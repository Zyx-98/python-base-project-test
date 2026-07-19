# Cursor Agent Prompt — `base_repository.py` Refactor

Copy everything below the rule into Cursor Agent.

---

Refactor `app/repositories/base_repository.py` for an early-stage product app (~10 models total, all CRUD-shaped). Read the whole file first, plus `app/database.py`, `app/models/scoping.py`, `app/repositories/application_repository.py`, and `app/services/application_service.py` (the only current caller) before changing anything.

## Goals

### 1. Unify `list`, `count`, and `get_by_id` around one `get` method

Today `list()` is the fully-featured query path (filters, custom_filters, search, sorts, limit/offset, includes, fan-out-safe pagination) but `get_by_id()` is a separate, thinner method that only takes `id_` + `includes` — it doesn't go through `allow_filter`/`allow_include` the same way and can't take arbitrary filter conditions.

Refactor so a single method — call it `get` — is the one query entrypoint for both "fetch a page of rows" and "fetch a single row", parameterized by the same `filters` / `custom_filters` / `search` / `includes` / `sorts` building blocks that `list()` already has. Concretely:

- `get(*, filters=None, custom_filters=None, search=None, includes=None, sorts=None, limit=50, offset=0, skip_tenant_scope=False, skip_soft_delete_scope=False) -> Sequence[ModelType]` replaces `list()`. `limit` is `int | None`: passing `limit=None` returns every matching row unpaginated (no `.limit()`/`.offset()` applied on either the plain path or the fan-out distinct-PK path) — `list()` already implements this (see `app/repositories/base_repository.py`), so carry it over into `get` rather than dropping it.
- Add a thin single-row convenience on top of it — e.g. `get_one(...)` or `first(...)` — that calls `get(limit=1, ...)` and returns `ModelType | None` instead of a sequence. This is what `get_by_id` becomes: a call site can do `get_one(filters=[FilterCondition(field="id", operator=FilterOperator.EQ, value=id_)], includes=...)`, or keep a dedicated `get_by_id(id_, includes=..., ...)` thin wrapper around `get_one` if that reads better at call sites — your call, but it must go through the same `allow_include` / whitelist path `get`/`list` uses, not a separate code path.
- Decide whether `count()` stays standalone (it has a different SELECT shape — `func.count(distinct(pk))` over a subquery — so it likely can't just call `get()`) or becomes a `count=True`-style flag on the same method. Prefer keeping `count()` separate if unifying it would make `get` return different types depending on a flag — don't make `get`'s return type conditional on a parameter.
- Preserve the existing fan-out-safe pagination behavior in `list()` (the `fan_out_relations` / `__fan_out__` / distinct-PK-then-refetch logic at lines 340–365) exactly — this is load-bearing for correct `limit`/`offset` when a filter/search/include joins a one-to-many relation, and must carry over into `get` unchanged in behavior.
- Update `allow_include` enforcement so it's applied uniformly: right now `get_by_id`'s `includes` already goes through `_apply_includes` → `_build_load_option` → `IncludeNotAllowedError` if not in `allow_include`, so this check already exists — just make sure the unified `get` keeps it for both the single-row and multi-row paths, and doesn't accidentally bypass it anywhere `find_one_by`/`find_all` do today (those intentionally bypass `allow_filter`/`allow_sort` for trusted internal callers — see the comment above `_kwargs_to_conditions` at line 446 — decide if that trust boundary still makes sense for this app or if it should collapse into `get`/`get_one` too now that the app is small; if you collapse it, `allow_include` must still gate what `find_one_by`/`find_all`-equivalent trusted calls can eager-load, same as today).

### 2. Preserve pagination guarantees

`limit`/`offset` semantics — including the fan-out-safe two-phase query (paginate distinct parent PKs, then re-fetch with includes) — must produce identical results before and after. Do not change default `limit` (50) or silently drop `offset`. If you rename parameters, update every call site.

### 3. Tenant scope / soft-delete: no change needed, just verify

The actual scoping logic already lives on the model side, not in `base_repository.py`:
- `ScopedMixin.scope_criteria` (`app/models/scoping.py`) + the `do_orm_execute` listener `apply_tenant_scope` in `app/database.py` auto-apply tenant scoping via `with_loader_criteria` on every SELECT.
- `SoftDeleteMixin` (`app/models/scoping.py`) + the `apply_soft_delete_scope` listener in `app/database.py` auto-exclude soft-deleted rows the same way.
- `base_repository.py` only ever toggles this via `execution_options(skip_tenant_scope=True)` / `execution_options(skip_soft_delete_scope=True)` in `_exec_options`.

This design is correct and should NOT be re-architected — do not move `scope_criteria` logic into the repository, and do not have the repository build its own tenant/soft-delete WHERE clauses. Just confirm after your refactor that every query path in the new `get`/`get_one`/`count`/etc. still calls `_exec_options(...)` (or equivalent) with `skip_tenant_scope`/`skip_soft_delete_scope` passed through, so the listener-based auto-scoping keeps working unchanged. If you rename `_exec_options` or restructure how execution_options get attached, keep both flags wired through every read path, including the fan-out re-fetch query.

### 4. Soft delete: reuse/enhance, don't reinvent

`delete()` (lines 430–440) already does the right thing: soft-delete via `deleted_at = func.now()` if the model has `SoftDeleteMixin`, else a real `DELETE`, with `hard_delete()` as an explicit escape hatch. Keep this behavior. If it's useful for the app's ~10 models, consider adding a small helper for "restore" (un-soft-delete: set `deleted_at = None`) since `skip_soft_delete_scope` already lets you read trashed rows but there's currently no method to un-delete one — only add this if it's a natural, small addition, not speculative scope creep.

### 5. Remove redundant methods/files

With ~10 models and this being a fresh product app, evaluate whether all of these still earn their keep, and remove what doesn't:
- `find_one_by` / `find_all` — these exist to bypass `allow_filter`/`allow_sort` for "trusted internal" callers (see comment at line 446). Decide: does this app actually need a separate trusted-bypass path, or can internal callers just use `get`/`get_one` with explicit `FilterCondition`s? Losing unpaginated fetch is NOT a reason to keep `find_all` — `get`'s `limit=None` already covers "fetch everything," so the only remaining difference would be the whitelist bypass itself. If nothing in the codebase relies on the bypass semantics (check via search — as of now only `app/services/application_service.py` calls repository methods, and it only calls `get_by_id`), consider deleting `find_one_by`/`find_all`/`_kwargs_to_conditions` entirely rather than keeping a parallel query path.
- `upsert` vs `upsert_on_conflict` vs `get_or_create` — these overlap a lot (`upsert` and `get_or_create` both do check-then-act via `find_one_by`, differing only in whether they update on hit). If the app doesn't need the non-atomic race-prone versions, collapse to whichever subset is actually used, or keep all three only if each has a real distinct use case — don't keep methods with zero call sites "just in case."
- `create_many` — keep only if bulk insert is an actual need for this product; otherwise drop it.
- Search for any other dead code this refactor creates (e.g. `_kwargs_to_conditions` becomes unreachable if `find_one_by`/`find_all` are removed).

Grep the whole repo for every call site of every method you touch or remove (`grep -rn "\.get_by_id\|\.list(\|\.count(\|\.find_one_by\|\.find_all\|\.upsert\|\.get_or_create\|\.create_many\|\.hard_delete" --include="*.py" app`) and update them. As of now the only call site outside `base_repository.py`/`application_repository.py` is `app/services/application_service.py`'s `get_detail`, which calls `get_by_id(id_, includes=[...])` — update it to whatever the new API is.

### 6. Prefer modify/rename over new methods

Before adding a new method name, check if an existing one can be renamed or extended to cover the case. Don't end up with two methods that do almost the same query for no reason. The end state should have fewer total public methods than today, not more.

## Constraints

- Keep `FilterCondition`, `FilterOperator`, `RelationConfig`, `IncludeSpec`, `SortCondition`, `CustomFilterConfig`, and the `*NotAllowedError` exception classes — these are the public query vocabulary and don't need to change shape unless the method unification forces it.
- Keep behavior 1:1 for anything not explicitly called out above — this is a structural refactor of the method surface, not a rewrite of filter/sort/include/search semantics.
- Update `app/repositories/application_repository.py` and `app/services/application_service.py` as needed to match the new API.
- If there are tests for `base_repository.py` or `application_repository.py`/`application_service.py`, run them after and fix breakage. If there are none, at minimum manually trace through `get_detail`'s call to confirm the new API produces the same query.

## Deliverable

Show a summary of: which methods were removed/renamed/merged and why, what changed in `application_repository.py`/`application_service.py`, and explicit confirmation that tenant-scope and soft-delete auto-filtering still apply on every read path (list/get/get_one/count/find equivalents) after the refactor.
