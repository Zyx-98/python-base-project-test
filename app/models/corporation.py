from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Corporation(Base):
    __tablename__ = "corporations"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)

    schools: Mapped[list["School"]] = relationship(back_populates="corporation")
    users: Mapped[list["User"]] = relationship(back_populates="corporation")
    applications: Mapped[list["Application"]] = relationship(back_populates="corporation")
