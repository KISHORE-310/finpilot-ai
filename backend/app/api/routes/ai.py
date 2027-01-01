import json
from typing import List
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.dependencies import get_current_user
from app.db.models.user import User
from app.db.models.conversation import Conversation, Message
from app.db.session import get_db
from app.core.config import settings
from app.core.rate_limit import rate_limit_ai
from app.ai.config import ai_settings
from app.ai.services.analyst_service import FinancialAnalystService
from app.ai.rag.ingestion import load_knowledge_documents
from app.ai.tools import get_financial_tools
from app.ai.schemas.chat import (
    AIHealthResponse,
    ChatRequest,
    ChatResponse,
    ConversationListItem,
    ConversationResponse,
    MessageItemResponse,
)

router = APIRouter(prefix="/ai", tags=["AI Financial Analyst"])


def _to_message_item_response(m: Message) -> MessageItemResponse:
    tools_used = []
    citations = []
    if m.metadata_json:
        try:
            meta = json.loads(m.metadata_json)
            tools_used = meta.get("tools_used", [])
            citations = meta.get("citations", [])
        except (ValueError, TypeError):
            pass
    return MessageItemResponse(
        id=m.id,
        role=m.role,
        content=m.content,
        metadata_json=m.metadata_json,
        tools_used=tools_used,
        citations=citations,
        created_at=m.created_at,
    )


async def _get_owned_conversation(db: AsyncSession, conversation_id: str, user_id: str) -> Conversation:
    """Fetches a conversation that must belong to the current user, else raises 404."""
    stmt = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.user_id == user_id,
    )
    res = await db.execute(stmt)
    conv = res.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conv


@router.get("/health", response_model=AIHealthResponse)
async def get_ai_health():
    """Safe AI configuration health check without revealing secrets or keys."""
    docs = load_knowledge_documents()
    from app.ai.models.provider import get_ai_provider_status
    from app.ai.rag.vector_store import get_vector_store

    status_info = get_ai_provider_status()
    try:
        store = get_vector_store()
        rag_mode = getattr(store, "storage_type", "in_memory")
    except RuntimeError:
        rag_mode = "unavailable"

    return AIHealthResponse(
        enabled=True,
        provider=status_info["provider"],
        model=status_info["model"],
        tools_count=len(get_financial_tools(session=None, user_id="")),
        knowledge_docs_count=len(docs),
        rag_documents_count=len(docs),
        rate_limit_per_minute=settings.RATE_LIMIT_AI_PER_MINUTE,
        mode=status_info["mode"],
        is_mock=status_info["is_mock"],
        status_label=status_info["status_label"],
        rag_persistence=rag_mode,
    )


@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(rate_limit_ai)])
async def chat_with_analyst(
    request: ChatRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Processes a natural language financial query using LangChain tool calling and deterministic grounding."""
    service = FinancialAnalystService(db)
    return await service.execute_chat(user_id=str(current_user.id), request=request)


@router.post("/conversations", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(rate_limit_ai)])
async def create_conversation(
    title: str = Query("New Financial Analysis"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Creates a new conversation thread."""
    conv = Conversation(
        user_id=str(current_user.id),
        title=title,
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return ConversationResponse(
        id=conv.id,
        user_id=conv.user_id,
        title=conv.title,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[],
    )


@router.get("/conversations", response_model=List[ConversationListItem])
async def list_conversations(
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Lists recent conversation threads for the authenticated user."""
    stmt = (
        select(Conversation)
        .where(Conversation.user_id == str(current_user.id))
        .order_by(desc(Conversation.created_at))
        .limit(limit)
    )
    res = await db.execute(stmt)
    convs = list(res.scalars().all())

    from sqlalchemy import func
    conv_ids = [c.id for c in convs]
    counts_map: dict[str, int] = {}
    if conv_ids:
        cnt_stmt = (
            select(Message.conversation_id, func.count(Message.id))
            .where(Message.conversation_id.in_(conv_ids))
            .group_by(Message.conversation_id)
        )
        cnt_res = await db.execute(cnt_stmt)
        counts_map = {cid: int(cnt) for cid, cnt in cnt_res.all()}

    return [
        ConversationListItem(
            id=c.id,
            title=c.title,
            created_at=c.created_at,
            updated_at=c.updated_at,
            message_count=counts_map.get(c.id, 0),
        )
        for c in convs
    ]


@router.get("/conversations/{conversation_id}", response_model=ConversationResponse)
async def get_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieves conversation thread with full message history."""
    conv = await _get_owned_conversation(db, conversation_id, str(current_user.id))

    # Load messages
    msg_stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc())
    )
    msg_res = await db.execute(msg_stmt)
    messages = list(msg_res.scalars().all())

    return ConversationResponse(
        id=conv.id,
        user_id=conv.user_id,
        title=conv.title,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[_to_message_item_response(m) for m in messages],
    )


@router.get("/conversations/{conversation_id}/messages", response_model=List[MessageItemResponse])
async def list_conversation_messages(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Lists messages for a conversation thread."""
    await _get_owned_conversation(db, conversation_id, str(current_user.id))

    msg_stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc())
    )
    msg_res = await db.execute(msg_stmt)
    messages = list(msg_res.scalars().all())
    return [_to_message_item_response(m) for m in messages]


@router.post("/conversations/{conversation_id}/messages", response_model=ChatResponse, dependencies=[Depends(rate_limit_ai)])
async def send_message_to_conversation(
    conversation_id: str,
    request: ChatRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Sends a message within an existing conversation thread."""
    # Verify ownership
    await _get_owned_conversation(db, conversation_id, str(current_user.id))

    request.conversation_id = conversation_id
    service = FinancialAnalystService(db)
    return await service.execute_chat(user_id=str(current_user.id), request=request)


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Deletes a conversation thread and its message history."""
    conv = await _get_owned_conversation(db, conversation_id, str(current_user.id))

    await db.delete(conv)
    await db.commit()
    return None
