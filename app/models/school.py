from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.scoping import CorporationIdMixin, ScopedMixin


class School(CorporationIdMixin, ScopedMixin, Base):
    __tablename__ = "schools"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    corporation_id: Mapped[int] = mapped_column(ForeignKey("corporations.id"), nullable=False)

    corporation: Mapped["Corporation"] = relationship(back_populates="schools")
    users: Mapped[list["User"]] = relationship(back_populates="school")
