from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Generic, Sequence, Type, TypeVar

from sqlalchemy import and_, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, joinedload, selectinload

ModelType = TypeVar("ModelType", bound=DeclarativeBase)


class FilterOperator(str, Enum):
    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    IN = "in"
    NOT_IN = "not_in"
    LIKE = "like"
    ILIKE = "ilike"
    IS_NULL = "is_null"
    BETWEEN = "between"


@dataclass
class FilterCondition:
    field: str  # supports dot-path, e.g. "role.name"
    operator: FilterOperator
    value: Any = None


@dataclass
class RelationConfig:
    load_strategy: str = "selectin"  # "selectin" | "joined"
    # Closer to Laravel's behavior: unselected columns on a load_only'd
    # relation come back null and raise on access, instead of silently
    # issuing a lazy-load query.
    strict_columns: bool = False
    # Default row-level filter on the related model when the caller's
    # IncludeSpec doesn't supply its own (see IncludeSpec.criteria, which
    # takes priority when given). e.g.
    # criteria=lambda ApplicationFile: ApplicationFile.file_type.in_([...]).
    # Only applies at the leaf of a dotted include path (see
    # _build_load_option) — intermediate hops are always loaded in full.
    criteria: Callable[[Type], Any] | None = None


@dataclass
class IncludeSpec:
    """Laravel-style include, e.g. "org.owner:id,email" -> path="org.owner",
    fields=["id", "email"]. Column selection only applies at the leaf;
    intermediate hops in a dotted path are always loaded in full.

    criteria, like Laravel's ->with(['files' => fn ($q) => $q->where(...)]),
    is a call-time row-filter on the leaf's related model. When given, it
    REPLACES (does not AND with) the leaf's RelationConfig.criteria — the
    caller has full control over what's loaded, same as any other
    trusted-caller path in this repository (find_one_by/find_all bypass
    allow_filter the same way). allow_include still gates which
    relationship paths may be loaded at all; this only controls which rows
    within an already-permitted relationship."""

    path: str
    fields: list[str] | None = None
    criteria: Callable[[Type], Any] | None = None


@dataclass
class SortCondition:
    field: str
    descending: bool = False


@dataclass
class CustomFilterConfig:
    """Registers a custom_filter handler.

    method: bound method name, signature (self, query, value, joined: set[str]) -> query
    relations: relationship names the handler joins, e.g. ("orders",) — lets the
        repository auto-flag fan-out risk without the handler remembering to do it.
    """

    method: str
    relations: tuple[str, ...] = ()


class RepositoryError(Exception):
    pass


class FilterNotAllowedError(RepositoryError):
    def __init__(self, field_name: str):
        super().__init__(f"Filtering on '{field_name}' is not allowed")


class IncludeNotAllowedError(RepositoryError):
    def __init__(self, name: str):
        super().__init__(f"Include '{name}' is not allowed")


class UnknownCustomFilterError(RepositoryError):
    def __init__(self, name: str):
        super().__init__(f"Unknown custom filter '{name}'")


class BaseRepository(Generic[ModelType]):
    model: Type[ModelType]

    # Whitelists (default-deny)
    allow_filter: set[str] = set()
    allow_include: dict[str, RelationConfig] = {}
    allow_sort: set[str] = set()
    allow_search: set[str] = set()  # OR'd, ILIKE; supports dot-paths like allow_filter
    custom_filter_registry: dict[str, str | CustomFilterConfig] = {}

    # Relationship names that can multiply parent rows (one-to-many /
    # many-to-many) when filtered/joined. Triggers subquery pagination.
    fan_out_relations: set[str] = set()

    def __init__(self, session: AsyncSession):
        self.session = session

    def _base_query(self):
        return select(self.model)

    def _exec_options(
        self,
        query,
        skip_tenant_scope: bool = False,
        skip_soft_delete_scope: bool = False,
    ):
        if skip_tenant_scope:
            query = query.execution_options(skip_tenant_scope=True)
        if skip_soft_delete_scope:
            query = query.execution_options(skip_soft_delete_scope=True)
        return query

    def _resolve_field(self, query, path: str, joined: set[str]):
        parts = path.split(".")
        current_model = self.model

        for part in parts[:-1]:
            if part not in joined:
                relationship_attr = getattr(current_model, part)
                query = query.join(relationship_attr)
                joined.add(part)
                if part in self.fan_out_relations:
                    joined.add("__fan_out__")
            relationship_attr = getattr(current_model, part)
            current_model = relationship_attr.property.mapper.class_

        column = getattr(current_model, parts[-1])
        return column, query

    def _build_condition(self, column, operator: FilterOperator, value: Any):
        match operator:
            case FilterOperator.EQ:
                return column == value
            case FilterOperator.NE:
                return column != value
            case FilterOperator.GT:
                return column > value
            case FilterOperator.GTE:
                return column >= value
            case FilterOperator.LT:
                return column < value
            case FilterOperator.LTE:
                return column <= value
            case FilterOperator.IN:
                return column.in_(value)
            case FilterOperator.NOT_IN:
                return column.not_in(value)
            case FilterOperator.LIKE:
                return column.like(f"%{value}%")
            case FilterOperator.ILIKE:
                return column.ilike(f"%{value}%")
            case FilterOperator.IS_NULL:
                return column.is_(None) if value else column.is_not(None)
            case FilterOperator.BETWEEN:
                lo, hi = value
                return column.between(lo, hi)
            case _:
                raise RepositoryError(f"Unsupported operator: {operator}")

    def _apply_filters(self, query, filters: list[FilterCondition], joined: set[str]):
        if not filters:
            return query

        conditions = []
        for f in filters:
            if f.field not in self.allow_filter:
                raise FilterNotAllowedError(f.field)
            column, query = self._resolve_field(query, f.field, joined)
            conditions.append(self._build_condition(column, f.operator, f.value))

        if conditions:
            query = query.where(and_(*conditions))
        return query

    def _resolve_custom_filter_config(self, name: str) -> CustomFilterConfig:
        raw = self.custom_filter_registry.get(name)
        if raw is None:
            raise UnknownCustomFilterError(name)
        if isinstance(raw, str):
            return CustomFilterConfig(method=raw)
        return raw

    def _apply_custom_filters(self, query, custom_filters: dict[str, Any], joined: set[str]):
        if not custom_filters:
            return query

        for name, value in custom_filters.items():
            config = self._resolve_custom_filter_config(name)

            # Auto fan-out flag based on declared relations, before calling
            # the handler — the handler still dedupes its own joins.
            for relation in config.relations:
                if relation in self.fan_out_relations:
                    joined.add("__fan_out__")

            handler = getattr(self, config.method)
            query = handler(query, value, joined)
        return query

    def _apply_search(self, query, term: str | None, joined: set[str]):
        if not term or not self.allow_search:
            return query

        conditions = []
        for search_field in self.allow_search:
            column, query = self._resolve_field(query, search_field, joined)
            conditions.append(column.ilike(f"%{term}%"))

            relation = search_field.rsplit(".", 1)[0] if "." in search_field else None
            if relation and relation in self.fan_out_relations:
                joined.add("__fan_out__")

        if conditions:
            query = query.where(or_(*conditions))
        return query

    def _parse_include(self, raw: str) -> IncludeSpec:
        if ":" in raw:
            path, field_str = raw.split(":", 1)
            fields = [f.strip() for f in field_str.split(",") if f.strip()]
            return IncludeSpec(path=path.strip(), fields=fields or None)
        return IncludeSpec(path=raw.strip())

    def _build_load_option(self, spec: IncludeSpec):
        if spec.path not in self.allow_include:
            raise IncludeNotAllowedError(spec.path)

        config = self.allow_include[spec.path]
        parts = spec.path.split(".")
        current_model = self.model
        load_opt = None

        for i, part in enumerate(parts):
            relationship_attr = getattr(current_model, part)
            is_leaf = i == len(parts) - 1
            # Intermediate hops default to selectin to avoid accidental
            # cartesian joins; only the leaf's config picks the strategy.
            strategy = config.load_strategy if is_leaf else "selectin"

            related_model = relationship_attr.property.mapper.class_
            if is_leaf:
                # Call-time criteria (IncludeSpec) takes priority over the
                # repository-declared default (RelationConfig) — see
                # IncludeSpec's docstring.
                criteria = spec.criteria if spec.criteria is not None else config.criteria
                if criteria is not None:
                    relationship_attr = relationship_attr.and_(criteria(related_model))

            if load_opt is None:
                load_opt = (
                    selectinload(relationship_attr)
                    if strategy == "selectin"
                    else joinedload(relationship_attr)
                )
            else:
                load_opt = (
                    load_opt.selectinload(relationship_attr)
                    if strategy == "selectin"
                    else load_opt.joinedload(relationship_attr)
                )

            current_model = related_model

        if spec.fields:
            columns = [getattr(current_model, f) for f in spec.fields]
            load_opt = load_opt.load_only(*columns, raiseload=config.strict_columns)

        return load_opt

    def _apply_includes(self, query, includes: list[str | IncludeSpec] | None):
        if not includes:
            return query

        for raw in includes:
            spec = raw if isinstance(raw, IncludeSpec) else self._parse_include(raw)
            query = query.options(self._build_load_option(spec))

        return query

    def _apply_sort(self, query, sorts: list[SortCondition] | None, joined: set[str]):
        if not sorts:
            return query

        for s in sorts:
            if s.field not in self.allow_sort:
                raise RepositoryError(f"Sorting on '{s.field}' is not allowed")
            column, query = self._resolve_field(query, s.field, joined)
            query = query.order_by(column.desc() if s.descending else column.asc())
        return query

    async def list(
        self,
        filters: list[FilterCondition] | None = None,
        custom_filters: dict[str, Any] | None = None,
        search: str | None = None,
        includes: list[str | IncludeSpec] | None = None,
        sorts: list[SortCondition] | None = None,
        limit: int | None = 50,
        offset: int = 0,
        skip_tenant_scope: bool = False,
        skip_soft_delete_scope: bool = False,
    ) -> Sequence[ModelType]:
        """limit=None fetches every matching row, unpaginated."""
        joined: set[str] = set()

        query = self._base_query()
        query = self._apply_filters(query, filters or [], joined)
        query = self._apply_custom_filters(query, custom_filters or {}, joined)
        query = self._apply_search(query, search, joined)
        query = self._apply_sort(query, sorts, joined)

        fan_out = "__fan_out__" in joined

        if fan_out:
            # A relationship filter could multiply parent rows. Paginate on
            # distinct primary keys first, then re-fetch + eager-load so
            # LIMIT/OFFSET reflect parent rows, not joined rows.
            pk_column = self.model.__mapper__.primary_key[0]
            id_query = query.with_only_columns(distinct(pk_column)).offset(offset)
            if limit is not None:
                id_query = id_query.limit(limit)
            id_query = self._exec_options(id_query, skip_tenant_scope, skip_soft_delete_scope)
            id_result = await self.session.execute(id_query)
            ids = [row[0] for row in id_result.all()]
            if not ids:
                return []

            fetch_query = self._base_query().where(pk_column.in_(ids))
            fetch_query = self._apply_includes(fetch_query, includes)
            fetch_query = self._apply_sort(fetch_query, sorts, set())
            fetch_query = self._exec_options(fetch_query, skip_tenant_scope, skip_soft_delete_scope)
            result = await self.session.execute(fetch_query)
            return result.scalars().unique().all()

        query = self._apply_includes(query, includes)
        query = query.offset(offset)
        if limit is not None:
            query = query.limit(limit)
        query = self._exec_options(query, skip_tenant_scope, skip_soft_delete_scope)
        result = await self.session.execute(query)
        return result.scalars().unique().all()

    async def count(
        self,
        filters: list[FilterCondition] | None = None,
        custom_filters: dict[str, Any] | None = None,
        search: str | None = None,
        skip_tenant_scope: bool = False,
        skip_soft_delete_scope: bool = False,
    ) -> int:
        joined: set[str] = set()
        query = self._base_query()
        query = self._apply_filters(query, filters or [], joined)
        query = self._apply_custom_filters(query, custom_filters or {}, joined)
        query = self._apply_search(query, search, joined)

        pk_name = self.model.__mapper__.primary_key[0].name
        subquery = query.subquery()
        count_query = select(func.count(distinct(subquery.c[pk_name])))
        count_query = self._exec_options(count_query, skip_tenant_scope, skip_soft_delete_scope)
        result = await self.session.execute(count_query)
        return result.scalar_one()

    async def get_by_id(
        self,
        id_: Any,
        includes: list[str | IncludeSpec] | None = None,
        skip_tenant_scope: bool = False,
        skip_soft_delete_scope: bool = False,
    ) -> ModelType | None:
        pk_column = self.model.__mapper__.primary_key[0]
        query = self._base_query().where(pk_column == id_)
        query = self._apply_includes(query, includes)
        query = self._exec_options(query, skip_tenant_scope, skip_soft_delete_scope)
        result = await self.session.execute(query)
        return result.scalars().unique().one_or_none()

    async def exists(
        self,
        filters: list[FilterCondition] | None = None,
        skip_tenant_scope: bool = False,
        skip_soft_delete_scope: bool = False,
    ) -> bool:
        joined: set[str] = set()
        query = self._base_query()
        query = self._apply_filters(query, filters or [], joined)
        pk_name = self.model.__mapper__.primary_key[0].name
        subquery = query.subquery()
        exists_query = select(subquery.c[pk_name]).limit(1)
        exists_query = self._exec_options(exists_query, skip_tenant_scope, skip_soft_delete_scope)
        result = await self.session.execute(exists_query)
        return result.first() is not None

    async def create(self, **kwargs) -> ModelType:
        instance = self.model(**kwargs)
        self.session.add(instance)
        await self.session.flush()
        return instance

    async def update(self, instance: ModelType, **kwargs) -> ModelType:
        for key, value in kwargs.items():
            setattr(instance, key, value)
        await self.session.flush()
        return instance

    async def delete(self, instance: ModelType) -> None:
        """Soft-deletes if the model has SoftDeleteMixin's deleted_at
        column, else falls back to a real SQL DELETE. Use hard_delete to
        force a real delete on a soft-deletable model."""
        if hasattr(instance, "deleted_at"):
            instance.deleted_at = func.now()
            await self.session.flush()
            return

        await self.session.delete(instance)
        await self.session.flush()

    async def hard_delete(self, instance: ModelType) -> None:
        await self.session.delete(instance)
        await self.session.flush()

    # Bypasses allow_filter deliberately: allow_filter guards the dynamic,
    # client-driven filter path. These are for repository/service code
    # calling with known, trusted field names — same distinction as
    # Django's `.filter(**kwargs)` used internally vs. a whitelisted API
    # filter layer. Field names use "__" for relationship traversal, e.g.
    # find_one_by(role__name="admin").

    def _kwargs_to_conditions(self, query, kwargs: dict[str, Any], joined: set[str]):
        conditions = []
        for key, value in kwargs.items():
            path = key.replace("__", ".")
            column, query = self._resolve_field(query, path, joined)
            if isinstance(value, (list, tuple, set)):
                conditions.append(column.in_(value))
            else:
                conditions.append(column == value)
        return query, conditions

    async def find_one_by(
        self,
        includes: list[str | IncludeSpec] | None = None,
        skip_tenant_scope: bool = False,
        skip_soft_delete_scope: bool = False,
        **kwargs,
    ) -> ModelType | None:
        """Returns None on 0 matches; does not raise on >1 — use get_by_id,
        or add a uniqueness constraint upstream, if that must be guaranteed."""
        joined: set[str] = set()
        query = self._base_query()
        query, conditions = self._kwargs_to_conditions(query, kwargs, joined)
        if conditions:
            query = query.where(and_(*conditions))
        query = self._apply_includes(query, includes)
        query = query.limit(1)
        query = self._exec_options(query, skip_tenant_scope, skip_soft_delete_scope)

        result = await self.session.execute(query)
        return result.scalars().unique().one_or_none()

    async def find_all(
        self,
        includes: list[str | IncludeSpec] | None = None,
        sorts: list[SortCondition] | None = None,
        limit: int | None = None,
        offset: int = 0,
        skip_tenant_scope: bool = False,
        skip_soft_delete_scope: bool = False,
        **kwargs,
    ) -> Sequence[ModelType]:
        """Skips allow_filter/allow_sort validation — same trust boundary as
        find_one_by. Prefer list() for anything driven by client input."""
        joined: set[str] = set()
        query = self._base_query()
        query, conditions = self._kwargs_to_conditions(query, kwargs, joined)
        if conditions:
            query = query.where(and_(*conditions))

        if sorts:
            for s in sorts:
                column, query = self._resolve_field(query, s.field, joined)
                query = query.order_by(column.desc() if s.descending else column.asc())

        query = self._apply_includes(query, includes)
        if limit is not None:
            query = query.limit(limit).offset(offset)
        query = self._exec_options(query, skip_tenant_scope, skip_soft_delete_scope)

        result = await self.session.execute(query)
        return result.scalars().unique().all()

    async def upsert(
        self,
        lookup: dict[str, Any],
        defaults: dict[str, Any] | None = None,
    ) -> tuple[ModelType, bool]:
        """Check-then-act, not atomic — under concurrent writers this can
        race (two requests both miss the lookup and both insert). For a
        hard uniqueness guarantee, use upsert_on_conflict, which requires a
        real unique constraint on the target column(s)."""
        instance = await self.find_one_by(**lookup)
        defaults = defaults or {}

        if instance:
            for key, value in defaults.items():
                setattr(instance, key, value)
            await self.session.flush()
            return instance, False

        instance = self.model(**{**lookup, **defaults})
        self.session.add(instance)
        await self.session.flush()
        return instance, True

    async def upsert_on_conflict(
        self,
        values: dict[str, Any],
        conflict_columns: list[str],
        update_columns: list[str] | None = None,
    ) -> ModelType:
        """Atomic upsert via Postgres INSERT ... ON CONFLICT DO UPDATE.
        conflict_columns must correspond to a real unique/primary key
        constraint, or Postgres will raise."""
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        update_columns = update_columns or [
            k for k in values.keys() if k not in conflict_columns
        ]

        stmt = pg_insert(self.model).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=conflict_columns,
            set_={col: getattr(stmt.excluded, col) for col in update_columns},
        ).returning(self.model)

        result = await self.session.execute(stmt)
        await self.session.flush()
        return result.scalar_one()

    async def create_many(self, items: list[dict[str, Any]]) -> Sequence[ModelType]:
        instances = [self.model(**item) for item in items]
        self.session.add_all(instances)
        await self.session.flush()
        return instances

    async def get_or_create(
        self,
        lookup: dict[str, Any],
        defaults: dict[str, Any] | None = None,
    ) -> tuple[ModelType, bool]:
        """Like upsert, but never updates an existing row — only creates if
        missing. Same non-atomic caveat applies."""
        instance = await self.find_one_by(**lookup)
        if instance:
            return instance, False

        instance = self.model(**{**lookup, **(defaults or {})})
        self.session.add(instance)
        await self.session.flush()
        return instance, True
