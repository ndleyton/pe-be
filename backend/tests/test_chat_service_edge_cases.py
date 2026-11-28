import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch, MagicMock
from src.chat.recommendations import (
    RecommendationFilters,
    excluded_equipment,
    rank_recommendations,
)
from src.chat.service import ChatService, PersonalizedRoutineSetArgs
from datetime import date, datetime, timezone


@pytest.fixture
def chat_service_no_db():
    return ChatService(user_id=1, session=None)


@pytest.fixture
def chat_service_with_db():
    session_mock = AsyncMock()
    return ChatService(user_id=1, session=session_mock)


@pytest.mark.asyncio
async def test_get_last_exercise_performance_no_db(chat_service_no_db):
    result = await chat_service_no_db._get_last_exercise_performance("squat")
    assert result == "Database session not available."


@pytest.mark.asyncio
@patch("src.chat.service.get_exercise_types")
async def test_get_last_exercise_performance_no_exercise(
    mock_get_types, chat_service_with_db
):
    mock_get_types.return_value = MagicMock(data=[])
    result = await chat_service_with_db._get_last_exercise_performance("unknown")
    assert result == "No exercise named 'unknown' found."


@pytest.mark.asyncio
@patch("src.chat.service.get_exercise_types")
@patch("src.chat.service.get_recent_exercises_by_type")
async def test_get_last_exercise_performance_no_stats(
    mock_get_recent, mock_types, chat_service_with_db
):
    mock_type = MagicMock(id=1)
    mock_types.return_value = MagicMock(data=[mock_type])
    mock_get_recent.return_value = []  # Empty recent exercises

    result = await chat_service_with_db._get_last_exercise_performance("squat")
    assert result == "No workout data found for squat."
    mock_get_recent.assert_awaited_once_with(
        chat_service_with_db.session, 1, 1, limit=1
    )


@pytest.mark.asyncio
async def test_get_last_workout_summary_no_db_in_method(chat_service_with_db):
    # This specifically tests line inside _get_last_workout_summary
    chat_service_with_db.session = None
    result = await chat_service_with_db._get_last_workout_summary()
    assert result == "Database session not available."


@pytest.mark.asyncio
@patch("src.chat.service.get_latest_workout_for_user")
async def test_get_last_workout_summary_exception(
    mock_get_latest, chat_service_with_db
):
    mock_get_latest.side_effect = Exception("DB error")
    result = await chat_service_with_db._get_last_workout_summary()
    assert "Error retrieving workout: DB error" in result


@pytest.mark.asyncio
@patch("src.chat.service.get_latest_workout_for_user")
async def test_get_last_workout_summary_no_workout(
    mock_get_latest, chat_service_with_db
):
    mock_get_latest.return_value = None
    result = await chat_service_with_db._get_last_workout_summary()
    assert result == "No workout history found."


@pytest.mark.asyncio
@patch("src.chat.service.get_exercises_for_workout")
@patch("src.chat.service.get_latest_workout_for_user")
async def test_get_last_workout_summary_exercises_exception(
    mock_get_latest, mock_get_exercises, chat_service_with_db
):
    mock_workout = MagicMock(id=1, name="Test")
    mock_get_latest.return_value = mock_workout
    mock_get_exercises.side_effect = Exception("Exercise error")

    result = await chat_service_with_db._get_last_workout_summary()
    assert "Error retrieving exercises: Exercise error" in result


@pytest.mark.asyncio
@patch("src.chat.service.get_exercises_for_workout")
@patch("src.chat.service.get_latest_workout_for_user")
async def test_get_last_workout_summary_generate_exception(
    mock_get_latest, mock_get_exercises, chat_service_with_db
):
    mock_workout = MagicMock(id=1, name="Test")
    mock_workout.start_time.strftime.side_effect = Exception("Date formatting error")
    mock_get_latest.return_value = mock_workout

    mock_exercise = MagicMock()
    mock_get_exercises.return_value = [mock_exercise]

    result = await chat_service_with_db._get_last_workout_summary()
    assert "Error generating summary: Date formatting error" in result


@pytest.mark.asyncio
@patch("src.chat.service.get_exercises_for_workout")
@patch("src.chat.service.get_latest_workout_for_user")
async def test_get_last_workout_summary_no_exercises(
    mock_get_latest, mock_get_exercises, chat_service_with_db
):
    mock_workout = MagicMock(id=1, name="Test Workout")
    mock_workout.start_time = date(2023, 1, 1)
    mock_get_latest.return_value = mock_workout
    mock_get_exercises.return_value = []

    result = await chat_service_with_db._get_last_workout_summary()
    assert "doesn't have any exercises logged." in result


@pytest.mark.asyncio
async def test_get_workout_summary_by_date_no_db(chat_service_no_db):
    result = await chat_service_no_db._get_workout_summary_by_date("2023-01-01")
    assert result == "Database session not available."


@pytest.mark.asyncio
async def test_get_workout_summary_by_date_invalid_date(chat_service_with_db):
    result = await chat_service_with_db._get_workout_summary_by_date("invalid-date")
    assert result == "Invalid date format. Please use YYYY-MM-DD."


@pytest.mark.asyncio
@patch("src.chat.service.get_workout_by_date")
async def test_get_workout_summary_by_date_no_workout(mock_get, chat_service_with_db):
    mock_get.return_value = None
    result = await chat_service_with_db._get_workout_summary_by_date("2023-01-01")
    assert result == "No workout found on 2023-01-01."


@pytest.mark.asyncio
@patch("src.chat.service.get_exercises_for_workout")
@patch("src.chat.service.get_workout_by_date")
async def test_get_workout_summary_by_date_no_exercises(
    mock_get_workout, mock_get_exercises, chat_service_with_db
):
    mock_workout = MagicMock(id=1, name="Test Workout")
    mock_get_workout.return_value = mock_workout
    mock_get_exercises.return_value = []
    result = await chat_service_with_db._get_workout_summary_by_date("2023-01-01")
    assert "Test Workout" in result
    assert "doesn't have any exercises logged." in result


@pytest.mark.asyncio
async def test_parse_workout_and_save_already_saved(chat_service_with_db):
    chat_service_with_db._workout_saved_this_request = True
    result = await chat_service_with_db._parse_workout_and_save()
    assert "WORKOUT ALREADY SAVED" in result


@pytest.mark.asyncio
async def test_parse_workout_and_save_no_db(chat_service_no_db):
    # This will still parse and hit the no db block
    kwargs = {"name": "Test", "workout_type_id": 1, "exercises": []}
    result = await chat_service_no_db._parse_workout_and_save(**kwargs)
    assert "Failed to save workout: no database session available." in result


@pytest.mark.asyncio
async def test_recommend_exercise_substitutions_no_db(chat_service_no_db):
    result = await chat_service_no_db._recommend_exercise_substitutions(
        exercise_type_id=12
    )
    assert result == "Failed to recommend substitutions: no database session available."


@pytest.mark.asyncio
async def test_recommend_existing_routines_no_db(chat_service_no_db):
    result = await chat_service_no_db._recommend_existing_routines(
        query="beginner full body routine"
    )
    assert result == "Failed to recommend routines: no database session available."


@pytest.mark.asyncio
@patch("src.chat.service.get_visible_routines_summary")
async def test_recommend_existing_routines_emits_grounded_event(
    mock_get_summaries, chat_service_with_db
):
    mock_get_summaries.return_value = [
        {
            "id": 42,
            "name": "Beginner Full Body A",
            "description": "A beginner full body gym strength routine.",
            "visibility": "public",
            "is_readonly": True,
            "author": "Personal Bestie",
            "category": "Beginner",
            "times_used": 10,
            "exercise_count": 6,
            "set_count": 18,
            "exercise_names_preview": ["Squat", "Bench Press", "Lat Pulldown"],
        },
        {
            "id": 99,
            "name": "Advanced Arms",
            "description": "Arm isolation work.",
            "visibility": "public",
            "is_readonly": True,
            "author": "Personal Bestie",
            "category": "Advanced",
            "times_used": 1,
            "exercise_count": 5,
            "set_count": 15,
            "exercise_names_preview": ["Curl"],
        },
    ]

    result = await chat_service_with_db._recommend_existing_routines(
        query="recommend a beginner full body routine",
        goal="strength",
        experience_level="beginner",
    )

    assert "GROUNDED ROUTINE RECOMMENDATION READY" in result
    assert chat_service_with_db._pending_chat_events[0].model_dump(mode="json") == {
        "type": "routine_recommended",
        "title": "Recommended routine",
        "query": "recommend a beginner full body routine",
        "recommendations": [
            {
                "id": 42,
                "name": "Beginner Full Body A",
                "description": "A beginner full body gym strength routine.",
                "author": "Personal Bestie",
                "category": "Beginner",
                "exercise_count": 6,
                "set_count": 18,
                "exercise_names_preview": [
                    "Squat",
                    "Bench Press",
                    "Lat Pulldown",
                ],
                "score": 1.0,
                "reason": "Name match; category match; description match.",
            }
        ],
    }
    mock_get_summaries.assert_awaited_once_with(
        chat_service_with_db.session, None, offset=0, limit=1000
    )


@pytest.mark.asyncio
@patch("src.chat.service.get_visible_routines_summary")
async def test_recommend_existing_routines_is_idempotent_per_request(
    mock_get_summaries, chat_service_with_db
):
    mock_get_summaries.return_value = [
        {
            "id": 42,
            "name": "Beginner Full Body A",
            "description": "A beginner full body gym strength routine.",
            "visibility": "public",
            "is_readonly": True,
            "author": "Personal Bestie",
            "category": "Beginner",
            "times_used": 10,
            "exercise_count": 6,
            "set_count": 18,
            "exercise_names_preview": ["Squat", "Bench Press", "Lat Pulldown"],
        }
    ]

    first = await chat_service_with_db._recommend_existing_routines(
        query="recommend a beginner full body routine"
    )
    second = await chat_service_with_db._recommend_existing_routines(
        query="recommend a beginner full body routine"
    )

    assert "GROUNDED ROUTINE RECOMMENDATION READY" in first
    assert "ROUTINES ALREADY RECOMMENDED" in second
    assert len(chat_service_with_db._pending_chat_events) == 1
    mock_get_summaries.assert_awaited_once()


@pytest.mark.asyncio
@patch("src.chat.service.get_visible_routines_summary")
async def test_recommend_existing_routines_returns_no_event_for_low_confidence(
    mock_get_summaries, chat_service_with_db
):
    mock_get_summaries.return_value = [
        {
            "id": 42,
            "name": "Advanced Arms",
            "description": "Arm isolation work.",
            "visibility": "public",
            "is_readonly": True,
            "author": "Personal Bestie",
            "category": "Advanced",
            "times_used": 1,
            "exercise_count": 5,
            "set_count": 15,
            "exercise_names_preview": ["Curl"],
        }
    ]

    result = await chat_service_with_db._recommend_existing_routines(
        query="beginner full body routine"
    )

    assert "NO STRONG ROUTINE MATCH FOUND" in result
    assert chat_service_with_db._pending_chat_events == []


def test_rank_recommendations_keeps_precise_score_for_gating():
    ranked = rank_recommendations(
        [
            {
                "id": 42,
                "name": "Beginner Full Body",
                "description": None,
                "visibility": "public",
                "is_readonly": False,
                "times_used": 0,
                "exercise_names_preview": [],
            }
        ],
        RecommendationFilters(query="beginner full body"),
        preview_key="exercise_names_preview",
        limit=3,
    )

    assert ranked[0].score == pytest.approx(12.5 / 16)
    assert ranked[0].score > 0.78


@pytest.mark.asyncio
@patch("src.chat.service._RECOMMENDATION_PAGE_SIZE", 2)
@pytest.mark.parametrize(
    ("fetcher", "method"),
    [
        ("get_visible_routines_summary", "_recommend_existing_routines"),
        ("get_visible_programs_summary", "_recommend_existing_routine_programs"),
    ],
)
@pytest.mark.parametrize("library_size", [4, 5])
async def test_recommendations_rank_matches_beyond_the_first_page(
    fetcher, method, library_size, chat_service_with_db
):
    library = [
        {
            "id": item_id,
            # Page 1 already has enough weak matches to fill the limit.
            "name": "Leg Day",
            "description": None,
            "visibility": "public",
            "is_readonly": False,
            "times_used": 0,
        }
        for item_id in range(1, library_size + 1)
    ]
    library[-1] = {
        **library[-1],
        "name": "Beginner Leg Strength",
        "category": "Beginner",
    }

    async def fetch_page(_session, user_id, *, offset, limit):
        assert user_id is None
        return library[offset : offset + limit]

    with patch(f"src.chat.service.{fetcher}", side_effect=fetch_page) as fetch:
        result = await getattr(chat_service_with_db, method)(
            query="beginner leg strength", limit=1
        )

    assert "Found a strong existing" in result
    assert f"id={library_size}," in result
    assert fetch.await_count == 3


def _rank_routine(name, query, days_per_week=None, **overrides):
    ranked = rank_recommendations(
        [
            {
                "id": 7,
                "name": name,
                "description": None,
                "visibility": "public",
                "is_readonly": False,
                "times_used": 0,
                "exercise_names_preview": [],
                **overrides,
            }
        ],
        RecommendationFilters(query=query, days_per_week=days_per_week),
        preview_key="exercise_names_preview",
        limit=3,
    )
    return ranked[0].score if ranked else None


@pytest.mark.parametrize(
    ("query", "excluded"),
    [
        ("strength routine with no barbell", {"barbell"}),
        ("strength, I don't have access to a barbell", {"barbell"}),
        ("strength, I don’t want to use barbells", {"barbell"}),
        ("barbell-free strength", {"barbell"}),
        ("strength without barbells or machines", {"barbell", "machine"}),
        ("no barbell, machine, or cable", {"barbell", "machine", "cable"}),
        ("no barbell/machine", {"barbell", "machine"}),
        ("no barbell, dumbbells only", {"barbell"}),
        ("no barbell and dumbbells only", {"barbell"}),
        ("strength with no pull-up bar", {"pull-up bar"}),
        ("not only barbell strength", set()),
        ("barbell strength", set()),
        ("barbell free weights", set()),
        ("home strength", set()),
    ],
)
def test_excluded_equipment(query, excluded):
    assert excluded_equipment(RecommendationFilters(query=query)) == excluded
    assert (
        excluded_equipment(RecommendationFilters(query="strength", constraints=query))
        == excluded
    )


def test_rank_recommendations_rejects_excluded_equipment():
    query = "strength routine with no barbell"
    popular = {"is_readonly": True, "times_used": 20}

    assert _rank_routine("Barbell Strength", "barbell strength", **popular)
    assert _rank_routine("Barbell Strength", query, **popular) is None
    assert _rank_routine("Strength", query, equipment=["Barbell"], **popular) is None
    assert _rank_routine("Strength", query, equipment=["Dumbbell"], **popular)
    assert _rank_routine("Strength", query, description="No barbell needed.", **popular)
    # Excluded terms earn no points: both queries score the same.
    assert _rank_routine("Strength", query, **popular) == _rank_routine(
        "Strength", "strength routine", **popular
    )
    assert _rank_routine("Cardio", "no cardio", **popular) is None


def _rank_program(query, weekly_frequency, days_per_week=3, **filters):
    ranked = rank_recommendations(
        [
            {
                "id": 7,
                "name": "Foundation",
                "visibility": "public",
                "is_readonly": True,
                "times_used": 20,
                "weekly_frequency": weekly_frequency,
            }
        ],
        RecommendationFilters(query=query, days_per_week=days_per_week, **filters),
        preview_key="day_labels_preview",
        limit=3,
        is_program=True,
    )
    return ranked[0].score if ranked else None


def test_rank_recommendations_qualifies_exact_schedule_only_matches():
    for query in (
        "Recommend a program for 3 days per week",
        "a three day split",
        "3x weekly please",
    ):
        assert _rank_program(query, 3) == 0.45
        assert _rank_program(query, 4) is None
        assert _rank_program(query, None) is None
    query = "Recommend a program for 3 days per week"
    # Any other criterion must still match on its own.
    assert _rank_program(f"{query} for swimmers", 3) is None
    assert _rank_program(f"{query} for 8 weeks", 3) is None
    assert _rank_program(f"{query}, no barbell", 3) is None
    assert _rank_program(f'{query} like "Workout"', 3) is None
    assert _rank_program(query, 3, goal="swimming") is None
    assert _rank_program(query, 3, constraints="bad knee") is None


@pytest.mark.parametrize("name", ["Workout A", "Workout"])
def test_rank_recommendations_matches_quoted_filler_names(name):
    for query in (f'recommend "{name}"', f"recommend “{name}”"):
        assert _rank_routine(name, query) == pytest.approx(8.5 / 16)
    assert _rank_routine(name, f"recommend {name}") is None
    assert _rank_routine(name, 'recommend "Workout B"') is None
    assert _rank_routine("", 'recommend "!"') is None


def test_rank_recommendations_ignores_filler_words_in_name_matches():
    assert (
        _rank_routine("My Routine for the Day", "recommend a routine for the day")
        is None
    )
    # Popular and described, so a match on the injected "day" alone would clear 0.45.
    assert (
        _rank_routine(
            "Chest Day",
            "mobility",
            days_per_week=3,
            description="A chest day.",
            is_readonly=True,
            times_used=20,
        )
        is None
    )
    assert (
        _rank_routine(
            "Day 3", "mobility", days_per_week=3, is_readonly=True, times_used=20
        )
        is None
    )


@pytest.mark.parametrize(
    ("name", "query", "days_per_week", "raw_score"),
    [
        ("Leg Day", "leg", None, 8.5),
        ("Leg Day", "leg", 3, 8.5),
        ("Leg Day", "leg day", None, 10.5),
        ("Leg Day 1", "leg", None, 8.5),
    ],
)
def test_rank_recommendations_keeps_short_name_matches(
    name, query, days_per_week, raw_score
):
    assert _rank_routine(name, query, days_per_week) == pytest.approx(raw_score / 16)


@pytest.mark.asyncio
@patch("src.chat.service.get_visible_programs_summary")
async def test_recommend_existing_routine_programs_emits_grounded_event(
    mock_get_summaries, chat_service_with_db
):
    mock_get_summaries.return_value = [
        {
            "id": 12,
            "name": "Upper Lower 4 Day",
            "description": "Four day upper lower hypertrophy split.",
            "visibility": "public",
            "is_readonly": True,
            "author": "Personal Bestie",
            "category": "Hypertrophy",
            "source_label": "Library",
            "times_used": 9,
            "day_count": 4,
            "weekly_frequency": 4,
            "routine_count": 4,
            "day_labels_preview": ["Upper 1", "Lower 1", "Upper 2", "Lower 2"],
        }
    ]

    result = await chat_service_with_db._recommend_existing_routine_programs(
        query="do you have a 4 day upper lower split",
        days_per_week=4,
    )

    assert "GROUNDED ROUTINE PROGRAM RECOMMENDATION READY" in result
    event = chat_service_with_db._pending_chat_events[0].model_dump(mode="json")
    assert event["type"] == "routine_program_recommended"
    assert event["recommendations"][0]["id"] == 12
    assert event["recommendations"][0]["day_count"] == 4
    assert "program preview match" in event["recommendations"][0]["reason"].lower()


@pytest.mark.asyncio
@patch("src.chat.service.get_visible_programs_summary")
async def test_recommend_existing_routine_programs_is_idempotent_per_request(
    mock_get_summaries, chat_service_with_db
):
    mock_get_summaries.return_value = [
        {
            "id": 12,
            "name": "Upper Lower 4 Day",
            "description": "Four day upper lower hypertrophy split.",
            "visibility": "public",
            "is_readonly": True,
            "author": "Personal Bestie",
            "category": "Hypertrophy",
            "source_label": "Library",
            "times_used": 9,
            "day_count": 4,
            "weekly_frequency": 4,
            "routine_count": 4,
            "day_labels_preview": ["Upper 1", "Lower 1", "Upper 2", "Lower 2"],
        }
    ]

    first = await chat_service_with_db._recommend_existing_routine_programs(
        query="do you have a 4 day upper lower split",
        days_per_week=4,
    )
    second = await chat_service_with_db._recommend_existing_routine_programs(
        query="do you have a 4 day upper lower split",
        days_per_week=4,
    )

    assert "GROUNDED ROUTINE PROGRAM RECOMMENDATION READY" in first
    assert "ROUTINE PROGRAMS ALREADY RECOMMENDED" in second
    assert len(chat_service_with_db._pending_chat_events) == 1
    mock_get_summaries.assert_awaited_once()


@pytest.mark.asyncio
@patch("src.chat.service.get_similar_exercise_type_matches")
@patch("src.chat.service.get_exercise_type_by_id")
async def test_recommend_exercise_substitutions_reranks_by_context_notes(
    mock_get_exercise_type_by_id,
    mock_get_similar_exercise_type_matches,
    chat_service_with_db,
):
    mock_get_exercise_type_by_id.return_value = SimpleNamespace(
        id=12,
        name="Lat Pulldown",
        equipment="machine",
    )
    mock_get_similar_exercise_type_matches.return_value = (
        [
            {
                "exercise_type": SimpleNamespace(
                    id=21,
                    name="Chest-Supported Row",
                    equipment="machine",
                    description=None,
                    category="strength",
                    exercise_muscles=[],
                ),
                "match_reason": "same_primary_muscle",
            },
            {
                "exercise_type": SimpleNamespace(
                    id=22,
                    name="Seated Cable Row",
                    equipment="cable",
                    description=None,
                    category="strength",
                    exercise_muscles=[],
                ),
                "match_reason": "same_primary_muscle_group",
            },
        ],
        "same_primary_muscle_then_group_by_times_used",
    )

    result = await chat_service_with_db._recommend_exercise_substitutions(
        exercise_type_id=12,
        context_notes="I only have access to cables right now.",
        limit=2,
    )

    assert (
        "Candidates: Seated Cable Row (same_primary_muscle_group), Chest-Supported Row (same_primary_muscle)."
        in result
    )
    assert (
        chat_service_with_db._pending_chat_events[0].substitutions[0].name
        == "Seated Cable Row"
    )


def test_extract_equipment_preferences_handles_apostrophes_in_avoidance():
    preferred, avoided, same_equip = ChatService._extract_equipment_preferences(
        "I don't have cables"
    )
    assert "cable" in avoided

    preferred, avoided, same_equip = ChatService._extract_equipment_preferences(
        "no barbell, but I have a dumbbell"
    )
    assert "barbell" in avoided
    assert "barbell" not in preferred
    assert "dumbbell" in preferred


@pytest.mark.parametrize(
    ("notes", "equipment"),
    [
        ("no barbell", "barbell"),
        ("without a barbell", "barbell"),
        ("avoid an olympic bar", "barbell"),
        ("don't have the pull-up bar", "pull-up bar"),
        ("at home without any resistance bands", "band"),
    ],
)
def test_extract_equipment_preferences_accepts_articles_in_avoidance(notes, equipment):
    preferred, avoided, _same_equip = ChatService._extract_equipment_preferences(notes)

    assert equipment in avoided
    assert equipment not in preferred


@pytest.mark.parametrize(
    "notes",
    [
        "not the same equipment",
        "do not use the same machine",
        "don't use the same setup",
        "avoid the same equipment",
        "without the same machine",
        "no same equipment",
        "can't use the same machine",
        "doesn't have to be the same equipment",
    ],
)
def test_extract_equipment_preferences_negated_same_equipment(notes):
    _preferred, _avoided, same_equip = ChatService._extract_equipment_preferences(notes)
    assert not same_equip


@pytest.mark.parametrize(
    "notes",
    [
        "same equipment",
        "use the same machine",
        "similar equipment",
        "same setup",
        "no barbell, but use the same equipment",
        "don't have dumbbells, but same machine is fine",
    ],
)
def test_extract_equipment_preferences_positive_same_equipment(notes):
    _preferred, _avoided, same_equip = ChatService._extract_equipment_preferences(notes)
    assert same_equip


@pytest.mark.asyncio
@patch("src.workouts.service.WorkoutService.create_workout_from_parsed")
async def test_parse_workout_and_save_exception(mock_create, chat_service_with_db):
    mock_create.side_effect = Exception("DB save failed")
    kwargs = {"name": "Test", "workout_type_id": 1, "exercises": []}
    result = await chat_service_with_db._parse_workout_and_save(**kwargs)
    assert "Failed to save workout: DB save failed" in result


@pytest.mark.asyncio
async def test_generate_response_empty_final_message_has_generation(chat_service_no_db):
    chat_service_no_db.langfuse = MagicMock()
    mock_trace = MagicMock()
    chat_service_no_db.langfuse.start_observation.return_value = mock_trace

    mock_llm = AsyncMock()
    mock_llm.model_name = "test"
    mock_tool_call_response = MagicMock()
    mock_tool_call_response.tool_calls = []
    # Make response_text evaluate to an empty string to trigger `or "(no content)"` in `end()` call
    mock_tool_call_response.message = MagicMock(role="assistant", content="")
    mock_llm.acomplete.return_value = mock_tool_call_response

    with (
        patch("src.chat.service.ChatService._get_llm_client", return_value=mock_llm),
        patch("src.chat.service.settings.GOOGLE_AI_KEY", "test_key", create=True),
    ):
        await chat_service_no_db.generate_response(
            [{"role": "user", "content": "hi"}], save_to_db=False
        )
        generation_kwargs = mock_trace.start_observation.call_args.kwargs
        assert generation_kwargs["as_type"] == "generation"
        assert generation_kwargs["output"] == "(no content)"
        mock_trace.start_observation.return_value.end.assert_called_once()
        mock_trace.end.assert_called_once()


@pytest.mark.asyncio
async def test_chat_service_initialization_with_clients():
    """Test ChatService init initializes properly without db"""
    # Force Langfuse configuration to test initialisation
    with (
        patch("src.chat.service.settings.LANGFUSE_PUBLIC_KEY", "pub_key"),
        patch("src.chat.service.settings.LANGFUSE_SECRET_KEY", "sec_key"),
        patch("src.chat.service.settings.LANGFUSE_HOST", "http://localhost"),
    ):
        service = ChatService(user_id=1)
        assert service.langfuse is not None


@pytest.mark.asyncio
async def test_get_llm_client_lazy_initialization():
    service = ChatService(user_id=1)
    with patch("src.chat.service.settings.GOOGLE_AI_KEY", "some_key"):
        client = service._get_llm_client()
        assert client is not None
        # Verify it caches the instance
        client2 = service._get_llm_client()
        assert client is client2


@pytest.mark.asyncio
@patch("src.chat.service.ChatService._get_llm_client")
async def test_generate_response_records_generation_and_ends_trace(
    mock_get_llm, chat_service_no_db
):
    """Tracing enabled: a root span with one ended generation child is recorded"""
    mock_llm = AsyncMock()
    mock_llm.model_name = "test"
    mock_tool_call_response = MagicMock()
    mock_tool_call_response.tool_calls = []
    mock_tool_call_response.message = MagicMock(role="assistant", content="hi from llm")
    mock_llm.acomplete.return_value = mock_tool_call_response
    mock_get_llm.return_value = mock_llm

    chat_service_no_db.langfuse = MagicMock()
    mock_trace = MagicMock()
    chat_service_no_db.langfuse.start_observation.return_value = mock_trace

    with patch("src.chat.service.settings.GOOGLE_AI_KEY", "test_key", create=True):
        result = await chat_service_no_db.generate_response(
            [{"role": "user", "content": "hi"}], save_to_db=False
        )
        assert result["message"] == "hi from llm"
        root_kwargs = chat_service_no_db.langfuse.start_observation.call_args.kwargs
        assert root_kwargs["name"] == "fitness-chat-conversation"
        assert root_kwargs["as_type"] == "span"
        assert mock_trace.start_observation.call_count == 1
        assert mock_trace.start_observation.call_args.kwargs["output"] == "hi from llm"
        mock_trace.start_observation.return_value.end.assert_called_once()
        mock_trace.end.assert_called_once()


@pytest.mark.asyncio
async def test_parse_workout_and_save_tool_wrapper(chat_service_with_db):
    # We mock out the create_workout_from_parsed function inside the service completely
    with patch(
        "src.workouts.service.WorkoutService.create_workout_from_parsed"
    ) as mock_create:
        # Test 1: Workout is empty/not a proper workout -> exception
        res1 = await chat_service_with_db._parse_workout_and_save()
        assert "Failed to save workout" in res1

        # Test 2: Proper workout creation
        kwargs = {
            "name": "Test generated",
            "workout_type_id": 1,
            "exercises": [
                {
                    "exercise_type_name": "Pushups",
                    "sets": [{"reps": 10, "intensity": 60, "intensity_unit": "lbs"}],
                }
            ],
        }
        mock_create.return_value = SimpleNamespace(
            id=123,
            name="Test generated",
            notes=None,
            start_time=datetime(2026, 4, 1, tzinfo=timezone.utc),
            end_time=None,
        )
        res2 = await chat_service_with_db._parse_workout_and_save(**kwargs)
        assert "WORKOUT SAVED SUCCESSFULLY" in res2
        assert mock_create.called
        assert len(chat_service_with_db._pending_chat_events) == 1


@pytest.mark.asyncio
@patch("src.chat.service.routine_service.create_routine_admin")
@patch("src.chat.service.get_intensity_units")
@patch("src.chat.service.get_exercise_types")
@patch("src.chat.service.get_workout_types")
async def test_create_personalized_routine_success(
    mock_get_workout_types,
    mock_get_exercise_types,
    mock_get_intensity_units,
    mock_create_routine,
    chat_service_with_db,
):
    mock_get_workout_types.return_value = [
        SimpleNamespace(id=4, name="Strength Training")
    ]
    mock_get_exercise_types.return_value = MagicMock(
        data=[SimpleNamespace(id=9, name="Goblet Squat", default_intensity_unit=3)]
    )
    mock_get_intensity_units.return_value = [
        SimpleNamespace(id=3, name="Bodyweight", abbreviation="bw")
    ]
    mock_create_routine.return_value = SimpleNamespace(
        id=42,
        name="Beginner Full Body",
        description="Build muscle. Commercial gym access. 3 day(s) per week",
        workout_type_id=4,
        exercise_templates=[
            SimpleNamespace(set_templates=[SimpleNamespace(), SimpleNamespace()]),
        ],
    )

    result = await chat_service_with_db._create_personalized_routine(
        name="Beginner Full Body",
        goal_summary="Build muscle",
        equipment_notes="Commercial gym access",
        exercises=[
            {
                "exercise_type_name": "Goblet Squat",
                "sets": [
                    {"reps": 10},
                    {"reps": 10},
                ],
            }
        ],
    )

    assert "ROUTINE CREATED SUCCESSFULLY" in result
    assert len(chat_service_with_db._pending_chat_events) == 1
    assert chat_service_with_db._pending_chat_events[0].model_dump(mode="json") == {
        "type": "routine_created",
        "title": "Routine created",
        "cta_label": "View routine",
        "routine": {
            "id": 42,
            "name": "Beginner Full Body",
            "description": "Build muscle. Commercial gym access. 3 day(s) per week",
            "workout_type_id": 4,
            "exercise_count": 1,
            "set_count": 2,
        },
    }
    mock_create_routine.assert_awaited_once()


@pytest.mark.asyncio
@patch("src.chat.service.routine_service.create_routine_admin")
@patch("src.chat.service.get_intensity_units")
@patch("src.chat.service.get_exercise_types")
@patch("src.chat.service.get_workout_types")
async def test_create_personalized_routine_persists_duration_seconds(
    mock_get_workout_types,
    mock_get_exercise_types,
    mock_get_intensity_units,
    mock_create_routine,
    chat_service_with_db,
):
    mock_get_workout_types.return_value = [SimpleNamespace(id=4, name="Strength")]
    mock_get_exercise_types.return_value = MagicMock(
        data=[SimpleNamespace(id=9, name="Sled Push", default_intensity_unit=7)]
    )
    mock_get_intensity_units.return_value = [
        SimpleNamespace(id=7, name="Time Based", abbreviation="time-based")
    ]
    mock_create_routine.return_value = SimpleNamespace(
        id=101,
        name="Conditioning Builder",
        description="desc",
        workout_type_id=4,
        exercise_templates=[SimpleNamespace(set_templates=[SimpleNamespace()])],
    )

    await chat_service_with_db._create_personalized_routine(
        name="Conditioning Builder",
        goal_summary="Build conditioning",
        equipment_notes="Track and sled access",
        exercises=[
            {
                "exercise_type_name": "Sled Push",
                "sets": [{"reps": "5-10 minutes", "intensity_unit": "time-based"}],
            }
        ],
    )

    routine_payload = mock_create_routine.await_args.args[1]
    assert routine_payload.exercise_templates[0].set_templates[0].reps is None
    assert (
        routine_payload.exercise_templates[0].set_templates[0].duration_seconds == 600
    )


@pytest.mark.asyncio
@patch("src.chat.service.routine_service.create_routine_admin")
@patch("src.chat.service.get_intensity_units")
@patch("src.chat.service.get_exercise_types")
@patch("src.chat.service.get_workout_types")
async def test_create_personalized_routine_defaults_duration_for_speed_units(
    mock_get_workout_types,
    mock_get_exercise_types,
    mock_get_intensity_units,
    mock_create_routine,
    chat_service_with_db,
):
    mock_get_workout_types.return_value = [SimpleNamespace(id=4, name="Strength")]
    mock_get_exercise_types.return_value = MagicMock(
        data=[SimpleNamespace(id=9, name="Treadmill Run", default_intensity_unit=8)]
    )
    mock_get_intensity_units.return_value = [
        SimpleNamespace(id=8, name="Kilometers per Hour", abbreviation="km/h")
    ]
    mock_create_routine.return_value = SimpleNamespace(
        id=102,
        name="Conditioning Builder",
        description="desc",
        workout_type_id=4,
        exercise_templates=[SimpleNamespace(set_templates=[SimpleNamespace()])],
    )

    await chat_service_with_db._create_personalized_routine(
        name="Conditioning Builder",
        goal_summary="Build conditioning",
        equipment_notes="Treadmill access",
        exercises=[
            {
                "exercise_type_name": "Treadmill Run",
                "sets": [{"intensity": 12, "intensity_unit": "km/h"}],
            }
        ],
    )

    routine_payload = mock_create_routine.await_args.args[1]
    assert routine_payload.exercise_templates[0].set_templates[0].reps is None
    assert (
        routine_payload.exercise_templates[0].set_templates[0].duration_seconds == 600
    )
    assert routine_payload.exercise_templates[0].set_templates[0].intensity == 12


@pytest.mark.asyncio
@patch("src.chat.service.get_workout_types")
async def test_resolve_workout_type_unknown_workout_type(
    mock_get_workout_types, chat_service_with_db
):
    mock_get_workout_types.return_value = [SimpleNamespace(id=4, name="Strength")]

    with pytest.raises(
        ValueError,
        match="Unknown workout type 'Conditioning'. Available workout types: Strength.",
    ):
        await chat_service_with_db._resolve_workout_type("Conditioning")


@pytest.mark.asyncio
@patch("src.chat.service.get_exercise_types")
@patch("src.chat.service.get_workout_types")
async def test_create_personalized_routine_unknown_exercise_type(
    mock_get_workout_types, mock_get_exercise_types, chat_service_with_db
):
    mock_get_workout_types.return_value = [SimpleNamespace(id=4, name="Strength")]
    mock_get_exercise_types.return_value = MagicMock(data=[])

    result = await chat_service_with_db._create_personalized_routine(
        name="Beginner Full Body",
        goal_summary="Build muscle",
        equipment_notes="Commercial gym access",
        exercises=[
            {
                "exercise_type_name": "Goblet Squat",
                "sets": [{"reps": 10, "intensity_unit": "BW"}],
            }
        ],
    )

    assert (
        result
        == "Failed to create routine: Unknown exercise type 'Goblet Squat'. Please choose a canonical exercise name."
    )


@pytest.mark.asyncio
@patch("src.chat.service.get_intensity_units")
@patch("src.chat.service.get_exercise_types")
@patch("src.chat.service.get_workout_types")
async def test_create_personalized_routine_unknown_intensity_unit(
    mock_get_workout_types,
    mock_get_exercise_types,
    mock_get_intensity_units,
    chat_service_with_db,
):
    mock_get_workout_types.return_value = [SimpleNamespace(id=4, name="Strength")]
    mock_get_exercise_types.return_value = MagicMock(
        data=[SimpleNamespace(id=9, name="Goblet Squat", default_intensity_unit=3)]
    )
    mock_get_intensity_units.return_value = [
        SimpleNamespace(id=3, name="Bodyweight", abbreviation="bw")
    ]

    result = await chat_service_with_db._create_personalized_routine(
        name="Beginner Full Body",
        goal_summary="Build muscle",
        equipment_notes="Commercial gym access",
        exercises=[
            {
                "exercise_type_name": "Goblet Squat",
                "sets": [{"reps": 10, "intensity_unit": "stone"}],
            }
        ],
    )

    assert (
        result
        == "Failed to create routine: Unknown intensity unit 'stone'. Available units: bw."
    )


@pytest.mark.asyncio
@patch("src.chat.service.routine_service.create_routine_admin")
@patch("src.chat.service.get_intensity_units")
@patch("src.chat.service.get_exercise_types")
@patch("src.chat.service.get_workout_types")
async def test_create_personalized_routine_persists_rpe_and_default_intensity_unit(
    mock_get_workout_types,
    mock_get_exercise_types,
    mock_get_intensity_units,
    mock_create_routine,
    chat_service_with_db,
):
    mock_get_workout_types.return_value = [SimpleNamespace(id=4, name="Strength")]
    mock_get_exercise_types.return_value = MagicMock(
        data=[
            SimpleNamespace(
                id=9,
                name="Barbell Bench Press",
                default_intensity_unit=5,
            )
        ]
    )
    mock_get_intensity_units.return_value = [
        SimpleNamespace(id=5, name="Kilograms", abbreviation="kg")
    ]
    mock_create_routine.return_value = SimpleNamespace(
        id=103,
        name="Bench Builder",
        description="desc",
        workout_type_id=4,
        exercise_templates=[SimpleNamespace(set_templates=[SimpleNamespace()])],
    )

    await chat_service_with_db._create_personalized_routine(
        name="Bench Builder",
        goal_summary="Build bench strength",
        equipment_notes="Full gym access",
        exercises=[
            {
                "exercise_type_name": "Barbell Bench Press",
                "sets": [{"reps": 5, "rpe": "RPE 7-8"}],
            }
        ],
    )

    routine_payload = mock_create_routine.await_args.args[1]
    set_template = routine_payload.exercise_templates[0].set_templates[0]
    assert set_template.rpe == 8
    assert set_template.intensity_unit_id == 5


@pytest.mark.asyncio
@patch("src.chat.service.get_exercise_types")
@patch("src.chat.service.get_workout_types")
async def test_create_personalized_routine_requires_unit_when_exercise_has_no_default(
    mock_get_workout_types,
    mock_get_exercise_types,
    chat_service_with_db,
):
    mock_get_workout_types.return_value = [SimpleNamespace(id=4, name="Strength")]
    mock_get_exercise_types.return_value = MagicMock(
        data=[
            SimpleNamespace(
                id=9, name="Barbell Bench Press", default_intensity_unit=None
            )
        ]
    )

    result = await chat_service_with_db._create_personalized_routine(
        name="Bench Builder",
        goal_summary="Build bench strength",
        equipment_notes="Full gym access",
        exercises=[
            {
                "exercise_type_name": "Barbell Bench Press",
                "sets": [{"reps": 5, "rpe": 8}],
            }
        ],
    )

    assert result == (
        "Failed to create routine: Exercise type 'Barbell Bench Press' does not have "
        "a default intensity unit. Provide an intensity_unit."
    )


def test_personalized_routine_set_args_normalizes_rep_range_text():
    parsed = PersonalizedRoutineSetArgs.model_validate(
        {"reps": "6-8 or AMRAP", "intensity_unit": "bw"}
    )

    assert parsed.reps == 8
    assert parsed.duration_seconds is None


def test_personalized_routine_set_args_converts_time_text_to_duration_seconds():
    parsed = PersonalizedRoutineSetArgs.model_validate(
        {"reps": "5-10 minutes", "intensity_unit": "time-based"}
    )

    assert parsed.reps is None
    assert parsed.duration_seconds == 600


def test_personalized_routine_set_args_normalizes_intensity_range_text():
    parsed = PersonalizedRoutineSetArgs.model_validate(
        {"intensity": "75-80", "reps": 6, "intensity_unit": "kg"}
    )

    assert parsed.intensity == 80


def test_personalized_routine_set_args_normalizes_rpe_range_text():
    parsed = PersonalizedRoutineSetArgs.model_validate({"rpe": "RPE 7-8", "reps": 6})

    assert parsed.rpe == 8


def test_personalized_routine_set_args_normalizes_rir_range_text():
    parsed = PersonalizedRoutineSetArgs.model_validate({"rir": "RIR 2-3", "reps": 6})

    assert parsed.rir == 3


def test_personalized_routine_set_args_normalizes_empty_intensity_unit_to_none():
    parsed = PersonalizedRoutineSetArgs.model_validate(
        {"reps": 6, "intensity_unit": ""}
    )

    assert parsed.intensity_unit is None


@pytest.mark.asyncio
@patch("src.chat.service.get_workout_types")
async def test_resolve_workout_type_prefers_raw_exact_match_over_normalized_match(
    mock_get_workout_types, chat_service_with_db
):
    mock_get_workout_types.return_value = [
        SimpleNamespace(id=4, name="Strength"),
        SimpleNamespace(id=5, name="Strength Training"),
    ]

    workout_type = await chat_service_with_db._resolve_workout_type("Strength")

    assert workout_type.id == 4


@pytest.mark.asyncio
@patch("src.chat.service.get_workout_types")
async def test_resolve_or_default_workout_type_prefers_strength_training_default(
    mock_get_workout_types, chat_service_with_db
):
    mock_get_workout_types.return_value = [
        SimpleNamespace(id=2, name="Mobility"),
        SimpleNamespace(id=4, name="Strength Training"),
        SimpleNamespace(id=5, name="Strength"),
    ]

    workout_type = await chat_service_with_db._resolve_or_default_workout_type(None)

    assert workout_type.id == 4


@pytest.mark.asyncio
async def test_get_workout_summary_by_date_intensity_display_paths(chat_service_no_db):
    # Unit tests specifically for the logic handling missing intensity vs missing abbreviation in summaries
    mock_workout = MagicMock()
    mock_workout.name = "Test"
    mock_workout.start_time = MagicMock()
    mock_workout.start_time.strftime.return_value = "2024-01-01"

    # Set up exercise with various set combos:
    mock_exercise = MagicMock()
    mock_exercise.exercise_type.name = "Test Exercise"

    set1 = MagicMock(id=1, reps=10, intensity=50, intensity_unit=None)

    class FakeUnitNoAbbrev:
        pass

    set2 = MagicMock(id=2, reps=12, intensity=60, intensity_unit=FakeUnitNoAbbrev())

    mock_exercise.exercise_sets = [set1, set2]

    with (
        patch("src.chat.service.get_workout_by_date", return_value=mock_workout),
        patch(
            "src.chat.service.get_exercises_for_workout", return_value=[mock_exercise]
        ),
    ):
        chat_service_no_db.session = (
            AsyncMock()
        )  # Required to not trip the no session check
        res = await chat_service_no_db._get_workout_summary_by_date("2024-01-01")
        assert "at 50" in res
        assert "at 60" in res


@pytest.mark.asyncio
async def test_get_last_workout_summary_intensity_display_paths(chat_service_no_db):
    mock_workout = MagicMock()
    mock_workout.name = "Test"
    mock_workout.start_time = MagicMock()
    mock_workout.start_time.strftime.return_value = "2024-01-01"

    mock_exercise = MagicMock()
    mock_exercise.exercise_type.name = "Test Exercise"

    set1 = MagicMock(id=1, reps=10, intensity=50, intensity_unit=None)

    class FakeUnitNoAbbrev:
        pass

    set2 = MagicMock(id=2, reps=12, intensity=60, intensity_unit=FakeUnitNoAbbrev())
    mock_exercise.exercise_sets = [set1, set2]

    # Required for last workout fetching
    chat_service_no_db.session = AsyncMock()
    with (
        patch(
            "src.chat.service.get_latest_workout_for_user", return_value=mock_workout
        ),
        patch(
            "src.chat.service.get_exercises_for_workout", return_value=[mock_exercise]
        ),
    ):
        res = await chat_service_no_db._get_last_workout_summary()
        assert "at 50" in res
        assert "at 60" in res
