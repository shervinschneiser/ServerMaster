import logging

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware

from app.api.health import router as health_router
from app.api.servers import router as servers_router
from app.api.version import router as version_router
from app.core.config import get_settings
from app.core.cors import configure_cors
from app.core.exception_handlers import register_exception_handlers
from app.core.lifespan import lifespan
from app.core.logging import configure_logging
from app.core.metrics import MetricsMiddleware, router as metrics_router
from app.middleware.request_id import RequestIDMiddleware
from app.api.agent_tokens import router as agent_tokens_router
from app.api.server_operations import router as server_operations_router


configure_logging()

settings = get_settings()
logger = logging.getLogger(__name__)

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description=("Backend API for ServerPulse, a Linux server monitoring platform."),
    contact={"name": "ServerPulse"},
    license_info={"name": "MIT"},
    openapi_tags=[
        {
            "name": "Servers",
            "description": "Server registration and management.",
        },
        {
            "name": "Health",
            "description": "Service health and readiness checks.",
        },
        {
            "name": "System",
            "description": "API and service information.",
        },
        {
            "name": "Metrics",
            "description": "API request metrics.",
        },
    ],
    lifespan=lifespan,
)

register_exception_handlers(app)

app.add_middleware(
    GZipMiddleware,
    minimum_size=1000,
    compresslevel=5,
)
app.add_middleware(MetricsMiddleware)
app.add_middleware(RequestIDMiddleware)

configure_cors(app)

app.include_router(server_operations_router)
app.include_router(servers_router)
app.include_router(health_router)
app.include_router(version_router)
app.include_router(metrics_router)
app.include_router(agent_tokens_router)


@app.get("/", tags=["System"])
async def root() -> dict[str, str]:
    return {
        "name": settings.app_name,
        "version": "0.1.0",
        "status": "running",
    }
