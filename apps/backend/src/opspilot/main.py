from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

from opspilot.api.router import router
from opspilot.core.config import Settings
from opspilot.core.db import create_database_engine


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


@app.middleware("http")
async def request_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request.state.request_id = str(uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["Cache-Control"] = "no-store"
    return response
