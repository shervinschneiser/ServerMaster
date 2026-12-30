import csv
from datetime import UTC, datetime, timedelta
from io import StringIO
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import and_, case, func, not_, or_, select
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
ServerStatus = Literal["online", "offline"]
TimelinePeriod = Literal["day", "week", "month"]

ExportField = Literal[
    "id",
    "name",
    "hostname",
    "status",
    "is_online",
    "created_at",
    "last_seen_at",
    "seconds_since_heartbeat",
]

DEFAULT_EXPORT_FIELDS = [
    "id",
    "name",
    "hostname",
    "status",
    "is_online",
    "created_at",
    "last_seen_at",
    "seconds_since_heartbeat",
]


def validate_date_range(
    start: datetime | None,
    end: datetime | None,
    field_name: str,
) -> None:
    if start is not None and start.tzinfo is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{field_name}_after must include a timezone",
        )

    if end is not None and end.tzinfo is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{field_name}_before must include a timezone",
        )

    if start is not None and end is not None and start > end:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{field_name}_after cannot be later than {field_name}_before",
        )


def get_online_condition(now: datetime):
    cutoff = now - HEARTBEAT_TIMEOUT

    return and_(
        Server.is_online.is_(True),
        Server.last_seen_at.is_not(None),
        Server.last_seen_at >= cutoff,
    )


def get_server_filters(
    search: str | None = None,
    status_filter: ServerStatus | None = None,
    now: datetime | None = None,
    last_seen_after: datetime | None = None,
    last_seen_before: datetime | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
) -> list:
    filters = []

    if search and search.strip():
        search_term = f"%{search.strip()}%"
        filters.append(
            or_(
                Server.name.ilike(search_term),
                Server.hostname.ilike(search_term),
            )
        )

    if status_filter is not None:
        online_condition = get_online_condition(now or datetime.now(UTC))

        if status_filter == "online":
            filters.append(online_condition)
        else:
            filters.append(not_(online_condition))

    if last_seen_after is not None:
        filters.append(Server.last_seen_at >= last_seen_after)

    if last_seen_before is not None:
        filters.append(Server.last_seen_at <= last_seen_before)

    if created_after is not None:
        filters.append(Server.created_at >= created_after)

    if created_before is not None:
        filters.append(Server.created_at <= created_before)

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


def safe_csv_value(value: str | None) -> str:
    if value is None:
        return ""

    if value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return f"'{value}"

    return value


def select_export_fields(
    fields: list[ExportField] | None,
) -> list[str]:
    if fields is None:
        return DEFAULT_EXPORT_FIELDS.copy()

    selected = list(dict.fromkeys(fields))

    if not selected:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one export field must be selected",
        )

    return selected


def build_server_export_item(
    server: Server,
    now: datetime,
) -> dict:
    online = is_server_online(server, now)

    seconds_since_heartbeat = None

    if server.last_seen_at is not None:
        seconds_since_heartbeat = max(
            0,
            int((now - server.last_seen_at).total_seconds()),
        )

    return {
        "id": server.id,
        "name": server.name,
        "hostname": server.hostname,
        "status": "online" if online else "offline",
        "is_online": online,
        "created_at": (server.created_at.isoformat() if server.created_at is not None else None),
        "last_seen_at": (
            server.last_seen_at.isoformat() if server.last_seen_at is not None else None
        ),
        "seconds_since_heartbeat": seconds_since_heartbeat,
    }


async def get_filtered_servers(
    session: AsyncSession,
    search: str | None = None,
    status_filter: ServerStatus | None = None,
    now: datetime | None = None,
    sort_by: SortField = "id",
    sort_order: SortOrder = "asc",
    last_seen_after: datetime | None = None,
    last_seen_before: datetime | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    skip: int = 0,
    limit: int | None = None,
) -> list[Server]:
    filters = get_server_filters(
        search=search,
        status_filter=status_filter,
        now=now,
        last_seen_after=last_seen_after,
        last_seen_before=last_seen_before,
        created_after=created_after,
        created_before=created_before,
    )

    statement = (
        select(Server)
        .where(*filters)
        .order_by(
            get_sort_expression(sort_by, sort_order),
            Server.id.asc(),
        )
        .offset(skip)
    )

    if limit is not None:
        statement = statement.limit(limit)

    result = await session.scalars(statement)
    return list(result.all())


@router.get("/status/summary")
async def get_servers_status_summary(
    search: str | None = Query(default=None, min_length=1, max_length=255),
    last_seen_after: datetime | None = Query(default=None),
    last_seen_before: datetime | None = Query(default=None),
    created_after: datetime | None = Query(default=None),
    created_before: datetime | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    validate_date_range(last_seen_after, last_seen_before, "last_seen")
    validate_date_range(created_after, created_before, "created")

    now = datetime.now(UTC)
    online_condition = get_online_condition(now)

    filters = get_server_filters(
        search=search,
        last_seen_after=last_seen_after,
        last_seen_before=last_seen_before,
        created_after=created_after,
        created_before=created_before,
        now=now,
    )

    statement = select(
        func.count(Server.id).label("total"),
        func.sum(case((online_condition, 1), else_=0)).label("online"),
        func.sum(case((Server.last_seen_at.is_(None), 1), else_=0)).label("never_seen"),
    ).where(*filters)

    result = await session.execute(statement)
    row = result.one()

    total = row.total or 0
    online = row.online or 0
    never_seen = row.never_seen or 0
    offline = total - online

    return {
        "total": total,
        "online": online,
        "offline": offline,
        "never_seen": never_seen,
        "stale_heartbeat": offline - never_seen,
        "heartbeat_timeout_seconds": int(HEARTBEAT_TIMEOUT.total_seconds()),
        "generated_at": now.isoformat(),
    }


@router.get("/status")
async def get_servers_status(
    search: str | None = Query(default=None, min_length=1, max_length=255),
    status_filter: ServerStatus | None = Query(default=None, alias="status"),
    sort_by: SortField = Query(default="id"),
    sort_order: SortOrder = Query(default="asc"),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    last_seen_after: datetime | None = Query(default=None),
    last_seen_before: datetime | None = Query(default=None),
    created_after: datetime | None = Query(default=None),
    created_before: datetime | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    validate_date_range(last_seen_after, last_seen_before, "last_seen")
    validate_date_range(created_after, created_before, "created")

    now = datetime.now(UTC)

    filters = get_server_filters(
        search=search,
        status_filter=status_filter,
        now=now,
        last_seen_after=last_seen_after,
        last_seen_before=last_seen_before,
        created_after=created_after,
        created_before=created_before,
    )

    total = await session.scalar(select(func.count(Server.id)).where(*filters)) or 0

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

    online_count = sum(1 for item in items if item["is_online"])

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


@router.get("/status/stale")
async def get_stale_servers(
    search: str | None = Query(default=None, min_length=1, max_length=255),
    sort_by: SortField = Query(default="last_seen_at"),
    sort_order: SortOrder = Query(default="asc"),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    now = datetime.now(UTC)
    cutoff = now - HEARTBEAT_TIMEOUT

    filters = get_server_filters(search=search)

    filters.extend(
        [
            Server.last_seen_at.is_not(None),
            Server.last_seen_at < cutoff,
        ]
    )

    total = await session.scalar(select(func.count(Server.id)).where(*filters)) or 0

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
        stale_seconds = max(
            0,
            int((now - server.last_seen_at).total_seconds()),
        )

        items.append(
            {
                "id": server.id,
                "name": server.name,
                "hostname": server.hostname,
                "status": "stale",
                "is_online": False,
                "last_seen_at": server.last_seen_at.isoformat(),
                "stale_seconds": stale_seconds,
                "timeout_seconds": int(HEARTBEAT_TIMEOUT.total_seconds()),
            }
        )

    return {
        "total": total,
        "returned": len(items),
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(items) < total,
        "heartbeat_timeout_seconds": int(HEARTBEAT_TIMEOUT.total_seconds()),
        "generated_at": now.isoformat(),
        "servers": items,
    }


@router.get("/status/by-hostname")
async def get_servers_status_by_hostname(
    search: str | None = Query(default=None, min_length=1, max_length=255),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    now = datetime.now(UTC)
    online_condition = get_online_condition(now)

    filters = get_server_filters(
        search=search,
        now=now,
    )

    statement = (
        select(
            Server.hostname.label("hostname"),
            func.count(Server.id).label("total"),
            func.sum(case((online_condition, 1), else_=0)).label("online"),
        )
        .where(*filters)
        .group_by(Server.hostname)
        .order_by(Server.hostname.asc().nullslast())
    )

    result = await session.execute(statement)
    rows = result.all()

    items = []

    for row in rows:
        total = row.total or 0
        online = row.online or 0

        items.append(
            {
                "hostname": row.hostname,
                "total": total,
                "online": online,
                "offline": total - online,
                "online_percentage": (round((online / total) * 100, 2) if total > 0 else 0),
            }
        )

    total_servers = sum(item["total"] for item in items)
    online_servers = sum(item["online"] for item in items)

    return {
        "total": total_servers,
        "online": online_servers,
        "offline": total_servers - online_servers,
        "hostname_count": len(items),
        "heartbeat_timeout_seconds": int(HEARTBEAT_TIMEOUT.total_seconds()),
        "generated_at": now.isoformat(),
        "hostnames": items,
    }


@router.get("/inventory/timeline")
async def get_server_inventory_timeline(
    period: TimelinePeriod = Query(default="day"),
    search: str | None = Query(default=None, min_length=1, max_length=255),
    created_after: datetime | None = Query(default=None),
    created_before: datetime | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    validate_date_range(created_after, created_before, "created")

    now = datetime.now(UTC)

    filters = get_server_filters(
        search=search,
        created_after=created_after,
        created_before=created_before,
        now=now,
    )

    bucket_expression = func.date_trunc(period, Server.created_at)

    statement = (
        select(
            bucket_expression.label("bucket"),
            func.count(Server.id).label("count"),
        )
        .where(*filters)
        .group_by(bucket_expression)
        .order_by(bucket_expression.asc())
    )

    result = await session.execute(statement)
    rows = result.all()

    timeline = [
        {
            "period": row.bucket.isoformat(),
            "count": row.count,
        }
        for row in rows
    ]

    total = sum(item["count"] for item in timeline)

    return {
        "period": period,
        "total": total,
        "buckets": len(timeline),
        "generated_at": now.isoformat(),
        "filters": {
            "search": search,
            "created_after": (created_after.isoformat() if created_after is not None else None),
            "created_before": (created_before.isoformat() if created_before is not None else None),
        },
        "timeline": timeline,
    }


@router.get("/inventory/recent")
async def get_recently_registered_servers(
    search: str | None = Query(default=None, min_length=1, max_length=255),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    created_after: datetime | None = Query(default=None),
    created_before: datetime | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    validate_date_range(created_after, created_before, "created")

    now = datetime.now(UTC)

    filters = get_server_filters(
        search=search,
        created_after=created_after,
        created_before=created_before,
        now=now,
    )

    total = await session.scalar(select(func.count(Server.id)).where(*filters)) or 0

    statement = (
        select(Server)
        .where(*filters)
        .order_by(
            Server.created_at.desc().nullslast(),
            Server.id.desc(),
        )
        .offset(skip)
        .limit(limit)
    )

    result = await session.scalars(statement)
    servers = result.all()

    items = []

    for server in servers:
        items.append(
            {
                "id": server.id,
                "name": server.name,
                "hostname": server.hostname,
                "created_at": (
                    server.created_at.isoformat() if server.created_at is not None else None
                ),
                "last_seen_at": (
                    server.last_seen_at.isoformat() if server.last_seen_at is not None else None
                ),
                "status": ("online" if is_server_online(server, now) else "offline"),
            }
        )

    return {
        "total": total,
        "returned": len(items),
        "skip": skip,
        "limit": limit,
        "has_more": skip + len(items) < total,
        "generated_at": now.isoformat(),
        "filters": {
            "search": search,
            "created_after": (created_after.isoformat() if created_after is not None else None),
            "created_before": (created_before.isoformat() if created_before is not None else None),
        },
        "servers": items,
    }


@router.get("/inventory/age-distribution")
async def get_server_inventory_age_distribution(
    search: str | None = Query(default=None, min_length=1, max_length=255),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    now = datetime.now(UTC)

    filters = get_server_filters(
        search=search,
        now=now,
    )

    bucket_expression = case(
        (Server.created_at.is_(None), "unknown"),
        (Server.created_at >= now - timedelta(days=7), "last_7_days"),
        (Server.created_at >= now - timedelta(days=30), "last_30_days"),
        (Server.created_at >= now - timedelta(days=90), "last_90_days"),
        (Server.created_at >= now - timedelta(days=365), "last_365_days"),
        else_="older",
    )

    statement = (
        select(
            bucket_expression.label("age_bucket"),
            func.count(Server.id).label("count"),
        )
        .where(*filters)
        .group_by(bucket_expression)
    )

    result = await session.execute(statement)
    rows = result.all()

    counts = {row.age_bucket: row.count for row in rows}

    bucket_order = [
        "last_7_days",
        "last_30_days",
        "last_90_days",
        "last_365_days",
        "older",
        "unknown",
    ]

    buckets = [
        {
            "bucket": bucket,
            "count": counts.get(bucket, 0),
        }
        for bucket in bucket_order
    ]

    total = sum(item["count"] for item in buckets)

    return {
        "total": total,
        "generated_at": now.isoformat(),
        "filters": {
            "search": search,
        },
        "buckets": buckets,
    }


@router.get("/export")
async def export_servers(
    search: str | None = Query(default=None, min_length=1, max_length=255),
    status_filter: ServerStatus | None = Query(default=None, alias="status"),
    sort_by: SortField = Query(default="id"),
    sort_order: SortOrder = Query(default="asc"),
    last_seen_after: datetime | None = Query(default=None),
    last_seen_before: datetime | None = Query(default=None),
    created_after: datetime | None = Query(default=None),
    created_before: datetime | None = Query(default=None),
    fields: list[ExportField] | None = Query(default=None),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=1000, ge=1, le=10000),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    validate_date_range(last_seen_after, last_seen_before, "last_seen")
    validate_date_range(created_after, created_before, "created")

    selected_fields = select_export_fields(fields)
    now = datetime.now(UTC)

    filters = get_server_filters(
        search=search,
        status_filter=status_filter,
        now=now,
        last_seen_after=last_seen_after,
        last_seen_before=last_seen_before,
        created_after=created_after,
        created_before=created_before,
    )

    total = await session.scalar(select(func.count(Server.id)).where(*filters)) or 0

    servers = await get_filtered_servers(
        session=session,
        search=search,
        status_filter=status_filter,
        now=now,
        sort_by=sort_by,
        sort_order=sort_order,
        last_seen_after=last_seen_after,
        last_seen_before=last_seen_before,
        created_after=created_after,
        created_before=created_before,
        skip=skip,
        limit=limit,
    )

    output = StringIO()
    writer = csv.writer(output)

    writer.writerow(selected_fields)

    for server in servers:
        item = build_server_export_item(server, now)

        writer.writerow(
            [
                safe_csv_value(str(item[field])) if item[field] is not None else ""
                for field in selected_fields
            ]
        )

    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="serverpulse-inventory.csv"',
            "X-Total-Count": str(total),
            "X-Exported-Count": str(len(servers)),
            "X-Export-Offset": str(skip),
            "X-Export-Generated-At": now.isoformat(),
            "X-Export-Format": "csv",
            "X-Export-Sort-By": sort_by,
            "X-Export-Sort-Order": sort_order,
            "X-Export-Status": status_filter or "all",
            "X-Export-Fields": ",".join(selected_fields),
            "Access-Control-Expose-Headers": (
                "X-Total-Count, "
                "X-Exported-Count, "
                "X-Export-Offset, "
                "X-Export-Generated-At, "
                "X-Export-Format, "
                "X-Export-Sort-By, "
                "X-Export-Sort-Order, "
                "X-Export-Status, "
                "X-Export-Fields"
            ),
        },
    )


@router.get("/export/json")
async def export_servers_json(
    search: str | None = Query(default=None, min_length=1, max_length=255),
    status_filter: ServerStatus | None = Query(default=None, alias="status"),
    sort_by: SortField = Query(default="id"),
    sort_order: SortOrder = Query(default="asc"),
    last_seen_after: datetime | None = Query(default=None),
    last_seen_before: datetime | None = Query(default=None),
    created_after: datetime | None = Query(default=None),
    created_before: datetime | None = Query(default=None),
    fields: list[ExportField] | None = Query(default=None),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=1000, ge=1, le=10000),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    validate_date_range(last_seen_after, last_seen_before, "last_seen")
    validate_date_range(created_after, created_before, "created")

    selected_fields = select_export_fields(fields)
    now = datetime.now(UTC)

    filters = get_server_filters(
        search=search,
        status_filter=status_filter,
        now=now,
        last_seen_after=last_seen_after,
        last_seen_before=last_seen_before,
        created_after=created_after,
        created_before=created_before,
    )

    total = await session.scalar(select(func.count(Server.id)).where(*filters)) or 0

    servers = await get_filtered_servers(
        session=session,
        search=search,
        status_filter=status_filter,
        now=now,
        sort_by=sort_by,
        sort_order=sort_order,
        last_seen_after=last_seen_after,
        last_seen_before=last_seen_before,
        created_after=created_after,
        created_before=created_before,
        skip=skip,
        limit=limit,
    )

    items = []

    for server in servers:
        export_item = build_server_export_item(server, now)

        items.append({field: export_item[field] for field in selected_fields})

    return {
        "metadata": {
            "generated_at": now.isoformat(),
            "format": "json",
            "total": total,
            "exported": len(items),
            "skip": skip,
            "limit": limit,
            "has_more": skip + len(items) < total,
            "sort_by": sort_by,
            "sort_order": sort_order,
            "fields": selected_fields,
            "filters": {
                "search": search,
                "status": status_filter,
                "last_seen_after": (
                    last_seen_after.isoformat() if last_seen_after is not None else None
                ),
                "last_seen_before": (
                    last_seen_before.isoformat() if last_seen_before is not None else None
                ),
                "created_after": (created_after.isoformat() if created_after is not None else None),
                "created_before": (
                    created_before.isoformat() if created_before is not None else None
                ),
            },
        },
        "servers": items,
    }
