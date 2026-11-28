from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.chat.crud import create_chat_attachment, update_chat_attachment_provider_ref
from src.chat.llm_client import UploadedFileRef
from src.chat.schemas import ChatMessage, ChatMessagePart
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
