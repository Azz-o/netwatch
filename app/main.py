from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.dependencies import build_runtime
from app.api.routes import router as api_router
from app.core.config import AppConfig

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


def create_app(config: AppConfig | None = None) -> FastAPI:
    """Create and configure the NetWatch FastAPI application."""
    resolved_config = config or AppConfig.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        runtime = build_runtime(resolved_config)
        app.state.runtime = runtime
        if resolved_config.enable_scheduler:
            await runtime.scheduler.start()
            await runtime.discovery_scheduler.start()
        try:
            yield
        finally:
            await runtime.discovery_scheduler.stop()
            await runtime.scheduler.stop()
            runtime.engine.dispose()

    application = FastAPI(
        title="NetWatch API",
        description=(
            "Self-hosted network discovery, availability monitoring, analytics, "
            "and event management - Pi-NOC Project 01."
        ),
        version="1.2.1",
        lifespan=lifespan,
    )
    application.include_router(api_router)

    if FRONTEND_DIR.is_dir():
        application.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

    @application.get("/", include_in_schema=False, response_model=None)
    def serve_dashboard() -> FileResponse | JSONResponse:
        index_file = FRONTEND_DIR / "index.html"
        if index_file.is_file():
            return FileResponse(index_file)
        return JSONResponse(
            {
                "service": "NetWatch",
                "version": "1.2.1",
                "docs": "/docs",
                "health": "/api/health",
            }
        )

    return application


app = create_app()

