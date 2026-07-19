import enum

from sqlalchemy import Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class FileType(str, enum.Enum):
    IDENTITY = "identity"
    TRANSPARENT = "transparent"
    OTHER = "other"


class ApplicationFile(Base):
    __tablename__ = "application_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"), nullable=False)
    file_type: Mapped[FileType] = mapped_column(
        Enum(FileType, values_callable=lambda enum_cls: [member.value for member in enum_cls]),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    size: Mapped[int | None] = mapped_column(nullable=True)

    application: Mapped["Application"] = relationship(back_populates="files")
