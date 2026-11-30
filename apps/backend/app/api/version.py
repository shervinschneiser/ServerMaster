from fastapi import APIRouter

router = APIRouter(tags=["System"])


@router.get("/version")
async def get_version() -> dict[str, str]:
    return {
        "name": "ServerPulse API",
        "version": "0.1.0",
        "api_version": "v1",
    }
