from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.chat.models import (
    ChatAttachment,
    Conversation,
    ConversationMessage as ConversationMessageModel,
    ConversationMessagePart,
)
from src.chat.llm_client import ConversationMessage, LLMResponse
from src.chat.service import ChatService
from src.users.models import User


pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_get_last_exercise_performance_happy_path(monkeypatch):
    svc = ChatService(user_id=123, session=object())

    async def _fake_get_exercise_types(session, name, limit, user_id):
        assert name == "Deadlift"
        assert limit == 1
        assert user_id == 123
        return SimpleNamespace(data=[SimpleNamespace(id=9, name="Deadlift")])

    exercise = SimpleNamespace(
        id=42,
        created_at=datetime(2026, 2, 28, tzinfo=timezone.utc),
        workout=SimpleNamespace(
            start_time=datetime(2026, 2, 28, tzinfo=timezone.utc),
        ),
        exercise_type=SimpleNamespace(name="Deadlift"),
        notes="Belt felt tight on final set",
        exercise_sets=[
            SimpleNamespace(
                id=1,
                reps=5,
                duration_seconds=None,
                intensity=315,
                rpe=Decimal("8"),
                rir=None,
                intensity_unit=SimpleNamespace(abbreviation="lbs"),
                notes="Felt smooth",
            ),
            SimpleNamespace(
                id=2,
                reps=3,
                duration_seconds=None,
                intensity=335,
                rpe=Decimal("9.5"),
                rir=None,
                intensity_unit=SimpleNamespace(abbreviation="lbs"),
                notes="Gripped mixed",
            ),
        ],
    )

    async def _fake_get_recent_exercises_by_type(
        session, exercise_type_id, user_id, limit=1
    ):
        assert exercise_type_id == 9
        assert user_id == 123
        return [exercise]

    monkeypatch.setattr("src.chat.service.get_exercise_types", _fake_get_exercise_types)
    monkeypatch.setattr(
        "src.chat.service.get_recent_exercises_by_type",
        _fake_get_recent_exercises_by_type,
    )

    summary = await svc._get_last_exercise_performance("Deadlift")
    assert "2026-02-28" in summary
    assert "Exercise notes: Belt felt tight on final set" in summary
    assert "315 lbs" in summary
    assert "Set notes: Felt smooth" in summary
    assert "335 lbs" in summary
    assert "Set notes: Gripped mixed" in summary


async def test_get_last_exercise_performance_multi_session_comparison(monkeypatch):
    svc = ChatService(user_id=123, session=object())

    async def _fake_get_exercise_types(session, name, limit, user_id):
        return SimpleNamespace(data=[SimpleNamespace(id=9, name="Bench Press")])

    session1 = SimpleNamespace(
        id=101,
        created_at=datetime(2026, 3, 10, tzinfo=timezone.utc),
        workout=SimpleNamespace(start_time=datetime(2026, 3, 10, tzinfo=timezone.utc)),
        exercise_type=SimpleNamespace(name="Bench Press"),
        notes="Felt explosive",
        exercise_sets=[
            SimpleNamespace(
                id=1,
                reps=8,
                duration_seconds=None,
                intensity=205,
                rpe=Decimal("8.5"),
                rir=None,
                intensity_unit=SimpleNamespace(abbreviation="lbs"),
                notes="Smooth tempo",
            )
        ],
    )
    session2 = SimpleNamespace(
        id=90,
        created_at=datetime(2026, 3, 3, tzinfo=timezone.utc),
        workout=SimpleNamespace(start_time=datetime(2026, 3, 3, tzinfo=timezone.utc)),
        exercise_type=SimpleNamespace(name="Bench Press"),
        notes="Heavy fatigue",
        exercise_sets=[
            SimpleNamespace(
                id=2,
                reps=8,
                duration_seconds=None,
                intensity=195,
                rpe=Decimal("9"),
                rir=None,
                intensity_unit=SimpleNamespace(abbreviation="lbs"),
                notes="Hard lockout",
            )
        ],
    )

    async def _fake_get_recent_exercises_by_type(
        session, exercise_type_id, user_id, limit=1
    ):
        assert limit == 2
        return [session1, session2]

    monkeypatch.setattr("src.chat.service.get_exercise_types", _fake_get_exercise_types)
    monkeypatch.setattr(
        "src.chat.service.get_recent_exercises_by_type",
        _fake_get_recent_exercises_by_type,
    )

    summary = await svc._get_last_exercise_performance("Bench Press", limit=2)
    assert "Here are your last 2 sessions for Bench Press:" in summary
    assert "Session 1 (Most recent - 2026-03-10):" in summary
    assert "Exercise notes: Felt explosive" in summary
    assert "205 lbs" in summary
    assert "Set notes: Smooth tempo" in summary
    assert "Session 2 (2026-03-03):" in summary
    assert "Exercise notes: Heavy fatigue" in summary
    assert "195 lbs" in summary
    assert "Set notes: Hard lockout" in summary


async def test_get_last_exercise_performance_groups_multiple_entries_per_workout(
    monkeypatch,
):
    svc = ChatService(user_id=123, session=object())

    async def _fake_get_exercise_types(session, name, limit, user_id):
        return SimpleNamespace(data=[SimpleNamespace(id=9, name="Bench Press")])

    workout_latest = SimpleNamespace(
        id=101, start_time=datetime(2026, 3, 10, tzinfo=timezone.utc)
    )
    workout_older = SimpleNamespace(
        id=90, start_time=datetime(2026, 3, 3, tzinfo=timezone.utc)
    )

    entry_latest_1 = SimpleNamespace(
        id=1,
        workout_id=101,
        workout=workout_latest,
        created_at=datetime(2026, 3, 10, 10, 0, tzinfo=timezone.utc),
        exercise_type=SimpleNamespace(name="Bench Press"),
        notes="Working sets",
        exercise_sets=[
            SimpleNamespace(
                id=11,
                reps=5,
                duration_seconds=None,
                intensity=225,
                rpe=Decimal("8"),
                rir=None,
                intensity_unit=SimpleNamespace(abbreviation="lbs"),
                notes="Felt crisp",
            )
        ],
    )
    entry_latest_2 = SimpleNamespace(
        id=2,
        workout_id=101,
        workout=workout_latest,
        created_at=datetime(2026, 3, 10, 10, 30, tzinfo=timezone.utc),
        exercise_type=SimpleNamespace(name="Bench Press"),
        notes="Drop sets",
        exercise_sets=[
            SimpleNamespace(
                id=12,
                reps=10,
                duration_seconds=None,
                intensity=185,
                rpe=Decimal("9.5"),
                rir=None,
                intensity_unit=SimpleNamespace(abbreviation="lbs"),
                notes="Burnout",
            )
        ],
    )
    entry_older = SimpleNamespace(
        id=3,
        workout_id=90,
        workout=workout_older,
        created_at=datetime(2026, 3, 3, 10, 0, tzinfo=timezone.utc),
        exercise_type=SimpleNamespace(name="Bench Press"),
        notes="Volume day",
        exercise_sets=[
            SimpleNamespace(
                id=13,
                reps=8,
                duration_seconds=None,
                intensity=205,
                rpe=Decimal("8.5"),
                rir=None,
                intensity_unit=SimpleNamespace(abbreviation="lbs"),
                notes="Solid reps",
            )
        ],
    )

    async def _fake_get_recent_exercises_by_type(
        session, exercise_type_id, user_id, limit=1
    ):
        if limit == 1:
            return [entry_latest_1, entry_latest_2]
        elif limit == 2:
            return [entry_latest_1, entry_latest_2, entry_older]
        return []

    monkeypatch.setattr("src.chat.service.get_exercise_types", _fake_get_exercise_types)
    monkeypatch.setattr(
        "src.chat.service.get_recent_exercises_by_type",
        _fake_get_recent_exercises_by_type,
    )

    # Test limit=2: 3 entries grouped under exactly 2 session headers
    summary_2 = await svc._get_last_exercise_performance("Bench Press", limit=2)
    assert "Here are your last 2 sessions for Bench Press:" in summary_2
    assert "Session 1 (Most recent - 2026-03-10):" in summary_2
    assert "Session 2 (2026-03-03):" in summary_2
    assert "Session 3" not in summary_2

    # Assert note-set associations are preserved per entry
    pos_s1 = summary_2.index("Session 1 (Most recent - 2026-03-10):")
    pos_s2 = summary_2.index("Session 2 (2026-03-03):")
    s1_text = summary_2[pos_s1:pos_s2]
    s2_text = summary_2[pos_s2:]

    assert "Exercise notes: Working sets" in s1_text
    assert "225 lbs" in s1_text
    assert "Exercise notes: Drop sets" in s1_text
    assert "185 lbs" in s1_text
    # Notes precede their own sets within Session 1
    pos_notes1 = s1_text.index("Exercise notes: Working sets")
    pos_set1 = s1_text.index("225 lbs")
    pos_notes2 = s1_text.index("Exercise notes: Drop sets")
    pos_set2 = s1_text.index("185 lbs")
    assert pos_notes1 < pos_set1 < pos_notes2 < pos_set2

    assert "Exercise notes: Volume day" in s2_text
    assert "205 lbs" in s2_text

    # Test limit=1: exactly 1 workout header, including both entries from latest workout
    summary_1 = await svc._get_last_exercise_performance("Bench Press", limit=1)
    assert "On your last Bench Press workout on 2026-03-10:" in summary_1
    assert "Session 1" not in summary_1
    assert "Session 2" not in summary_1
    assert "Exercise notes: Working sets" in summary_1
    assert "225 lbs" in summary_1
    assert "Exercise notes: Drop sets" in summary_1
    assert "185 lbs" in summary_1
    assert "Volume day" not in summary_1
    assert "205 lbs" not in summary_1
    pos_1_notes1 = summary_1.index("Exercise notes: Working sets")
    pos_1_set1 = summary_1.index("225 lbs")
    pos_1_notes2 = summary_1.index("Exercise notes: Drop sets")
    pos_1_set2 = summary_1.index("185 lbs")
    assert pos_1_notes1 < pos_1_set1 < pos_1_notes2 < pos_1_set2


async def test_get_last_workout_summary_happy_path(monkeypatch):
    svc = ChatService(user_id=222, session=object())
    workout = SimpleNamespace(
        id=7,
        name="Upper Strength",
        start_time=datetime(2026, 3, 1, tzinfo=timezone.utc),
        notes="Felt strong throughout",
    )
    exercise = SimpleNamespace(
        exercise_type=SimpleNamespace(name="Bench Press"),
        notes="Paused first rep",
        exercise_sets=[
            SimpleNamespace(
                id=1,
                reps=8,
                intensity=185,
                intensity_unit=SimpleNamespace(abbreviation="lbs"),
                notes="Last rep slowed down",
            )
        ],
    )

    async def _fake_get_latest_workout_for_user(session, user_id):
        assert user_id == 222
        return workout

    async def _fake_get_exercises_for_workout(session, workout_id):
        assert workout_id == 7
        return [exercise]

    monkeypatch.setattr(
        "src.chat.service.get_latest_workout_for_user",
        _fake_get_latest_workout_for_user,
    )
    monkeypatch.setattr(
        "src.chat.service.get_exercises_for_workout", _fake_get_exercises_for_workout
    )

    summary = await svc._get_last_workout_summary()
    assert "Upper Strength" in summary
    assert "Workout notes: Felt strong throughout" in summary
    assert "Bench Press" in summary
    assert "Exercise notes: Paused first rep" in summary
    assert "8 reps at 185 lbs" in summary
    assert "Set notes: Last rep slowed down" in summary


async def test_get_workout_summary_by_date_happy_path(monkeypatch):
    svc = ChatService(user_id=333, session=object())
    workout = SimpleNamespace(id=5, name="Conditioning", notes="Short session")
    exercise = SimpleNamespace(
        exercise_type=SimpleNamespace(name="Row"),
        notes="Keep stroke rate steady",
        exercise_sets=[
            SimpleNamespace(
                id=10,
                reps=15,
                intensity=50,
                intensity_unit=SimpleNamespace(abbreviation="kg"),
                notes="Could have gone heavier",
            )
        ],
    )

    async def _fake_get_workout_by_date(session, user_id, parsed_date):
        assert user_id == 333
        assert parsed_date.isoformat() == "2026-02-20"
        return workout

    async def _fake_get_exercises_for_workout(session, workout_id):
        assert workout_id == 5
        return [exercise]

    monkeypatch.setattr(
        "src.chat.service.get_workout_by_date", _fake_get_workout_by_date
    )
    monkeypatch.setattr(
        "src.chat.service.get_exercises_for_workout", _fake_get_exercises_for_workout
    )

    summary = await svc._get_workout_summary_by_date("2026-02-20")
    assert "Conditioning" in summary
    assert "Workout notes: Short session" in summary
    assert "Row" in summary
    assert "Exercise notes: Keep stroke rate steady" in summary
    assert "15 reps at 50 kg" in summary
    assert "Set notes: Could have gone heavier" in summary


async def test_get_workout_summary_delegates_correctly(monkeypatch):
    svc = ChatService(user_id=1, session=object())

    async def _mock_last():
        return "Last workout called"

    async def _mock_by_date(date_str):
        return f"Date workout called: {date_str}"

    monkeypatch.setattr(svc, "_get_last_workout_summary", _mock_last)
    monkeypatch.setattr(svc, "_get_workout_summary_by_date", _mock_by_date)

    # When date is omitted -> calls last
    assert await svc._get_workout_summary() == "Last workout called"
    assert await svc._get_workout_summary(None) == "Last workout called"

    # When date is provided -> calls by_date
    assert (
        await svc._get_workout_summary("2026-03-01")
        == "Date workout called: 2026-03-01"
    )
    assert await svc._get_workout_summary("") == "Date workout called: "


async def test_get_last_workout_summary_formats_duration_based_sets(monkeypatch):
    svc = ChatService(user_id=444, session=object())
    workout = SimpleNamespace(
        id=8,
        name="Treadmill Session",
        start_time=datetime(2026, 3, 2, tzinfo=timezone.utc),
        notes=None,
    )
    exercise = SimpleNamespace(
        exercise_type=SimpleNamespace(name="Treadmill"),
        notes=None,
        exercise_sets=[
            SimpleNamespace(
                id=11,
                reps=None,
                duration_seconds=1200,
                intensity=10,
                intensity_unit=SimpleNamespace(abbreviation="km/h"),
                notes=None,
            )
        ],
    )

    async def _fake_get_latest_workout_for_user(session, user_id):
        assert user_id == 444
        return workout

    async def _fake_get_exercises_for_workout(session, workout_id):
        assert workout_id == 8
        return [exercise]

    monkeypatch.setattr(
        "src.chat.service.get_latest_workout_for_user",
        _fake_get_latest_workout_for_user,
    )
    monkeypatch.setattr(
        "src.chat.service.get_exercises_for_workout", _fake_get_exercises_for_workout
    )

    summary = await svc._get_last_workout_summary()
    assert "20 min at 10 km/h" in summary


async def test_generate_response_happy_path_without_persistence(monkeypatch):
    monkeypatch.setattr(
        "src.chat.service.settings.GOOGLE_AI_KEY", "test-key", raising=False
    )

    class FakeClient:
        model_name = "test-model"

        async def acomplete(self, _messages, _tools, on_text=None):
            return LLMResponse(
                message=ConversationMessage(
                    role="assistant", content="Use progressive overload."
                )
            )

    svc = ChatService(user_id=1, session=None, llm_client=FakeClient())
    svc._get_system_prompt = lambda: "system prompt"

    result = await svc.generate_response(
        messages=[{"role": "user", "content": "How do I progress?"}],
        save_to_db=False,
    )
    assert result["message"] == "Use progressive overload."
    assert result["conversation_id"] is None


async def test_generate_response_happy_path_with_persistence(monkeypatch):
    monkeypatch.setattr(
        "src.chat.service.settings.GOOGLE_AI_KEY", "test-key", raising=False
    )

    async def _fake_create_conversation(session, conversation_data, user_id):
        assert user_id == 77
        assert conversation_data.title == "Log my pull day"
        return SimpleNamespace(id=88)

    async def _fake_add_message_to_conversation(
        session, conversation_id, message_data, user_id
    ):
        saved_messages.append(
            (conversation_id, message_data.role, message_data.content)
        )
        return SimpleNamespace(id=len(saved_messages))

    class FakeClient:
        model_name = "test-model"

        async def acomplete(self, _messages, _tools, on_text=None):
            return LLMResponse(
                message=ConversationMessage(
                    role="assistant", content="Pull day logged."
                )
            )

    svc = ChatService(user_id=77, session=AsyncMock(), llm_client=FakeClient())
    svc._get_system_prompt = lambda: "system prompt"
    saved_messages = []

    monkeypatch.setattr(
        "src.chat.service.create_conversation",
        _fake_create_conversation,
    )
    monkeypatch.setattr(
        "src.chat.service.add_message_to_conversation",
        _fake_add_message_to_conversation,
    )
    result = await svc.generate_response(
        messages=[{"role": "user", "content": "Log my pull day"}],
        save_to_db=True,
    )
    assert result["conversation_id"] == 88
    assert result["message"] == "Pull day logged."
    assert saved_messages == [
        (88, "user", "Log my pull day"),
        (88, "assistant", "Pull day logged."),
    ]


async def test_chat_service_history_and_conversation_list_happy_path(monkeypatch):
    svc = ChatService(user_id=10, session=object())
    conversation = SimpleNamespace(
        messages=[
            SimpleNamespace(role="user", content="hello", parts=[]),
            SimpleNamespace(role="assistant", content="hi", parts=[]),
        ]
    )
    conversations = [
        SimpleNamespace(
            id=1,
            title="Chat 1",
            created_at=datetime(2026, 3, 1, tzinfo=timezone.utc),
            updated_at=datetime(2026, 3, 1, tzinfo=timezone.utc),
            is_active=True,
        )
    ]

    async def _fake_get_conversation_by_id(session, conversation_id, user_id):
        assert conversation_id == 5
        assert user_id == 10
        return conversation

    async def _fake_get_user_conversations(session, user_id, limit, offset):
        assert user_id == 10
        assert limit == 20
        assert offset == 0
        return conversations

    monkeypatch.setattr(
        "src.chat.service.get_conversation_by_id", _fake_get_conversation_by_id
    )
    monkeypatch.setattr(
        "src.chat.service.get_user_conversations", _fake_get_user_conversations
    )

    history = await svc.load_conversation_history(5)
    assert history == [
        {
            "role": "user",
            "content": "hello",
            "parts": [{"type": "text", "text": "hello"}],
        },
        {
            "role": "assistant",
            "content": "hi",
            "parts": [{"type": "text", "text": "hi"}],
        },
    ]

    conv_list = await svc.get_user_conversation_list()
    assert conv_list[0]["id"] == 1
    assert conv_list[0]["title"] == "Chat 1"
    assert conv_list[0]["is_active"] is True


async def test_cleanup_orphaned_attachments_deletes_only_stale_unlinked_files(
    db_session, monkeypatch, tmp_path
):
    monkeypatch.setattr(
        "src.chat.service.settings.CHAT_ATTACHMENT_STORAGE_DIR",
        str(tmp_path),
        raising=False,
    )

    user = User(
        email="cleanup-chat@example.com",
        hashed_password="x",
        is_active=True,
        is_superuser=False,
        is_verified=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    stale_orphan = ChatAttachment(
        user_id=user.id,
        original_filename="stale.png",
        storage_key="stale.png",
        mime_type="image/png",
        size_bytes=3,
        sha256="a" * 64,
        created_at=datetime(2026, 3, 10, tzinfo=timezone.utc),
    )
    attached = ChatAttachment(
        user_id=user.id,
        original_filename="attached.png",
        storage_key="attached.png",
        mime_type="image/png",
        size_bytes=3,
        sha256="b" * 64,
        created_at=datetime(2026, 3, 10, tzinfo=timezone.utc),
    )
    db_session.add_all([stale_orphan, attached])
    await db_session.commit()
    await db_session.refresh(stale_orphan)
    await db_session.refresh(attached)

    conversation = Conversation(user_id=user.id, title="Cleanup", is_active=True)
    db_session.add(conversation)
    await db_session.commit()
    await db_session.refresh(conversation)

    message = ConversationMessageModel()
    message.conversation_id = conversation.id
    message.role = "user"
    message.content = "linked image"
    db_session.add(message)
    await db_session.commit()
    await db_session.refresh(message)

    linked_part = ConversationMessagePart(
        conversation_message_id=message.id,
        order_index=0,
        part_type="image",
        attachment_id=attached.id,
    )
    db_session.add(linked_part)
    await db_session.commit()

    (tmp_path / "stale.png").write_bytes(b"old")
    (tmp_path / "attached.png").write_bytes(b"new")

    deleted_count = await ChatService.cleanup_orphaned_attachments(
        db_session,
        older_than_hours=24,
        batch_size=10,
    )

    assert deleted_count == 1
    assert not (tmp_path / "stale.png").exists()
    assert (tmp_path / "attached.png").exists()
