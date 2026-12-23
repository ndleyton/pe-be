import logging
from decimal import Decimal
from typing import Any, Dict, List, Optional
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from opentelemetry import trace
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, case, delete, desc, func, or_, select, true, update
from sqlalchemy.orm import aliased, joinedload, selectinload
from sqlalchemy.exc import IntegrityError
from thefuzz import process, fuzz

from src.core.errors import DomainValidationError
from src.core.observability import traced_model_validate
from src.exercises.models import (
    Exercise,
    ExerciseType,
    IntensityUnit,
    Muscle,
    MuscleGroup,
    ExerciseMuscle,
)
from src.exercise_sets.models import ExerciseSet
from src.workouts.models import Workout
from src.users.models import User
from src.exercises.schemas import (
    ExerciseCreate,
    ExerciseTypeCreate,
    PaginatedExerciseTypesResponse,
)
from src.exercises.intensity_units import (
    are_intensity_units_compatible,
    convert_intensity_value,
    normalize_intensity_for_storage,
)
from src.exercises.thumbnail_keys import determine_thumbnail_key


def is_new_personal_best(
    current_weight: Decimal,
    current_reps: int,
    current_rir: Optional[Decimal],
    best_weight: Decimal,
    best_reps: int,
    best_rir: Optional[Decimal],
) -> bool:
    """
    Helper function to determine if a performance beats a prior best.

    This function uses strict comparisons because the backend uses Decimal for
    exact arithmetic, ensuring data integrity as the project's Source of Truth.
    Unlike the frontend, it does not require epsilon tolerance for math noise.
    """
    if current_weight > best_weight:
        return True
    if current_weight == best_weight:
        if current_reps > best_reps:
            return True
        if current_reps == best_reps:
            if current_rir is not None:
                if best_rir is None or current_rir > best_rir:
                    return True
    return False


# Minimum fuzzy-match score that an exercise-type name must reach to be
# considered a match.  Tweaking this value lets us control how permissive the
# search is without hunting through the implementation.
FUZZY_SCORE_CUTOFF = 70  # stricter to reduce loosely related search matches
MAX_FUZZY_SEARCH_RESULTS = 1000
logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)
NON_RELEASED_EXERCISE_TYPE_STATUSES = (
    ExerciseType.ExerciseTypeStatus.candidate,
    ExerciseType.ExerciseTypeStatus.in_review,
)
EXACT_MATCH_STATUS_PRIORITY = {
    ExerciseType.ExerciseTypeStatus.released: 0,
    ExerciseType.ExerciseTypeStatus.in_review: 1,
    ExerciseType.ExerciseTypeStatus.candidate: 2,
}


def _exercise_type_visibility_clause(
    *,
    user_id: Optional[int],
    is_admin: bool,
    released_only: bool = False,
):
    released_clause = ExerciseType.status == ExerciseType.ExerciseTypeStatus.released
    if released_only:
        return released_clause
    if is_admin:
        return true()
    if user_id is None:
        return released_clause
    return or_(
        released_clause,
        and_(
            ExerciseType.owner_id == user_id,
            ExerciseType.status.in_(NON_RELEASED_EXERCISE_TYPE_STATUSES),
        ),
    )


# PostgreSQL btrim defaults to just the space character. Share the whitespace
# recognized by Python str.strip() so stored names and search input match.
_NAME_WHITESPACE = (
    " \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)


def _exercise_type_relationship_option(deep: bool = False):
    """
    Optimized relationship loading.

    If deep=False (default), we only load the join table association IDs;
    the Pydantic schema (ExerciseTypeRead) hydrates the actual Muscle and
    MuscleGroup data from the in-memory TaxonomyCache during serialization.
    This eliminates the need for 4-way joins in the database for taxonomy metadata.

    If deep=True, we perform deep eager loading. This is useful for detail paths
    where we want to guarantee data consistency for serialization without
    requiring the caller to explicitly warm the TaxonomyCache first.
    """
    if deep:
        return (
            selectinload(ExerciseType.exercise_muscles)
            .selectinload(ExerciseMuscle.muscle)
            .selectinload(Muscle.muscle_group)
        )
    return selectinload(ExerciseType.exercise_muscles)


def _exact_match_sort_key(
    *,
    status: ExerciseType.ExerciseTypeStatus,
    owner_id: Optional[int],
    updated_at: Optional[datetime],
    exercise_type_id: int,
    user_id: Optional[int],
) -> tuple[int, int, float, int]:
    return (
        EXACT_MATCH_STATUS_PRIORITY.get(status, 99),
        0 if user_id is not None and owner_id == user_id else 1,
        -(updated_at.timestamp() if updated_at is not None else 0.0),
        -exercise_type_id,
    )


def _next_cursor_for_page(offset: int, limit: int, total_results: int) -> Optional[int]:
    return offset + limit if offset + limit < total_results else None


async def _load_muscles_by_ids(
    session: AsyncSession,
    muscle_ids: list[int],
) -> list[Muscle]:
    result = await session.execute(select(Muscle).where(Muscle.id.in_(muscle_ids)))
    muscles = result.scalars().all()
    found_ids = {muscle.id for muscle in muscles}
    missing_ids = set(muscle_ids) - found_ids
    if missing_ids:
        raise ValueError(
            f"Muscle IDs not found: {', '.join(map(str, sorted(missing_ids)))}"
        )
    return muscles


async def _replace_exercise_type_muscles(
    session: AsyncSession,
    exercise_type: ExerciseType,
    muscle_ids: Optional[list[int]],
    *,
    primary_muscle_id: Optional[int] = None,
) -> None:
    if muscle_ids is None:
        return

    await session.execute(
        delete(ExerciseMuscle).where(
            ExerciseMuscle.exercise_type_id == exercise_type.id
        )
    )

    if not muscle_ids:
        return

    unique_muscle_ids = list(dict.fromkeys(muscle_ids))
    muscles = await _load_muscles_by_ids(session, unique_muscle_ids)
    muscles_by_id = {muscle.id: muscle for muscle in muscles}
    resolved_primary_muscle_id = (
        primary_muscle_id if primary_muscle_id is not None else unique_muscle_ids[0]
    )

    if resolved_primary_muscle_id not in muscles_by_id:
        raise ValueError(
            f"Primary muscle ID {resolved_primary_muscle_id} must be one of the provided muscle IDs"
        )

    for muscle_id in unique_muscle_ids:
        session.add(
            ExerciseMuscle(
                exercise_type=exercise_type,
                muscle=muscles_by_id[muscle_id],
                is_primary=muscle_id == resolved_primary_muscle_id,
            )
        )


async def _refresh_thumbnail_key(
    session: AsyncSession, exercise_type: ExerciseType
) -> None:
    await session.flush()
    rows = (
        await session.execute(
            select(MuscleGroup.name, ExerciseMuscle.is_primary)
            .join(Muscle, Muscle.muscle_group_id == MuscleGroup.id)
            .join(ExerciseMuscle, ExerciseMuscle.muscle_id == Muscle.id)
            .where(ExerciseMuscle.exercise_type_id == exercise_type.id)
        )
    ).all()
    exercise_type.thumbnail_key = determine_thumbnail_key(
        exercise_name=exercise_type.name,
        category=exercise_type.category,
        muscle_group_names=[name for name, _ in rows],
        primary_muscle_group_names=[name for name, is_primary in rows if is_primary],
    )


async def _hydrate_exercise_types_by_ids(
    session: AsyncSession,
    exercise_type_ids: List[int],
    *,
    user_id: Optional[int] = None,
    is_admin: bool = False,
    released_only: bool = False,
) -> List[ExerciseType]:
    if not exercise_type_ids:
        return []

    with tracer.start_as_current_span("exercise_types.search.hydrate_matches") as span:
        span.set_attribute("exercise_types.search.match_count", len(exercise_type_ids))
        result = await session.execute(
            select(ExerciseType)
            .options(_exercise_type_relationship_option(deep=False))
            .where(
                ExerciseType.id.in_(exercise_type_ids),
                _exercise_type_visibility_clause(
                    user_id=user_id,
                    is_admin=is_admin,
                    released_only=released_only,
                ),
            )
        )
        hydrated_types = result.unique().scalars().all()
        hydrated_by_id = {
            exercise_type.id: exercise_type for exercise_type in hydrated_types
        }
        return [
            hydrated_by_id[exercise_type_id]
            for exercise_type_id in exercise_type_ids
            if exercise_type_id in hydrated_by_id
        ]


def _build_paginated_exercise_types_response(
    *,
    exercise_types: list[ExerciseType],
    next_cursor: Optional[int],
    offset: int,
    limit: int,
    name: Optional[str],
    muscle_group_id: Optional[int],
    order_by: str,
) -> PaginatedExerciseTypesResponse:
    return traced_model_validate(
        PaginatedExerciseTypesResponse,
        {"data": exercise_types, "next_cursor": next_cursor},
        span_name="exercises.get_exercise_types.response_model_validate",
        attributes={
            "query.offset": offset,
            "query.limit": limit,
            "query.has_name_filter": name is not None,
            "query.has_muscle_group_filter": muscle_group_id is not None,
            "query.order_by": order_by,
            "serialization.item_count": len(exercise_types),
        },
    )


def _serialize_numeric(value: Decimal | int | float) -> int | float:
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)

    if isinstance(value, int):
        return value

    if value.is_integer():
        return int(value)
    return value


def _get_stats_intensity_value(
    exercise_set: ExerciseSet,
    *,
    intensity_units_by_id: dict[int, IntensityUnit],
    stats_intensity_unit: Optional[IntensityUnit],
) -> Optional[Decimal]:
    canonical_intensity = exercise_set.canonical_intensity
    canonical_unit = intensity_units_by_id.get(exercise_set.canonical_intensity_unit_id)

    if canonical_intensity is None:
        canonical_intensity, canonical_unit_key = normalize_intensity_for_storage(
            exercise_set.intensity,
            exercise_set.intensity_unit,
        )
        canonical_unit = next(
            (
                unit
                for unit in intensity_units_by_id.values()
                if unit.abbreviation.lower() == canonical_unit_key
            ),
            None,
        )

    return convert_intensity_value(
        canonical_intensity,
        canonical_unit,
        stats_intensity_unit,
    )


def _get_constraint_name(error: IntegrityError) -> Optional[str]:
    if error.orig is None:
        return None

    diag = getattr(error.orig, "diag", None)
    if diag is not None:
        constraint_name = getattr(diag, "constraint_name", None)
        if constraint_name:
            return constraint_name

    return getattr(error.orig, "constraint_name", None)


def _map_exercise_integrity_error(
    error: IntegrityError,
) -> Optional[DomainValidationError]:
    constraint_name = _get_constraint_name(error)
    error_message = str(error.orig) if error.orig is not None else str(error)
    lowered = error_message.lower()

    if (
        constraint_name == "fk_exercises_exercise_type_id_exercise_types"
        or constraint_name == "exercises_exercise_type_id_fkey"
        or ("exercise_type_id" in error_message and "foreign key constraint" in lowered)
    ):
        return DomainValidationError.invalid_reference(field="exercise_type_id")

    if (
        constraint_name == "fk_exercises_workout_id_workouts"
        or constraint_name == "exercises_workout_id_fkey"
        or ("workout_id" in error_message and "foreign key constraint" in lowered)
    ):
        return DomainValidationError.invalid_reference(field="workout_id")

    return None


def _exercise_set_sort_key(exercise_set: ExerciseSet) -> tuple[int, int]:
    # Position is authoritative per RFC 0010. id is a deterministic tie-breaker
    # for the rare case of a gap-free duplicate (shouldn't occur with the unique
    # partial index, but keeps the sort stable).
    position = exercise_set.position if exercise_set.position is not None else 0
    return (position, exercise_set.id)


def _sort_loaded_exercise_sets(exercises: List[Exercise]) -> List[Exercise]:
    for exercise in exercises:
        exercise.exercise_sets = sorted(
            exercise.exercise_sets,
            key=_exercise_set_sort_key,
        )
    return exercises


async def get_exercise_by_id(
    session: AsyncSession, exercise_id: int
) -> Optional[Exercise]:
    """Get an exercise by ID with relationships loaded"""
    result = await session.execute(
        select(Exercise)
        .options(
            joinedload(Exercise.exercise_type)
            .selectinload(ExerciseType.exercise_muscles)
            .joinedload(ExerciseMuscle.muscle)
            .joinedload(Muscle.muscle_group),
            selectinload(
                Exercise.exercise_sets.and_(ExerciseSet.deleted_at.is_(None))
            ).joinedload(ExerciseSet.intensity_unit),
        )
        .where(Exercise.id == exercise_id, Exercise.deleted_at.is_(None))
    )
    exercise = result.scalar_one_or_none()
    if exercise is None:
        return None

    return _sort_loaded_exercise_sets([exercise])[0]


async def get_muscle_groups(session: AsyncSession) -> List[MuscleGroup]:
    """Get all muscle groups ordered alphabetically."""
    result = await session.execute(select(MuscleGroup).order_by(MuscleGroup.name))
    return result.scalars().all()


async def get_exercises_for_workout(
    session: AsyncSession, workout_id: int
) -> List[Exercise]:
    """Get all exercises for a specific workout (excluding soft-deleted sets)"""
    result = await session.execute(
        select(Exercise)
        .options(
            joinedload(Exercise.exercise_type)
            .selectinload(ExerciseType.exercise_muscles)
            .joinedload(ExerciseMuscle.muscle)
            .joinedload(Muscle.muscle_group),
            selectinload(
                Exercise.exercise_sets.and_(ExerciseSet.deleted_at.is_(None))
            ).joinedload(ExerciseSet.intensity_unit),
        )
        .where(Exercise.workout_id == workout_id, Exercise.deleted_at.is_(None))
        .order_by(Exercise.id.asc())
    )
    return _sort_loaded_exercise_sets(result.scalars().all())


async def get_recent_exercises_by_type(
    session: AsyncSession,
    exercise_type_id: int,
    user_id: int,
    limit: int = 1,
) -> List[Exercise]:
    """Get the most recent non-deleted exercises of a specific type for a user with sets and units loaded."""
    matching_exercise_exists = (
        select(1)
        .where(
            Exercise.workout_id == Workout.id,
            Exercise.exercise_type_id == exercise_type_id,
            Exercise.deleted_at.is_(None),
        )
        .exists()
    )

    workout_subquery = (
        select(
            Workout.id.label("workout_id"),
            Workout.start_time.label("workout_start_time"),
        )
        .where(
            Workout.owner_id == user_id,
            matching_exercise_exists,
        )
        .order_by(Workout.start_time.desc().nullslast(), Workout.id.desc())
        .limit(limit)
        .subquery()
    )

    result = await session.execute(
        select(Exercise)
        .join(workout_subquery, Exercise.workout_id == workout_subquery.c.workout_id)
        .options(
            joinedload(Exercise.exercise_type),
            joinedload(Exercise.workout),
            selectinload(
                Exercise.exercise_sets.and_(ExerciseSet.deleted_at.is_(None))
            ).joinedload(ExerciseSet.intensity_unit),
        )
        .where(
            Exercise.exercise_type_id == exercise_type_id,
            Exercise.deleted_at.is_(None),
        )
        .order_by(
            workout_subquery.c.workout_start_time.desc().nullslast(),
            workout_subquery.c.workout_id.desc(),
            Exercise.created_at.asc(),
            Exercise.id.asc(),
        )
    )
    exercises = result.scalars().all()
    return _sort_loaded_exercise_sets(list(exercises))


async def get_latest_exercise_by_type(
    session: AsyncSession,
    exercise_type_id: int,
    user_id: int,
) -> Optional[Exercise]:
    """Get the most recent non-deleted exercise of a specific type for a user with sets and units loaded."""
    result = await session.execute(
        select(Exercise)
        .join(Workout, Exercise.workout_id == Workout.id)
        .options(
            joinedload(Exercise.exercise_type),
            joinedload(Exercise.workout),
            selectinload(
                Exercise.exercise_sets.and_(ExerciseSet.deleted_at.is_(None))
            ).joinedload(ExerciseSet.intensity_unit),
        )
        .where(
            Exercise.exercise_type_id == exercise_type_id,
            Exercise.deleted_at.is_(None),
            Workout.owner_id == user_id,
        )
        .order_by(
            Workout.start_time.desc().nullslast(),
            Workout.id.desc(),
            Exercise.id.desc(),
        )
        .limit(1)
    )
    exercise = result.scalar_one_or_none()
    if exercise is None:
        return None
    return _sort_loaded_exercise_sets([exercise])[0]


async def create_exercise(
    session: AsyncSession,
    exercise_create: ExerciseCreate,
    *,
    user_id: Optional[int] = None,
    is_admin: bool = False,
) -> Exercise:
    """Create a new exercise"""
    if user_id is not None:
        visible_exercise_type = await get_exercise_type_by_id(
            session,
            exercise_create.exercise_type_id,
            user_id=user_id,
            is_admin=is_admin,
        )
        if visible_exercise_type is None:
            raise DomainValidationError.invalid_reference(field="exercise_type_id")

    exercise = Exercise(**exercise_create.dict())
    session.add(exercise)

    try:
        # Increment the times_used count for the selected exercise type
        await session.execute(
            update(ExerciseType)
            .where(ExerciseType.id == exercise_create.exercise_type_id)
            .values(times_used=ExerciseType.times_used + 1)
        )
        await session.commit()
    except IntegrityError as e:
        await session.rollback()
        mapped_error = _map_exercise_integrity_error(e)
        if mapped_error:
            raise mapped_error from e
        raise
    await session.refresh(exercise)

    # Fetch the exercise with eager loading for the response
    result = await session.execute(
        select(Exercise)
        .options(
            joinedload(Exercise.exercise_type)
            .selectinload(ExerciseType.exercise_muscles)
            .joinedload(ExerciseMuscle.muscle)
            .joinedload(Muscle.muscle_group),
            selectinload(
                Exercise.exercise_sets.and_(ExerciseSet.deleted_at.is_(None))
            ).joinedload(ExerciseSet.intensity_unit),
        )
        .where(Exercise.id == exercise.id)
    )
    return result.scalar_one()


# Exercise Type CRUD operations
async def get_exercise_types(
    session: AsyncSession,
    name: Optional[str] = None,
    muscle_group_id: Optional[int] = None,
    order_by: str = "usage",
    offset: int = 0,
    limit: int = 100,
    user_id: Optional[int] = None,
    is_admin: bool = False,
    released_only: bool = False,
    exact_name: bool = False,
) -> PaginatedExerciseTypesResponse:
    """Get all exercise types with optional filtering, ordering and pagination"""
    if exact_name and (name is None or not name.strip(_NAME_WHITESPACE)):
        return _build_paginated_exercise_types_response(
            exercise_types=[],
            next_cursor=None,
            offset=offset,
            limit=limit,
            name=name,
            muscle_group_id=muscle_group_id,
            order_by=order_by,
        )

    visibility_clause = _exercise_type_visibility_clause(
        user_id=user_id,
        is_admin=is_admin,
        released_only=released_only,
    )
    query = (
        select(ExerciseType)
        .options(_exercise_type_relationship_option(deep=False))
        .where(visibility_clause)
    )
    if muscle_group_id is not None:
        query = query.where(
            ExerciseType.exercise_muscles.any(
                ExerciseMuscle.muscle.has(Muscle.muscle_group_id == muscle_group_id)
            )
        )

    if name:
        with tracer.start_as_current_span(
            "exercises.crud.get_exercise_types.fetch_candidates"
        ) as span:
            if not exact_name:
                span.set_attribute(
                    "exercise_types.search.candidate_limit", MAX_FUZZY_SEARCH_RESULTS
                )
            exact_name_expr = func.lower(
                func.btrim(ExerciseType.name, _NAME_WHITESPACE)
            ) == func.lower(func.btrim(name, _NAME_WHITESPACE))
            candidate_query = select(
                ExerciseType.id,
                ExerciseType.name,
                ExerciseType.status,
                ExerciseType.owner_id,
                ExerciseType.updated_at,
                exact_name_expr.label("matches_exact_name"),
            ).where(visibility_clause)
            if muscle_group_id is not None:
                candidate_query = candidate_query.where(
                    ExerciseType.exercise_muscles.any(
                        ExerciseMuscle.muscle.has(
                            Muscle.muscle_group_id == muscle_group_id
                        )
                    )
                )
            if exact_name:
                candidate_query = candidate_query.where(exact_name_expr)
            else:
                candidate_query = candidate_query.order_by(
                    case((exact_name_expr, 0), else_=1)
                ).limit(MAX_FUZZY_SEARCH_RESULTS)
            result = await session.execute(candidate_query)
            candidate_rows = result.all()
            span.set_attribute(
                "exercise_types.search.candidate_count", len(candidate_rows)
            )

        # Quick path: exact (case-insensitive) name match for determinism
        exact_match_ids = [
            row.id
            for row in sorted(
                (row for row in candidate_rows if row.matches_exact_name),
                key=lambda row: _exact_match_sort_key(
                    status=row.status,
                    owner_id=row.owner_id,
                    updated_at=row.updated_at,
                    exercise_type_id=row.id,
                    user_id=user_id,
                ),
            )
        ]
        if exact_match_ids or exact_name:
            total_results = len(exact_match_ids)
            paged_exact_match_ids = exact_match_ids[offset : offset + limit]
            exercise_types = await _hydrate_exercise_types_by_ids(
                session,
                paged_exact_match_ids,
                user_id=user_id,
                is_admin=is_admin,
                released_only=released_only,
            )
            next_cursor = _next_cursor_for_page(offset, limit, total_results)
            return _build_paginated_exercise_types_response(
                exercise_types=exercise_types,
                next_cursor=next_cursor,
                offset=offset,
                limit=limit,
                name=name,
                muscle_group_id=muscle_group_id,
                order_by=order_by,
            )

        # Filter out None/empty names to avoid TypeError from thefuzz
        valid_candidates = [
            (row.id, row.name)
            for row in candidate_rows
            if isinstance(row.name, str) and row.name.strip()
        ]

        # Use name->id mapping and pass only names to thefuzz to avoid tuple-order
        # differences across versions when passing a dict. Map back to ids afterward.
        name_to_id = {
            str(candidate_name): exercise_type_id
            for exercise_type_id, candidate_name in valid_candidates
        }
        candidate_names = list(name_to_id.keys())

        with tracer.start_as_current_span(
            "exercises.crud.get_exercise_types.fuzzy_matching"
        ) as span:
            span.set_attribute(
                "exercise_types.search.valid_candidate_count", len(candidate_names)
            )
            matches = process.extractBests(
                name,
                candidate_names,
                scorer=fuzz.WRatio,  # Using WRatio for better overall matching
                score_cutoff=FUZZY_SCORE_CUTOFF,
                limit=min(
                    limit * 3, 100
                ),  # Get more candidates than needed, but cap at 100
            )
            span.set_attribute("exercise_types.search.match_count", len(matches))
        logger.debug(
            "Computed fuzzy exercise type matches query=%r count=%s",
            name,
            len(matches),
        )
        if matches:
            # Create a score lookup by ID
            score_lookup = {
                name_to_id[m[0]]: m[1] for m in matches if m and m[0] in name_to_id
            }

            # Simple sort key function that prioritizes:
            # 1. Starts with query (case-insensitive)
            # 2. Contains query (case-insensitive)
            # 3. Higher fuzzy score
            # 4. Alphabetical for deterministic order
            query_lower = name.lower()

            def _sort_key(t):
                name_lower = t[1].lower()
                starts_with = 0 if name_lower.startswith(query_lower) else 1
                contains = 0 if query_lower in name_lower else 1
                return (starts_with, contains, -score_lookup[t[0]], name_lower)

            sorted_matches = sorted(
                (
                    (matched_id, candidate_name)
                    for candidate_name, matched_id in name_to_id.items()
                    if matched_id in score_lookup
                ),
                key=_sort_key,
            )
            matched_ids = [matched_id for matched_id, _ in sorted_matches]

            # Apply pagination
            total_results = len(matched_ids)
            paged_matched_ids = matched_ids[offset : offset + limit]
            exercise_types = await _hydrate_exercise_types_by_ids(
                session,
                paged_matched_ids,
                user_id=user_id,
                is_admin=is_admin,
                released_only=released_only,
            )
            next_cursor = _next_cursor_for_page(offset, limit, total_results)
        else:
            exercise_types = []
            next_cursor = None
    else:
        # Original pagination logic when no name is provided
        if order_by == "usage":
            query = query.order_by(desc(ExerciseType.times_used), ExerciseType.name)
        elif order_by == "name":
            query = query.order_by(ExerciseType.name)
        else:
            query = query.order_by(desc(ExerciseType.times_used), ExerciseType.name)

        result = await session.execute(query.offset(offset).limit(limit))
        exercise_types = result.unique().scalars().all()
        next_cursor = offset + limit if len(exercise_types) == limit else None

    return _build_paginated_exercise_types_response(
        exercise_types=exercise_types,
        next_cursor=next_cursor,
        offset=offset,
        limit=limit,
        name=name,
        muscle_group_id=muscle_group_id,
        order_by=order_by,
    )


async def get_exercise_type_by_id(
    session: AsyncSession,
    exercise_type_id: int,
    *,
    user_id: Optional[int] = None,
    is_admin: bool = False,
    released_only: bool = False,
) -> Optional[ExerciseType]:
    """Get an exercise type by ID with relationships loaded"""
    result = await session.execute(
        select(ExerciseType)
        .options(
            joinedload(ExerciseType.exercise_muscles)
            .joinedload(ExerciseMuscle.muscle)
            .joinedload(Muscle.muscle_group)
        )
        .where(
            ExerciseType.id == exercise_type_id,
            _exercise_type_visibility_clause(
                user_id=user_id,
                is_admin=is_admin,
                released_only=released_only,
            ),
        )
    )
    return result.unique().scalar_one_or_none()


async def get_similar_exercise_types(
    session: AsyncSession,
    exercise_type: ExerciseType,
    *,
    limit: int = 3,
) -> tuple[list[dict[str, Any]], str]:
    """Get released exercise types similar to the provided exercise type."""
    primary_muscle_ids = sorted(
        {
            exercise_muscle.muscle_id
            for exercise_muscle in exercise_type.exercise_muscles
            if exercise_muscle.is_primary and exercise_muscle.muscle_id is not None
        }
    )
    primary_muscle_group_ids = sorted(
        {
            exercise_muscle.muscle.muscle_group_id
            for exercise_muscle in exercise_type.exercise_muscles
            if exercise_muscle.is_primary
            and exercise_muscle.muscle is not None
            and exercise_muscle.muscle.muscle_group_id is not None
        }
    )

    if not primary_muscle_ids:
        return [], "no_primary_muscle"

    sort_columns = (
        desc(ExerciseType.times_used),
        ExerciseType.name.asc(),
        ExerciseType.id.asc(),
    )

    primary_match_ids = (
        (
            await session.execute(
                select(ExerciseType.id)
                .where(
                    ExerciseType.status == ExerciseType.ExerciseTypeStatus.released,
                    ExerciseType.id != exercise_type.id,
                    ExerciseType.exercise_muscles.any(
                        and_(
                            ExerciseMuscle.is_primary.is_(True),
                            ExerciseMuscle.muscle_id.in_(primary_muscle_ids),
                        )
                    ),
                )
                .order_by(*sort_columns)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    backfill_ids: list[int] = []
    remaining = limit - len(primary_match_ids)
    if remaining > 0 and primary_muscle_group_ids:
        excluded_ids = [exercise_type.id, *primary_match_ids]
        backfill_ids = (
            (
                await session.execute(
                    select(ExerciseType.id)
                    .where(
                        ExerciseType.status == ExerciseType.ExerciseTypeStatus.released,
                        ExerciseType.id.not_in(excluded_ids),
                        ExerciseType.exercise_muscles.any(
                            and_(
                                ExerciseMuscle.is_primary.is_(True),
                                ExerciseMuscle.muscle.has(
                                    Muscle.muscle_group_id.in_(primary_muscle_group_ids)
                                ),
                            )
                        ),
                    )
                    .order_by(*sort_columns)
                    .limit(remaining)
                )
            )
            .scalars()
            .all()
        )

    ordered_ids = [*primary_match_ids, *backfill_ids]
    hydrated_matches = await _hydrate_exercise_types_by_ids(
        session,
        ordered_ids,
        released_only=True,
    )
    primary_match_id_set = set(primary_match_ids)

    return (
        [
            {
                "exercise_type": similar_exercise_type,
                "match_reason": (
                    "same_primary_muscle"
                    if similar_exercise_type.id in primary_match_id_set
                    else "same_primary_muscle_group"
                ),
            }
            for similar_exercise_type in hydrated_matches
        ],
        "same_primary_muscle_then_group_by_times_used",
    )


async def create_exercise_type(
    session: AsyncSession,
    exercise_type_create: ExerciseTypeCreate,
    *,
    owner_id: Optional[int] = None,
    status: Optional[ExerciseType.ExerciseTypeStatus] = None,
) -> ExerciseType:
    """Create a new exercise type"""
    resolved_status = status or (
        ExerciseType.ExerciseTypeStatus.candidate
        if owner_id is not None
        else ExerciseType.ExerciseTypeStatus.released
    )
    now = datetime.now(timezone.utc)
    exercise_type: Optional[ExerciseType] = None

    try:
        # Create base ExerciseType instance
        exercise_type = ExerciseType(
            name=exercise_type_create.name,
            description=exercise_type_create.description,
            default_intensity_unit=exercise_type_create.default_intensity_unit,
            owner_id=owner_id,
            status=resolved_status,
            instructions=exercise_type_create.instructions,
            equipment=exercise_type_create.equipment,
            category=exercise_type_create.category,
            released_at=(
                now
                if resolved_status == ExerciseType.ExerciseTypeStatus.released
                else None
            ),
        )
        session.add(exercise_type)
        await session.flush()

        # If muscle IDs were provided, fetch and associate them
        await _replace_exercise_type_muscles(
            session,
            exercise_type,
            exercise_type_create.muscle_ids,
            primary_muscle_id=exercise_type_create.primary_muscle_id,
        )
        await _refresh_thumbnail_key(session, exercise_type)
        await session.commit()
        await session.refresh(exercise_type)

        # Eagerly load muscles and muscle_group relationships for response serialization
        result = await session.execute(
            select(ExerciseType)
            .options(_exercise_type_relationship_option(deep=True))
            .where(ExerciseType.id == exercise_type.id)
        )
        return result.unique().scalar_one()
    except IntegrityError:
        await session.rollback()
        duplicate_query = select(ExerciseType).where(
            ExerciseType.name.ilike(exercise_type_create.name)
        )
        if (
            owner_id is not None
            and resolved_status in NON_RELEASED_EXERCISE_TYPE_STATUSES
        ):
            duplicate_query = duplicate_query.where(
                ExerciseType.owner_id == owner_id,
                ExerciseType.status.in_(NON_RELEASED_EXERCISE_TYPE_STATUSES),
            )
        elif resolved_status == ExerciseType.ExerciseTypeStatus.released:
            duplicate_query = duplicate_query.where(
                ExerciseType.status == ExerciseType.ExerciseTypeStatus.released
            )

        dup = await session.execute(duplicate_query)
        existing = dup.unique().scalar_one_or_none()
        if existing is None:
            raise

        # Use deep loading to ensure taxonomy data is present for the response
        # even if the TaxonomyCache hasn't been warmed by the caller.
        result = await session.execute(
            select(ExerciseType)
            .options(_exercise_type_relationship_option(deep=True))
            .where(ExerciseType.id == existing.id)
        )
        return result.unique().scalar_one()


async def update_exercise_type(
    session: AsyncSession,
    exercise_type: ExerciseType,
    exercise_type_update,
) -> ExerciseType:
    """Update an existing exercise type and reload relationships."""
    update_data = exercise_type_update.model_dump(exclude_unset=True)
    muscle_ids = update_data.pop("muscle_ids", None)
    primary_muscle_id = update_data.pop("primary_muscle_id", None)

    for field, value in update_data.items():
        setattr(exercise_type, field, value)

    await _replace_exercise_type_muscles(
        session,
        exercise_type,
        muscle_ids,
        primary_muscle_id=primary_muscle_id,
    )

    try:
        # Flushes, so name conflicts surface here and get rolled back below.
        await _refresh_thumbnail_key(session, exercise_type)
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise

    session.expire(exercise_type, ["exercise_muscles"])
    # Use deep loading to ensure taxonomy data is present for the response
    # even if the TaxonomyCache hasn't been warmed by the caller.
    result = await session.execute(
        select(ExerciseType)
        .execution_options(populate_existing=True)
        .options(_exercise_type_relationship_option(deep=True))
        .where(ExerciseType.id == exercise_type.id)
    )
    return result.unique().scalar_one()


async def request_exercise_type_evaluation(
    session: AsyncSession,
    exercise_type: ExerciseType,
) -> ExerciseType:
    exercise_type.status = ExerciseType.ExerciseTypeStatus.in_review
    exercise_type.review_requested_at = datetime.now(timezone.utc)

    await session.commit()
    await session.refresh(exercise_type)
    return await get_exercise_type_by_id(
        session,
        exercise_type.id,
        user_id=exercise_type.owner_id,
    )


async def get_exercise_type_review_queue(session: AsyncSession) -> list[ExerciseType]:
    result = await session.execute(
        select(ExerciseType)
        .options(_exercise_type_relationship_option(deep=False))
        .where(ExerciseType.status == ExerciseType.ExerciseTypeStatus.in_review)
        .order_by(desc(ExerciseType.review_requested_at), ExerciseType.id.desc())
    )
    return result.unique().scalars().all()


async def release_exercise_type(
    session: AsyncSession,
    exercise_type: ExerciseType,
    *,
    reviewer_id: int,
    review_notes: Optional[str] = None,
) -> ExerciseType:
    now = datetime.now(timezone.utc)
    exercise_type.status = ExerciseType.ExerciseTypeStatus.released
    exercise_type.released_at = exercise_type.released_at or now
    exercise_type.reviewed_by = reviewer_id
    exercise_type.review_notes = review_notes

    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise

    return await get_exercise_type_by_id(
        session,
        exercise_type.id,
        is_admin=True,
    )


# Intensity Unit CRUD operations
async def get_intensity_units(session: AsyncSession) -> List[IntensityUnit]:
    """Get all intensity units"""
    result = await session.execute(select(IntensityUnit))
    return result.unique().scalars().all()


async def get_muscles(session: AsyncSession) -> List[Muscle]:
    """Get all muscles ordered for taxonomy pickers."""
    result = await session.execute(
        select(Muscle)
        .options(joinedload(Muscle.muscle_group))
        .join(Muscle.muscle_group)
        .order_by(MuscleGroup.name.asc(), Muscle.name.asc())
    )
    return result.unique().scalars().all()


async def get_visible_exercise_type_ids(
    session: AsyncSession,
    exercise_type_ids: list[int],
    *,
    user_id: Optional[int],
    is_admin: bool = False,
    released_only: bool = False,
) -> set[int]:
    if not exercise_type_ids:
        return set()

    result = await session.execute(
        select(ExerciseType.id).where(
            ExerciseType.id.in_(exercise_type_ids),
            _exercise_type_visibility_clause(
                user_id=user_id,
                is_admin=is_admin,
                released_only=released_only,
            ),
        )
    )
    return set(result.scalars().all())


async def get_exercise_type_stats(
    session: AsyncSession,
    exercise_type_id: int,
    user_id: int,
    *,
    exercise_type: Optional[ExerciseType] = None,
    metrics_version: int = 1,
) -> Dict[str, Any]:
    """Get exercise type statistics with optimized database queries"""

    # Get the exercise type first to get the default intensity unit
    if exercise_type is None:
        exercise_type = await get_exercise_type_by_id(
            session,
            exercise_type_id,
            user_id=user_id,
        )

    if not exercise_type:
        return {
            "progressiveOverload": [],
            "lastWorkout": None,
            "personalBest": None,
            "totalSets": 0,
            "intensityUnit": None,
        }

    intensity_units_result = await session.execute(select(IntensityUnit))
    intensity_units = intensity_units_result.scalars().all()
    intensity_units_by_id = {unit.id: unit for unit in intensity_units}

    stats_intensity_unit = intensity_units_by_id.get(
        exercise_type.default_intensity_unit
    )

    # For now, use a hybrid approach - fetch exercises but use some optimized queries
    exercises_result = await session.execute(
        select(Exercise)
        .join(Workout, Exercise.workout_id == Workout.id)
        .options(
            selectinload(
                Exercise.exercise_sets.and_(ExerciseSet.deleted_at.is_(None))
            ).selectinload(ExerciseSet.intensity_unit),
            joinedload(Exercise.workout),
        )
        .where(
            Exercise.exercise_type_id == exercise_type_id,
            Exercise.deleted_at.is_(None),
            Workout.owner_id == user_id,
        )
        .order_by(Exercise.created_at.desc(), Exercise.id.desc())
    )
    exercises = exercises_result.unique().scalars().all()

    if not exercises:
        empty_stats = {
            "progressiveOverload": [],
            "lastWorkout": None,
            "personalBest": None,
            "totalSets": 0,
            "intensityUnit": {
                "id": stats_intensity_unit.id,
                "name": stats_intensity_unit.name,
                "abbreviation": stats_intensity_unit.abbreviation,
            }
            if stats_intensity_unit
            else None,
        }
        if metrics_version == 2:
            empty_stats.update(
                metricsVersion=2,
                sidePersonalBests={},
                sessions=[],
                exclusions={
                    "incompleteSets": 0,
                    "incompatibleLoadSets": 0,
                    "missingLoadSets": 0,
                },
            )
        return empty_stats

    if stats_intensity_unit is None:
        first_set_with_unit = next(
            (
                exercise_set
                for exercise in exercises
                for exercise_set in exercise.exercise_sets
                if exercise_set.intensity_unit is not None
            ),
            None,
        )
        if first_set_with_unit is not None:
            stats_intensity_unit = first_set_with_unit.intensity_unit

    if metrics_version == 2:
        user_timezone = (
            await session.scalar(select(User.timezone).where(User.id == user_id))
            or "UTC"
        )
        try:
            display_timezone = ZoneInfo(user_timezone)
        except ZoneInfoNotFoundError:
            display_timezone = ZoneInfo("UTC")

        sessions: dict[int, dict[str, Any]] = {}
        exclusions = {
            "incompleteSets": 0,
            "incompatibleLoadSets": 0,
            "missingLoadSets": 0,
        }
        side_personal_bests: dict[str, dict[str, Any]] = {}
        for exercise in exercises:
            workout = exercise.workout
            session_data = sessions.setdefault(
                workout.id,
                {
                    "dateTime": workout.start_time or workout.created_at,
                    "sets": 0,
                    "reps": 0,
                    "volume": Decimal("0"),
                    "maxWeight": Decimal("0"),
                    "sides": {},
                },
            )
            for exercise_set in exercise.exercise_sets:
                if not exercise_set.done:
                    exclusions["incompleteSets"] += 1
                    continue
                # null means the user did not tag a side; treat as "both" since
                # any unilateral work would have been explicitly tagged left/right.
                side_key = exercise_set.side or "both"
                side_data = session_data["sides"].setdefault(
                    side_key,
                    {
                        "sets": 0,
                        "reps": 0,
                        "volume": Decimal("0"),
                        "maxWeight": Decimal("0"),
                        "loadExcludedSets": 0,
                    },
                )
                reps = exercise_set.reps or 0
                session_data["sets"] += 1
                session_data["reps"] += reps
                side_data["sets"] += 1
                side_data["reps"] += reps
                if exercise_set.intensity is None:
                    exclusions["missingLoadSets"] += 1
                    side_data["loadExcludedSets"] += 1
                    continue
                if not are_intensity_units_compatible(
                    exercise_set.intensity_unit, stats_intensity_unit
                ):
                    exclusions["incompatibleLoadSets"] += 1
                    side_data["loadExcludedSets"] += 1
                    continue
                converted = _get_stats_intensity_value(
                    exercise_set,
                    intensity_units_by_id=intensity_units_by_id,
                    stats_intensity_unit=stats_intensity_unit,
                )
                if converted is None:
                    side_data["loadExcludedSets"] += 1
                    continue
                volume = converted * reps
                session_data["volume"] += volume
                session_data["maxWeight"] = max(session_data["maxWeight"], converted)
                side_data["volume"] += volume
                side_data["maxWeight"] = max(side_data["maxWeight"], converted)
                if exercise_set.reps is None:
                    continue
                current_best = side_personal_bests.get(side_key)
                if current_best is None or is_new_personal_best(
                    converted,
                    reps,
                    exercise_set.rir,
                    current_best["_weight"],
                    current_best["reps"],
                    current_best["_rir"],
                ):
                    side_personal_bests[side_key] = {
                        "date": (workout.start_time or workout.created_at).isoformat(),
                        "weight": _serialize_numeric(converted),
                        "reps": reps,
                        "volume": _serialize_numeric(volume),
                        "rpe": _serialize_numeric(exercise_set.rpe)
                        if exercise_set.rpe is not None
                        else None,
                        "rir": _serialize_numeric(exercise_set.rir)
                        if exercise_set.rir is not None
                        else None,
                        "_weight": converted,
                        "_rir": exercise_set.rir,
                    }

        # Planned/empty exercises are not performance sessions, but their
        # incomplete sets still contribute to the exclusion count above.
        sessions = {
            workout_id: item
            for workout_id, item in sessions.items()
            if item["sets"] > 0
        }
        ordered_sessions = sorted(sessions.values(), key=lambda item: item["dateTime"])
        daily: dict[str, dict[str, Any]] = {}
        for item in ordered_sessions:
            date_key = item["dateTime"].astimezone(display_timezone).date().isoformat()
            bucket = daily.setdefault(
                date_key,
                {
                    "maxWeight": Decimal("0"),
                    "totalVolume": Decimal("0"),
                    "reps": 0,
                    "sideBreakdown": {},
                },
            )
            bucket["maxWeight"] = max(bucket["maxWeight"], item["maxWeight"])
            bucket["totalVolume"] += item["volume"]
            bucket["reps"] += item["reps"]
            for side_key, side_data in item["sides"].items():
                target = bucket["sideBreakdown"].setdefault(
                    side_key,
                    {
                        "sets": 0,
                        "reps": 0,
                        "totalVolume": Decimal("0"),
                        "maxWeight": Decimal("0"),
                    },
                )
                target["sets"] += side_data["sets"]
                target["reps"] += side_data["reps"]
                target["totalVolume"] += side_data["volume"]
                target["maxWeight"] = max(target["maxWeight"], side_data["maxWeight"])

        progressive = []
        for date_key, item in daily.items():
            progressive.append(
                {
                    "date": date_key,
                    "maxWeight": _serialize_numeric(item["maxWeight"]),
                    "totalVolume": _serialize_numeric(item["totalVolume"]),
                    "reps": item["reps"],
                    "sideBreakdown": {
                        key: {
                            **value,
                            "totalVolume": _serialize_numeric(value["totalVolume"]),
                            "maxWeight": _serialize_numeric(value["maxWeight"]),
                        }
                        for key, value in item["sideBreakdown"].items()
                    },
                }
            )
        last = ordered_sessions[-1] if ordered_sessions else None
        cleaned_bests = {
            key: {
                field: value
                for field, value in best.items()
                if not field.startswith("_")
            }
            for key, best in side_personal_bests.items()
        }
        return {
            "metricsVersion": 2,
            "progressiveOverload": progressive,
            "lastWorkout": {
                "date": last["dateTime"].isoformat(),
                "sets": last["sets"],
                "totalReps": last["reps"],
                "maxWeight": _serialize_numeric(last["maxWeight"]),
                "totalVolume": _serialize_numeric(last["volume"]),
            }
            if last
            else None,
            "personalBest": None,
            "sidePersonalBests": cleaned_bests,
            "totalSets": sum(item["sets"] for item in ordered_sessions),
            "intensityUnit": {
                "id": stats_intensity_unit.id,
                "name": stats_intensity_unit.name,
                "abbreviation": stats_intensity_unit.abbreviation,
            }
            if stats_intensity_unit
            else None,
            "exclusions": exclusions,
            "sessions": [
                {
                    "workoutId": workout_id,
                    "date": item["dateTime"].isoformat(),
                    "sets": item["sets"],
                    "totalReps": item["reps"],
                    "maxWeight": _serialize_numeric(item["maxWeight"]),
                    "totalVolume": _serialize_numeric(item["volume"]),
                    "sideBreakdown": {
                        side: {
                            "sets": values["sets"],
                            "totalReps": values["reps"],
                            "maxWeight": _serialize_numeric(values["maxWeight"]),
                            "totalVolume": _serialize_numeric(values["volume"]),
                            "loadExcludedSets": values["loadExcludedSets"],
                        }
                        for side, values in item["sides"].items()
                    },
                }
                for workout_id, item in sorted(
                    sessions.items(), key=lambda entry: entry[1]["dateTime"]
                )
            ],
        }

    # Calculate progressive overload data (grouped by date)
    progressive_overload = []
    date_groups = {}

    for exercise in exercises:
        date = exercise.created_at.date()
        if date not in date_groups:
            date_groups[date] = {
                "maxWeight": Decimal("0"),
                "totalVolume": Decimal("0"),
                "totalReps": 0,
            }

        for exercise_set in exercise.exercise_sets:
            converted_intensity = _get_stats_intensity_value(
                exercise_set,
                intensity_units_by_id=intensity_units_by_id,
                stats_intensity_unit=stats_intensity_unit,
            )
            if converted_intensity:
                date_groups[date]["maxWeight"] = max(
                    date_groups[date]["maxWeight"], converted_intensity
                )
                if exercise_set.reps:
                    date_groups[date]["totalVolume"] += (
                        converted_intensity * exercise_set.reps
                    )
                    date_groups[date]["totalReps"] += exercise_set.reps

    for date, data in sorted(date_groups.items()):
        progressive_overload.append(
            {
                "date": date.isoformat(),
                "maxWeight": _serialize_numeric(data["maxWeight"]),
                "totalVolume": _serialize_numeric(data["totalVolume"]),
                "reps": data["totalReps"],
            }
        )

    last_exercise = exercises[0] if exercises else None
    last_workout = None
    if last_exercise:
        sets_count = len(last_exercise.exercise_sets)
        total_reps = sum(s.reps or 0 for s in last_exercise.exercise_sets)
        max_weight = max(
            (
                _get_stats_intensity_value(
                    s,
                    intensity_units_by_id=intensity_units_by_id,
                    stats_intensity_unit=stats_intensity_unit,
                )
                or Decimal("0")
                for s in last_exercise.exercise_sets
            ),
            default=Decimal("0"),
        )
        total_volume = sum(
            (
                (
                    (
                        _get_stats_intensity_value(
                            s,
                            intensity_units_by_id=intensity_units_by_id,
                            stats_intensity_unit=stats_intensity_unit,
                        )
                        or Decimal("0")
                    )
                    * (s.reps or 0)
                )
                for s in last_exercise.exercise_sets
            ),
            Decimal("0"),
        )

        last_workout = {
            "date": last_exercise.created_at.isoformat(),
            "sets": sets_count,
            "totalReps": total_reps,
            "maxWeight": _serialize_numeric(max_weight),
            "totalVolume": _serialize_numeric(total_volume),
        }

    # Get personal best (highest weight for single rep)
    personal_best = None
    best_weight = Decimal("0")
    best_reps = 0
    best_rir = None
    best_set = None
    best_exercise = None

    for exercise in exercises:
        for exercise_set in exercise.exercise_sets:
            converted_intensity = _get_stats_intensity_value(
                exercise_set,
                intensity_units_by_id=intensity_units_by_id,
                stats_intensity_unit=stats_intensity_unit,
            )
            if converted_intensity:
                is_new_pr = False
                if not best_set:
                    is_new_pr = True
                else:
                    is_new_pr = is_new_personal_best(
                        current_weight=converted_intensity,
                        current_reps=exercise_set.reps or 0,
                        current_rir=exercise_set.rir,
                        best_weight=best_weight,
                        best_reps=best_reps,
                        best_rir=best_rir,
                    )

                if is_new_pr:
                    best_weight = converted_intensity
                    best_reps = exercise_set.reps or 0
                    best_rir = exercise_set.rir
                    best_set = exercise_set
                    best_exercise = exercise

    if best_set:
        volume = best_weight * (best_reps)
        personal_best = {
            "date": best_exercise.created_at.isoformat(),
            "weight": _serialize_numeric(best_weight),
            "reps": best_reps,
            "volume": _serialize_numeric(volume),
            "rpe": _serialize_numeric(best_set.rpe)
            if best_set.rpe is not None
            else None,
            "rir": _serialize_numeric(best_set.rir)
            if best_set.rir is not None
            else None,
        }

    # Calculate total sets across all exercises
    total_sets = sum(len(exercise.exercise_sets) for exercise in exercises)

    return {
        "progressiveOverload": progressive_overload,
        "lastWorkout": last_workout,
        "personalBest": personal_best,
        "totalSets": total_sets,
        "intensityUnit": {
            "id": stats_intensity_unit.id,
            "name": stats_intensity_unit.name,
            "abbreviation": stats_intensity_unit.abbreviation,
        }
        if stats_intensity_unit
        else None,
    }


async def get_prior_side_stats(
    session: AsyncSession,
    exercise_type_ids: list[int],
    user_id: int,
    workout: Workout,
) -> Dict[int, Dict[str, Any]]:
    """Get display units and per-side history before a workout, batched by type.

    Follows the unit and exclusion rules of get_exercise_type_stats (metrics v2).
    """
    types_result = await session.execute(
        select(ExerciseType.id, ExerciseType.default_intensity_unit).where(
            ExerciseType.id.in_(exercise_type_ids),
            _exercise_type_visibility_clause(user_id=user_id, is_admin=False),
        )
    )
    unit_id_by_type = {row.id: row.default_intensity_unit for row in types_result}
    if not unit_id_by_type:
        return {}
    units_by_id = {unit.id: unit for unit in await get_intensity_units(session)}

    types_without_unit = [
        type_id for type_id, unit_id in unit_id_by_type.items() if unit_id is None
    ]
    if types_without_unit:
        fallback_result = await session.execute(
            select(Exercise.exercise_type_id, ExerciseSet.intensity_unit_id)
            .distinct(Exercise.exercise_type_id)
            .join(Workout, Exercise.workout_id == Workout.id)
            .join(ExerciseSet, ExerciseSet.exercise_id == Exercise.id)
            .where(
                Exercise.exercise_type_id.in_(types_without_unit),
                Exercise.deleted_at.is_(None),
                ExerciseSet.deleted_at.is_(None),
                Workout.owner_id == user_id,
            )
            .order_by(
                Exercise.exercise_type_id,
                Exercise.created_at.desc(),
                Exercise.id.desc(),
                ExerciseSet.position,
                ExerciseSet.id,
            )
        )
        unit_id_by_type.update(
            (row.exercise_type_id, row.intensity_unit_id) for row in fallback_result
        )

    stats: Dict[int, Dict[str, Any]] = {}
    for type_id, unit_id in unit_id_by_type.items():
        unit = units_by_id.get(unit_id)
        stats[type_id] = {
            "intensityUnit": {"abbreviation": unit.abbreviation} if unit else None,
            "sides": {},
        }

    performed_at = func.coalesce(Workout.start_time, Workout.created_at)
    prior = (
        select(
            Exercise.exercise_type_id,
            func.coalesce(ExerciseSet.side, "both").label("side"),
            performed_at.label("performed_at"),
            Exercise.workout_id,
            ExerciseSet.reps,
            ExerciseSet.intensity,
            ExerciseSet.intensity_unit_id,
            ExerciseSet.canonical_intensity,
            ExerciseSet.canonical_intensity_unit_id,
        )
        .join(Workout, Exercise.workout_id == Workout.id)
        .join(ExerciseSet, ExerciseSet.exercise_id == Exercise.id)
        .where(
            Exercise.exercise_type_id.in_(unit_id_by_type),
            Exercise.deleted_at.is_(None),
            ExerciseSet.deleted_at.is_(None),
            ExerciseSet.done.is_(True),
            Workout.owner_id == user_id,
            # Its stored start time may move earlier after the recap loads it.
            Workout.id != workout.id,
            performed_at < (workout.start_time or workout.created_at),
        )
        .subquery()
    )
    # Rows expose the attributes _get_stats_intensity_value reads from a set.
    set_unit = aliased(IntensityUnit, name="intensity_unit")

    def display_value(row) -> Optional[Decimal]:
        unit = units_by_id.get(unit_id_by_type[row.exercise_type_id])
        if row.intensity is None or not are_intensity_units_compatible(
            row.intensity_unit, unit
        ):
            return None
        return _get_stats_intensity_value(
            row, intensity_units_by_id=units_by_id, stats_intensity_unit=unit
        )

    # Rank only here: a window in the shared subquery would block filter pushdown.
    ranked = select(
        prior,
        func.dense_rank()
        .over(
            partition_by=(prior.c.exercise_type_id, prior.c.side),
            order_by=(prior.c.performed_at.desc(), prior.c.workout_id.desc()),
        )
        .label("session_rank"),
    ).subquery()
    latest_result = await session.execute(
        select(
            ranked.c.exercise_type_id,
            ranked.c.side,
            ranked.c.reps,
            ranked.c.intensity,
            ranked.c.canonical_intensity,
            ranked.c.canonical_intensity_unit_id,
            set_unit,
        )
        .join(set_unit, set_unit.id == ranked.c.intensity_unit_id)
        .where(ranked.c.session_rank == 1)
    )
    for row in latest_result:
        side_stats = stats[row.exercise_type_id]["sides"].setdefault(
            row.side,
            {
                "maxWeight": Decimal("0"),
                "totalVolume": Decimal("0"),
                "loadExcludedSets": 0,
                "allTimeMaxWeight": Decimal("0"),
            },
        )
        value = display_value(row)
        if value is None:
            side_stats["loadExcludedSets"] += 1
            continue
        side_stats["maxWeight"] = max(side_stats["maxWeight"], value)
        side_stats["totalVolume"] += value * (row.reps or 0)

    # Conversion is monotonic, so each stored unit's maximum can be converted
    # afterwards instead of converting every historical set.
    max_result = await session.execute(
        select(
            prior.c.exercise_type_id,
            prior.c.side,
            prior.c.canonical_intensity_unit_id,
            func.max(prior.c.intensity).label("intensity"),
            func.max(prior.c.canonical_intensity).label("canonical_intensity"),
            set_unit,
        )
        .join(set_unit, set_unit.id == prior.c.intensity_unit_id)
        .where(prior.c.intensity.is_not(None))
        .group_by(
            prior.c.exercise_type_id,
            prior.c.side,
            prior.c.canonical_intensity_unit_id,
            prior.c.canonical_intensity.is_(None),
            set_unit.id,
        )
    )
    for row in max_result:
        value = display_value(row)
        # A concurrent commit between the two reads can add an unseen side.
        side_stats = stats[row.exercise_type_id]["sides"].get(row.side)
        if value is not None and side_stats is not None:
            side_stats["allTimeMaxWeight"] = max(side_stats["allTimeMaxWeight"], value)

    return stats


async def soft_delete_exercise(session: AsyncSession, exercise_id: int) -> bool:
    """Soft delete an exercise and all its exercise sets by setting deleted_at timestamp"""
    exercise = await get_exercise_by_id(session, exercise_id)
    if not exercise:
        return False

    now = datetime.now(timezone.utc)

    # Soft delete the exercise
    exercise.deleted_at = now

    # Also soft delete all associated exercise sets that haven't been deleted yet
    await session.execute(
        update(ExerciseSet)
        .where(
            ExerciseSet.exercise_id == exercise_id,
            ExerciseSet.deleted_at.is_(None),
        )
        .values(deleted_at=now)
    )

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    return True


async def get_exercise_owner_id(
    session: AsyncSession, exercise_id: int
) -> Optional[int]:
    """Return the owner_id for the exercise's workout, or None if not found.

    This performs a lightweight join without loading full ORM graphs.
    """
    result = await session.execute(
        select(Workout.owner_id)
        .select_from(Exercise)
        .join(Workout, Exercise.workout_id == Workout.id)
        .where(Exercise.id == exercise_id)
    )
    return result.scalar_one_or_none()


async def verify_exercise_ownership(
    session: AsyncSession, exercise_id: int, user_id: int
) -> Optional[Exercise]:
    """Verify that an exercise belongs to the specified user (excluding soft-deleted)"""
    result = await session.execute(
        select(Exercise)
        .options(selectinload(Exercise.workout))
        .where(Exercise.id == exercise_id, Exercise.deleted_at.is_(None))
    )
    exercise = result.unique().scalar_one_or_none()

    if not exercise or exercise.workout.owner_id != user_id:
        return None

    return exercise
