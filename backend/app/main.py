from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.routers.health import router as health_router
from app.routers.jobs import router as jobs_router
from app.routers.recipes import router as recipes_router
from app.routers.upload import router as upload_router


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    application = FastAPI(
        title=settings.app_name,
        description="Backend API foundation for Andaaz Se — From memories to recipes.",
        version="0.1.0",
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(health_router, prefix=settings.api_prefix)
    application.include_router(upload_router, prefix=settings.api_prefix)
    application.include_router(jobs_router, prefix=settings.api_prefix)
    application.include_router(recipes_router, prefix=settings.api_prefix)
    return application


app = create_app()
