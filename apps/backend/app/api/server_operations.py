import csv
from datetime import UTC, datetime
from io import StringIO
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.servers import HEARTBEAT_TIMEOUT, is_server_online
from app.db.session import get_db_session
from app.models.server import Server

router = APIRouter(prefix="/servers", tags=["Server Operations"])

SortField = Literal[
    "id",
    "name",
    "hostname",
    "created_at",
    "last_seen_at",
]

SortOrder = Literal["asc", "desc"]


def get_server_filters(
    search: str | None = None,
    status_filter: Literal["online", "offline"] | None = None,
    now: datetime | None = None,
) -> list:
    filters = []

    if search:
        search_term = f"%{search.strip()}%"
        filters.append(
            or_(
                Server.name.ilike(search_term),
                Server.hostname.ilike(search_term),
            )
        )

    if status_filter is not None:
        current_time = now or datetime.now(UTC)
        cutoff = current_time - HEARTBEAT_TIMEOUT

        online_condition = and_(
            Server.is_online.is_(True),
            Server.last_seen_at.is_not(None),
            Server.last_seen_at >= cutoff,
        )

        if status_filter == "online":
            filters.append(online_condition)
        else:
            filters.append(not_(online_condition))

    return filters


def get_sort_expression(
    sort_by: SortField,
    sort_order: SortOrder,
):
    sort_columns = {
        "id": Server.id,
        "name": Server.name,
        "hostname": Server.hostname,
        "created_at": Server.created_at,
        "last_seen_at": Server.last_seen_at,
    }

    column = sort_columns[sort_by]

    if sort_order == "desc":
        return column.desc().nullslast()

    return column.asc().nullslast()


async def get_filtered_servers(
    session: AsyncSession,
    search: str | None = None,
    status_filter: Literal["online", "offline"] | None = None,
    now: datetime | None = None,
    sort_by: SortField = "id",
    sort_order: SortOrder = "asc",
) -> list[Server]:
    statement = (
        select(Server)
        .where(*get_server_filters(search, status_filter, now))
        .order_by(
            get_sort_expression(sort_by, sort_order),
            Server.id.asc(),
        )
    )

    result = await session.scalars(statement)
    return list(result.all())


@router.get("/status")
async def get_servers_status(
    search: str | None = Query(default=None, min_length=1, max_length=255),
    status_filter: Literal["online", "offline"] | None = Query(
        default=None,
        alias="status",
    ),
    sort_by: SortField = Query(default="id"),
    sort_order: SortOrder = Query(default="asc"),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    now = datetime.now(UTC)

    filters = get_server_filters(search, status_filter, now)

    count_statement = select(func.count(Server.id)).where(*filters)
    total = await session.scalar(count_statement) or 0

    statement = (
        select(Server)
        .where(*filters)
        .order_by(
            get_sort_expression(sort_by, sort_order),
            Server.id.asc(),
        )
        .offset(skip)
        .limit(limit)
    )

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
        "total": total,
        "returned": len(items),
        "online": online_count,
        "offline": len(items) - online_count,
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(items) < total,
        "sort_by": sort_by,
        "sort_order": sort_order,
        "heartbeat_timeout_seconds": int(HEARTBEAT_TIMEOUT.total_seconds()),
        "servers": items,
    }


@router.get("/export")
async def export_servers(
    search: str | None = Query(default=None, min_length=1, max_length=255),
    status_filter: Literal["online", "offline"] | None = Query(
        default=None,
        alias="status",
    ),
    sort_by: SortField = Query(default="id"),
    sort_order: SortOrder = Query(default="asc"),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    now = datetime.now(UTC)

    servers = await get_filtered_servers(
        session=session,
        search=search,
        status_filter=status_filter,
        now=now,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    output = StringIO()
    writer = csv.writer(output)

    writer.writerow(
        [
            "id",
            "name",
            "hostname",
            "status",
            "is_online",
            "created_at",
            "last_seen_at",
        ]
    )

    for server in servers:
        online = is_server_online(server, now)

        writer.writerow(
            [
                server.id,
                safe_csv_value(server.name),
                safe_csv_value(server.hostname),
                "online" if online else "offline",
                online,
                (server.created_at.isoformat() if server.created_at is not None else ""),
                (server.last_seen_at.isoformat() if server.last_seen_at is not None else ""),
            ]
        )

    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": ('attachment; filename="serverpulse-inventory.csv"')},
    )


def safe_csv_value(value: str | None) -> str:
    if value is None:
        return ""

    dangerous_prefixes = ("=", "+", "-", "@")

    if value.lstrip(" \t\r\n").startswith(dangerous_prefixes):
        return f"'{value}"

    return value
