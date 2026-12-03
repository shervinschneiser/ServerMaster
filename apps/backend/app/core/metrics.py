import time
from collections import defaultdict
from threading import Lock

from fastapi import APIRouter, Depends
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from app.core.metrics_auth import verify_metrics_api_key

router = APIRouter(tags=["Metrics"])

_request_counts: dict[str, int] = defaultdict(int)
_error_counts: dict[str, int] = defaultdict(int)
_total_duration: dict[str, float] = defaultdict(float)
_lock = Lock()


class MetricsMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope["method"]
        path = scope["path"]
        start_time = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code

            if message["type"] == "http.response.start":
                status_code = message["status"]

            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration = time.perf_counter() - start_time
            metric_key = f"{method} {path}"

            with _lock:
                _request_counts[metric_key] += 1
                _total_duration[metric_key] += duration

                if status_code >= 500:
                    _error_counts[metric_key] += 1


@router.get(
    "/metrics",
    dependencies=[Depends(verify_metrics_api_key)],
)
async def get_metrics() -> dict:
    with _lock:
        return {
            "requests": dict(_request_counts),
            "errors": dict(_error_counts),
            "average_duration_seconds": {
                key: round(
                    _total_duration[key] / _request_counts[key],
                    4,
                )
                for key in _request_counts
                if _request_counts[key] > 0
            },
        }
