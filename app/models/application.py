from sqlalchemy import ForeignKey, String, and_, func, or_, select
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.scoping import CorporationIdMixin, ScopedMixin


class Application(CorporationIdMixin, ScopedMixin, Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    corporation_id: Mapped[int] = mapped_column(
        ForeignKey("corporations.id"), nullable=False
    )

    corporation: Mapped["Corporation"] = relationship(back_populates="applications")
    files: Mapped[list["ApplicationFile"]] = relationship(
        back_populates="application", cascade="all, delete-orphan"
    )

    @classmethod
    def scope_criteria(
        cls,
        user_type: str | None = None,
        school_id: int | None = None,
        corporation_id: int | None = None,
    ):
        """Application only has corporation_id, no school_id, but a
        school-scoped user still needs to reach it: resolve the school's
        owning corporation and filter on that instead. Same tracer
        contract as ScopedMixin.scope_criteria: branch in SQL (never in
        Python on the param values), and consume every param as a bind in
        every path."""
        from app.models.school import School
        from app.models.user import UserType

        scope_type = func.coalesce(user_type, "")
        owning_corporation_id = (
            select(School.corporation_id).where(School.id == school_id).scalar_subquery()
        )
        return and_(
            or_(scope_type != UserType.CORPORATION.value, cls.corporation_id == corporation_id),
            or_(scope_type != UserType.SCHOOL.value, cls.corporation_id == owning_corporation_id),
        )
