from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.capital_allocation_service import CapitalAllocationService
from app.config import Settings, get_settings
from app.database import get_session

router = APIRouter(tags=["capital-allocation"])


@router.get("/portfolio/allocation")
async def get_portfolio_allocation(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = CapitalAllocationService(session, settings)
    return await service.build_allocation()


@router.get("/portfolio/growth-profile")
async def get_portfolio_growth_profile(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = CapitalAllocationService(session, settings)
    return await service.build_growth_profile()


@router.get("/financial-independence/status")
async def get_financial_independence_status(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    service = CapitalAllocationService(session, settings)
    return await service.build_fi_status()
