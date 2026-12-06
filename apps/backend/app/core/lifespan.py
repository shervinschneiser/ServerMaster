import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI

logger = logging.getLogger("serverpulse.lifecycle")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info("ServerPulse API is starting")

    try:
        yield
    finally:
        logger.info("ServerPulse API is shutting down")
