# Cursor Agent Prompt — `base_repository.py` Refactor

Copy everything below the rule into Cursor Agent.

---

Refactor this product's `base_repository.py` (find its actual path — likely `app/repositories/base_repository.py` or similar). Before changing anything:

1. Read the whole file first.
2. Find and read the session-scoping/lifecycle setup it depends on (the equivalent of a `database.py` with tenant-scope / soft-delete `do_orm_execute` listeners, or wherever that logic actually lives in this repo — do not assume the file name, locate it).
3. Find and read every model mixin the repository's scoping/soft-delete logic depends on (the equivalent of `scoping.py`).
4. Enumerate every concrete repository subclass (`grep -rn "BaseRepository\[" --include="*.py"` or equivalent) and every call site of any `BaseRepository` method across the whole codebase (services, routes, tasks, scripts, tests) — not just one representative caller. Build a real inventory before touching anything; the rest of this prompt refers to "all call sites" and "all repositories," meaning what you find in this step, not a single example.

Do not assume this is a small app with one caller — check the actual scale (number of model/repository subclasses, number of call sites) before deciding how aggressively to simplify in Goal 5.

## Goals

### 1. Unify `list`, `count`, and `get_by_id` around one `get` method

Today `list()` is the fully-featured query path (filters, custom_filters, search, sorts, limit/offset, includes, fan-out-safe pagination) but `get_by_id()` is a separate, thinner method that only takes `id_` + `includes` — it doesn't go through `allow_filter`/`allow_include` the same way and can't take arbitrary filter conditions.

Refactor so a single method — call it `get` — is the one query entrypoint for both "fetch a page of rows" and "fetch a single row", parameterized by the same `filters` / `custom_filters` / `search` / `includes` / `sorts` building blocks that `list()` already has. Concretely:

- `get(*, filters=None, custom_filters=None, search=None, includes=None, sorts=None, limit=50, offset=0, skip_tenant_scope=False, skip_soft_delete_scope=False) -> Sequence[ModelType]` replaces `list()`. `limit` is `int | None`: passing `limit=None` returns every matching row unpaginated (no `.limit()`/`.offset()` applied on either the plain path or the fan-out distinct-PK path) — `list()` already implements this, so carry it over into `get` rather than dropping it.
- Add a thin single-row convenience on top of it — e.g. `get_one(...)` or `first(...)` — that calls `get(limit=1, ...)` and returns `ModelType | None` instead of a sequence. This is what `get_by_id` becomes: a call site can do `get_one(filters=[FilterCondition(field="id", operator=FilterOperator.EQ, value=id_)], includes=...)`, or keep a dedicated `get_by_id(id_, includes=..., ...)` thin wrapper around `get_one` if that reads better at call sites — your call, but it must go through the same `allow_include` / whitelist path `get`/`list` uses, not a separate code path.
- Decide whether `count()` stays standalone (it has a different SELECT shape — `func.count(distinct(pk))` over a subquery — so it likely can't just call `get()`) or becomes a `count=True`-style flag on the same method. Prefer keeping `count()` separate if unifying it would make `get` return different types depending on a flag — don't make `get`'s return type conditional on a parameter.
- Preserve the existing fan-out-safe pagination behavior in `list()` (the `fan_out_relations` / `__fan_out__` / distinct-PK-then-refetch logic) exactly — this is load-bearing for correct `limit`/`offset` when a filter/search/include joins a one-to-many relation, and must carry over into `get` unchanged in behavior.
- Update `allow_include` enforcement so it's applied uniformly: right now `get_by_id`'s `includes` already goes through `_apply_includes` → `_build_load_option` → `IncludeNotAllowedError` if not in `allow_include`, so this check already exists — just make sure the unified `get` keeps it for both the single-row and multi-row paths, and doesn't accidentally bypass it anywhere `find_one_by`/`find_all` do today (those intentionally bypass `allow_filter`/`allow_sort` for trusted internal callers — see the comment above `_kwargs_to_conditions` — decide, based on the real call-site inventory from step 4 above, whether that trust boundary still earns its keep or should collapse into `get`/`get_one`; if you collapse it, `allow_include` must still gate what `find_one_by`/`find_all`-equivalent trusted calls can eager-load, same as today).

### 2. Preserve pagination guarantees

`limit`/`offset` semantics — including the fan-out-safe two-phase query (paginate distinct parent PKs, then re-fetch with includes) — must produce identical results before and after. Do not change default `limit` (50) or silently drop `offset`. If you rename parameters, update every call site.

### 3. Tenant scope / soft-delete: no change needed, just verify

The actual scoping logic lives on the model side / session-event-listener side, not in `base_repository.py` — confirm this product follows the same split (tenant-scope and soft-delete criteria attached via `with_loader_criteria` in a `do_orm_execute`-style listener, keyed off mixins on the models) rather than assuming it. If it does:

- A `ScopedMixin`-equivalent (or whatever this product calls it) + a `do_orm_execute` listener auto-apply tenant scoping via `with_loader_criteria` on every SELECT.
- A `SoftDeleteMixin`-equivalent + a matching listener auto-exclude soft-deleted rows the same way.
- `base_repository.py` only ever toggles this via `execution_options(skip_tenant_scope=True)` / `execution_options(skip_soft_delete_scope=True)` (or this product's equivalent flag names) in `_exec_options`.

This design is correct and should NOT be re-architected — do not move `scope_criteria` logic into the repository, and do not have the repository build its own tenant/soft-delete WHERE clauses. Just confirm after your refactor that every query path in the new `get`/`get_one`/`count`/etc. still calls `_exec_options(...)` (or equivalent) with `skip_tenant_scope`/`skip_soft_delete_scope` passed through, so the listener-based auto-scoping keeps working unchanged. If you rename `_exec_options` or restructure how execution_options get attached, keep both flags wired through every read path, including the fan-out re-fetch query.

### 3.5 Session / Unit-of-Work: no change needed, just verify

This product's `BaseRepository` operates under a unit-of-work pattern: it does not own the session lifecycle or transaction boundary — it receives `session` via `__init__`, and something outside the repository (find it — e.g. a UoW context manager, middleware, or a `get_db`-style dependency — search the codebase for it before assuming) owns `commit()`/`rollback()` at a higher boundary than any single repository call.

Repository methods calling `session.flush()` (in `create`, `update`, `delete`, `hard_delete`, `upsert`, `upsert_on_conflict`, `create_many`, `get_or_create`) is expected and must stay exactly as-is — `flush()` is not `commit()` and does not end the UoW's transaction. While merging `list`/`get_by_id`/`count` into `get` (and while deciding what to do with `find_one_by`/`find_all`/`upsert`/`get_or_create` in Goal 5):

- Do not add `session.commit()` or `session.rollback()` anywhere in `base_repository.py`.
- Do not change which methods call `flush()` vs. not, and do not move a `flush()` call to a different point in a merged method without confirming it doesn't change when partially-written state becomes visible to other queries in the same transaction.
- If collapsing `upsert`/`get_or_create`/`find_one_by`-based check-then-act logic, keep in mind these are documented as non-atomic (race-prone under concurrent writers) specifically because they don't control the transaction boundary — that caveat must survive the refactor in whatever docstring covers the merged method(s), not just the deleted ones.

### 4. Soft delete: reuse/enhance, don't reinvent

`delete()` already does the right thing: soft-delete via `deleted_at = func.now()` if the model has `SoftDeleteMixin`, else a real `DELETE`, with `hard_delete()` as an explicit escape hatch. Keep this behavior. If it's genuinely useful across this product's models, consider adding a small helper for "restore" (un-soft-delete: set `deleted_at = None`) since `skip_soft_delete_scope` already lets you read trashed rows but there's currently no method to un-delete one — only add this if it's a natural, small addition, not speculative scope creep.

### 5. Remove redundant methods/files

Using the real repository/model/call-site inventory you built in step 4 above (not an assumption about app size), evaluate whether all of these still earn their keep, and remove what doesn't. Weigh this against actual usage — a codebase with many repositories and call sites should be more conservative about deletion than a small one, since "no call sites found" is easy to get wrong with an incomplete grep:

- `find_one_by` / `find_all` — these exist to bypass `allow_filter`/`allow_sort` for "trusted internal" callers (see the comment above `_kwargs_to_conditions`). Decide, from the real call-site inventory: does this product actually need a separate trusted-bypass path, or can internal callers just use `get`/`get_one` with explicit `FilterCondition`s? Losing unpaginated fetch is NOT a reason to keep `find_all` — `get`'s `limit=None` already covers "fetch everything," so the only remaining difference would be the whitelist bypass itself. Only delete `find_one_by`/`find_all`/`_kwargs_to_conditions` if the inventory confirms nothing relies on the bypass semantics — if any caller does, keep them.
- `upsert` vs `upsert_on_conflict` vs `get_or_create` — these overlap a lot (`upsert` and `get_or_create` both do check-then-act via `find_one_by`, differing only in whether they update on hit). If the product doesn't need the non-atomic race-prone versions anywhere, collapse to whichever subset is actually used, or keep all three only if each has a real distinct use case — don't keep methods with zero call sites "just in case," but don't delete methods with real call sites either.
- `create_many` — keep only if bulk insert is an actual need for this product; otherwise drop it.
- Search for any other dead code this refactor creates (e.g. `_kwargs_to_conditions` becomes unreachable if `find_one_by`/`find_all` are removed).

Using the call-site inventory from step 4, re-grep for every call site of every method you touch or remove (`grep -rn "\.get_by_id\|\.list(\|\.count(\|\.find_one_by\|\.find_all\|\.upsert\|\.get_or_create\|\.create_many\|\.hard_delete" --include="*.py" .` adjusted to this repo's source root) and update every one of them — across all services/routes/tasks/scripts/tests, not just the repositories most similar to the example you read first.

### 6. Prefer modify/rename over new methods

Before adding a new method name, check if an existing one can be renamed or extended to cover the case. Don't end up with two methods that do almost the same query for no reason. The end state should have fewer total public methods than today, not more.

### 7. Controller/query-schema layer: replace hand-written filter-building with a declarative mapping

This product's controllers (routers/views — find the actual layer, framework may not be FastAPI) currently build `filters`/`custom_filters` for repository calls by hand, e.g. a per-field `if query.x is not None: filters.append(FilterCondition(...))` block repeated in each service/controller method. Find every place that currently does this (grep for `FilterCondition(` and `custom_filters\[` / `custom_filters =` outside `base_repository.py` itself) and replace it with a declarative version:

- Define query-param schemas (Pydantic `BaseModel` or this product's equivalent request-validation layer) where each filterable field declares its own mapping via field metadata — e.g. a `filter_field(operator, target=None)` helper that stores `{"filter_op": operator, "filter_target": target}` on the field, and a `custom_filter_field(name=None)` helper for fields that feed `custom_filters` instead.
- Write two small, shared, reusable functions — e.g. `to_filter_conditions(query) -> list[FilterCondition]` and `to_custom_filters(query) -> dict[str, Any]` — that walk the schema's fields once, read that metadata, skip `None` values, and produce the `filters`/`custom_filters` arguments. These live in one shared module (e.g. alongside the query schemas), not duplicated per endpoint.
- Every list/search endpoint's service method then becomes `self.repository.get(filters=to_filter_conditions(query), custom_filters=to_custom_filters(query), search=query.search, ...)` — no per-field `if` branches at any call site.
- This does not change `allow_filter`/`allow_include`/`allow_sort` enforcement in the repository at all — the repository-side whitelist stays the sole security boundary; the schema layer is purely about removing boilerplate at the call site, not a trust boundary itself. A schema field must still map to something present in the target repository's `allow_filter`/`custom_filter_registry`, or the existing `FilterNotAllowedError`/`UnknownCustomFilterError` will correctly reject it at call time — don't try to validate that overlap in the schema layer too.
- If existing endpoints' hand-written filter-building blocks are being replaced, confirm each replacement produces the same `FilterCondition`/`custom_filters` values for the same query params (same field name, same operator, same value shape) — this is a call-site refactor, not a behavior change to what gets filtered.

## Constraints

- Keep `FilterCondition`, `FilterOperator`, `RelationConfig`, `IncludeSpec`, `SortCondition`, `CustomFilterConfig`, and the `*NotAllowedError` exception classes — these are the public query vocabulary and don't need to change shape unless the method unification forces it.
- Keep behavior 1:1 for anything not explicitly called out above — this is a structural refactor of the method surface, not a rewrite of filter/sort/include/search semantics.
- Update every concrete repository subclass and every service/route/task/script call site found in step 4 as needed to match the new API — not just one representative example.
- If there are tests covering `base_repository.py` or any repository/service that calls it, run them after and fix breakage. If coverage is thin or absent for a given call site, at minimum manually trace through that call to confirm the new API produces the same query.

## Deliverable

Show a summary of: which methods were removed/renamed/merged and why, the full list of files changed at call sites (not just repositories), and explicit confirmation that tenant-scope and soft-delete auto-filtering still apply on every read path (list/get/get_one/count/find equivalents) after the refactor.
