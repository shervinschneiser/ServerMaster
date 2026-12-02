import logging

from fastapi import FastAPI

from app.api.servers import router as servers_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.api.health import router as health_router
from app.middleware.request_id import RequestIDMiddleware
from app.core.exception_handlers import register_exception_handlers
from app.api.version import router as version_router
from app.core.cors import configure_cors
from app.core.metrics import MetricsMiddleware, router as metrics_router


configure_logging()

settings = get_settings()
logger = logging.getLogger(__name__)

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
)
register_exception_handlers(app)
app.add_middleware(MetricsMiddleware)
app.include_router(metrics_router)
app.include_router(servers_router)
app.include_router(health_router)
app.add_middleware(RequestIDMiddleware)
app.include_router(version_router)
configure_cors(app)


@app.get("/health")
async def health_check() -> dict[str, str]:
    logger.info("Health check requested")
    return {"status": "ok"}
