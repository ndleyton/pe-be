"""Pooled DB connections must be free while waiting on Gemini."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text

from src.admin import exercise_image_service
from src.chat.llm_client import ConversationMessage, LLMResponse, ToolDefinition
from src.chat.models import ChatAttachment, Conversation, ConversationMessage as Message
from src.chat.service import ChatService, WorkoutSummaryArgs
from src.core.config import settings
from src.workouts import recap as recap_module
from src.workouts.models import Workout
from tests.test_mcp_integration import _seed_catalog

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest.mark.parametrize("max_iterations", [1, 3])
@pytest.mark.parametrize("broken_tool", ["flush", "sql_error"])
async def test_chat_releases_connection_and_discards_failed_tool(
    db_session, monkeypatch, broken_tool, max_iterations
):
    monkeypatch.setattr(settings, "GOOGLE_AI_KEY", "key")
    monkeypatch.setattr(settings, "CHAT_MAX_TOOL_ITERATIONS", max_iterations)
    user, _, _ = await _seed_catalog(db_session)
    user_id = user.id
    attachment = ChatAttachment(
        user_id=user_id,
        original_filename="a.png",
        storage_key="a.png",
        mime_type="image/png",
        size_bytes=1,
        sha256="0" * 64,
    )
    db_session.add(attachment)
    await db_session.commit()
    attachment_id = attachment.id
    calls = []

    async def failing_tool(**kwargs):
        if broken_tool == "sql_error":
            await db_session.execute(text("select * from missing_table"))
        db_session.add(Conversation(title="partial", user_id=user_id, is_active=True))
        await db_session.flush()
        raise RuntimeError("tool failed")

    class FakeClient:
        model_name = "test"

        async def aupload_file(self, **kwargs):
            assert not db_session.in_transaction()
            calls.append("upload")
            return SimpleNamespace(name="file", uri="uri")

        async def acomplete(self, messages, tools, on_text=None):
            assert not db_session.in_transaction()
            calls.append("llm")
            tool_calls = []
            if calls.count("llm") == 1:
                tool_calls = [SimpleNamespace(name="broken", args={}, call_id="1")]
            return LLMResponse(
                message=ConversationMessage(
                    role="assistant", content="Done", tool_calls=tool_calls
                )
            )

    service = ChatService(user_id=user_id, session=db_session, llm_client=FakeClient())
    service._get_system_prompt = lambda: "prompt"
    service.langfuse = None
    service._get_tools = lambda: [
        ToolDefinition(
            name="broken",
            description="",
            args_model=WorkoutSummaryArgs,
            handler=failing_tool,
        )
    ]
    parts = [
        {"type": "text", "text": "hi"},
        {"type": "image", "attachment_id": attachment_id},
    ]
    result = await service.generate_response(
        [{"role": "user", "content": "hi", "parts": parts}]
    )

    assert calls == ["upload"] + ["llm"] * min(max_iterations, 2)
    assert ("Done" if max_iterations > 1 else "Error executing") in result["message"]
    titles = (await db_session.scalars(select(Conversation.title))).all()
    assert "partial" not in titles
    roles = (await db_session.scalars(select(Message.role).order_by(Message.id))).all()
    assert roles == ["user", "assistant"]
    uri = await db_session.scalar(select(ChatAttachment.provider_file_uri))
    assert uri == "uri"


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("deleted", [False, True])
async def test_recap_releases_connection_and_rechecks_workout(
    db_session, monkeypatch, strict, deleted
):
    monkeypatch.setattr(settings, "GOOGLE_AI_KEY", "key")
    user, workout_type, _ = await _seed_catalog(db_session)
    workout = Workout(
        owner_id=user.id,
        workout_type_id=workout_type.id,
        name="Push",
        start_time=datetime.now(timezone.utc),
    )
    db_session.add(workout)
    await db_session.commit()
    workout_id, user_id = workout.id, user.id
    exercise = SimpleNamespace(
        exercise_type_id=1,
        exercise_type=SimpleNamespace(name="Bench", default_intensity_unit_ref=None),
        exercise_sets=[],
        notes=None,
    )
    monkeypatch.setattr(
        recap_module, "get_exercises_for_workout", AsyncMock(return_value=[exercise])
    )
    monkeypatch.setattr(
        recap_module,
        "get_exercise_type_stats",
        AsyncMock(return_value={"sessions": []}),
    )
    monkeypatch.setattr(
        recap_module.WorkoutRecapService,
        "_get_langfuse_client",
        staticmethod(lambda: None),
    )

    async def generate_content(**kwargs):
        assert not db_session.in_transaction()
        if deleted:
            await db_session.execute(
                text("delete from workouts where id = :id"), {"id": workout_id}
            )
            await db_session.commit()
        return SimpleNamespace(text="Nice work")

    models = SimpleNamespace(generate_content=generate_content)
    monkeypatch.setattr(
        recap_module.genai,
        "Client",
        lambda **kwargs: SimpleNamespace(aio=SimpleNamespace(models=models)),
    )

    recap = await recap_module.WorkoutRecapService.generate_recap(
        db_session, workout_id, user_id, raise_on_error=strict
    )

    assert recap == (None if deleted else "Nice work")
    # Strict callers own the final commit, so a rollback must undo the recap.
    await db_session.rollback()
    saved = await db_session.scalar(
        select(Workout.recap).where(Workout.id == workout_id)
    )
    assert saved == (None if deleted or strict else "Nice work")


@pytest.mark.parametrize("phase", [False, True])
async def test_image_generation_releases_connection(db_session, monkeypatch, phase):
    _, _, exercise_type = await _seed_catalog(db_session)
    exercise_type.reference_images_url = None if phase else '["https://x.test/a.png"]'
    await db_session.commit()
    context = SimpleNamespace()
    monkeypatch.setattr(exercise_image_service, "_exercise_context", lambda _: context)

    async def generate(*args, **kwargs):
        assert not db_session.in_transaction()
        raise RuntimeError("stop after generation")

    monkeypatch.setattr(
        exercise_image_service, "generate_reference_image_variant", generate
    )
    monkeypatch.setattr(
        exercise_image_service, "generate_exercise_phase_pair", generate
    )
    with pytest.raises(RuntimeError, match="stop after generation"):
        await exercise_image_service.generate_reference_image_options(
            db_session, exercise_type
        )
