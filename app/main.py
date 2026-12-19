from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.dependencies import build_runtime
from app.api.routes import router as api_router
from app.core.config import AppConfig


def create_app(config: AppConfig | None = None) -> FastAPI:
    """Create and configure the NetWatch FastAPI application."""
    resolved_config = config or AppConfig.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        runtime = build_runtime(resolved_config)
        app.state.runtime = runtime
        if resolved_config.enable_scheduler:
            await runtime.scheduler.start()
        try:
            yield
        finally:
            await runtime.scheduler.stop()
            runtime.engine.dispose()

    application = FastAPI(
        title="NetWatch API",
        description=(
            "Self-hosted network discovery, availability monitoring, analytics, "
            "and event management - Pi-NOC Project 01."
        ),
        version="0.3.0",
        lifespan=lifespan,
    )
    application.include_router(api_router)

    @application.get("/", tags=["root"])
    def root() -> dict[str, str]:
        return {
            "service": "NetWatch",
            "version": "0.3.0",
            "docs": "/docs",
            "health": "/api/health",
        }

    return application


app = create_app()

