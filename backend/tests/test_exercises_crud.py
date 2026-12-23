import random
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from src.core.errors import DomainValidationError
from src.exercise_sets.models import ExerciseSet
from src.exercises import crud
from src.exercises.intensity_units import normalize_intensity_for_storage
from src.exercises.models import (
    Exercise,
    ExerciseMuscle,
    ExerciseType,
    IntensityUnit,
    Muscle,
    MuscleGroup,
)
from src.exercises.schemas import ExerciseCreate, ExerciseTypeCreate, ExerciseTypeUpdate
from src.users.models import User
from src.workouts.models import Workout, WorkoutType


pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _seed_user(db_session, email: str) -> User:
    user = User(
        email=email,
        hashed_password="x",
        is_active=True,
        is_superuser=False,
        is_verified=True,
    )
    db_session.add(user)
    await db_session.flush()
    return user


async def _seed_workout_type(db_session, name: str) -> WorkoutType:
    workout_type = WorkoutType(name=name, description=f"{name} description")
    db_session.add(workout_type)
    await db_session.flush()
    return workout_type


async def _seed_workout(
    db_session,
    owner_id: int,
    workout_type_id: int,
    name: str = "Workout",
    start_time: datetime | None = None,
) -> Workout:
    workout = Workout(
        name=name,
        start_time=start_time or datetime.now(timezone.utc),
        owner_id=owner_id,
        workout_type_id=workout_type_id,
    )
    db_session.add(workout)
    await db_session.flush()
    return workout


async def _seed_intensity_unit(
    db_session, name: str = "Kilograms", abbreviation: str = "kg"
) -> IntensityUnit:
    unit = IntensityUnit(name=name, abbreviation=abbreviation)
    db_session.add(unit)
    await db_session.flush()
    return unit


async def _seed_exercise_type(
    db_session,
    name: str,
    *,
    description: str = "Exercise",
    default_intensity_unit: int | None = None,
    times_used: int = 0,
    owner_id: int | None = None,
    status: ExerciseType.ExerciseTypeStatus = ExerciseType.ExerciseTypeStatus.released,
    released_at: datetime | None = None,
) -> ExerciseType:
    exercise_type = ExerciseType(
        name=name,
        description=description,
        default_intensity_unit=default_intensity_unit,
        times_used=times_used,
        owner_id=owner_id,
        status=status,
        released_at=released_at,
    )
    db_session.add(exercise_type)
    await db_session.flush()
    return exercise_type


async def _seed_exercise(
    db_session,
    *,
    workout_id: int,
    exercise_type_id: int,
    created_at: datetime,
    notes: str = "notes",
    deleted_at: datetime | None = None,
) -> Exercise:
    exercise = Exercise(
        workout_id=workout_id,
        exercise_type_id=exercise_type_id,
        notes=notes,
        timestamp=created_at,
        created_at=created_at,
        updated_at=created_at,
        deleted_at=deleted_at,
    )
    db_session.add(exercise)
    await db_session.flush()
    return exercise


async def _seed_exercise_set(
    db_session,
    *,
    exercise_id: int,
    intensity_unit_id: int,
    intensity,
    reps: int | None,
    created_at: datetime | None = None,
    deleted_at: datetime | None = None,
    notes: str | None = None,
) -> ExerciseSet:
    timestamp = created_at or datetime.now(timezone.utc)
    intensity_unit = await db_session.get(IntensityUnit, intensity_unit_id)
    canonical_intensity, canonical_unit_key = normalize_intensity_for_storage(
        intensity,
        intensity_unit,
    )
    canonical_intensity_unit_id = intensity_unit_id
    if canonical_unit_key is not None:
        canonical_intensity_unit_id = (
            (
                await db_session.execute(
                    select(IntensityUnit).where(
                        func.lower(IntensityUnit.abbreviation) == canonical_unit_key
                    )
                )
            )
            .scalar_one()
            .id
        )
    result = await db_session.execute(
        select(func.coalesce(func.max(ExerciseSet.position), -1)).where(
            ExerciseSet.exercise_id == exercise_id
        )
    )
    next_position = result.scalar_one() + 1
    exercise_set = ExerciseSet(
        exercise_id=exercise_id,
        intensity_unit_id=intensity_unit_id,
        intensity=intensity,
        canonical_intensity=canonical_intensity,
        canonical_intensity_unit_id=canonical_intensity_unit_id,
        reps=reps,
        position=next_position,
        notes=notes,
        created_at=timestamp,
        updated_at=timestamp,
        deleted_at=deleted_at,
    )
    db_session.add(exercise_set)
    await db_session.flush()
    await db_session.flush()
    return exercise_set


async def _seed_muscle_group(db_session, name: str) -> MuscleGroup:
    muscle_group = MuscleGroup(name=name)
    db_session.add(muscle_group)
    await db_session.flush()
    return muscle_group


async def _seed_muscle(db_session, name: str, muscle_group_id: int) -> Muscle:
    muscle = Muscle(name=name, muscle_group_id=muscle_group_id)
    db_session.add(muscle)
    await db_session.flush()
    return muscle


async def test_get_muscle_groups_orders_alphabetically(db_session):
    await _seed_muscle_group(db_session, "Legs Crud")
    await _seed_muscle_group(db_session, "Arms Crud")
    await db_session.commit()

    result = await crud.get_muscle_groups(db_session)

    assert [group.name for group in result] == ["Arms Crud", "Legs Crud"]


async def test_get_muscles_orders_by_group_then_name(db_session):
    back = await _seed_muscle_group(db_session, "Back Crud")
    chest = await _seed_muscle_group(db_session, "Chest Crud")
    await _seed_muscle(db_session, "Row", back.id)
    await _seed_muscle(db_session, "Cable Fly", chest.id)
    await _seed_muscle(db_session, "Bench", chest.id)
    await db_session.commit()

    result = await crud.get_muscles(db_session)

    assert [(muscle.muscle_group.name, muscle.name) for muscle in result] == [
        ("Back Crud", "Row"),
        ("Chest Crud", "Bench"),
        ("Chest Crud", "Cable Fly"),
    ]


async def test_get_similar_exercise_types_prefers_same_primary_muscle_then_group(
    db_session,
):
    back = await _seed_muscle_group(db_session, "Back Similar")
    lats = await _seed_muscle(db_session, "Lats Similar", back.id)
    rhomboids = await _seed_muscle(db_session, "Rhomboids Similar", back.id)
    rear_delts = await _seed_muscle(db_session, "Rear Delts Similar", back.id)

    current = await _seed_exercise_type(
        db_session,
        "Current Row Similar",
        times_used=40,
    )
    top_primary = await _seed_exercise_type(
        db_session,
        "Chest Supported Row Similar",
        times_used=200,
    )
    second_primary = await _seed_exercise_type(
        db_session,
        "Neutral Grip Pulldown Similar",
        times_used=150,
    )
    backfill = await _seed_exercise_type(
        db_session,
        "Face Pull Similar",
        times_used=175,
    )
    hidden_candidate = await _seed_exercise_type(
        db_session,
        "Owner Draft Similar",
        times_used=500,
        status=ExerciseType.ExerciseTypeStatus.candidate,
    )
    other_group = await _seed_exercise_type(
        db_session,
        "Leg Press Similar",
        times_used=999,
    )

    db_session.add_all(
        [
            ExerciseMuscle(
                exercise_type_id=current.id,
                muscle_id=lats.id,
                is_primary=True,
            ),
            ExerciseMuscle(
                exercise_type_id=top_primary.id,
                muscle_id=lats.id,
                is_primary=True,
            ),
            ExerciseMuscle(
                exercise_type_id=second_primary.id,
                muscle_id=lats.id,
                is_primary=True,
            ),
            ExerciseMuscle(
                exercise_type_id=backfill.id,
                muscle_id=rhomboids.id,
                is_primary=True,
            ),
            ExerciseMuscle(
                exercise_type_id=hidden_candidate.id,
                muscle_id=lats.id,
                is_primary=True,
            ),
            ExerciseMuscle(
                exercise_type_id=other_group.id,
                muscle_id=rear_delts.id,
                is_primary=False,
            ),
        ]
    )
    await db_session.commit()
    current = await crud.get_exercise_type_by_id(db_session, current.id, is_admin=True)

    suggestions, strategy = await crud.get_similar_exercise_types(
        db_session,
        current,
        limit=3,
    )

    assert strategy == "same_primary_muscle_then_group_by_times_used"
    assert [item["exercise_type"].name for item in suggestions] == [
        "Chest Supported Row Similar",
        "Neutral Grip Pulldown Similar",
        "Face Pull Similar",
    ]
    assert [item["match_reason"] for item in suggestions] == [
        "same_primary_muscle",
        "same_primary_muscle",
        "same_primary_muscle_group",
    ]


async def test_get_similar_exercise_types_returns_no_primary_strategy_when_missing_primary(
    db_session,
):
    chest = await _seed_muscle_group(db_session, "Chest Similar No Primary")
    pecs = await _seed_muscle(db_session, "Pecs Similar No Primary", chest.id)
    current = await _seed_exercise_type(db_session, "Current Press No Primary")
    candidate = await _seed_exercise_type(
        db_session,
        "Bench Press No Primary",
        times_used=250,
    )
    db_session.add_all(
        [
            ExerciseMuscle(
                exercise_type_id=current.id,
                muscle_id=pecs.id,
                is_primary=False,
            ),
            ExerciseMuscle(
                exercise_type_id=candidate.id,
                muscle_id=pecs.id,
                is_primary=True,
            ),
        ]
    )
    await db_session.commit()
    current = await crud.get_exercise_type_by_id(db_session, current.id, is_admin=True)

    suggestions, strategy = await crud.get_similar_exercise_types(
        db_session,
        current,
        limit=3,
    )

    assert suggestions == []
    assert strategy == "no_primary_muscle"


async def test_get_exercise_queries_filter_deleted_exercises_and_sets(db_session):
    owner = await _seed_user(db_session, "exercise-queries@example.com")
    workout_type = await _seed_workout_type(db_session, "Strength")
    workout = await _seed_workout(db_session, owner.id, workout_type.id)
    unit = await _seed_intensity_unit(db_session)
    exercise_type = await _seed_exercise_type(db_session, "Bench Press Query Test")
    deleted_at = datetime(2026, 1, 3, tzinfo=timezone.utc)

    first = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        notes="first",
    )
    deleted = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        notes="deleted",
        deleted_at=deleted_at,
    )
    third = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 1, 4, tzinfo=timezone.utc),
        notes="third",
    )

    older_kept_set = await _seed_exercise_set(
        db_session,
        exercise_id=first.id,
        intensity_unit_id=unit.id,
        intensity=95,
        reps=8,
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
    )
    newer_kept_set = await _seed_exercise_set(
        db_session,
        exercise_id=first.id,
        intensity_unit_id=unit.id,
        intensity=100,
        reps=5,
        created_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=first.id,
        intensity_unit_id=unit.id,
        intensity=120,
        reps=1,
        created_at=datetime(2026, 1, 3, tzinfo=timezone.utc),
        deleted_at=deleted_at,
    )
    await db_session.commit()

    found = await crud.get_exercise_by_id(db_session, first.id)
    assert found is not None
    assert found.id == first.id
    assert [exercise_set.id for exercise_set in found.exercise_sets] == [
        older_kept_set.id,
        newer_kept_set.id,
    ]
    assert await crud.get_exercise_by_id(db_session, deleted.id) is None

    exercises = await crud.get_exercises_for_workout(db_session, workout.id)
    assert [exercise.id for exercise in exercises] == [first.id, third.id]
    assert [exercise_set.id for exercise_set in exercises[0].exercise_sets] == [
        older_kept_set.id,
        newer_kept_set.id,
    ]


async def test_create_exercise_increments_times_used_and_loads_relationships(
    db_session,
):
    owner = await _seed_user(db_session, "exercise-create@example.com")
    workout_type = await _seed_workout_type(db_session, "Hypertrophy")
    workout = await _seed_workout(db_session, owner.id, workout_type.id)
    exercise_type = await _seed_exercise_type(
        db_session, "Incline Press Create Test", times_used=2
    )
    await db_session.commit()

    created = await crud.create_exercise(
        db_session,
        ExerciseCreate(
            timestamp=datetime(2026, 2, 1, 9, 30),
            notes="top set",
            exercise_type_id=exercise_type.id,
            workout_id=workout.id,
        ),
    )

    assert created.id is not None
    assert created.exercise_type.id == exercise_type.id
    assert created.workout_id == workout.id
    assert created.timestamp.tzinfo == timezone.utc

    refreshed_type = await crud.get_exercise_type_by_id(db_session, exercise_type.id)
    assert refreshed_type is not None
    assert refreshed_type.times_used == 3


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        (
            {"exercise_type_id": 999999, "workout_id": lambda ctx: ctx["workout_id"]},
            "exercise_type_id",
        ),
        (
            {
                "exercise_type_id": lambda ctx: ctx["exercise_type_id"],
                "workout_id": 999999,
            },
            "workout_id",
        ),
    ],
)
async def test_create_exercise_maps_invalid_foreign_keys(db_session, payload, field):
    owner = await _seed_user(db_session, f"{field}@example.com")
    workout_type = await _seed_workout_type(db_session, f"{field}-type")
    workout = await _seed_workout(db_session, owner.id, workout_type.id)
    exercise_type = await _seed_exercise_type(db_session, f"{field}-exercise")
    await db_session.commit()

    resolved = {
        key: value({"exercise_type_id": exercise_type.id, "workout_id": workout.id})
        if callable(value)
        else value
        for key, value in payload.items()
    }

    with pytest.raises(DomainValidationError) as exc_info:
        await crud.create_exercise(
            db_session,
            ExerciseCreate(
                notes="should fail",
                timestamp=datetime(2026, 2, 2, tzinfo=timezone.utc),
                exercise_type_id=resolved["exercise_type_id"],
                workout_id=resolved["workout_id"],
            ),
        )

    assert exc_info.value.field == field


async def test_get_exercise_types_orders_paginates_and_matches_names(db_session):
    suffix = "order-search"
    await _seed_exercise_type(
        db_session, f"Zercher Squat {suffix}", times_used=1, description="legs"
    )
    await _seed_exercise_type(
        db_session, f"Bench Press {suffix}", times_used=5, description="push"
    )
    await _seed_exercise_type(
        db_session, f"Arnold Press {suffix}", times_used=5, description="shoulders"
    )
    await db_session.commit()

    usage_page = await crud.get_exercise_types(
        db_session, order_by="usage", offset=0, limit=2
    )
    assert [exercise_type.name for exercise_type in usage_page.data] == [
        f"Arnold Press {suffix}",
        f"Bench Press {suffix}",
    ]
    assert usage_page.next_cursor == 2

    name_page = await crud.get_exercise_types(db_session, order_by="name", limit=10)
    assert [exercise_type.name for exercise_type in name_page.data[:3]] == [
        f"Arnold Press {suffix}",
        f"Bench Press {suffix}",
        f"Zercher Squat {suffix}",
    ]

    fallback_order_page = await crud.get_exercise_types(
        db_session, order_by="unexpected", limit=10
    )
    assert [exercise_type.name for exercise_type in fallback_order_page.data[:2]] == [
        f"Arnold Press {suffix}",
        f"Bench Press {suffix}",
    ]

    exact = await crud.get_exercise_types(
        db_session, name=f"bench press {suffix}", offset=0, limit=10
    )
    assert [exercise_type.name for exercise_type in exact.data] == [
        f"Bench Press {suffix}"
    ]
    assert exact.next_cursor is None

    db_session.add(ExerciseType(name="   ", description="skip me"))
    await db_session.commit()

    fuzzy = await crud.get_exercise_types(
        db_session, name=f"Bench Pres {suffix}", offset=0, limit=10
    )
    assert fuzzy.data
    assert fuzzy.data[0].name == f"Bench Press {suffix}"

    no_match = await crud.get_exercise_types(
        db_session, name="completely unrelated phrase", offset=0, limit=10
    )
    assert no_match.data == []
    assert no_match.next_cursor is None


async def test_get_exercise_types_filters_by_muscle_group_before_pagination(
    db_session,
):
    upper = await _seed_muscle_group(db_session, "Upper Body Filter")
    lower = await _seed_muscle_group(db_session, "Lower Body Filter")
    biceps = await _seed_muscle(db_session, "Biceps Filter", upper.id)
    quads = await _seed_muscle(db_session, "Quads Filter", lower.id)
    curl = await _seed_exercise_type(
        db_session, "Filter Biceps Curl", times_used=10, description="arms"
    )
    row = await _seed_exercise_type(
        db_session, "Filter Bent Row", times_used=8, description="back"
    )
    squat = await _seed_exercise_type(
        db_session, "Filter Back Squat", times_used=12, description="legs"
    )
    db_session.add_all(
        [
            ExerciseMuscle(exercise_type_id=curl.id, muscle_id=biceps.id),
            ExerciseMuscle(exercise_type_id=row.id, muscle_id=biceps.id),
            ExerciseMuscle(exercise_type_id=squat.id, muscle_id=quads.id),
        ]
    )
    await db_session.commit()

    result = await crud.get_exercise_types(
        db_session, muscle_group_id=upper.id, order_by="usage", limit=10
    )

    assert [item.id for item in result.data] == [curl.id, row.id]
    assert [item.name for item in result.data] == [
        "Filter Biceps Curl",
        "Filter Bent Row",
    ]
    assert result.next_cursor is None


async def test_get_exercise_types_applies_name_search_within_muscle_group_filter(
    db_session,
    monkeypatch,
):
    arms = await _seed_muscle_group(db_session, "Arms Search Filter")
    legs = await _seed_muscle_group(db_session, "Legs Search Filter")
    biceps = await _seed_muscle(db_session, "Biceps Search Filter", arms.id)
    quads = await _seed_muscle(db_session, "Quads Search Filter", legs.id)
    arms_type = await _seed_exercise_type(
        db_session, "Search Filter Curl", description="arms"
    )
    legs_type = await _seed_exercise_type(
        db_session, "Search Filter Squat", description="legs"
    )
    db_session.add_all(
        [
            ExerciseMuscle(exercise_type_id=arms_type.id, muscle_id=biceps.id),
            ExerciseMuscle(exercise_type_id=legs_type.id, muscle_id=quads.id),
        ]
    )
    await db_session.commit()

    monkeypatch.setattr(crud.process, "extractBests", lambda *args, **kwargs: [])
    monkeypatch.setattr(crud.process, "extractOne", lambda *args, **kwargs: None)

    no_match = await crud.get_exercise_types(
        db_session,
        name="search filter squat",
        muscle_group_id=arms.id,
        limit=10,
    )
    assert no_match.data == []

    exact = await crud.get_exercise_types(
        db_session,
        name="search filter curl",
        muscle_group_id=arms.id,
        limit=10,
    )
    assert [item.id for item in exact.data] == [arms_type.id]


async def test_get_exercise_types_returns_no_results_when_extract_bests_finds_none(
    db_session, monkeypatch
):
    await _seed_exercise_type(db_session, "Fallback Lift", description="fallback")
    await db_session.commit()

    monkeypatch.setattr(crud.process, "extractBests", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        crud.process,
        "extractOne",
        lambda *args, **kwargs: pytest.fail("extractOne fallback should not be called"),
    )

    result = await crud.get_exercise_types(db_session, name="fallbak lift", limit=10)
    assert result.data == []
    assert result.next_cursor is None


async def test_get_exercise_types_preserves_fuzzy_order_after_hydration(
    db_session, monkeypatch
):
    first = await _seed_exercise_type(db_session, "First Ranked Lift")
    second = await _seed_exercise_type(db_session, "Second Ranked Lift")
    await db_session.commit()

    monkeypatch.setattr(
        crud.process,
        "extractBests",
        lambda *args, **kwargs: [
            ("Second Ranked Lift", 95),
            ("First Ranked Lift", 90),
        ],
    )

    result = await crud.get_exercise_types(db_session, name="ranked", limit=10)

    assert [item.id for item in result.data] == [second.id, first.id]
    assert [item.name for item in result.data] == [
        "Second Ranked Lift",
        "First Ranked Lift",
    ]
    assert result.next_cursor is None


async def test_get_exercise_types_exact_match_prefers_released_before_owned_draft(
    db_session,
):
    owner = await _seed_user(db_session, "exact-precedence@example.com")
    released = await _seed_exercise_type(
        db_session,
        "Bench Press",
        released_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    owner_candidate = await _seed_exercise_type(
        db_session,
        "Bench Press",
        owner_id=owner.id,
        status=ExerciseType.ExerciseTypeStatus.candidate,
    )
    await db_session.commit()

    first_page = await crud.get_exercise_types(
        db_session,
        name="Bench Press",
        user_id=owner.id,
        offset=0,
        limit=1,
    )
    second_page = await crud.get_exercise_types(
        db_session,
        name="Bench Press",
        user_id=owner.id,
        offset=1,
        limit=1,
    )

    assert [item.id for item in first_page.data] == [released.id]
    assert [item.id for item in second_page.data] == [owner_candidate.id]


async def test_get_exercise_types_exact_name_matches_normalized_visibility_without_fuzzy_fallback(
    db_session, monkeypatch
):
    owner = await _seed_user(db_session, "exact-lookup-owner@example.com")
    other_user = await _seed_user(db_session, "exact-lookup-other@example.com")
    released = await _seed_exercise_type(
        db_session,
        "\u00a0 Bench Press\t",
        released_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    owner_candidate = await _seed_exercise_type(
        db_session,
        "Bench Press",
        owner_id=owner.id,
        status=ExerciseType.ExerciseTypeStatus.candidate,
    )
    other_candidate = await _seed_exercise_type(
        db_session,
        "Secret Press",
        owner_id=other_user.id,
        status=ExerciseType.ExerciseTypeStatus.candidate,
    )
    await _seed_exercise_type(db_session, "Bench Presser")
    dotted_i = await _seed_exercise_type(db_session, "İtiş")
    await db_session.commit()

    monkeypatch.setattr(
        crud.process,
        "extractBests",
        lambda *args, **kwargs: pytest.fail(
            "Fuzzy fallback should not run for exact_name queries"
        ),
    )

    anonymous_match = await crud.get_exercise_types(
        db_session, name="  bench press ", exact_name=True
    )
    assert [item.id for item in anonymous_match.data] == [released.id]
    assert anonymous_match.next_cursor is None

    for exact_name in (True, False):
        unicode_match = await crud.get_exercise_types(
            db_session, name="İtiş", exact_name=exact_name
        )
        assert [item.id for item in unicode_match.data] == [dotted_i.id]

    owner_match = await crud.get_exercise_types(
        db_session, name="BENCH PRESS", user_id=owner.id, exact_name=True
    )
    assert [item.id for item in owner_match.data] == [released.id, owner_candidate.id]

    hidden_match = await crud.get_exercise_types(
        db_session,
        name=other_candidate.name,
        user_id=owner.id,
        exact_name=True,
    )
    assert hidden_match.data == []

    no_fuzzy = await crud.get_exercise_types(
        db_session, name="Bench Pres", user_id=owner.id, exact_name=True
    )
    assert no_fuzzy.data == []
    assert no_fuzzy.next_cursor is None

    blank_exact = await crud.get_exercise_types(
        db_session, name="   ", user_id=owner.id, exact_name=True
    )
    assert blank_exact.data == []

    monkeypatch.setattr(crud, "MAX_FUZZY_SEARCH_RESULTS", 1)
    untruncated_exact = await crud.get_exercise_types(
        db_session, name="bench press", user_id=owner.id, exact_name=True
    )
    assert [item.id for item in untruncated_exact.data] == [
        released.id,
        owner_candidate.id,
    ]


async def test_create_exercise_type_creates_muscles_and_is_idempotent(db_session):
    unit = await _seed_intensity_unit(db_session, "Pounds", "lb")
    arms_group = await _seed_muscle_group(db_session, "Arms")
    back_group = await _seed_muscle_group(db_session, "Back")
    biceps = await _seed_muscle(db_session, "Biceps", arms_group.id)
    back = await _seed_muscle(db_session, "Back", back_group.id)
    await db_session.commit()

    created = await crud.create_exercise_type(
        db_session,
        ExerciseTypeCreate(
            name="Weighted Chin-Up",
            description="Pull movement",
            default_intensity_unit=unit.id,
            muscle_ids=[biceps.id, back.id],
        ),
    )

    assert created.default_intensity_unit == unit.id
    assert {item.muscle.id for item in created.exercise_muscles} == {
        biceps.id,
        back.id,
    }
    primary_by_muscle_id = {
        item.muscle.id: item.is_primary for item in created.exercise_muscles
    }
    assert primary_by_muscle_id == {
        biceps.id: True,
        back.id: False,
    }
    assert created.thumbnail_key == "arms"

    duplicate = await crud.create_exercise_type(
        db_session,
        ExerciseTypeCreate(
            name="Weighted Chin-Up",
            description="Duplicate insert",
            default_intensity_unit=unit.id,
        ),
    )
    count = await db_session.scalar(
        select(func.count())
        .select_from(ExerciseType)
        .where(ExerciseType.name == "Weighted Chin-Up")
    )

    assert duplicate.id == created.id
    assert count == 1


async def test_update_exercise_type_replaces_muscles_and_honors_explicit_primary(
    db_session,
):
    back = await _seed_muscle_group(db_session, "Back Primary Update")
    lats = await _seed_muscle(db_session, "Lats Primary Update", back.id)
    rhomboids = await _seed_muscle(db_session, "Rhomboids Primary Update", back.id)
    rear_delts = await _seed_muscle(db_session, "Rear Delts Primary Update", back.id)
    exercise_type = await _seed_exercise_type(db_session, "Rows Primary Update")
    await db_session.commit()

    created = await crud.update_exercise_type(
        db_session,
        exercise_type,
        ExerciseTypeUpdate(
            muscle_ids=[lats.id, rhomboids.id],
            primary_muscle_id=rhomboids.id,
        ),
    )

    created_flags = {
        item.muscle.id: item.is_primary for item in created.exercise_muscles
    }
    assert created_flags == {
        lats.id: False,
        rhomboids.id: True,
    }

    updated = await crud.update_exercise_type(
        db_session,
        created,
        ExerciseTypeUpdate(
            muscle_ids=[rear_delts.id, lats.id],
        ),
    )

    updated_flags = {
        item.muscle.id: item.is_primary for item in updated.exercise_muscles
    }
    assert updated_flags == {
        rear_delts.id: True,
        lats.id: False,
    }


async def test_update_exercise_type_recomputes_thumbnail_key(db_session):
    back_group = await _seed_muscle_group(db_session, "Back")
    chest_group = await _seed_muscle_group(db_session, "Chest")
    lats = await _seed_muscle(db_session, "Lats", back_group.id)
    chest = await _seed_muscle(db_session, "Chest", chest_group.id)
    exercise_type = await crud.create_exercise_type(
        db_session,
        ExerciseTypeCreate(
            name="Thumbnail Refresh",
            description="Start on back",
            muscle_ids=[lats.id],
        ),
    )

    assert exercise_type.thumbnail_key == "back"

    updated = await crud.update_exercise_type(
        db_session,
        exercise_type,
        ExerciseTypeUpdate(
            muscle_ids=[chest.id],
        ),
    )

    assert updated.thumbnail_key == "chest"

    renamed = await crud.update_exercise_type(
        db_session,
        updated,
        ExerciseTypeUpdate(name="Treadmill Sprint"),
    )

    assert renamed.thumbnail_key == "chest"

    recategorized = await crud.update_exercise_type(
        db_session,
        renamed,
        ExerciseTypeUpdate(category="cardio"),
    )

    assert recategorized.thumbnail_key == "cardio"


async def test_exercise_type_visibility_filters_by_user_and_status(db_session):
    owner = await _seed_user(db_session, "visibility-owner@example.com")
    other_user = await _seed_user(db_session, "visibility-other@example.com")

    released = await _seed_exercise_type(
        db_session,
        "Visibility Released",
        released_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    owner_candidate = await _seed_exercise_type(
        db_session,
        "Visibility Owner Candidate",
        owner_id=owner.id,
        status=ExerciseType.ExerciseTypeStatus.candidate,
    )
    owner_in_review = await _seed_exercise_type(
        db_session,
        "Visibility Owner Review",
        owner_id=owner.id,
        status=ExerciseType.ExerciseTypeStatus.in_review,
    )
    other_candidate = await _seed_exercise_type(
        db_session,
        "Visibility Other Candidate",
        owner_id=other_user.id,
        status=ExerciseType.ExerciseTypeStatus.candidate,
    )
    await db_session.commit()

    anonymous = await crud.get_exercise_types(db_session)
    assert [item.id for item in anonymous.data] == [released.id]

    owner_visible = await crud.get_exercise_types(db_session, user_id=owner.id)
    assert {item.id for item in owner_visible.data} == {
        released.id,
        owner_candidate.id,
        owner_in_review.id,
    }

    other_visible = await crud.get_exercise_types(db_session, user_id=other_user.id)
    assert {item.id for item in other_visible.data} == {
        released.id,
        other_candidate.id,
    }

    admin_visible = await crud.get_exercise_types(db_session, is_admin=True)
    assert {item.id for item in admin_visible.data} == {
        released.id,
        owner_candidate.id,
        owner_in_review.id,
        other_candidate.id,
    }

    owner_detail = await crud.get_exercise_type_by_id(
        db_session,
        owner_candidate.id,
        user_id=owner.id,
    )
    assert owner_detail is not None

    hidden_detail = await crud.get_exercise_type_by_id(
        db_session,
        owner_candidate.id,
        user_id=other_user.id,
    )
    assert hidden_detail is None

    admin_detail = await crud.get_exercise_type_by_id(
        db_session,
        owner_candidate.id,
        is_admin=True,
    )
    assert admin_detail is not None

    anonymous_search = await crud.get_exercise_types(
        db_session,
        name="Visibility Owner Candidate",
    )
    assert owner_candidate.id not in {item.id for item in anonymous_search.data}

    owner_search = await crud.get_exercise_types(
        db_session,
        name="Visibility Owner Candidate",
        user_id=owner.id,
    )
    assert [item.id for item in owner_search.data] == [owner_candidate.id]


async def test_exercise_type_review_lifecycle_updates_status_and_release_metadata(
    db_session,
):
    owner = await _seed_user(db_session, "review-owner@example.com")
    reviewer = await _seed_user(db_session, "review-admin@example.com")
    await db_session.commit()

    created = await crud.create_exercise_type(
        db_session,
        ExerciseTypeCreate(
            name="Lifecycle Exercise",
            description="Review me",
        ),
        owner_id=owner.id,
    )

    assert created.owner_id == owner.id
    assert created.status == ExerciseType.ExerciseTypeStatus.candidate
    assert created.released_at is None

    in_review = await crud.request_exercise_type_evaluation(db_session, created)
    assert in_review is not None
    assert in_review.status == ExerciseType.ExerciseTypeStatus.in_review
    assert in_review.review_requested_at is not None

    released = await crud.release_exercise_type(
        db_session,
        in_review,
        reviewer_id=reviewer.id,
        review_notes="Looks good",
    )
    assert released is not None
    assert released.status == ExerciseType.ExerciseTypeStatus.released
    assert released.released_at is not None
    assert released.reviewed_by == reviewer.id
    assert released.review_notes == "Looks good"

    public_detail = await crud.get_exercise_type_by_id(db_session, released.id)
    assert public_detail is not None


async def test_create_exercise_type_rejects_missing_muscles_and_invalid_unit(
    db_session,
):
    with pytest.raises(ValueError, match="Muscle IDs not found: 999"):
        await crud.create_exercise_type(
            db_session,
            ExerciseTypeCreate(
                name="Missing Muscles",
                description="Should fail",
                muscle_ids=[999],
            ),
        )

    with pytest.raises(IntegrityError):
        await crud.create_exercise_type(
            db_session,
            ExerciseTypeCreate(
                name="Invalid Unit",
                description="Should fail",
                default_intensity_unit=999,
            ),
        )


async def test_get_intensity_units_and_exercise_type_by_id(db_session):
    await _seed_intensity_unit(db_session, "Kilograms", "kg")
    await _seed_intensity_unit(db_session, "Pounds", "lb")
    exercise_type = await _seed_exercise_type(db_session, "Lookup Exercise")
    await db_session.commit()

    intensity_units = await crud.get_intensity_units(db_session)
    assert {(unit.name, unit.abbreviation) for unit in intensity_units} == {
        ("Kilograms", "kg"),
        ("Pounds", "lb"),
    }

    found = await crud.get_exercise_type_by_id(db_session, exercise_type.id)
    assert found is not None
    assert found.id == exercise_type.id
    assert await crud.get_exercise_type_by_id(db_session, 999999) is None


async def test_get_exercise_type_by_id_uses_single_joined_query(db_session):
    group = await _seed_muscle_group(db_session, "Back")
    muscle = await _seed_muscle(db_session, "Lats", group.id)
    exercise_type = await _seed_exercise_type(db_session, "Pull-Up")
    exercise_type_id = exercise_type.id
    db_session.add(
        ExerciseMuscle(
            exercise_type_id=exercise_type_id,
            muscle_id=muscle.id,
            is_primary=True,
        )
    )
    await db_session.commit()
    db_session.expire_all()

    statements: list[str] = []

    def capture_selects(
        conn, cursor, statement, parameters, context, executemany
    ) -> None:
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    sync_engine = db_session.bind.sync_engine
    event.listen(sync_engine, "before_cursor_execute", capture_selects)
    try:
        found = await crud.get_exercise_type_by_id(db_session, exercise_type_id)
    finally:
        event.remove(sync_engine, "before_cursor_execute", capture_selects)

    assert found is not None
    assert len(statements) == 1
    assert found.exercise_muscles[0].muscle.name == "Lats"
    assert found.exercise_muscles[0].muscle.muscle_group.name == "Back"


async def test_get_exercise_type_stats_handles_missing_empty_and_populated_cases(
    db_session,
):
    owner = await _seed_user(db_session, "stats@example.com")

    missing = await crud.get_exercise_type_stats(db_session, 999999, owner.id)
    assert missing == {
        "progressiveOverload": [],
        "lastWorkout": None,
        "personalBest": None,
        "totalSets": 0,
        "intensityUnit": None,
    }

    workout_type = await _seed_workout_type(db_session, "Stats Type")
    workout = await _seed_workout(
        db_session, owner.id, workout_type.id, "Stats Workout"
    )
    unit = await _seed_intensity_unit(db_session, "Kilograms", "kg")
    pounds_unit = await _seed_intensity_unit(db_session, "Pounds", "lbs")
    exercise_type = await _seed_exercise_type(
        db_session,
        "Stats Exercise",
        default_intensity_unit=unit.id,
    )
    await db_session.commit()

    empty = await crud.get_exercise_type_stats(db_session, exercise_type.id, owner.id)
    assert empty == {
        "progressiveOverload": [],
        "lastWorkout": None,
        "personalBest": None,
        "totalSets": 0,
        "intensityUnit": {"id": unit.id, "name": "Kilograms", "abbreviation": "kg"},
    }

    empty_v2 = await crud.get_exercise_type_stats(
        db_session, exercise_type.id, owner.id, metrics_version=2
    )
    assert empty_v2 == {
        **empty,
        "metricsVersion": 2,
        "sessions": [],
        "sidePersonalBests": {},
        "exclusions": {
            "incompleteSets": 0,
            "incompatibleLoadSets": 0,
            "missingLoadSets": 0,
        },
    }

    first = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
        notes="first",
    )
    second = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc),
        notes="second",
    )
    deleted_exercise = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 1, 7, 12, 0, tzinfo=timezone.utc),
        notes="deleted exercise",
        deleted_at=datetime(2026, 1, 8, tzinfo=timezone.utc),
    )
    other_owner = await _seed_user(db_session, "other-stats@example.com")
    other_workout = await _seed_workout(
        db_session, other_owner.id, workout_type.id, "Other Stats Workout"
    )
    other_exercise = await _seed_exercise(
        db_session,
        workout_id=other_workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 1, 9, 12, 0, tzinfo=timezone.utc),
        notes="other owner",
    )
    deleted_at = datetime(2026, 1, 6, tzinfo=timezone.utc)
    await _seed_exercise_set(
        db_session,
        exercise_id=first.id,
        intensity_unit_id=unit.id,
        intensity=100,
        reps=5,
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=first.id,
        intensity_unit_id=unit.id,
        intensity=105,
        reps=3,
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=first.id,
        intensity_unit_id=unit.id,
        intensity=999,
        reps=1,
        deleted_at=deleted_at,
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=second.id,
        intensity_unit_id=pounds_unit.id,
        intensity=225,
        reps=2,
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=second.id,
        intensity_unit_id=unit.id,
        intensity=90,
        reps=None,
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=deleted_exercise.id,
        intensity_unit_id=unit.id,
        intensity=400,
        reps=1,
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=other_exercise.id,
        intensity_unit_id=unit.id,
        intensity=500,
        reps=1,
    )
    await db_session.commit()

    stats = await crud.get_exercise_type_stats(db_session, exercise_type.id, owner.id)

    assert stats["progressiveOverload"] == [
        {"date": "2026-01-01", "maxWeight": 105, "totalVolume": 815, "reps": 8},
        {
            "date": "2026-01-05",
            "maxWeight": 102.058,
            "totalVolume": 204.116,
            "reps": 2,
        },
    ]
    assert stats["lastWorkout"] == {
        "date": "2026-01-05T12:00:00+00:00",
        "sets": 2,
        "totalReps": 2,
        "maxWeight": 102.058,
        "totalVolume": 204.116,
    }
    assert stats["personalBest"] == {
        "date": "2026-01-01T12:00:00+00:00",
        "weight": 105,
        "reps": 3,
        "volume": 315,
        "rpe": None,
        "rir": None,
    }
    assert stats["totalSets"] == 4
    assert stats["intensityUnit"] == {
        "id": unit.id,
        "name": "Kilograms",
        "abbreviation": "kg",
    }

    other_owner_stats = await crud.get_exercise_type_stats(
        db_session, exercise_type.id, other_owner.id
    )
    assert other_owner_stats["progressiveOverload"] == [
        {"date": "2026-01-09", "maxWeight": 500, "totalVolume": 500, "reps": 1}
    ]
    assert other_owner_stats["lastWorkout"] == {
        "date": "2026-01-09T12:00:00+00:00",
        "sets": 1,
        "totalReps": 1,
        "maxWeight": 500,
        "totalVolume": 500,
    }
    assert other_owner_stats["personalBest"] == {
        "date": "2026-01-09T12:00:00+00:00",
        "weight": 500,
        "reps": 1,
        "volume": 500,
        "rpe": None,
        "rir": None,
    }
    assert other_owner_stats["totalSets"] == 1


async def test_get_exercise_type_stats_last_workout_handles_no_active_sets(db_session):
    owner = await _seed_user(db_session, "stats-no-active-sets@example.com")
    workout_type = await _seed_workout_type(db_session, "Stats No Active Sets Type")
    workout = await _seed_workout(
        db_session, owner.id, workout_type.id, "Stats Workout"
    )
    unit = await _seed_intensity_unit(db_session, "Kilograms", "kg")
    exercise_type = await _seed_exercise_type(
        db_session,
        "Stats No Active Sets Exercise",
        default_intensity_unit=unit.id,
    )

    populated_exercise = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
        notes="populated",
    )
    latest_exercise = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc),
        notes="latest",
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=populated_exercise.id,
        intensity_unit_id=unit.id,
        intensity=100,
        reps=5,
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=latest_exercise.id,
        intensity_unit_id=unit.id,
        intensity=110,
        reps=3,
        deleted_at=datetime(2026, 1, 2, 12, 30, tzinfo=timezone.utc),
    )
    await db_session.commit()

    stats = await crud.get_exercise_type_stats(db_session, exercise_type.id, owner.id)

    assert stats["lastWorkout"] == {
        "date": "2026-01-02T12:00:00+00:00",
        "sets": 0,
        "totalReps": 0,
        "maxWeight": 0,
        "totalVolume": 0,
    }
    assert stats["personalBest"] == {
        "date": "2026-01-01T12:00:00+00:00",
        "weight": 100,
        "reps": 5,
        "volume": 500,
        "rpe": None,
        "rir": None,
    }
    assert stats["totalSets"] == 1


async def test_get_exercise_type_stats_handles_latest_exercise_without_sets(db_session):
    owner = await _seed_user(db_session, "stats-no-sets@example.com")
    workout_type = await _seed_workout_type(db_session, "Stats Empty Latest Type")
    workout = await _seed_workout(
        db_session, owner.id, workout_type.id, "Stats Empty Latest Workout"
    )
    unit = await _seed_intensity_unit(db_session, "Kilograms", "kg")
    exercise_type = await _seed_exercise_type(
        db_session,
        "Stats Empty Latest Exercise",
        default_intensity_unit=unit.id,
    )

    previous_exercise = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc),
        notes="previous",
    )
    latest_exercise = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 2, 3, 12, 0, tzinfo=timezone.utc),
        notes="latest without sets",
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=previous_exercise.id,
        intensity_unit_id=unit.id,
        intensity=80,
        reps=5,
    )
    await db_session.commit()

    stats = await crud.get_exercise_type_stats(db_session, exercise_type.id, owner.id)

    assert stats["progressiveOverload"] == [
        {"date": "2026-02-01", "maxWeight": 80, "totalVolume": 400, "reps": 5},
        {"date": "2026-02-03", "maxWeight": 0, "totalVolume": 0, "reps": 0},
    ]
    assert stats["lastWorkout"] == {
        "date": latest_exercise.created_at.isoformat(),
        "sets": 0,
        "totalReps": 0,
        "maxWeight": 0,
        "totalVolume": 0,
    }
    assert stats["personalBest"] == {
        "date": previous_exercise.created_at.isoformat(),
        "weight": 80,
        "reps": 5,
        "volume": 400,
        "rpe": None,
        "rir": None,
    }
    assert stats["totalSets"] == 1


async def test_soft_delete_exercise_marks_active_sets_and_handles_missing(db_session):
    owner = await _seed_user(db_session, "soft-delete@example.com")
    workout_type = await _seed_workout_type(db_session, "Delete Type")
    workout = await _seed_workout(db_session, owner.id, workout_type.id)
    unit = await _seed_intensity_unit(db_session)
    exercise_type = await _seed_exercise_type(db_session, "Delete Exercise")
    exercise = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 2, 10, tzinfo=timezone.utc),
    )
    existing_deleted_at = datetime(2026, 2, 11, tzinfo=timezone.utc)
    active_set = await _seed_exercise_set(
        db_session,
        exercise_id=exercise.id,
        intensity_unit_id=unit.id,
        intensity=80,
        reps=8,
    )
    already_deleted_set = await _seed_exercise_set(
        db_session,
        exercise_id=exercise.id,
        intensity_unit_id=unit.id,
        intensity=90,
        reps=5,
        deleted_at=existing_deleted_at,
    )
    await db_session.commit()

    assert await crud.soft_delete_exercise(db_session, 999999) is False
    assert await crud.soft_delete_exercise(db_session, exercise.id) is True

    await db_session.refresh(exercise)
    await db_session.refresh(active_set)
    await db_session.refresh(already_deleted_set)

    assert exercise.deleted_at is not None
    assert active_set.deleted_at == exercise.deleted_at
    assert already_deleted_set.deleted_at == existing_deleted_at


async def test_soft_delete_exercise_rolls_back_when_commit_fails(
    db_session, monkeypatch
):
    owner = await _seed_user(db_session, "soft-delete-failure@example.com")
    workout_type = await _seed_workout_type(db_session, "Delete Failure Type")
    workout = await _seed_workout(db_session, owner.id, workout_type.id)
    exercise_type = await _seed_exercise_type(db_session, "Delete Failure Exercise")
    exercise = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 2, 12, tzinfo=timezone.utc),
    )
    await db_session.commit()

    rollback = AsyncMock()
    monkeypatch.setattr(
        db_session,
        "commit",
        AsyncMock(side_effect=RuntimeError("commit failed")),
    )
    monkeypatch.setattr(db_session, "rollback", rollback)

    with pytest.raises(RuntimeError, match="commit failed"):
        await crud.soft_delete_exercise(db_session, exercise.id)

    rollback.assert_awaited_once()


async def test_exercise_owner_queries_respect_user_and_deleted_state(db_session):
    owner = await _seed_user(db_session, "owner@example.com")
    other = await _seed_user(db_session, "other@example.com")
    workout_type = await _seed_workout_type(db_session, "Ownership Type")
    workout = await _seed_workout(db_session, owner.id, workout_type.id)
    exercise_type = await _seed_exercise_type(db_session, "Ownership Exercise")
    active = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 2, 13, tzinfo=timezone.utc),
    )
    deleted = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 2, 14, tzinfo=timezone.utc),
        deleted_at=datetime(2026, 2, 15, tzinfo=timezone.utc),
    )
    await db_session.commit()

    assert await crud.get_exercise_owner_id(db_session, active.id) == owner.id
    assert await crud.get_exercise_owner_id(db_session, 999999) is None

    verified = await crud.verify_exercise_ownership(db_session, active.id, owner.id)
    assert verified is not None
    assert verified.id == active.id
    assert await crud.verify_exercise_ownership(db_session, active.id, other.id) is None
    assert (
        await crud.verify_exercise_ownership(db_session, deleted.id, owner.id) is None
    )


async def test_is_new_personal_best():
    from decimal import Decimal
    from src.exercises.crud import is_new_personal_best

    # strictly higher weight
    assert (
        is_new_personal_best(Decimal("105"), 5, None, Decimal("100"), 5, None) is True
    )
    # same weight, higher reps
    assert (
        is_new_personal_best(Decimal("100"), 6, None, Decimal("100"), 5, None) is True
    )
    # worse weight
    assert (
        is_new_personal_best(Decimal("95"), 10, None, Decimal("100"), 5, None) is False
    )
    # same weight and reps
    assert (
        is_new_personal_best(Decimal("100"), 5, None, Decimal("100"), 5, None) is False
    )
    # same weight, same reps, missing vs present RIR (present RIR is treated as better unless best has RIR)
    # Actually wait: code says `if best_rir is None or current_rir > best_rir:`
    assert (
        is_new_personal_best(Decimal("100"), 5, Decimal("1"), Decimal("100"), 5, None)
        is True
    )
    # higher RIR
    assert (
        is_new_personal_best(
            Decimal("100"), 5, Decimal("2"), Decimal("100"), 5, Decimal("1")
        )
        is True
    )
    # lower RIR
    assert (
        is_new_personal_best(
            Decimal("100"), 5, Decimal("1"), Decimal("100"), 5, Decimal("2")
        )
        is False
    )
    # same RIR
    assert (
        is_new_personal_best(
            Decimal("100"), 5, Decimal("1"), Decimal("100"), 5, Decimal("1")
        )
        is False
    )


async def test_get_latest_exercise_by_type_returns_most_recent_and_respects_filters(
    db_session,
):
    owner = await _seed_user(db_session, "latest-exercise@example.com")
    other_user = await _seed_user(db_session, "other-user@example.com")
    workout_type = await _seed_workout_type(db_session, "Strength Workout")
    workout1 = await _seed_workout(db_session, owner.id, workout_type.id)
    workout2 = await _seed_workout(db_session, owner.id, workout_type.id)
    other_workout = await _seed_workout(db_session, other_user.id, workout_type.id)
    unit = await _seed_intensity_unit(db_session)
    exercise_type = await _seed_exercise_type(db_session, "Bench Press")

    # None when no exercises exist
    assert (
        await crud.get_latest_exercise_by_type(db_session, exercise_type.id, owner.id)
        is None
    )

    # Older exercise
    older_exercise = await _seed_exercise(
        db_session,
        workout_id=workout1.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 1, 10, tzinfo=timezone.utc),
        notes="Older note",
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=older_exercise.id,
        reps=10,
        intensity=135,
        intensity_unit_id=unit.id,
    )

    # Newer exercise for owner
    newer_exercise = await _seed_exercise(
        db_session,
        workout_id=workout2.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 2, 20, tzinfo=timezone.utc),
        notes="Paused on chest",
    )
    active_set = await _seed_exercise_set(
        db_session,
        exercise_id=newer_exercise.id,
        reps=8,
        intensity=185,
        intensity_unit_id=unit.id,
        notes="Felt good",
    )
    # Soft deleted set in newer exercise
    await _seed_exercise_set(
        db_session,
        exercise_id=newer_exercise.id,
        reps=5,
        intensity=200,
        intensity_unit_id=unit.id,
        deleted_at=datetime(2026, 2, 20, tzinfo=timezone.utc),
    )

    # Even newer exercise but for another user
    other_exercise = await _seed_exercise(
        db_session,
        workout_id=other_workout.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 3, 1, tzinfo=timezone.utc),
        notes="Other user note",
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=other_exercise.id,
        reps=5,
        intensity=225,
        intensity_unit_id=unit.id,
    )

    latest = await crud.get_latest_exercise_by_type(
        db_session, exercise_type.id, owner.id
    )
    assert latest is not None
    assert latest.id == newer_exercise.id
    assert latest.notes == "Paused on chest"
    assert len(latest.exercise_sets) == 1
    assert latest.exercise_sets[0].id == active_set.id
    assert latest.exercise_sets[0].notes == "Felt good"
    assert latest.exercise_sets[0].intensity_unit.id == unit.id

    # Recent with limit=2 returns newer and older for owner in desc order
    recent = await crud.get_recent_exercises_by_type(
        db_session, exercise_type.id, owner.id, limit=2
    )
    assert len(recent) == 2
    assert recent[0].id == newer_exercise.id
    assert recent[1].id == older_exercise.id


async def test_get_recent_exercises_by_type_orders_by_workout_start_time_over_creation_time(
    db_session,
):
    owner = await _seed_user(db_session, "start-time-order@example.com")
    workout_type = await _seed_workout_type(db_session, "Strength Workout")
    exercise_type = await _seed_exercise_type(db_session, "Overhead Press")
    unit = await _seed_intensity_unit(db_session)

    # Workout A happened earlier (Jan 1), but was logged/created later (Feb 20)
    workout_early = await _seed_workout(
        db_session,
        owner.id,
        workout_type.id,
        name="Early Workout",
        start_time=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
    )

    # Workout B happened later (Feb 1), but was logged/created earlier (Jan 15)
    workout_late = await _seed_workout(
        db_session,
        owner.id,
        workout_type.id,
        name="Late Workout",
        start_time=datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc),
    )

    # Exercise for workout_late has an EARLIER created_at (Jan 15)
    exercise_for_late_workout = await _seed_exercise(
        db_session,
        workout_id=workout_late.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 1, 15, tzinfo=timezone.utc),
        notes="More recent workout date",
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=exercise_for_late_workout.id,
        reps=5,
        intensity=115,
        intensity_unit_id=unit.id,
    )

    # Exercise for workout_early has a LATER created_at (Feb 20, e.g. back-filled)
    exercise_for_early_workout = await _seed_exercise(
        db_session,
        workout_id=workout_early.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 2, 20, tzinfo=timezone.utc),
        notes="Back-filled older workout",
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=exercise_for_early_workout.id,
        reps=5,
        intensity=95,
        intensity_unit_id=unit.id,
    )

    # get_latest_exercise_by_type should return the exercise from the latest workout start_time (Feb 1), NOT latest created_at
    latest = await crud.get_latest_exercise_by_type(
        db_session, exercise_type.id, owner.id
    )
    assert latest is not None
    assert latest.id == exercise_for_late_workout.id
    assert latest.workout.start_time == datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc)

    # get_recent_exercises_by_type should return workout_late first, then workout_early
    recent = await crud.get_recent_exercises_by_type(
        db_session, exercise_type.id, owner.id, limit=2
    )
    assert len(recent) == 2
    assert recent[0].id == exercise_for_late_workout.id
    assert recent[1].id == exercise_for_early_workout.id


async def test_get_recent_exercises_by_type_limits_distinct_workouts_and_orders_intra_workout_chronologically(
    db_session,
):
    owner = await _seed_user(db_session, "distinct-workouts@example.com")
    workout_type = await _seed_workout_type(db_session, "Strength Workout")
    exercise_type = await _seed_exercise_type(db_session, "Incline Dumbbell Press")
    unit = await _seed_intensity_unit(db_session)

    workout_older = await _seed_workout(
        db_session,
        owner.id,
        workout_type.id,
        name="Older Workout",
        start_time=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
    )
    workout_latest = await _seed_workout(
        db_session,
        owner.id,
        workout_type.id,
        name="Latest Workout",
        start_time=datetime(2026, 3, 10, 10, 0, tzinfo=timezone.utc),
    )

    exercise_older = await _seed_exercise(
        db_session,
        workout_id=workout_older.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 3, 1, 10, 15, tzinfo=timezone.utc),
        notes="Older workout entry",
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=exercise_older.id,
        reps=10,
        intensity=70,
        intensity_unit_id=unit.id,
    )

    # First entry in latest workout (chronologically earlier within workout)
    exercise_latest_first = await _seed_exercise(
        db_session,
        workout_id=workout_latest.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 3, 10, 10, 10, tzinfo=timezone.utc),
        notes="Heavy working sets",
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=exercise_latest_first.id,
        reps=8,
        intensity=85,
        intensity_unit_id=unit.id,
    )

    # Second entry in latest workout (chronologically later within workout)
    exercise_latest_second = await _seed_exercise(
        db_session,
        workout_id=workout_latest.id,
        exercise_type_id=exercise_type.id,
        created_at=datetime(2026, 3, 10, 10, 40, tzinfo=timezone.utc),
        notes="Drop sets to failure",
    )
    await _seed_exercise_set(
        db_session,
        exercise_id=exercise_latest_second.id,
        reps=12,
        intensity=60,
        intensity_unit_id=unit.id,
    )

    # limit=1 should return both entries from the latest workout, ordered chronologically (created_at asc, id asc)
    recent_limit_1 = await crud.get_recent_exercises_by_type(
        db_session, exercise_type.id, owner.id, limit=1
    )
    assert len(recent_limit_1) == 2
    assert recent_limit_1[0].id == exercise_latest_first.id
    assert recent_limit_1[1].id == exercise_latest_second.id

    # limit=2 should return all three entries across the 2 distinct workouts
    recent_limit_2 = await crud.get_recent_exercises_by_type(
        db_session, exercise_type.id, owner.id, limit=2
    )
    assert len(recent_limit_2) == 3
    assert recent_limit_2[0].id == exercise_latest_first.id
    assert recent_limit_2[1].id == exercise_latest_second.id
    assert recent_limit_2[2].id == exercise_older.id

    # get_latest_exercise_by_type preserves singular semantics (most recent entry in most recent workout)
    latest_singular = await crud.get_latest_exercise_by_type(
        db_session, exercise_type.id, owner.id
    )
    assert latest_singular is not None
    assert latest_singular.id == exercise_latest_second.id
    assert latest_singular.notes == "Drop sets to failure"


@pytest.mark.parametrize("include_completed", [False, True])
async def test_v2_stats_exclude_unperformed_sessions_and_preserve_side_history(
    db_session, include_completed
):
    user = await _seed_user(db_session, "side-stats@example.com")
    workout_type = await _seed_workout_type(db_session, "Side stats")
    unit = await _seed_intensity_unit(db_session)
    exercise_type = await _seed_exercise_type(
        db_session, "Side stats", default_intensity_unit=unit.id
    )
    workouts = []
    for day in (1, 2):
        date = datetime(2026, 4, day, tzinfo=timezone.utc)
        workout = await _seed_workout(
            db_session, user.id, workout_type.id, start_time=date
        )
        workouts.append(workout)
        exercise = await _seed_exercise(
            db_session,
            workout_id=workout.id,
            exercise_type_id=exercise_type.id,
            created_at=date,
        )
        for side in ("left", "right"):
            row = await _seed_exercise_set(
                db_session,
                exercise_id=exercise.id,
                intensity_unit_id=unit.id,
                intensity=10 if side == "left" else 20,
                reps=5,
            )
            row.side = side
            row.done = include_completed and day == 1
    await db_session.commit()

    stats = await crud.get_exercise_type_stats(
        db_session, exercise_type.id, user.id, metrics_version=2
    )
    assert stats["exclusions"]["incompleteSets"] == (2 if include_completed else 4)
    if not include_completed:
        assert stats["sessions"] == []
        assert stats["progressiveOverload"] == []
        assert stats["lastWorkout"] is None
        assert stats["totalSets"] == 0
    else:
        assert [item["workoutId"] for item in stats["sessions"]] == [workouts[0].id]
        assert len(stats["progressiveOverload"]) == 1
        assert stats["lastWorkout"]["date"] == workouts[0].start_time.isoformat()
        assert stats["totalSets"] == 2
        assert stats["sessions"][0]["sideBreakdown"] == {
            "left": {
                "sets": 1,
                "totalReps": 5,
                "maxWeight": 10,
                "totalVolume": 50,
                "loadExcludedSets": 0,
            },
            "right": {
                "sets": 1,
                "totalReps": 5,
                "maxWeight": 20,
                "totalVolume": 100,
                "loadExcludedSets": 0,
            },
        }


def _summarize_v2_stats(stats: dict, workout: Workout) -> dict:
    """Reduce full v2 stats to what get_prior_side_stats must report."""
    unit = stats["intensityUnit"]
    sides: dict = {}
    for session in stats.get("sessions", []):
        if (
            session["workoutId"] == workout.id
            or session["date"] >= workout.start_time.isoformat()
        ):
            continue
        for side, item in session["sideBreakdown"].items():
            previous = sides.get(side, {"allTimeMaxWeight": Decimal("0")})
            weight = Decimal(str(item["maxWeight"]))
            sides[side] = {
                "maxWeight": weight,
                "totalVolume": Decimal(str(item["totalVolume"])),
                "loadExcludedSets": item["loadExcludedSets"],
                "allTimeMaxWeight": max(previous["allTimeMaxWeight"], weight),
            }
    return {
        "intensityUnit": {"abbreviation": unit["abbreviation"]} if unit else None,
        "sides": sides,
    }


@pytest.mark.parametrize("type_count", [1, 8])
async def test_prior_side_stats_match_v2_stats_with_constant_queries(
    db_session, type_count
):
    user = await _seed_user(db_session, "prior@example.com")
    other = await _seed_user(db_session, "other-prior@example.com")
    workout_type = await _seed_workout_type(db_session, "Prior")
    kg = await _seed_intensity_unit(db_session)
    lbs = await _seed_intensity_unit(db_session, "Pounds", "lbs")
    bodyweight = await _seed_intensity_unit(db_session, "Bodyweight", "bw")
    exercise_types = [
        await _seed_exercise_type(
            db_session,
            f"Prior {index}",
            # Cycle through both mass units and the no-default fallback.
            default_intensity_unit=(kg.id, lbs.id, None)[index % 3],
        )
        for index in range(type_count - 1)
    ]
    # Another user's candidate is hidden from this user.
    exercise_types.append(
        await _seed_exercise_type(
            db_session,
            "Hidden",
            owner_id=other.id,
            status=ExerciseType.ExerciseTypeStatus.candidate,
        )
        if type_count > 1
        else await _seed_exercise_type(
            db_session, "Prior", default_intensity_unit=kg.id
        )
    )

    rng = random.Random(7)
    workouts = {}
    for day, owner in [*((day, user) for day in range(1, 9)), (3, other)]:
        date = datetime(2026, 4, day, tzinfo=timezone.utc)
        workout = await _seed_workout(
            db_session, owner.id, workout_type.id, start_time=date
        )
        if owner is user:
            workouts[day] = workout
        if day == 2:
            # Workouts without a start time are dated by creation.
            workout.start_time = None
            workout.created_at = date
        for exercise_type in exercise_types:
            for deleted in (False, day == 4):
                exercise = await _seed_exercise(
                    db_session,
                    workout_id=workout.id,
                    exercise_type_id=exercise_type.id,
                    created_at=date,
                    deleted_at=date if deleted else None,
                )
                for _ in range(3):
                    row = await _seed_exercise_set(
                        db_session,
                        exercise_id=exercise.id,
                        # One unit per exercise type and day keeps the fallback
                        # unit independent of exercise order within a workout.
                        intensity_unit_id=(
                            [kg, lbs][day % 2]
                            if day > 7
                            else rng.choice([kg, lbs, bodyweight])
                        ).id,
                        intensity=rng.choice(
                            [None, *(Decimal(value) for value in range(20, 60))]
                        ),
                        reps=rng.choice([None, 5, 8]),
                        deleted_at=date if rng.random() < 0.1 else None,
                    )
                    row.side = rng.choice([None, "both", "left", "right"])
                    row.done = rng.random() < 0.8
                    if rng.random() < 0.3:
                        # Legacy rows predate canonical loads.
                        row.canonical_intensity = None
                        if rng.random() < 0.5:
                            row.canonical_intensity_unit_id = None
    await db_session.commit()
    current = workouts[6]

    statements: list[str] = []

    def capture(conn, cursor, statement, *args) -> None:
        statements.append(statement)

    sync_engine = db_session.bind.sync_engine
    event.listen(sync_engine, "before_cursor_execute", capture)
    try:
        actual = await crud.get_prior_side_stats(
            db_session, [item.id for item in exercise_types], user.id, current
        )
    finally:
        event.remove(sync_engine, "before_cursor_execute", capture)

    # Types, units and two history reads, plus the fallback unit when needed.
    assert len(statements) == (4 if type_count == 1 else 5)
    if type_count > 1:
        statements.clear()
        event.listen(sync_engine, "before_cursor_execute", capture)
        try:
            hidden = await crud.get_prior_side_stats(
                db_session, [exercise_types[-1].id], user.id, current
            )
        finally:
            event.remove(sync_engine, "before_cursor_execute", capture)
        assert hidden == {}
        assert len(statements) == 1

    assert any(item["sides"] for item in actual.values())
    for exercise_type in exercise_types:
        expected = await crud.get_exercise_type_stats(
            db_session, exercise_type.id, user.id, metrics_version=2
        )
        assert actual.get(
            exercise_type.id, {"intensityUnit": None, "sides": {}}
        ) == _summarize_v2_stats(expected, current)
    if type_count > 1:
        assert exercise_types[-1].id not in actual


async def test_prior_side_stats_count_records_without_canonical_load(db_session):
    user = await _seed_user(db_session, "legacy-prior@example.com")
    workout_type = await _seed_workout_type(db_session, "Legacy prior")
    unit = await _seed_intensity_unit(db_session)
    exercise_type = await _seed_exercise_type(
        db_session, "Legacy prior", default_intensity_unit=unit.id
    )
    # The oldest session holds the record, stored without a canonical load.
    for day, intensity in ((1, 100), (2, 80), (3, 60)):
        date = datetime(2026, 4, day, tzinfo=timezone.utc)
        workout = await _seed_workout(
            db_session, user.id, workout_type.id, start_time=date
        )
        exercise = await _seed_exercise(
            db_session,
            workout_id=workout.id,
            exercise_type_id=exercise_type.id,
            created_at=date,
        )
        row = await _seed_exercise_set(
            db_session,
            exercise_id=exercise.id,
            intensity_unit_id=unit.id,
            intensity=intensity,
            reps=5,
        )
        row.done = True
        if day == 1:
            row.canonical_intensity = None
    await db_session.commit()

    stats = await crud.get_prior_side_stats(
        db_session, [exercise_type.id], user.id, workout
    )

    assert stats[exercise_type.id]["sides"]["both"] == {
        "maxWeight": 80,
        "totalVolume": 400,
        "loadExcludedSets": 0,
        "allTimeMaxWeight": 100,
    }


async def test_prior_side_stats_exclude_current_workout_moved_earlier(db_session):
    user = await _seed_user(db_session, "moved-prior@example.com")
    workout_type = await _seed_workout_type(db_session, "Moved prior")
    unit = await _seed_intensity_unit(db_session)
    exercise_type = await _seed_exercise_type(
        db_session, "Moved prior", default_intensity_unit=unit.id
    )
    date = datetime(2026, 4, 2, tzinfo=timezone.utc)
    workout = await _seed_workout(db_session, user.id, workout_type.id, start_time=date)
    exercise = await _seed_exercise(
        db_session,
        workout_id=workout.id,
        exercise_type_id=exercise_type.id,
        created_at=date,
    )
    row = await _seed_exercise_set(
        db_session,
        exercise_id=exercise.id,
        intensity_unit_id=unit.id,
        intensity=100,
        reps=5,
    )
    row.done = True
    await db_session.commit()
    # Another request moves the start time after the recap loaded the workout.
    await db_session.execute(
        update(Workout)
        .where(Workout.id == workout.id)
        .values(start_time=datetime(2026, 4, 1, tzinfo=timezone.utc))
        .execution_options(synchronize_session=False)
    )
    assert workout.start_time == date

    stats = await crud.get_prior_side_stats(
        db_session, [exercise_type.id], user.id, workout
    )

    assert stats[exercise_type.id]["sides"] == {}


@pytest.mark.parametrize("newest", ["kg", "lbs"])
async def test_fallback_unit_tie_matches_between_recap_and_v2_stats(db_session, newest):
    user = await _seed_user(db_session, "unit-tie@example.com")
    workout_type = await _seed_workout_type(db_session, "Unit tie")
    kg = await _seed_intensity_unit(db_session)
    lbs = await _seed_intensity_unit(db_session, "Pounds", "lbs")
    exercise_type = await _seed_exercise_type(db_session, "Unit tie")
    date = datetime(2026, 4, 1, tzinfo=timezone.utc)
    workout = await _seed_workout(db_session, user.id, workout_type.id, start_time=date)
    exercises = [
        await _seed_exercise(
            db_session,
            workout_id=workout.id,
            exercise_type_id=exercise_type.id,
            created_at=date,
        )
        for _ in range(2)
    ]
    units = [lbs, kg] if newest == "kg" else [kg, lbs]
    for exercise, unit in zip(exercises, units):
        await _seed_exercise_set(
            db_session,
            exercise_id=exercise.id,
            intensity_unit_id=unit.id,
            intensity=100,
            reps=5,
        )
    await db_session.commit()

    prior = await crud.get_prior_side_stats(
        db_session, [exercise_type.id], user.id, workout
    )
    v2 = await crud.get_exercise_type_stats(
        db_session, exercise_type.id, user.id, metrics_version=2
    )

    assert prior[exercise_type.id]["intensityUnit"]["abbreviation"] == newest
    assert v2["intensityUnit"]["abbreviation"] == newest
