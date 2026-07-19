# BaseRepository Usage Examples

Examples use the real models in this repo: `Corporation` → `Application` → `ApplicationFile`, and `User` (corporation- or school-scoped). Every call maps to a method that actually exists in [app/repositories/base_repository.py](../app/repositories/base_repository.py).

## Setup: declaring a repository

This is the "schema" that turns generic CRUD into a safe, client-facing query API — nothing is allowed unless it's explicitly listed (default-deny).

```python
from app.models.application import Application
from app.models.application_file import ApplicationFile, FileType
from app.models.user import User
from app.repositories.base_repository import (
    BaseRepository, CustomFilterConfig, FilterCondition, FilterOperator,
    IncludeSpec, RelationConfig, SortCondition,
)


class ApplicationRepository(BaseRepository[Application]):
    model = Application

    allow_filter = {
        "name",
        "corporation_id",
        "corporation.name",          # dot-path -> auto JOIN corporations
        "files.file_type",           # dot-path -> auto JOIN application_files
    }
    allow_sort = {"name"}
    allow_search = {"name", "corporation.name"}

    allow_include = {
        "files": RelationConfig(),                     # plain include, no default filter
        "corporation": RelationConfig(load_strategy="joined"),
    }

    # files is one-to-many: filtering/searching/including it can multiply
    # parent rows, so it must be flagged for the fan-out pagination path.
    fan_out_relations = {"files"}

    custom_filter_registry = {
        # shorthand form: value is just the bound method name
        "has_identity_file": "_filter_has_identity_file",
        # explicit form: also declares which relations the handler joins,
        # so fan-out is flagged automatically even without a plain allow_filter hit
        "min_file_count": CustomFilterConfig(method="_filter_min_file_count", relations=("files",)),
    }

    def _filter_has_identity_file(self, query, value: bool, joined: set[str]):
        if "files" not in joined:
            query = query.join(Application.files)
            joined.add("files")
        condition = ApplicationFile.file_type == FileType.IDENTITY
        return query.where(condition if value else ~condition)

    def _filter_min_file_count(self, query, value: int, joined: set[str]):
        # Example only: a real min-count filter needs a GROUP BY/HAVING.
        return query


class UserRepository(BaseRepository[User]):
    model = User

    allow_filter = {"name", "user_type", "school_id", "corporation_id"}
    allow_sort = {"name"}
    allow_search = {"name"}
    allow_include = {
        "school": RelationConfig(),
        "corporation": RelationConfig(),
    }
```

---

## Case 1 — Simple CRUD

The 80% case for any admin panel or REST resource.

```python
async def case_simple_crud(session):
    repo = ApplicationRepository(session)

    app_ = await repo.create(name="Onboarding Form", corporation_id=1)
    app_ = await repo.get_by_id(app_.id)
    app_ = await repo.update(app_, name="Onboarding Form v2")

    await repo.delete(app_)  # soft-delete if the model has deleted_at, else hard delete
```

## Case 2 — Plain listing with pagination

```python
async def case_list_paginated(session):
    repo = ApplicationRepository(session)
    page = await repo.list(limit=20, offset=0)
    total = await repo.count()
    return page, total
```

## Case 3 — Client-driven filtering via a whitelist

Typical `GET /apps?...` endpoint. Any field not in `allow_filter` raises `FilterNotAllowedError`.

```python
async def case_filtered_list(session):
    repo = ApplicationRepository(session)

    filters = [
        FilterCondition(field="name", operator=FilterOperator.ILIKE, value="onboarding"),
        FilterCondition(field="corporation_id", operator=FilterOperator.IN, value=[1, 2, 3]),
    ]
    return await repo.list(filters=filters, limit=25)
```

## Case 4 — Dot-path filter across a relationship

Auto-JOINs `corporations`, still whitelisted via `allow_filter`.

```python
async def case_relationship_filter(session):
    repo = ApplicationRepository(session)

    filters = [
        FilterCondition(field="corporation.name", operator=FilterOperator.EQ, value="Acme Corp"),
    ]
    return await repo.list(filters=filters)
```

## Case 5 — Free-text search

OR'd ILIKE across every field in `allow_search`.

```python
async def case_search(session):
    repo = ApplicationRepository(session)
    return await repo.list(search="acme", limit=10)
```

## Case 6 — Sorting

```python
async def case_sorted(session):
    repo = ApplicationRepository(session)
    sorts = [SortCondition(field="name", descending=False)]
    return await repo.list(sorts=sorts)
```

## Case 7 — Eager loading (N+1 avoidance)

Includes can be plain, column-limited, or nested with a call-time row filter (Laravel `->with(['files' => fn ($q) => ...])` style).

```python
async def case_includes(session):
    repo = ApplicationRepository(session)

    # simple include
    await repo.list(includes=["corporation"])

    # column-limited include: only id/name come back for files
    await repo.list(includes=["files:id,name"])

    # call-site row filter on the include
    only_identity_files = IncludeSpec(
        path="files",
        fields=["id", "name", "file_type"],
        criteria=lambda ApplicationFileModel: ApplicationFileModel.file_type == FileType.IDENTITY,
    )
    await repo.list(includes=[only_identity_files])
```

## Case 8 — Fan-out relation filter + pagination correctness

Filtering/searching on `files.*` joins a one-to-many relation, which can multiply parent rows. Because `files` is declared in `fan_out_relations`, `list()` automatically paginates distinct parent PKs first, then re-fetches with includes, so `limit`/`offset` stay correct.

```python
async def case_fan_out_safe_pagination(session):
    repo = ApplicationRepository(session)

    filters = [
        FilterCondition(field="files.file_type", operator=FilterOperator.EQ, value=FileType.IDENTITY),
    ]
    return await repo.list(filters=filters, includes=["files"], limit=10, offset=0)
```

## Case 9 — Custom filters

Business logic that doesn't reduce to a single column operator.

```python
async def case_custom_filter(session):
    repo = ApplicationRepository(session)
    return await repo.list(custom_filters={"has_identity_file": True})
```

## Case 10 — Combining everything

The shape of a real "list applications" endpoint.

```python
async def case_kitchen_sink(session):
    repo = ApplicationRepository(session)
    return await repo.list(
        filters=[FilterCondition(field="corporation_id", operator=FilterOperator.EQ, value=1)],
        custom_filters={"has_identity_file": True},
        search="onboarding",
        includes=["corporation", "files:id,name,file_type"],
        sorts=[SortCondition(field="name")],
        limit=20,
        offset=0,
    )
```

## Case 11 — Trusted internal lookups (bypass `allow_filter`)

`find_one_by`/`find_all` are for repository/service-internal code with hardcoded field names — not client input. `__` traverses relationships, same idea as Django's ORM double-underscore lookups.

```python
async def case_trusted_lookup(session):
    repo = ApplicationRepository(session)

    app_ = await repo.find_one_by(corporation_id=1, name="Onboarding Form")
    apps = await repo.find_all(corporation__name="Acme Corp", includes=["corporation"])
    return app_, apps
```

## Case 12 — `exists()` for cheap existence checks

```python
async def case_exists_check(session):
    repo = ApplicationRepository(session)
    filters = [FilterCondition(field="name", operator=FilterOperator.EQ, value="Onboarding Form")]
    return await repo.exists(filters=filters)
```

## Case 13 — Multi-tenancy

`ScopedMixin` filters every query automatically (via `do_orm_execute`), and `skip_tenant_scope` opts an internal/admin call out.

```python
async def case_tenant_scope_bypass(session):
    repo = ApplicationRepository(session)

    # Normal call: implicitly scoped to the current user_type/corporation_id/
    # school_id bound to the session (set elsewhere, e.g. middleware).
    scoped = await repo.list()

    # Admin/background job that must see across all tenants:
    unscoped = await repo.list(skip_tenant_scope=True)
    return scoped, unscoped
```

## Case 14 — Soft delete semantics

`delete()` vs `hard_delete()`, and reading through soft-deleted rows when needed (e.g. an admin "trash" view).

```python
async def case_soft_delete_semantics(session):
    repo = UserRepository(session)
    user = await repo.find_one_by(id=1)

    await repo.delete(user)  # sets deleted_at if the model has it, else removes the row;
    # excluded from subsequent list()/get_by_id() calls automatically once soft-deleted.

    # To see it anyway (e.g. a "deleted users" admin screen):
    still_visible = await repo.get_by_id(user.id, skip_soft_delete_scope=True)

    # To permanently remove regardless of soft-delete support:
    await repo.hard_delete(user)
    return still_visible
```

## Case 15 — Bulk insert

```python
async def case_bulk_create(session):
    repo = ApplicationRepository(session)
    return await repo.create_many([
        {"name": "Form A", "corporation_id": 1},
        {"name": "Form B", "corporation_id": 1},
    ])
```

## Case 16 — `get_or_create` / `upsert`

Non-atomic, check-then-act — can race under concurrent writers.

```python
async def case_get_or_create(session):
    repo = ApplicationRepository(session)
    instance, created = await repo.get_or_create(
        lookup={"corporation_id": 1, "name": "Default Form"},
        defaults={},
    )
    return instance, created


async def case_upsert(session):
    repo = ApplicationRepository(session)
    instance, created = await repo.upsert(
        lookup={"corporation_id": 1, "name": "Default Form"},
        defaults={"name": "Default Form (renamed)"},
    )
    return instance, created
```

## Case 17 — Atomic upsert via native `ON CONFLICT`

Use when concurrent writers are expected and `upsert()`'s race window is unacceptable. Requires a real unique constraint on the target columns.

```python
async def case_upsert_on_conflict(session):
    repo = ApplicationRepository(session)
    # Requires a UNIQUE constraint on (corporation_id, name) in the DB.
    return await repo.upsert_on_conflict(
        values={"corporation_id": 1, "name": "Default Form"},
        conflict_columns=["corporation_id", "name"],
        update_columns=["name"],
    )
```

---

## What this doesn't cover out of the box

- Aggregations / `GROUP BY` / `HAVING` (e.g. "orgs with > N applications")
- Cursor-based pagination (only `limit`/`offset`)
- Full-text search ranking (`allow_search` is plain OR'd ILIKE)
- Transactions spanning multiple repositories (session is shared, but commit/rollback boundaries are the caller's responsibility)
- Field-level write authorization (`create`/`update` take `**kwargs` verbatim; whitelisting what a client may write is a schema/service-layer concern)

These aren't oversights — they're genuinely out of scope for a generic base repository and belong in dedicated query objects or a service-layer whitelist.
