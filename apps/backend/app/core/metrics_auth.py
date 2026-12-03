import secrets
from typing import Annotated

from fastapi import Header, HTTPException, status

from app.core.config import settings


async def verify_metrics_api_key(
    x_metrics_api_key: Annotated[str | None, Header()] = None,
) -> None:
    configured_key = settings.METRICS_API_KEY

    if not configured_key or not x_metrics_api_key:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Metrics access is not configured.",
        )

    if not secrets.compare_digest(x_metrics_api_key, configured_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid metrics API key.",
        )