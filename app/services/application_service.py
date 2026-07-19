from sqlalchemy.ext.asyncio import AsyncSession

from app.models.application import Application
from app.models.application_file import FileType
from app.repositories.application_repository import ApplicationRepository
from app.repositories.base_repository import IncludeSpec

# Detail view shows only identity/transparent files — a presentation
# decision that belongs here, not baked into the repository.
DETAIL_FILE_TYPES = (FileType.IDENTITY, FileType.TRANSPARENT)


class ApplicationNotFoundError(Exception):
    def __init__(self, id_: int):
        self.id = id_
        super().__init__(f"Application {id_} not found")


class ApplicationService:
    def __init__(self, session: AsyncSession):
        self.repository = ApplicationRepository(session)

    async def get_detail(self, id_: int) -> Application:
        application = await self.repository.get_by_id(
            id_,
            includes=[
                IncludeSpec(
                    "files",
                    criteria=lambda application_file: application_file.file_type.in_(
                        DETAIL_FILE_TYPES
                    ),
                )
            ],
        )
        if application is None:
            raise ApplicationNotFoundError(id_)
        return application
