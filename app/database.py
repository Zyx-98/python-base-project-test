import os

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Session, with_loader_criteria

from app.context import get_current_user

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+asyncpg://demo:demo@localhost:5432/demo"
)

engine = create_async_engine(DATABASE_URL)
async_session = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


@event.listens_for(Session, "do_orm_execute")
def apply_tenant_scope(execute_state):
    """Auto-applies ScopedMixin.scope_criteria (see app/models/scoping.py)
    to every SELECT via with_loader_criteria, driven by the authenticated
    user's own user_type/school_id/corporation_id (set per-request by the
    auth layer via app.context.set_current_user). No current user — e.g.
    unauthenticated routes, scripts, tests — means the query runs
    unscoped. This works with a single shared scope_criteria — despite
    earlier failures — because it is written to the lambda tracer's
    contract: SQL-level branching only, every param consumed as a bind in
    every path (details in ScopedMixin's docstring). Unlike a manual
    .where() on the top-level statement, with_loader_criteria also scopes
    the entity inside eager loads, subqueries and relationship loads."""
    if not execute_state.is_select or execute_state.execution_options.get("skip_tenant_scope", False):
        return

    current_user = get_current_user()
    if current_user is None:
        return

    from app.models.scoping import ScopedMixin

    # Plain locals so the tracer tracks each as a simple bind value.
    user_type = current_user.user_type
    school_id = current_user.school_id
    corporation_id = current_user.corporation_id

    execute_state.statement = execute_state.statement.options(
        with_loader_criteria(
            ScopedMixin,
            lambda cls: cls.scope_criteria(user_type, school_id, corporation_id),
            include_aliases=True,
        )
    )


@event.listens_for(Session, "do_orm_execute")
def apply_soft_delete_scope(execute_state):
    """Auto-excludes soft-deleted rows (SoftDeleteMixin.deleted_at IS NULL,
    see app/models/scoping.py) from every SELECT via with_loader_criteria.
    Pass execution_options skip_soft_delete_scope=True to see deleted rows
    (e.g. an admin "trash" view or restore flow). Unconditional — unlike
    tenant scope, this doesn't depend on the current user."""
    if not execute_state.is_select or execute_state.execution_options.get(
        "skip_soft_delete_scope", False
    ):
        return

    from app.models.scoping import SoftDeleteMixin

    execute_state.statement = execute_state.statement.options(
        with_loader_criteria(
            SoftDeleteMixin,
            lambda cls: cls.deleted_at.is_(None),
            include_aliases=True,
        )
    )


async def get_db() -> AsyncSession:
    async with async_session() as session:
        yield session
