from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.application import ApplicationDetailOut
from app.services.application_service import ApplicationNotFoundError, ApplicationService

router = APIRouter(prefix="/applications", tags=["applications"])


@router.get("/{application_id}", response_model=ApplicationDetailOut)
async def get_application_detail(
    application_id: int, session: AsyncSession = Depends(get_db)
) -> ApplicationDetailOut:
    service = ApplicationService(session)
    try:
        application = await service.get_detail(application_id)
    except ApplicationNotFoundError:
        raise HTTPException(status_code=404, detail="Application not found")
    return application
