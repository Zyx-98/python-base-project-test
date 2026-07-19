from app.models.application import Application
from app.repositories.base_repository import BaseRepository, RelationConfig


class ApplicationRepository(BaseRepository[Application]):
    model = Application

    # Permission-only: "files" may be included, but with no baked-in
    # row-filter — callers decide which file_types they want via
    # IncludeSpec("files", criteria=...). See app/services/application_service.py.
    allow_include = {
        "files": RelationConfig(),
    }
