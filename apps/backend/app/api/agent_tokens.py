from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.models.agent_token import AgentToken
from app.models.server import Server
from app.schemas.agent_token import AgentTokenIssuedResponse
from app.services.agent_tokens import create_agent_token

router = APIRouter(prefix="/servers", tags=["Agent Tokens"])


@router.post(
    "/{server_id}/tokens/{token_id}/rotate",
    response_model=AgentTokenIssuedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def rotate_agent_token(
    server_id: int,
    token_id: int,
    session: AsyncSession = Depends(get_db_session),
) -> AgentTokenIssuedResponse:
    server = await session.get(Server, server_id)

    if server is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Server not found",
        )

    old_token = await session.get(AgentToken, token_id)

    if old_token is None or old_token.server_id != server_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent token not found",
        )

    if old_token.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Agent token has already been revoked",
        )

    now = datetime.now(UTC)

    try:
        new_token, raw_token = await create_agent_token(
            session=session,
            server_id=server_id,
        )

        old_token.revoked_at = now

        await session.commit()
        await session.refresh(new_token)

    except Exception:
        await session.rollback()
        raise

    return AgentTokenIssuedResponse(
        id=new_token.id,
        server_id=new_token.server_id,
        created_at=new_token.created_at,
        token=raw_token,
    )


@router.post("/{server_id}/tokens/revoke-all")
async def revoke_all_agent_tokens(
    server_id: int,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, int | str]:
    server = await session.get(Server, server_id)

    if server is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Server not found",
        )

    statement = select(AgentToken).where(
        AgentToken.server_id == server_id,
        AgentToken.revoked_at.is_(None),
    )

    result = await session.scalars(statement)
    active_tokens = result.all()

    now = datetime.now(UTC)

    for token in active_tokens:
        token.revoked_at = now

    if active_tokens:
        await session.commit()

    return {
        "status": "ok",
        "server_id": server_id,
        "revoked_count": len(active_tokens),
    }
