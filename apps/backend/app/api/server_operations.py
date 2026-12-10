from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.servers import HEARTBEAT_TIMEOUT, is_server_online
from app.db.session import get_db_session
from app.models.server import Server

router = APIRouter(prefix="/servers", tags=["Server Operations"])


@router.get("/status")
async def get_servers_status(
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    now = datetime.now(UTC)

    statement = select(Server).order_by(Server.id.asc())
    result = await session.scalars(statement)
    servers = result.all()

    items = []

    for server in servers:
        online = is_server_online(server, now)

        seconds_since_heartbeat = None

        if server.last_seen_at is not None:
            seconds_since_heartbeat = max(
                0,
                int((now - server.last_seen_at).total_seconds()),
            )

        items.append(
            {
                "id": server.id,
                "name": server.name,
                "hostname": server.hostname,
                "status": "online" if online else "offline",
                "is_online": online,
                "last_seen_at": (
                    server.last_seen_at.isoformat() if server.last_seen_at is not None else None
                ),
                "seconds_since_heartbeat": seconds_since_heartbeat,
            }
        )

    online_count = sum(1 for server in items if server["is_online"])

    return {
        "total": len(items),
        "online": online_count,
        "offline": len(items) - online_count,
        "heartbeat_timeout_seconds": int(HEARTBEAT_TIMEOUT.total_seconds()),
        "servers": items,
    }
