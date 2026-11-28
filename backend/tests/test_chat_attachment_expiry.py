import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.chat import service as chat_service
from src.chat.crud import (
    add_message_to_conversation,
    create_chat_attachment,
    create_conversation,
    update_chat_attachment_provider_ref,
)
from src.chat.llm_client import ConversationMessage, LLMResponse, UploadedFileRef
from src.chat.schemas import (
    ChatMessage,
    ChatMessagePart,
    ConversationCreate,
    ConversationMessageCreate,
)
from src.chat.service import ChatService
from src.users.models import User

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def attachment(db_session):
    user = User(email="chat-expiry@example.com", hashed_password="x")
    db_session.add(user)
    await db_session.flush()
    return await create_chat_attachment(
        db_session,
        user_id=user.id,
        original_filename="squat.jpg",
        storage_key="chat-expiry.jpg",
        mime_type="image/jpeg",
        size_bytes=1,
        sha256="0" * 64,
        width=1,
        height=1,
    )


async def _build(db_session, attachment, upload, *, is_history):
    service = ChatService(
        user_id=attachment.user_id,
        session=db_session,
        llm_client=SimpleNamespace(aupload_file=upload),
    )
    message = ChatMessage(
        role="user",
        parts=[ChatMessagePart(type="image", attachment_id=attachment.id)],
    )
    [built] = await service._build_conversation_messages(
        [message], is_history=is_history
    )
    return built.parts[0]


def _upload():
    return AsyncMock(return_value=UploadedFileRef("files/new", "new", "image/jpeg"))


@pytest.mark.parametrize("is_history", [True, False])
@pytest.mark.parametrize(
    ("uri", "age_hours", "reuploaded"),
    [
        ("old", 46, False),
        ("old", 47, True),
        ("old", None, True),
        (None, None, True),
    ],
)
async def test_refreshes_only_stale_provider_files(
    db_session, attachment, is_history, uri, age_hours, reuploaded
):
    now = datetime.now(timezone.utc)
    attachment.provider_file_uri = uri
    attachment.provider_uploaded_at = (
        now - timedelta(hours=age_hours) if age_hours is not None else None
    )
    await db_session.flush()
    upload = _upload()

    part = await _build(db_session, attachment, upload, is_history=is_history)

    assert part.file_uri == ("new" if reuploaded else "old")
    assert upload.await_count == int(reuploaded)
    if reuploaded:
        assert attachment.provider_file_uri == "new"
        assert attachment.provider_uploaded_at >= now
        # The refreshed reference is reused on the next turn.
        await _build(db_session, attachment, upload, is_history=True)
        assert upload.await_count == 1


@pytest.mark.parametrize(
    "outcome",
    [
        FileNotFoundError("gone"),
        RuntimeError("provider down"),
        UploadedFileRef("files/new", "", "image/jpeg"),
    ],
)
async def test_unavailable_history_image_becomes_placeholder(
    db_session, attachment, outcome
):
    upload = AsyncMock(side_effect=[outcome])

    part = await _build(db_session, attachment, upload, is_history=True)

    assert (part.type, part.text) == ("text", "[Image no longer available]")


@pytest.mark.parametrize(
    ("outcome", "error", "match"),
    [
        (FileNotFoundError("gone"), ValueError, "upload it again"),
        (RuntimeError("provider down"), RuntimeError, "provider down"),
        (UploadedFileRef("files/new", "", "image/jpeg"), ValueError, "not ready"),
    ],
)
async def test_unavailable_new_image_fails(
    db_session, attachment, outcome, error, match
):
    upload = AsyncMock(side_effect=[outcome])

    with pytest.raises(error, match=match):
        await _build(db_session, attachment, upload, is_history=False)


async def test_provider_ref_records_upload_time(db_session, attachment):
    before = datetime.now(timezone.utc)
    await update_chat_attachment_provider_ref(
        db_session, attachment, provider_file_name="files/a", provider_file_uri="a"
    )
    assert attachment.provider_uploaded_at >= before


async def test_stalled_history_uploads_do_not_block_text_reply(
    db_session, attachment, monkeypatch
):
    monkeypatch.setattr(chat_service, "HISTORY_UPLOAD_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(chat_service.settings, "GOOGLE_AI_KEY", "test-key")
    # Two stale images that stall, then one that is still usable after the deadline.
    attachments = [attachment]
    for key in ("stale-2.jpg", "fresh.jpg"):
        attachments.append(
            await create_chat_attachment(
                db_session,
                user_id=attachment.user_id,
                original_filename=key,
                storage_key=key,
                mime_type="image/jpeg",
                size_bytes=1,
                sha256="0" * 64,
                width=1,
                height=1,
            )
        )
    await update_chat_attachment_provider_ref(
        db_session,
        attachments[2],
        provider_file_name="files/fresh",
        provider_file_uri="fresh",
    )
    conversation = await create_conversation(
        db_session, ConversationCreate(title="Old"), attachment.user_id
    )
    await add_message_to_conversation(
        db_session,
        conversation.id,
        ConversationMessageCreate(
            role="user",
            content="",
            parts=[
                ChatMessagePart(type="image", attachment_id=item.id)
                for item in attachments
            ],
        ),
        attachment.user_id,
    )
    # Reload messages and parts as a new request would.
    conversation_id, user_id = conversation.id, attachment.user_id
    db_session.expire_all()

    upload_transactions = []

    async def stall(**_kwargs):
        upload_transactions.append(db_session.in_transaction())
        await asyncio.Event().wait()

    complete = AsyncMock(
        return_value=LLMResponse(ConversationMessage(role="assistant", content="Hi!"))
    )
    service = ChatService(
        user_id=user_id,
        session=db_session,
        llm_client=SimpleNamespace(
            model_name="test", aupload_file=stall, acomplete=complete
        ),
    )
    service.langfuse = None

    loop = asyncio.get_running_loop()
    started = loop.time()
    result = await asyncio.wait_for(
        service.generate_response(
            [{"role": "user", "content": "Hello"}], conversation_id=conversation_id
        ),
        timeout=5,
    )

    assert upload_transactions and not any(upload_transactions)
    assert result["message"] == "Hi!"
    # A per-image deadline would need at least 2s.
    assert loop.time() - started < 1.9
    history = complete.await_args.args[0][1]
    assert [part.text or part.file_uri for part in history.parts] == [
        "[Image no longer available]",
        "[Image no longer available]",
        "fresh",
    ]
