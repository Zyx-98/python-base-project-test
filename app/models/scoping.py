from datetime import datetime

from sqlalchemy import ForeignKey, and_, func, or_
from sqlalchemy.orm import Mapped, declared_attr, mapped_column


class SoftDeleteMixin:
    """Adds a nullable deleted_at column. NULL = active, non-null =
    soft-deleted (and records when). Auto-filtered on every SELECT via
    with_loader_criteria in app/database.py's do_orm_execute listener,
    same mechanism as ScopedMixin — pass execution_options
    skip_soft_delete_scope=True to bypass (see BaseRepository)."""

    @declared_attr
    def deleted_at(cls) -> Mapped[datetime | None]:
        return mapped_column(nullable=True)


class CorporationIdMixin:
    """Adds a corporation_id column. Column-only — no criteria logic here,
    that lives in ScopedMixin.scope_criteria."""

    @declared_attr
    def corporation_id(cls) -> Mapped[int | None]:
        return mapped_column(ForeignKey("corporations.id"), nullable=True)


class SchoolIdMixin:
    """Adds a school_id column. Column-only — no criteria logic here, that
    lives in ScopedMixin.scope_criteria."""

    @declared_attr
    def school_id(cls) -> Mapped[int | None]:
        return mapped_column(ForeignKey("schools.id"), nullable=True)


class ScopedMixin:
    """Single scope_criteria(cls, user_type, school_id, corporation_id),
    applied automatically to every SELECT through with_loader_criteria in
    app/database.py's do_orm_execute listener.

    Written to satisfy with_loader_criteria's lambda-tracer contract,
    which is what broke every earlier attempt at a single shared method:

    1. Never branch in Python on user_type/school_id/corporation_id —
       during the tracer's analysis pass they are PyWrapper placeholders
       (never None, wrong truthiness), so which-scope-applies branching is
       done in SQL instead: coalesce(:user_type,'') != 'corporation' OR
       corporation_id = :corporation_id.
    2. Branching on cls (which columns the model has) is allowed, but via
       getattr — during analysis cls is a _WrapUserEntity wrapper, and
       issubclass() on it raises TypeError.
    3. Every parameter must appear as a bind param in EVERY code path,
       including the analysis pass where cls is the bare ScopedMixin with
       no columns — hence the always-true coalesce(...) IS NOT NULL
       clauses consuming params a model has no column for.
    4. No literal() — the tracer pre-resolves params to BindParameter,
       which literal() rejects; coalesce()/column comparisons accept both
       plain values and pre-resolved binds."""

    @classmethod
    def scope_criteria(
        cls,
        user_type: str | None = None,
        school_id: int | None = None,
        corporation_id: int | None = None,
    ):
        from app.models.user import UserType

        scope_type = func.coalesce(user_type, "")
        conditions = []

        corporation_col = getattr(cls, "corporation_id", None)
        if corporation_col is not None:
            conditions.append(
                or_(scope_type != UserType.CORPORATION.value, corporation_col == corporation_id)
            )
        else:
            conditions.append(scope_type.is_not(None))
            conditions.append(func.coalesce(corporation_id, 0).is_not(None))

        school_col = getattr(cls, "school_id", None)
        if school_col is not None:
            # Only school users are scoped by school_id; entrust users have
            # neither id (ck_users_type_matches_owner) and run unscoped.
            conditions.append(or_(scope_type != UserType.SCHOOL.value, school_col == school_id))
        else:
            conditions.append(func.coalesce(school_id, 0).is_not(None))

        return and_(*conditions)
