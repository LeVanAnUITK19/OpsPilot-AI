from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from sqlalchemy.exc import SQLAlchemyError

from opspilot.api.router import router
from opspilot.connectors.transport import Policy
from opspilot.core.config import Settings
from opspilot.core.db import create_database_engine
from opspilot.core.errors import ApiError, error_response
from opspilot.modules.agents.router import router as agents_router
from opspilot.modules.analytics.router import router as analytics_router
from opspilot.modules.identity import admin, auth, tenancy
from opspilot.modules.incidents import dashboard, webhook
from opspilot.modules.incidents.router import router as incidents_router
from opspilot.modules.integrations.router import router as integrations_router
from opspilot.modules.performance.router import router as performance_router
from opspilot.modules.remediation.router import router as remediation_router
from opspilot.modules.runbooks.router import router as runbooks_router
from opspilot.modules.security_events.router import router as security_events_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings()  # type: ignore[call-arg]  # BaseSettings loads the password from the environment.
    database = create_database_engine(settings)
    broker = Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        socket_connect_timeout=2,
        socket_timeout=2,
        retry=Retry(NoBackoff(), 0),
    )
    app.state.database = database
    app.state.broker = broker
    app.state.settings = settings
    app.state.connector_policy = Policy.configured(settings)
    try:
        yield
    finally:
        try:
            await broker.aclose()
        finally:
            await database.dispose()


app = FastAPI(
    title="OpsPilot AI", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None
)
app.include_router(router)
for module_router in (
    auth.router,
    tenancy.router,
    admin.router,
    integrations_router,
    incidents_router,
    dashboard.router,
    webhook.router,
    agents_router,
    remediation_router,
    analytics_router,
    performance_router,
    runbooks_router,
    security_events_router,
):
    app.include_router(module_router, prefix="/api/v1")


@app.exception_handler(ApiError)
async def handle_api_error(request: Request, error: ApiError) -> JSONResponse:
    return error_response(request, error)


@app.exception_handler(RequestValidationError)
async def handle_validation(request: Request, _: RequestValidationError) -> JSONResponse:
    return error_response(request, ApiError(422, "VALIDATION_ERROR", "Check the submitted values."))


@app.exception_handler(SQLAlchemyError)
async def handle_database_error(request: Request, _: SQLAlchemyError) -> JSONResponse:
    return error_response(
        request, ApiError(503, "DEPENDENCY_UNAVAILABLE", "A required service is unavailable.")
    )


@app.middleware("http")
async def request_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request.state.request_id = str(uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["Cache-Control"] = "no-store"
    return response
