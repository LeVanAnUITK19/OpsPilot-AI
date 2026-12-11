import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/health", tags=["health"])


class HealthCheck(BaseModel, extra="forbid"):
    status: Literal["OK", "DEGRADED"]


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str


class Error(BaseModel):
    error: ErrorDetail


@router.get("/live", operation_id="get_health_live")
async def live() -> HealthCheck:
    return HealthCheck(status="OK")


@router.get(
    "/ready",
    operation_id="get_health_ready",
    response_model=HealthCheck,
    responses={503: {"model": Error, "description": "Dependency unavailable"}},
)
async def ready(request: Request) -> HealthCheck | Response:
    database: AsyncEngine = request.app.state.database
    broker: Redis = request.app.state.broker

    try:
        async with asyncio.timeout(3):
            async with database.connect() as connection:
                await connection.execute(text("SELECT 1"))
            if not await broker.ping():
                raise RedisError("Redis did not acknowledge readiness")
    except (SQLAlchemyError, RedisError, TimeoutError):
        request_id: str = request.state.request_id
        logger.warning("Readiness dependency unavailable request_id=%s", request_id)
        error = Error(
            error=ErrorDetail(
                code="DEPENDENCY_UNAVAILABLE",
                message="A required service is unavailable.",
                request_id=request_id,
            )
        )
        return JSONResponse(error.model_dump(), status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

    return HealthCheck(status="OK")
