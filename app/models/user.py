import enum

from sqlalchemy import CheckConstraint, Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.database import Base
from app.models.scoping import CorporationIdMixin, ScopedMixin, SchoolIdMixin


class UserType(str, enum.Enum):
    SCHOOL = "school"
    CORPORATION = "corporation"
    ENTRUST = "entrust"


class User(CorporationIdMixin, SchoolIdMixin, ScopedMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "(user_type = 'corporation' AND corporation_id IS NOT NULL AND school_id IS NULL) OR "
            "(user_type = 'school' AND school_id IS NOT NULL AND corporation_id IS NULL) OR "
            "(user_type = 'entrust' AND school_id IS NULL AND corporation_id IS NULL)",
            name="ck_users_type_matches_owner",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    user_type: Mapped[UserType] = mapped_column(
        Enum(UserType, values_callable=lambda enum_cls: [member.value for member in enum_cls]),
        nullable=False,
    )
    school_id: Mapped[int | None] = mapped_column(ForeignKey("schools.id"), nullable=True)
    corporation_id: Mapped[int | None] = mapped_column(
        ForeignKey("corporations.id"), nullable=True
    )

    school: Mapped["School"] = relationship(back_populates="users")
    corporation: Mapped["Corporation"] = relationship(back_populates="users")

    @validates("user_type", "school_id", "corporation_id")
    def _validate_type_matches_owner(self, key, value):
        """Rejects mismatched user_type/school_id/corporation_id combinations
        as soon as both relevant fields are known, regardless of assignment
        order. Does not by itself guarantee a required id was ever set (e.g.
        User(user_type=SCHOOL) with school_id never assigned) — that's
        still enforced by the ck_users_type_matches_owner DB constraint."""
        user_type = value if key == "user_type" else self.user_type
        school_id = value if key == "school_id" else self.school_id
        corporation_id = value if key == "corporation_id" else self.corporation_id

        if user_type == UserType.CORPORATION and school_id is not None:
            raise ValueError("corporation users must not have school_id set")
        if user_type == UserType.SCHOOL and corporation_id is not None:
            raise ValueError("school users must not have corporation_id set")
        if user_type == UserType.ENTRUST and (school_id is not None or corporation_id is not None):
            raise ValueError("entrust users must not have school_id or corporation_id set")

        return value
