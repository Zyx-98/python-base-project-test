from pydantic import BaseModel, ConfigDict

from app.models.application_file import FileType


class ApplicationFileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    file_type: FileType
    name: str
    file_path: str
    size: int | None


class ApplicationDetailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    corporation_id: int
    files: list[ApplicationFileOut]
