import asyncio
import hashlib
import logging
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar, Dict, List, Literal, Optional
from uuid import uuid4

from langfuse import Langfuse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from src.chat.crud import (
    add_message_to_conversation,
    create_conversation,
    create_chat_attachment,
    get_stale_orphaned_chat_attachments,
    get_chat_attachment_by_id,
    get_conversation_by_id,
    get_user_conversations,
    update_chat_attachment_provider_ref,
)
from src.chat.llm_client import (
    TextChunkHandler,
    ContentPart,
    ConversationMessage,
    GeminiGenAIClient,
    LLMClient,
    ToolDefinition,
)
from src.chat.recommendations import (
    RankedRecommendation,
    RecommendationFilters,
    rank_recommendations,
)
from src.chat.schemas import (
    ChatExerciseSubstitutionItem,
    ChatExerciseSubstitutionSource,
    ChatExerciseSubstitutionsEvent,
    ChatRoutineCreatedEvent,
    ChatRoutineEventRoutine,
    ChatRoutineProgramRecommendationItem,
    ChatRoutineProgramRecommendedEvent,
    ChatRoutineRecommendationItem,
    ChatRoutineRecommendedEvent,
    ChatMessage,
    ChatMessagePart,
    ChatWorkoutCreatedEvent,
    ChatWorkoutEventWorkout,
    ConversationCreate,
    ConversationMessageCreate,
)
from src.core.config import settings
from src.core.llm_tracing import get_langfuse_client, start_langfuse_trace
from src.exercises.crud import (
    get_exercise_type_by_id,
    get_recent_exercises_by_type,
    get_exercise_types,
    get_similar_exercise_types as get_similar_exercise_type_matches,
    get_intensity_units,
)
from src.exercises.intensity_units import (
    DEFAULT_DURATION_SECONDS_FOR_SPEED_SETS,
    prefers_duration_for_intensity_unit,
)
from src.exercises.substitution_service import ExerciseSubstitutionService
from src.exercises.crud import get_exercises_for_workout
from src.exercises.set_display import format_set_summary
from src.routine_programs.crud import (
    get_public_program_exercises,
    get_visible_programs_summary,
)
from src.routines.crud import (
    get_public_routine_exercises,
    get_visible_routines_summary,
)
from src.routines.models import Routine
from src.routines.schemas import (
    AdminRoutineCreate,
    ExerciseTemplateCreate,
    SetTemplateCreate,
)
from src.routines.service import routine_service
from src.shared.image_uploads import sanitize_image_upload
from src.workouts.crud import (
    get_latest_workout_for_user,
    get_workout_by_date,
    get_workout_types,
)

logger = logging.getLogger(__name__)

# Gemini deletes uploaded files after 48 hours; refresh before that.
PROVIDER_FILE_MAX_AGE = timedelta(hours=47)
# Shared by all history uploads in a turn, so old images cannot stall the reply.
HISTORY_UPLOAD_TIMEOUT_SECONDS = 10


class LastExercisePerformanceArgs(BaseModel):
    exercise_name: str
    limit: int = Field(
        default=1,
        ge=1,
        le=5,
        description=(
            "Number of recent sessions to retrieve (e.g. 1 for last session, "
            "or up to 5 to compare to previous workouts or track progress)."
        ),
    )


class WorkoutSummaryArgs(BaseModel):
    workout_date: Optional[str] = Field(
        default=None,
        description=(
            "Date in YYYY-MM-DD format if the user asked about a specific day. "
            "Leave null or omitted to retrieve the most recent workout."
        ),
    )


class ExerciseSubstitutionArgs(BaseModel):
    exercise_name: str | None = Field(default=None, min_length=1)
    exercise_type_id: int | None = Field(default=None, ge=1)
    context_notes: str | None = None
    limit: int = Field(default=3, ge=1, le=3)

    @model_validator(mode="after")
    def validate_source(self) -> "ExerciseSubstitutionArgs":
        if self.exercise_name is None and self.exercise_type_id is None:
            raise ValueError("exercise_name or exercise_type_id is required")
        return self


_RECOMMENDATION_PAGE_SIZE = 1000
_RecommendationEquipment = Literal[
    "band",
    "barbell",
    "bench",
    "bodyweight",
    "cable",
    "dumbbell",
    "ez bar",
    "kettlebell",
    "machine",
    "pull-up bar",
    "smith machine",
]
_ExcludableEquipment = Literal[_RecommendationEquipment, "gym"]


class RoutineRecommendationArgs(BaseModel):
    # A misplaced limit must fail the call instead of being dropped.
    model_config = ConfigDict(
        extra="forbid",
        # Gemini tool declarations do not need this key.
        json_schema_extra=lambda schema: schema.pop("additionalProperties", None),
    )

    query: str = Field(..., min_length=1)
    goal: str | None = None
    experience_level: str | None = None
    available_equipment: list[_RecommendationEquipment] = Field(
        default_factory=list,
        description=(
            "Everything the user has, only when that limits what they can do. "
            "Use ['bodyweight'] for no equipment. Leave empty for a full gym, a mere "
            "preference, or when unknown."
        ),
    )
    excluded_equipment: list[_ExcludableEquipment] = Field(
        default_factory=list,
        description=(
            "Equipment or places the user cannot or will not use, e.g. 'gym' for "
            "'I can't go to the gym'. Do not include equipment they said is fine."
        ),
    )
    excluded_exercises: list[str] = Field(
        default_factory=list,
        description=(
            "Exercises, movements or training types to avoid, one per item, "
            "e.g. ['squat', 'lunge', 'cardio']."
        ),
    )
    days_per_week: int | None = Field(default=None, ge=1, le=7)
    session_length_minutes: int | None = Field(default=None, ge=1, le=300)
    constraints: str | None = Field(
        default=None,
        description=(
            "Injuries or other limits the fields above cannot express, e.g. "
            "'knee injury'. Leave empty if there are none."
        ),
    )
    limit: int = Field(default=3, ge=1, le=3)


class PersonalizedRoutineSetArgs(BaseModel):
    reps: int | None = Field(default=None, ge=1)
    duration_seconds: int | None = Field(default=None, ge=1)
    intensity: Decimal | None = None
    rpe: Decimal | None = None
    rir: Decimal | None = None
    intensity_unit: str | None = Field(default=None, min_length=1)

    TIME_KEYWORDS: ClassVar[tuple[str, ...]] = (
        "min",
        "mins",
        "minute",
        "minutes",
        "sec",
        "secs",
        "second",
        "seconds",
        "hr",
        "hrs",
        "hour",
        "hours",
    )

    @staticmethod
    def _extract_numbers(value: str) -> list[Decimal]:
        return [Decimal(match) for match in re.findall(r"\d+(?:\.\d+)?", value)]

    @classmethod
    def _extract_duration_seconds(cls, value: str) -> int | None:
        lowered = value.casefold()
        numbers = cls._extract_numbers(lowered)
        if not numbers:
            return None

        upper_bound = numbers[-1]
        if any(keyword in lowered for keyword in ("hour", "hr")):
            return int(upper_bound * Decimal("3600"))
        if any(keyword in lowered for keyword in ("min", "minute")):
            return int(upper_bound * Decimal("60"))
        if any(keyword in lowered for keyword in ("sec", "second")):
            return int(upper_bound)
        return None

    @classmethod
    def _normalize_reps_text(cls, value: str) -> int | None:
        lowered = value.strip().casefold()
        if not lowered:
            return None

        if any(keyword in lowered for keyword in cls.TIME_KEYWORDS):
            return None

        numbers = cls._extract_numbers(lowered)
        if not numbers:
            return None

        # The routine schema stores a single rep target, so preserve the upper
        # bound when the model emits a range such as 6-8.
        return int(numbers[-1])

    @classmethod
    def _normalize_optional_int(cls, value: Any) -> int | None:
        if value is None or isinstance(value, int):
            return value
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            if stripped.isdigit():
                return int(stripped)
        return value

    @classmethod
    def _normalize_optional_decimal(cls, value: Any) -> Decimal | None | Any:
        if value is None or isinstance(value, (Decimal, int, float)):
            return value
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None

            numbers = cls._extract_numbers(stripped)
            if not numbers:
                return value

            return numbers[-1]
        return value

    @staticmethod
    def _normalize_optional_string(value: Any) -> str | None | Any:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    @model_validator(mode="before")
    @classmethod
    def normalize_set_prescription(cls, obj: Any) -> Any:
        if not isinstance(obj, dict):
            return obj

        normalized = dict(obj)
        normalized["duration_seconds"] = cls._normalize_optional_int(
            normalized.get("duration_seconds")
        )
        normalized["intensity"] = cls._normalize_optional_decimal(
            normalized.get("intensity")
        )
        normalized["rpe"] = cls._normalize_optional_decimal(normalized.get("rpe"))
        normalized["rir"] = cls._normalize_optional_decimal(normalized.get("rir"))
        normalized["intensity_unit"] = cls._normalize_optional_string(
            normalized.get("intensity_unit")
        )
        reps = normalized.get("reps")
        if isinstance(reps, str):
            normalized_reps = cls._normalize_reps_text(reps)
            normalized["reps"] = normalized_reps
            if normalized.get("duration_seconds") is None and normalized_reps is None:
                normalized["duration_seconds"] = cls._extract_duration_seconds(reps)

        return normalized


class PersonalizedRoutineExerciseArgs(BaseModel):
    exercise_type_name: str = Field(..., min_length=1)
    sets: list[PersonalizedRoutineSetArgs] = Field(..., min_length=1)


class PersonalizedRoutineArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    goal_summary: str = Field(..., min_length=1)
    intended_use: str | None = None
    equipment_notes: str = Field(..., min_length=1)
    restrictions: str | None = None
    exercises: list[PersonalizedRoutineExerciseArgs] = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_strings(cls, obj: Any) -> Any:
        if not isinstance(obj, dict):
            return obj

        normalized = dict(obj)
        for field_name in ("description", "intended_use", "restrictions"):
            value = normalized.get(field_name)
            if isinstance(value, str):
                stripped = value.strip()
                normalized[field_name] = stripped or None
        return normalized


class ChatService:
    _LOOKUP_TOKEN_RE = re.compile(r"[^a-z0-9]+")
    _KNOWN_EQUIPMENT_KEYWORDS = ExerciseSubstitutionService.KNOWN_EQUIPMENT_KEYWORDS

    @staticmethod
    def _is_provider_busy_error(error_message: str) -> bool:
        lowered = error_message.casefold()
        busy_markers = (
            "429",
            "resourceexhausted",
            "503",
            "unavailable",
            "high demand",
            "try again later",
        )
        return any(marker in lowered for marker in busy_markers)

    @staticmethod
    def _format_optional_notes(label: str, notes: Optional[str]) -> str:
        if not notes:
            return ""
        return f"{label}: {notes}\n"

    def _default_success_message_from_events(self) -> str | None:
        if not self._pending_chat_events:
            return None

        latest_event = self._pending_chat_events[-1]
        if isinstance(latest_event, ChatRoutineCreatedEvent):
            return "I created a routine for you. You can review it below."
        if isinstance(latest_event, ChatWorkoutCreatedEvent):
            return "I logged your workout. You can open it below."
        if isinstance(latest_event, ChatExerciseSubstitutionsEvent):
            return "I found grounded substitutions for you. You can review them below."
        if isinstance(
            latest_event,
            (ChatRoutineRecommendedEvent, ChatRoutineProgramRecommendedEvent),
        ):
            return "I found grounded library recommendations for you. You can review them below."
        return None

    @classmethod
    def _format_set_summary(cls, exercise_set: Any) -> str:
        intensity_unit = getattr(exercise_set, "intensity_unit", None)
        rendered_summary = format_set_summary(
            reps=getattr(exercise_set, "reps", None),
            duration_seconds=getattr(exercise_set, "duration_seconds", None),
            intensity=getattr(exercise_set, "intensity", None),
            rpe=getattr(exercise_set, "rpe", None),
            rir=getattr(exercise_set, "rir", None),
            intensity_unit_abbreviation=getattr(intensity_unit, "abbreviation", None),
        )
        summary = f"  - Set {exercise_set.id}: {rendered_summary}\n"
        summary += cls._format_optional_notes(
            "    Set notes", getattr(exercise_set, "notes", None)
        )
        return summary

    @classmethod
    def _format_workout_with_exercises(
        cls, intro: str, workout: Any, exercises: List[Any]
    ) -> str:
        summary = f"{intro}\n"
        summary += cls._format_optional_notes(
            "Workout notes", getattr(workout, "notes", None)
        )

        for exercise in exercises:
            summary += f"- {exercise.exercise_type.name}\n"
            summary += cls._format_optional_notes(
                "  Exercise notes", getattr(exercise, "notes", None)
            )
            for exercise_set in exercise.exercise_sets:
                summary += cls._format_set_summary(exercise_set)

        return summary

    def __init__(
        self,
        user_id: int,
        session: Optional[AsyncSession] = None,
        llm_client: Optional[LLMClient] = None,
    ):
        self.user_id = user_id
        self.session = session
        self.langfuse = self._get_langfuse_client()
        self._llm_client = llm_client
        self._workout_saved_this_request = False
        self._routine_created_this_request = False
        self._exercise_substitutions_generated_this_request = False
        self._existing_routines_generated_this_request = False
        self._existing_routine_programs_generated_this_request = False
        self._pending_chat_events: list[
            ChatWorkoutCreatedEvent
            | ChatRoutineCreatedEvent
            | ChatRoutineRecommendedEvent
            | ChatRoutineProgramRecommendedEvent
            | ChatExerciseSubstitutionsEvent
        ] = []

    @classmethod
    def _normalize_lookup_value(cls, value: str) -> str:
        return cls._LOOKUP_TOKEN_RE.sub(" ", value.strip().casefold()).strip()

    @classmethod
    def _extract_equipment_preferences(
        cls,
        context_notes: str | None,
    ) -> tuple[set[str], set[str], bool]:
        return ExerciseSubstitutionService.extract_equipment_preferences(context_notes)

    @classmethod
    def _rerank_substitution_suggestions(
        cls,
        suggestions: list[dict[str, Any]],
        *,
        source_exercise: Any,
        context_notes: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        return ExerciseSubstitutionService.rerank_suggestions(
            suggestions,
            source_exercise=source_exercise,
            context_notes=context_notes,
            limit=limit,
        )

    @classmethod
    def _normalize_compact_lookup_value(cls, value: str) -> str:
        return cls._LOOKUP_TOKEN_RE.sub("", value.strip().casefold())

    @classmethod
    def _normalize_workout_type_value(cls, value: str) -> str:
        tokens = [
            token
            for token in cls._normalize_lookup_value(value).split()
            if token not in {"training", "workout", "session", "routine"}
        ]
        return " ".join(tokens)

    @classmethod
    def _resolve_single_name_match(
        cls,
        *,
        requested_name: str,
        candidates: list[Any],
        candidate_name_getter,
        entity_label: str,
        compact_match: bool = False,
    ) -> Any:
        normalized_requested = cls._normalize_lookup_value(requested_name)
        normalized_compact_requested = cls._normalize_compact_lookup_value(
            requested_name
        )

        exact_matches = [
            candidate
            for candidate in candidates
            if cls._normalize_lookup_value(candidate_name_getter(candidate))
            == normalized_requested
            or (
                compact_match
                and cls._normalize_compact_lookup_value(
                    candidate_name_getter(candidate)
                )
                == normalized_compact_requested
            )
        ]
        unique_exact_matches = {candidate.id: candidate for candidate in exact_matches}
        if len(unique_exact_matches) == 1:
            return next(iter(unique_exact_matches.values()))
        if len(unique_exact_matches) > 1:
            candidate_names = ", ".join(
                sorted(candidate_name_getter(candidate) for candidate in exact_matches)
            )
            raise ValueError(
                f"Ambiguous {entity_label} '{requested_name}'. Matches: {candidate_names}."
            )

        raise ValueError(f"Unknown {entity_label} '{requested_name}'.")

    async def _resolve_workout_type(self, workout_type_name: str) -> Any:
        if not self.session:
            raise ValueError("Database session not available.")

        requested = workout_type_name.strip()
        workout_types = await get_workout_types(self.session)
        if not workout_types:
            raise ValueError("No workout types are configured.")

        raw_normalized_requested = self._normalize_lookup_value(requested)
        raw_exact_matches = [
            workout_type
            for workout_type in workout_types
            if self._normalize_lookup_value(workout_type.name)
            == raw_normalized_requested
        ]
        unique_raw_exact_matches = {
            workout_type.id: workout_type for workout_type in raw_exact_matches
        }
        if len(unique_raw_exact_matches) == 1:
            return next(iter(unique_raw_exact_matches.values()))
        if len(unique_raw_exact_matches) > 1:
            names = ", ".join(
                sorted(
                    workout_type.name
                    for workout_type in unique_raw_exact_matches.values()
                )
            )
            raise ValueError(f"Ambiguous workout type '{requested}'. Matches: {names}.")

        normalized_requested = self._normalize_workout_type_value(requested)
        exact_matches = [
            workout_type
            for workout_type in workout_types
            if self._normalize_workout_type_value(workout_type.name)
            == normalized_requested
        ]
        unique_exact_matches = {
            workout_type.id: workout_type for workout_type in exact_matches
        }
        if len(unique_exact_matches) == 1:
            return next(iter(unique_exact_matches.values()))
        if len(unique_exact_matches) > 1:
            names = ", ".join(
                sorted(
                    workout_type.name for workout_type in unique_exact_matches.values()
                )
            )
            raise ValueError(f"Ambiguous workout type '{requested}'. Matches: {names}.")

        contains_matches = [
            workout_type
            for workout_type in workout_types
            if normalized_requested
            and normalized_requested
            in self._normalize_workout_type_value(workout_type.name)
        ]
        unique_contains_matches = {
            workout_type.id: workout_type for workout_type in contains_matches
        }
        if len(unique_contains_matches) == 1:
            return next(iter(unique_contains_matches.values()))

        available_types = ", ".join(
            sorted(workout_type.name for workout_type in workout_types)
        )
        raise ValueError(
            f"Unknown workout type '{requested}'. Available workout types: {available_types}."
        )

    async def _resolve_or_default_workout_type(
        self, workout_type_name: str | None
    ) -> Any:
        if workout_type_name:
            return await self._resolve_workout_type(workout_type_name)

        if not self.session:
            raise ValueError("Database session not available.")

        workout_types = await get_workout_types(self.session)
        if not workout_types:
            raise ValueError("No workout types are configured.")

        def priority(workout_type: Any) -> tuple[int, str]:
            raw = self._normalize_lookup_value(workout_type.name)
            normalized = self._normalize_workout_type_value(workout_type.name)
            if raw == "strength training":
                return (0, raw)
            if raw == "strength":
                return (1, raw)
            if normalized == "strength":
                return (2, raw)
            if "strength" in normalized.split():
                return (3, raw)
            return (4, raw)

        return min(workout_types, key=priority)

    async def _resolve_exercise_type(self, exercise_type_name: str) -> Any:
        if not self.session:
            raise ValueError("Database session not available.")

        response = await get_exercise_types(
            self.session,
            name=exercise_type_name,
            limit=10,
            user_id=self.user_id,
        )
        if not response.data:
            raise ValueError(
                f"Unknown exercise type '{exercise_type_name}'. Please choose a canonical exercise name."
            )

        return self._resolve_single_name_match(
            requested_name=exercise_type_name,
            candidates=list(response.data),
            candidate_name_getter=lambda candidate: candidate.name,
            entity_label="exercise type",
            compact_match=True,
        )

    async def _resolve_intensity_unit(self, intensity_unit_text: str) -> Any:
        if not self.session:
            raise ValueError("Database session not available.")

        intensity_units = await get_intensity_units(self.session)
        if not intensity_units:
            raise ValueError("No intensity units are configured.")

        normalized_requested = self._normalize_lookup_value(intensity_unit_text)
        canonical_requested = {
            "min": "time based",
            "mins": "time based",
            "minute": "time based",
            "minutes": "time based",
            "sec": "time based",
            "secs": "time based",
            "second": "time based",
            "seconds": "time based",
            "hr": "time based",
            "hrs": "time based",
            "hour": "time based",
            "hours": "time based",
            "time": "time based",
            "time based": "time based",
            "kg": "kg",
            "kgs": "kg",
            "kilogram": "kg",
            "kilograms": "kg",
            "lb": "lbs",
            "lbs": "lbs",
            "pound": "lbs",
            "pounds": "lbs",
            "bw": "bodyweight",
            "body weight": "bodyweight",
            "bodyweight": "bodyweight",
        }.get(normalized_requested, normalized_requested)

        matches = [
            unit
            for unit in intensity_units
            if self._normalize_lookup_value(unit.name) == canonical_requested
            or self._normalize_lookup_value(unit.abbreviation) == canonical_requested
        ]
        unique_matches = {unit.id: unit for unit in matches}
        if len(unique_matches) == 1:
            return next(iter(unique_matches.values()))
        if len(unique_matches) > 1:
            names = ", ".join(sorted(unit.name for unit in unique_matches.values()))
            raise ValueError(
                f"Ambiguous intensity unit '{intensity_unit_text}'. Matches: {names}."
            )

        available_units = ", ".join(
            sorted(unit.abbreviation or unit.name for unit in intensity_units)
        )
        raise ValueError(
            f"Unknown intensity unit '{intensity_unit_text}'. Available units: {available_units}."
        )

    async def _resolve_default_intensity_unit(self, exercise_type: Any) -> Any:
        if not self.session:
            raise ValueError("Database session not available.")

        default_unit_id = getattr(exercise_type, "default_intensity_unit", None)
        if default_unit_id is None:
            raise ValueError(
                f"Exercise type '{exercise_type.name}' does not have a default intensity unit. "
                "Provide an intensity_unit."
            )

        intensity_units = await get_intensity_units(self.session)
        if not intensity_units:
            raise ValueError("No intensity units are configured.")

        unit = next(
            (
                candidate
                for candidate in intensity_units
                if candidate.id == default_unit_id
            ),
            None,
        )
        if unit is None:
            raise ValueError(
                f"Exercise type '{exercise_type.name}' references an unknown default intensity unit."
            )
        return unit

    @staticmethod
    def _build_routine_description(draft: PersonalizedRoutineArgs) -> str:
        if draft.description:
            return draft.description

        details = [draft.goal_summary.strip(), draft.equipment_notes.strip()]
        if draft.intended_use:
            details.append(draft.intended_use.strip())
        if draft.restrictions:
            details.append(f"Restrictions: {draft.restrictions.strip()}")
        return ". ".join(detail.rstrip(".") for detail in details if detail).strip()

    @staticmethod
    def _build_routine_created_event(routine: Any) -> ChatRoutineCreatedEvent:
        exercise_templates = list(getattr(routine, "exercise_templates", []) or [])
        set_count = sum(
            len(getattr(exercise_template, "set_templates", []) or [])
            for exercise_template in exercise_templates
        )
        return ChatRoutineCreatedEvent(
            type="routine_created",
            title="Routine created",
            cta_label="View routine",
            routine=ChatRoutineEventRoutine(
                id=routine.id,
                name=routine.name,
                description=routine.description,
                workout_type_id=routine.workout_type_id,
                exercise_count=len(exercise_templates),
                set_count=set_count,
            ),
        )

    @staticmethod
    def _build_exercise_substitutions_event(
        source_exercise: Any,
        suggestions: list[dict[str, Any]],
        *,
        strategy: str,
    ) -> ChatExerciseSubstitutionsEvent:
        return ChatExerciseSubstitutionsEvent(
            type="exercise_substitutions_recommended",
            title="Recommended substitutions",
            strategy=strategy,
            source_exercise=ChatExerciseSubstitutionSource(
                id=source_exercise.id,
                name=source_exercise.name,
            ),
            substitutions=[
                ChatExerciseSubstitutionItem(
                    id=item["exercise_type"].id,
                    name=item["exercise_type"].name,
                    description=item["exercise_type"].description,
                    equipment=item["exercise_type"].equipment,
                    category=item["exercise_type"].category,
                    match_reason=item["match_reason"],
                    muscles=[
                        exercise_muscle.muscle.name
                        for exercise_muscle in getattr(
                            item["exercise_type"], "exercise_muscles", []
                        )
                        if getattr(exercise_muscle, "muscle", None) is not None
                    ],
                )
                for item in suggestions
            ],
        )

    async def _load_all_public_summaries(
        self, fetch_page: Callable[..., Awaitable[list[dict[str, Any]]]]
    ) -> list[dict[str, Any]]:
        # shortcut: ranks the whole public library in memory, filter in SQL once
        # it outgrows a few pages.
        # Keyed by id because rows added between pages shift the offset.
        summaries: dict[int, dict[str, Any]] = {}
        offset = 0
        while True:
            page = await fetch_page(
                self.session,
                None,
                offset=offset,
                limit=_RECOMMENDATION_PAGE_SIZE,
                # Users control the text of their own public items, so only
                # admin-curated ones may reach another user's chat.
                readonly_only=True,
            )
            summaries.update((summary["id"], summary) for summary in page)
            if len(page) < _RECOMMENDATION_PAGE_SIZE:
                return list(summaries.values())
            offset += _RECOMMENDATION_PAGE_SIZE

    @staticmethod
    def _unverified_limits_note(ranked: list[RankedRecommendation]) -> str:
        limits = sorted({limit for item in ranked for limit in item.unverified})
        if not limits:
            return ""
        return (
            f" NOT VERIFIED against the user's stated limits: {', '.join(limits)}. "
            "Tell the user this was not checked, do not claim these fit, and offer a "
            "custom routine."
        )

    @staticmethod
    def _recommendation_filters_from_args(
        args: RoutineRecommendationArgs,
    ) -> RecommendationFilters:
        return RecommendationFilters(
            query=args.query,
            goal=args.goal,
            experience_level=args.experience_level,
            available_equipment=tuple(args.available_equipment),
            excluded_equipment=tuple(args.excluded_equipment),
            excluded_exercises=tuple(args.excluded_exercises),
            days_per_week=args.days_per_week,
            session_length_minutes=args.session_length_minutes,
            constraints=args.constraints,
        )

    async def _recommend_existing_routines(self, **kwargs) -> str:
        if self._existing_routines_generated_this_request:
            return (
                "ROUTINES ALREADY RECOMMENDED. Existing routine recommendations have "
                "already been generated in this conversation turn. No action taken."
            )

        try:
            args = RoutineRecommendationArgs(**kwargs)
            if not self.session:
                return "Failed to recommend routines: no database session available."

            filters = self._recommendation_filters_from_args(args)
            summaries = await self._load_all_public_summaries(
                get_visible_routines_summary
            )
            if (
                filters.available_equipment
                or filters.excluded_equipment
                or filters.excluded_exercises
            ):
                exercises = await get_public_routine_exercises(self.session)
                summaries = [
                    {**summary, "exercises": exercises.get(summary["id"], [])}
                    for summary in summaries
                ]
            ranked = rank_recommendations(
                summaries,
                filters,
                preview_key="exercise_names_preview",
                limit=args.limit,
            )

            if not ranked:
                return (
                    "NO STRONG ROUTINE MATCH FOUND. No public browseable routine "
                    "matched the request with enough confidence. Ask one short "
                    "follow-up question or offer to create a custom routine if the "
                    "user wants one."
                )

            if ranked[0].is_strong:
                ranked = ranked[:1]

            self._existing_routines_generated_this_request = True
            self._pending_chat_events.append(
                ChatRoutineRecommendedEvent(
                    type="routine_recommended",
                    title=(
                        "Recommended routine"
                        if len(ranked) == 1
                        else "Recommended routines"
                    ),
                    query=args.query,
                    recommendations=[
                        ChatRoutineRecommendationItem(
                            id=item.summary["id"],
                            name=item.summary["name"],
                            description=item.summary.get("description"),
                            author=item.summary.get("author"),
                            category=item.summary.get("category"),
                            exercise_count=item.summary.get("exercise_count", 0),
                            set_count=item.summary.get("set_count", 0),
                            exercise_names_preview=item.summary.get(
                                "exercise_names_preview", []
                            ),
                            score=round(item.score, 2),
                            reason=item.reason,
                        )
                        for item in ranked
                    ],
                )
            )

            candidates = ", ".join(
                f"{item.summary['name']} (id={item.summary['id']}, score={item.score:.2f})"
                for item in ranked
            )
            if ranked[0].is_strong:
                return (
                    "GROUNDED ROUTINE RECOMMENDATION READY. Found a strong existing "
                    f"public routine match: {candidates}. Do not call "
                    "create_personalized_routine unless the user explicitly rejects "
                    "this match and asks for a custom routine."
                )
            return (
                "GROUNDED ROUTINE RECOMMENDATIONS READY. Public routine candidates: "
                f"{candidates}. Only recommend routines from this list."
                f"{self._unverified_limits_note(ranked)}"
            )
        except Exception as exc:
            return f"Failed to recommend routines: {exc}"

    async def _recommend_existing_routine_programs(self, **kwargs) -> str:
        if self._existing_routine_programs_generated_this_request:
            return (
                "ROUTINE PROGRAMS ALREADY RECOMMENDED. Existing routine program "
                "recommendations have already been generated in this conversation "
                "turn. No action taken."
            )

        try:
            args = RoutineRecommendationArgs(**kwargs)
            if not self.session:
                return "Failed to recommend routine programs: no database session available."

            filters = self._recommendation_filters_from_args(args)
            summaries = await self._load_all_public_summaries(
                get_visible_programs_summary
            )
            if (
                filters.available_equipment
                or filters.excluded_equipment
                or filters.excluded_exercises
            ):
                exercises = await get_public_program_exercises(self.session)
                summaries = [
                    {**summary, "exercises": exercises.get(summary["id"], [])}
                    for summary in summaries
                ]
            ranked = rank_recommendations(
                summaries,
                filters,
                preview_key="day_labels_preview",
                limit=args.limit,
                is_program=True,
            )

            if not ranked:
                return (
                    "NO STRONG ROUTINE PROGRAM MATCH FOUND. No public browseable "
                    "routine program matched the request with enough confidence. Ask "
                    "one short follow-up question or explain that chat can create one "
                    "workout routine at a time if the user wants custom creation."
                )

            if ranked[0].is_strong:
                ranked = ranked[:1]

            self._existing_routine_programs_generated_this_request = True
            self._pending_chat_events.append(
                ChatRoutineProgramRecommendedEvent(
                    type="routine_program_recommended",
                    title=(
                        "Recommended program"
                        if len(ranked) == 1
                        else "Recommended programs"
                    ),
                    query=args.query,
                    recommendations=[
                        ChatRoutineProgramRecommendationItem(
                            id=item.summary["id"],
                            name=item.summary["name"],
                            description=item.summary.get("description"),
                            author=item.summary.get("author"),
                            category=item.summary.get("category"),
                            source_label=item.summary.get("source_label"),
                            day_count=item.summary.get("day_count", 0),
                            routine_count=item.summary.get("routine_count", 0),
                            day_labels_preview=item.summary.get(
                                "day_labels_preview", []
                            ),
                            score=round(item.score, 2),
                            reason=item.reason,
                        )
                        for item in ranked
                    ],
                )
            )

            candidates = ", ".join(
                f"{item.summary['name']} (id={item.summary['id']}, score={item.score:.2f})"
                for item in ranked
            )
            if ranked[0].is_strong:
                return (
                    "GROUNDED ROUTINE PROGRAM RECOMMENDATION READY. Found a strong "
                    f"existing public program match: {candidates}. Do not call "
                    "create_personalized_routine unless the user explicitly asks for "
                    "a custom single routine instead."
                )
            return (
                "GROUNDED ROUTINE PROGRAM RECOMMENDATIONS READY. Public program "
                f"candidates: {candidates}. Only recommend programs from this list."
                f"{self._unverified_limits_note(ranked)}"
            )
        except Exception as exc:
            return f"Failed to recommend routine programs: {exc}"

    async def _get_last_exercise_performance(
        self, exercise_name: str, limit: int = 1
    ) -> str:
        if not self.session:
            return "Database session not available."

        limit = max(1, min(limit, 5))

        exercise_types_response = await get_exercise_types(
            self.session,
            name=exercise_name,
            limit=1,
            user_id=self.user_id,
        )
        if not exercise_types_response.data:
            return f"No exercise named '{exercise_name}' found."

        exercise_type = exercise_types_response.data[0]
        recent_exercises = await get_recent_exercises_by_type(
            self.session, exercise_type.id, self.user_id, limit=limit
        )

        if not recent_exercises:
            return f"No workout data found for {exercise_name}."

        actual_name = (
            recent_exercises[0].exercise_type.name
            if getattr(recent_exercises[0], "exercise_type", None)
            else exercise_type.name
        )

        # Group exercises by workout while preserving workout ordering
        workout_sessions = []
        current_workout_id = None
        current_session = []

        for exercise in recent_exercises:
            workout_id = getattr(exercise, "workout_id", None)
            if workout_id is None:
                workout_obj = getattr(exercise, "workout", None)
                workout_id = (
                    getattr(workout_obj, "id", None) if workout_obj else id(exercise)
                )

            if current_workout_id is None or workout_id != current_workout_id:
                if current_session:
                    workout_sessions.append(current_session)
                current_session = [exercise]
                current_workout_id = workout_id
            else:
                current_session.append(exercise)

        if current_session:
            workout_sessions.append(current_session)

        summaries = []
        for i, session_exercises in enumerate(workout_sessions):
            first_exercise = session_exercises[0]
            workout_date = (
                first_exercise.workout.start_time.strftime("%Y-%m-%d")
                if getattr(first_exercise, "workout", None)
                and getattr(first_exercise.workout, "start_time", None)
                else first_exercise.created_at.strftime("%Y-%m-%d")
            )

            if len(workout_sessions) == 1:
                header = f"On your last {actual_name} workout on {workout_date}:"
            elif i == 0:
                header = f"Session 1 (Most recent - {workout_date}):"
            else:
                header = f"Session {i + 1} ({workout_date}):"

            session_summary = f"{header}\n"
            for exercise in session_exercises:
                session_summary += self._format_optional_notes(
                    "Exercise notes", getattr(exercise, "notes", None)
                )

                sets = getattr(exercise, "exercise_sets", []) or []
                if sets:
                    for exercise_set in sets:
                        session_summary += self._format_set_summary(exercise_set)
                else:
                    session_summary += "No sets were logged for this exercise.\n"

            summaries.append(session_summary.rstrip())

        if len(summaries) > 1:
            intro = (
                f"Here are your last {len(summaries)} sessions for {actual_name}:\n\n"
            )
            return intro + "\n\n".join(summaries)

        return summaries[0]

    async def _get_last_workout_summary(self) -> str:
        logger.debug("Fetching last workout summary user_id=%s", self.user_id)

        if not self.session:
            logger.debug(
                "Cannot fetch last workout summary without a database session user_id=%s",
                self.user_id,
            )
            return "Database session not available."

        try:
            workout = await get_latest_workout_for_user(self.session, self.user_id)
            logger.debug(
                "Last workout lookup completed user_id=%s found=%s",
                self.user_id,
                bool(workout),
            )
        except Exception as exc:
            logger.exception("Failed to retrieve last workout user_id=%s", self.user_id)
            return f"Error retrieving workout: {exc}"

        if not workout:
            logger.debug("No workout history found user_id=%s", self.user_id)
            return "No workout history found."

        try:
            exercises = await get_exercises_for_workout(self.session, workout.id)
            logger.debug(
                "Loaded exercises for last workout user_id=%s workout_id=%s count=%s",
                self.user_id,
                workout.id,
                len(exercises) if exercises else 0,
            )
        except Exception as exc:
            logger.exception(
                "Failed to retrieve exercises for last workout user_id=%s workout_id=%s",
                self.user_id,
                workout.id,
            )
            return f"Error retrieving exercises: {exc}"

        if not exercises:
            return (
                f"Your last workout was '{workout.name}' on "
                f"{workout.start_time.strftime('%Y-%m-%d')}, but it doesn't have any "
                "exercises logged."
            )

        try:
            summary = self._format_workout_with_exercises(
                (
                    f"Your last workout was '{workout.name}' on "
                    f"{workout.start_time.strftime('%Y-%m-%d')}. "
                    "You did the following exercises:"
                ),
                workout,
                exercises,
            )

            logger.debug(
                "Generated last workout summary user_id=%s workout_id=%s exercise_count=%s",
                self.user_id,
                workout.id,
                len(exercises),
            )
            return summary
        except Exception as exc:
            logger.exception(
                "Failed to generate last workout summary user_id=%s workout_id=%s",
                self.user_id,
                workout.id,
            )
            return f"Error generating summary: {exc}"

    async def _get_workout_summary_by_date(self, workout_date: str) -> str:
        if not self.session:
            return "Database session not available."

        try:
            parsed_date = date.fromisoformat(workout_date)
        except ValueError:
            return "Invalid date format. Please use YYYY-MM-DD."

        workout = await get_workout_by_date(self.session, self.user_id, parsed_date)

        if not workout:
            return f"No workout found on {workout_date}."

        exercises = await get_exercises_for_workout(self.session, workout.id)

        if not exercises:
            return (
                f"Your workout on {workout_date} ('{workout.name}') "
                "doesn't have any exercises logged."
            )

        return self._format_workout_with_exercises(
            f"On your workout on {workout_date} ('{workout.name}'), you did the following exercises:",
            workout,
            exercises,
        )

    async def _get_workout_summary(self, workout_date: Optional[str] = None) -> str:
        if workout_date is not None:
            return await self._get_workout_summary_by_date(workout_date)
        return await self._get_last_workout_summary()

    async def _recommend_exercise_substitutions(
        self,
        *,
        exercise_name: str | None = None,
        exercise_type_id: int | None = None,
        context_notes: str | None = None,
        limit: int = 3,
    ) -> str:
        if self._exercise_substitutions_generated_this_request:
            return (
                "SUBSTITUTIONS ALREADY RECOMMENDED. Exercise substitutions have already "
                "been generated in this conversation turn. No action taken."
            )

        if not self.session:
            return "Failed to recommend substitutions: no database session available."

        try:
            if exercise_type_id is not None:
                source_exercise = await get_exercise_type_by_id(
                    self.session,
                    exercise_type_id,
                    user_id=self.user_id,
                )
                if source_exercise is None:
                    return f"Failed to recommend substitutions: exercise type {exercise_type_id} was not found."
            else:
                resolved_exercise = await self._resolve_exercise_type(
                    exercise_name or ""
                )
                source_exercise = await get_exercise_type_by_id(
                    self.session,
                    resolved_exercise.id,
                    user_id=self.user_id,
                )
                if source_exercise is None:
                    return (
                        f"Failed to recommend substitutions: exercise type "
                        f"'{exercise_name}' was not found."
                    )

            substitution_result = (
                await ExerciseSubstitutionService().recommend_from_source(
                    self.session,
                    source_exercise,
                    context_notes=context_notes,
                    limit=limit,
                    candidate_limit=max(limit, 8),
                    similarity_loader=get_similar_exercise_type_matches,
                )
            )
            suggestions = [
                {
                    "exercise_type": item.exercise_type,
                    "match_reason": item.match_reason,
                }
                for item in substitution_result.substitutions
            ]
            strategy = substitution_result.strategy

            if not suggestions:
                if strategy == "no_primary_muscle":
                    return (
                        f"No grounded substitutions are available for {source_exercise.name} "
                        "because it does not have a primary muscle assigned yet."
                    )
                return f"No grounded substitutions are available for {source_exercise.name} yet."

            self._exercise_substitutions_generated_this_request = True
            self._pending_chat_events.append(
                self._build_exercise_substitutions_event(
                    source_exercise,
                    suggestions,
                    strategy=strategy,
                )
            )

            candidate_summaries = []
            for suggestion in suggestions:
                exercise_type = suggestion["exercise_type"]
                candidate_summaries.append(
                    f"{exercise_type.name} ({suggestion['match_reason']})"
                )

            return (
                "GROUNDED SUBSTITUTIONS READY. "
                f"Source exercise: '{source_exercise.name}'. "
                f"Candidates: {', '.join(candidate_summaries)}. "
                "Only recommend exercises from this list."
            )
        except Exception as exc:
            return f"Failed to recommend substitutions: {exc}"

    async def _parse_workout_and_save(self, **kwargs) -> str:
        if self._workout_saved_this_request:
            return (
                "WORKOUT ALREADY SAVED. A workout has already been logged in this "
                "conversation turn. No action taken."
            )

        try:
            from src.workouts.schemas import WorkoutParseResponse
            from src.workouts.service import WorkoutService

            parsed_workout = WorkoutParseResponse(**kwargs)

            if not self.session:
                return "Failed to save workout: no database session available."

            workout = await WorkoutService.create_workout_from_parsed(
                self.session, self.user_id, parsed_workout
            )

            self._workout_saved_this_request = True
            self._pending_chat_events.append(
                ChatWorkoutCreatedEvent(
                    type="workout_created",
                    title="Workout logged",
                    cta_label="Open workout",
                    workout=ChatWorkoutEventWorkout(
                        id=workout.id,
                        name=workout.name,
                        notes=workout.notes,
                        start_time=workout.start_time,
                        end_time=workout.end_time,
                    ),
                )
            )
            exercise_count = len(parsed_workout.exercises)
            return (
                "WORKOUT SAVED SUCCESSFULLY. "
                f"Name: '{parsed_workout.name}', Exercises: {exercise_count}. "
                "Do not call this tool again for this workout."
            )
        except Exception as exc:
            return f"Failed to save workout: {exc}"

    async def _create_personalized_routine(self, **kwargs) -> str:
        if self._routine_created_this_request:
            return (
                "ROUTINE ALREADY CREATED. A routine has already been created in this "
                "conversation turn. No action taken."
            )

        try:
            draft = PersonalizedRoutineArgs(**kwargs)
            if not self.session:
                return "Failed to create routine: no database session available."

            workout_type = await self._resolve_or_default_workout_type(None)
            exercise_templates: list[ExerciseTemplateCreate] = []
            for exercise_draft in draft.exercises:
                exercise_type = await self._resolve_exercise_type(
                    exercise_draft.exercise_type_name
                )
                set_templates: list[SetTemplateCreate] = []
                for position, set_draft in enumerate(exercise_draft.sets):
                    intensity_unit = (
                        await self._resolve_intensity_unit(set_draft.intensity_unit)
                        if set_draft.intensity_unit
                        else await self._resolve_default_intensity_unit(exercise_type)
                    )
                    duration_seconds = set_draft.duration_seconds
                    if (
                        duration_seconds is None
                        and set_draft.reps is None
                        and prefers_duration_for_intensity_unit(intensity_unit)
                    ):
                        duration_seconds = DEFAULT_DURATION_SECONDS_FOR_SPEED_SETS

                    set_templates.append(
                        SetTemplateCreate(
                            reps=set_draft.reps,
                            duration_seconds=duration_seconds,
                            intensity=set_draft.intensity,
                            rpe=set_draft.rpe,
                            rir=set_draft.rir,
                            intensity_unit_id=intensity_unit.id,
                            side=None,
                            position=position,
                        )
                    )

                exercise_templates.append(
                    ExerciseTemplateCreate(
                        exercise_type_id=exercise_type.id,
                        set_templates=set_templates,
                    )
                )

            routine = await routine_service.create_routine_admin(
                self.session,
                AdminRoutineCreate(
                    name=draft.name,
                    description=self._build_routine_description(draft),
                    workout_type_id=workout_type.id,
                    exercise_templates=exercise_templates,
                    template_tree_version=2,
                    visibility=Routine.RoutineVisibility.private,
                    is_readonly=False,
                ),
                self.user_id,
            )

            self._routine_created_this_request = True
            self._pending_chat_events.append(self._build_routine_created_event(routine))
            return (
                "ROUTINE CREATED SUCCESSFULLY. "
                f"Name: '{routine.name}', Exercises: {len(routine.exercise_templates)}. "
                "Do not call this tool again for this routine."
            )
        except Exception as exc:
            return f"Failed to create routine: {exc}"

    def _get_tools(self) -> List[ToolDefinition]:
        from src.workouts.schemas import WorkoutParseResponse

        return [
            ToolDefinition(
                name="recommend_exercise_substitutions",
                handler=self._recommend_exercise_substitutions,
                args_model=ExerciseSubstitutionArgs,
                description=(
                    "Use this tool when the user asks for alternatives, substitutions, "
                    "or swaps for a specific exercise and you need grounded exercise "
                    "recommendations from the database. Provide either exercise_type_id "
                    "or exercise_name. Pass context_notes when the user gives equipment "
                    "constraints or preferences so the grounded list can be reranked. "
                    "If you recommend specific exercises, call this tool instead of "
                    "answering from memory. Only mention exercises from the returned "
                    "grounded list."
                ),
            ),
            ToolDefinition(
                name="get_last_exercise_performance",
                handler=self._get_last_exercise_performance,
                args_model=LastExercisePerformanceArgs,
                description=(
                    "Useful for when you need to find out the user's recorded "
                    "performance for a specific exercise, including sets, reps, weight, "
                    "and any exercise or set notes. Set limit > 1 (up to 5) when "
                    "the user asks to compare to previous workouts, track progress, "
                    "or review multiple past sessions. Input should be the exact "
                    "name of the exercise."
                ),
            ),
            ToolDefinition(
                name="parse_workout",
                handler=self._parse_workout_and_save,
                args_model=WorkoutParseResponse,
                description=(
                    "Use this tool when the user provides a workout they want to log.\n"
                    "The input should be the structured workout data including:\n"
                    "- name: A name for the workout\n"
                    "- workout_type_id: 1(Low Intensity), 2(HIIT), 3(Sports), "
                    "4(Strength), 5(Mobility), 6(Other)\n"
                    "- notes: Optional workout notes\n"
                    "- exercises: List of exercises, each with exercise_type_name, "
                    "optional notes, and sets (either reps or duration_seconds, "
                    "plus optional intensity, rpe, intensity_unit, "
                    "rest_time_seconds, and optional notes)\n"
                ),
            ),
            ToolDefinition(
                name="recommend_existing_routines",
                handler=self._recommend_existing_routines,
                args_model=RoutineRecommendationArgs,
                description=(
                    "Use this tool when the user asks to recommend, suggest, find, "
                    "show, or choose a routine/template from the library. Pass user "
                    "intent fields such as goal, experience_level, "
                    "session_length_minutes and days_per_week when "
                    "available, and every equipment, exercise or injury limit. "
                    "Do not pass internal IDs. The tool returns only "
                    "grounded public routine matches; do not invent routine names."
                ),
            ),
            ToolDefinition(
                name="recommend_existing_routine_programs",
                handler=self._recommend_existing_routine_programs,
                args_model=RoutineRecommendationArgs,
                description=(
                    "Use this tool when the user asks for a multi-day routine "
                    "program, split, weekly plan, or ordered routine collection from "
                    "the library. Pass days_per_week when provided, and "
                    "every equipment, exercise or injury limit. Do not pass "
                    "internal IDs. The tool returns only grounded public program "
                    "matches; do not invent program names."
                ),
            ),
            ToolDefinition(
                name="create_personalized_routine",
                handler=self._create_personalized_routine,
                args_model=PersonalizedRoutineArgs,
                description=(
                    "Use this tool only when the user explicitly asks you to create "
                    "or save a routine. Ask follow-up questions until you have the "
                    "minimum planning context: a primary goal, intended use when "
                    "helpful, and equipment context. This phase supports a "
                    "single saved routine, not a full multi-day split. Use human-"
                    "readable names only: exercise_type_name and intensity_unit. "
                    "The backend will choose the workout type for standard lifting "
                    "routines. For sets, use reps for rep-based work, "
                    "duration_seconds for time-based work, and rpe for effort "
                    "targets such as RPE 7-8. intensity_unit is optional when the "
                    "exercise's default load unit should be used; omit it entirely "
                    "instead of sending an empty string. If you are "
                    "thinking in rep ranges like 6-8 or effort ranges like RPE 7-8, "
                    "choose a single target value. Do not invent internal numeric "
                    "IDs."
                ),
            ),
            ToolDefinition(
                name="get_workout_summary",
                handler=self._get_workout_summary,
                args_model=WorkoutSummaryArgs,
                description=(
                    "Use this tool to find out what exercises, sets, and notes were logged "
                    "in a workout. Pass workout_date in YYYY-MM-DD format if the user asks "
                    "about a specific day, or leave workout_date omitted to get the user's "
                    "most recent or last workout."
                ),
            ),
        ]

    def _get_runtime_instructions(self) -> str:
        return """
Routine creation policy:
- Only create or save a routine when the user explicitly asks for creation or saving.
- If the user asks to recommend, suggest, find, show, choose, or asks what routine they should use, call recommend_existing_routines or recommend_existing_routine_programs before discussing specific library items.
- For multi-day splits, weekly plans, or programs, call recommend_existing_routine_programs before falling back to single-routine creation limits.
- If a strong existing routine or program match is returned, explain why it fits and do not call create_personalized_routine.
- If a recommendation result lists limits that were NOT VERIFIED, tell the user they were not checked, never say the item is safe or suitable for them, and offer a custom routine.
- Pass every limit the user stated to the recommendation tools: available_equipment, excluded_equipment, excluded_exercises, or constraints for anything else such as injuries. Keep only what the user wants in query.
- If no suitable existing routine or program is found, ask one short follow-up or offer custom creation; do not call create_personalized_routine unless the user explicitly agrees.
- If the user wants general programming advice only, respond in prose and do not call create_personalized_routine.
- When the user asks for exercise alternatives, substitutions, or swaps for a specific exercise, call recommend_exercise_substitutions.
- For exercise substitutions, ask one brief follow-up question about equipment or constraints before calling recommend_exercise_substitutions unless the user already gave that context.
- When the user answers the follow-up question, pass their answer in context_notes to recommend_exercise_substitutions so the grounded list can be reranked.
- If you mention specific exercise recommendations in a substitution answer, they must come from recommend_exercise_substitutions.
- Do not invent exercise names or recommend exercises that are not present in the tool output.
- Before calling create_personalized_routine, gather enough context to avoid a low-quality routine:
  - goal or training focus
  - equipment constraints or gym/home context
  - intended use when it materially affects the single routine
  - injuries or movement restrictions if the user mentions them
- Do not ask the user to disambiguate internal workout type names for standard lifting routines.
- The backend chooses the workout type for create_personalized_routine.
- For create_personalized_routine, use rpe for effort targets like RPE 7-8.
- Do not put RPE or RIR into intensity_unit.
- intensity_unit is the quantitative load or time domain, and can be omitted when the exercise's default unit should apply.
- If intensity_unit is omitted, omit the field entirely; do not send an empty string.
- If the user asks to create a multi-day split and no program recommendation fits, explain that you can create one workout routine at a time in this phase and offer to start with the first day.
- Do not call create_personalized_routine more than once per request.
""".strip()

    def _get_llm_client(self) -> LLMClient:
        if self._llm_client is None:
            self._llm_client = GeminiGenAIClient(api_key=settings.GOOGLE_AI_KEY)
        return self._llm_client

    def _get_langfuse_client(self) -> Optional[Langfuse]:
        return get_langfuse_client()

    def _get_system_prompt(self) -> str:
        if self.langfuse:
            try:
                prompt = self.langfuse.get_prompt(
                    "fitness-chat-agent", label="production"
                )

                raw_prompt = getattr(prompt, "prompt", prompt)

                if hasattr(prompt, "to_string") and callable(prompt.to_string):
                    return prompt.to_string()

                if isinstance(raw_prompt, str):
                    return raw_prompt

                if isinstance(raw_prompt, list):
                    collected_parts = []
                    for part in raw_prompt:
                        if isinstance(part, dict):
                            content = part.get("content")
                            if isinstance(content, str):
                                collected_parts.append(content)
                            elif isinstance(content, list):
                                for item in content:
                                    if (
                                        isinstance(item, dict)
                                        and item.get("type") == "text"
                                        and "text" in item
                                    ):
                                        collected_parts.append(item["text"])
                                    elif isinstance(item, str):
                                        collected_parts.append(item)
                        elif isinstance(part, str):
                            collected_parts.append(part)
                    return "\n".join(collected_parts)

                return str(raw_prompt)
            except Exception:
                logger.warning(
                    "Could not fetch chat prompt from Langfuse; using fallback prompt",
                    exc_info=True,
                )

        return """You are a friendly and encouraging fitness coach and personal trainer.

Your expertise includes:
- Exercise selection and programming
- Form and technique guidance
- Workout planning and periodization
- Nutrition advice for fitness goals
- Recovery and injury prevention
- Motivation and goal setting

Guidelines:
- Be supportive, motivating, and professional
- Provide evidence-based advice
- Ask clarifying questions when needed
- Suggest practical, actionable solutions
- Keep responses conversational but informative
- If unsure about medical issues, recommend consulting healthcare professionals

You can help with questions like:
- "What exercises should I do to improve my bench press?"
- "How should I structure my weekly workout routine?"
- "What are good alternatives to squats?"
- "How do I break through a plateau?"

For workout logs, offer to help analyze performance and suggest improvements."""

    async def generate_response(
        self,
        messages: List[Dict[str, Any]],
        conversation_id: Optional[int] = None,
        save_to_db: bool = True,
        on_text: Optional[TextChunkHandler] = None,
    ) -> Dict[str, Any]:
        if not settings.GOOGLE_AI_KEY:
            raise ValueError("Google AI API key not configured")

        self._workout_saved_this_request = False
        self._routine_created_this_request = False
        self._exercise_substitutions_generated_this_request = False
        self._existing_routines_generated_this_request = False
        self._existing_routine_programs_generated_this_request = False
        self._pending_chat_events = []
        conversation = None
        persisted_history: list[ChatMessage] = []
        normalized_messages = self._normalize_incoming_messages(messages)
        if not normalized_messages:
            raise ValueError("At least one chat message is required")

        if save_to_db and self.session:
            if conversation_id:
                conversation = await get_conversation_by_id(
                    self.session, conversation_id, self.user_id
                )
                if not conversation:
                    raise ValueError(f"Conversation {conversation_id} not found")
                persisted_history = [
                    self._chat_message_from_orm(message)
                    for message in getattr(conversation, "messages", []) or []
                    if message.role in {"user", "assistant"}
                ]
            else:
                title = self._title_from_messages(normalized_messages)
                conversation = await create_conversation(
                    self.session,
                    ConversationCreate(title=title or "New Chat"),
                    self.user_id,
                )

        new_messages = normalized_messages

        llm_messages = [
            ConversationMessage(
                role="system",
                content=(
                    f"{self._get_system_prompt()}\n\n{self._get_runtime_instructions()}"
                ),
            )
        ]
        llm_messages.extend(
            await self._build_conversation_messages(persisted_history, is_history=True)
        )
        llm_messages.extend(
            await self._build_conversation_messages(new_messages, is_history=False)
        )

        llm_client = self._get_llm_client()
        trace = None
        if self.langfuse:
            trace = start_langfuse_trace(
                self.langfuse,
                name="fitness-chat-conversation",
                user_id=str(self.user_id),
                metadata={
                    "model": llm_client.model_name,
                    "conversation_id": conversation.id if conversation else None,
                    "incoming_messages": len(normalized_messages),
                    "new_messages": len(new_messages),
                },
            )

        try:
            tools = self._get_tools()
            tool_registry = {tool.name: tool for tool in tools}
            max_tool_iterations = settings.CHAT_MAX_TOOL_ITERATIONS
            iteration_count = 0
            last_tool_outputs_texts: List[str] = []
            response_text = ""
            llm_metadata: dict[str, Any] = {}

            while True:
                iteration_count += 1
                if self.session:
                    # Return the pooled connection; close() also drops leftovers
                    # of a failed tool without expiring loaded objects.
                    await self.session.close()
                if iteration_count > max_tool_iterations:
                    if last_tool_outputs_texts:
                        response_text = (
                            "Here is the result from the requested tool:\n"
                            + "\n\n".join(last_tool_outputs_texts)
                        )
                    else:
                        response_text = "I completed the requested operation."
                    break

                response = await llm_client.acomplete(
                    llm_messages, tools, on_text=on_text
                )
                llm_metadata = response.metadata
                llm_messages.append(response.message)

                if response.tool_calls:
                    tool_output_messages: List[ConversationMessage] = []

                    for tool_call in response.tool_calls:
                        tool = tool_registry.get(tool_call.name)
                        if tool is None:
                            output = f"Error: Tool {tool_call.name} not found."
                        else:
                            try:
                                output = await tool.ainvoke(tool_call.args)
                            except Exception as exc:
                                logger.exception(
                                    "Tool execution failed user_id=%s tool_name=%s",
                                    self.user_id,
                                    tool_call.name,
                                )
                                output = f"Error executing tool {tool_call.name}: {exc}"

                        tool_output_messages.append(
                            ConversationMessage(
                                role="tool",
                                content=str(output),
                                tool_call_id=tool_call.call_id,
                                tool_name=tool_call.name,
                            )
                        )

                    last_tool_outputs_texts = [
                        message.content for message in tool_output_messages
                    ]
                    llm_messages.extend(tool_output_messages)
                    continue

                response_text = response.message.content.strip()
                break

            final_message = response_text
            if not final_message:
                event_message = self._default_success_message_from_events()
                if event_message:
                    final_message = event_message
                elif last_tool_outputs_texts:
                    final_message = (
                        "Here is the result from the requested tool:\n"
                        + "\n\n".join(last_tool_outputs_texts)
                    )
                else:
                    final_message = "I completed the requested operation."

            if trace:
                trace.update(metadata={"llm": llm_metadata})
                trace.start_observation(
                    name="user-query-generation",
                    as_type="generation",
                    input=[
                        {
                            "role": message.role,
                            "content": message.content,
                            "parts": [
                                {
                                    "type": part.type,
                                    "attachment_id": part.attachment_id,
                                }
                                for part in message.parts
                            ],
                        }
                        for message in llm_messages
                    ],
                    model=llm_client.model_name,
                    output=response_text or "(no content)",
                ).end()

            if save_to_db and self.session and conversation:
                for message in new_messages:
                    if message.role not in {"user", "assistant"}:
                        continue
                    await add_message_to_conversation(
                        self.session,
                        conversation.id,
                        self._conversation_message_create_from_chat_message(message),
                        self.user_id,
                    )

                await add_message_to_conversation(
                    self.session,
                    conversation.id,
                    ConversationMessageCreate(
                        role="assistant",
                        content=final_message,
                        parts=[ChatMessagePart(type="text", text=final_message)],
                    ),
                    self.user_id,
                )

            return {
                "message": final_message,
                "conversation_id": conversation.id if conversation else None,
                "events": [
                    event.model_dump(mode="json") for event in self._pending_chat_events
                ],
            }
        except Exception as exc:
            if trace:
                trace.update(
                    level="ERROR",
                    status_message=str(exc),
                    metadata={"status": "error", "error": str(exc)},
                )

            error_msg = str(exc)
            if self._is_provider_busy_error(error_msg):
                raise ValueError(
                    "The AI service is currently busy. Please try again in a minute."
                )
            if "malformed function call" in error_msg.casefold():
                raise ValueError(
                    "The AI had trouble formatting its response. Please try again."
                )

            raise ValueError(f"Error generating response with Gemini: {exc}")
        finally:
            if trace:
                trace.end()

    async def save_uploaded_attachment(
        self,
        *,
        filename: str,
        content_type: str,
        data: bytes,
    ):
        if not self.session:
            raise ValueError("Database session required for attachments")

        image = await asyncio.to_thread(
            sanitize_image_upload,
            data,
            declared_mime_type=content_type,
            allowed_mime_types=settings.CHAT_ATTACHMENT_ALLOWED_MIME_TYPES,
            max_bytes=settings.CHAT_ATTACHMENT_MAX_BYTES,
            max_pixels=16_000_000,
        )
        storage_key = f"{uuid4().hex}.{image.extension}"
        stem = Path(filename).stem or "upload"
        suffix = f".{image.extension}"
        original_filename = stem[: 255 - len(suffix)] + suffix
        file_path = self._attachment_file_path(storage_key)
        await asyncio.to_thread(file_path.parent.mkdir, parents=True, exist_ok=True)
        try:
            await asyncio.to_thread(file_path.write_bytes, image.data)
            return await create_chat_attachment(
                self.session,
                user_id=self.user_id,
                original_filename=original_filename,
                storage_key=storage_key,
                mime_type=image.mime_type,
                size_bytes=len(image.data),
                sha256=hashlib.sha256(image.data).hexdigest(),
                width=image.width,
                height=image.height,
            )
        except Exception:
            await asyncio.to_thread(file_path.unlink, missing_ok=True)
            raise

    async def get_attachment(self, attachment_id: int):
        if not self.session:
            raise ValueError("Database session required for attachments")

        attachment = await get_chat_attachment_by_id(
            self.session, attachment_id, self.user_id
        )
        if not attachment:
            raise ValueError("Attachment not found")
        return attachment

    async def load_conversation_history(
        self, conversation_id: int
    ) -> List[Dict[str, Any]]:
        if not self.session:
            raise ValueError(
                "Database session required for loading conversation history"
            )

        conversation = await get_conversation_by_id(
            self.session, conversation_id, self.user_id
        )

        if not conversation:
            raise ValueError(f"Conversation {conversation_id} not found")

        return [
            self._chat_message_from_orm(message).model_dump(exclude_none=True)
            for message in conversation.messages
        ]

    async def get_user_conversation_list(
        self, limit: int = 20, offset: int = 0
    ) -> List[Dict[str, Any]]:
        if not self.session:
            raise ValueError("Database session required for loading conversations")

        conversations = await get_user_conversations(
            self.session, self.user_id, limit, offset
        )

        return [
            {
                "id": conversation.id,
                "title": conversation.title,
                "created_at": conversation.created_at,
                "updated_at": conversation.updated_at,
                "is_active": conversation.is_active,
            }
            for conversation in conversations
        ]

    @classmethod
    async def cleanup_orphaned_attachments(
        cls,
        session: AsyncSession,
        *,
        older_than_hours: Optional[int] = None,
        batch_size: Optional[int] = None,
    ) -> int:
        threshold = datetime.now(timezone.utc) - timedelta(
            hours=older_than_hours or settings.CHAT_ATTACHMENT_ORPHAN_TTL_HOURS
        )
        attachments = await get_stale_orphaned_chat_attachments(
            session,
            older_than=threshold,
            limit=batch_size or settings.CHAT_ATTACHMENT_CLEANUP_BATCH_SIZE,
        )
        if not attachments:
            return 0

        deleted_count = 0
        for attachment in attachments:
            try:
                cls._attachment_file_path(attachment.storage_key).unlink(
                    missing_ok=True
                )
            except (ValueError, OSError):
                logger.warning(
                    "Failed to remove stale chat attachment file attachment_id=%s",
                    attachment.id,
                    exc_info=True,
                )
            await session.delete(attachment)
            deleted_count += 1

        await session.commit()
        return deleted_count

    @staticmethod
    def _provider_file_is_fresh(attachment) -> bool:
        # A null upload time predates tracking, so its expiry is unknown.
        return bool(
            attachment.provider_file_uri
            and attachment.provider_uploaded_at
            and datetime.now(timezone.utc) - attachment.provider_uploaded_at
            < PROVIDER_FILE_MAX_AGE
        )

    async def _build_conversation_messages(
        self,
        messages: List[ChatMessage],
        *,
        is_history: bool,
    ) -> List[ConversationMessage]:
        built_messages: list[ConversationMessage] = []
        upload_deadline = (
            asyncio.get_running_loop().time() + HISTORY_UPLOAD_TIMEOUT_SECONDS
            if is_history
            else None
        )
        for message in messages:
            parts = []
            for part in self._normalize_parts(message):
                if part.type == "text":
                    parts.append(ContentPart(type="text", text=part.text))
                    continue

                attachment = await self.get_attachment(part.attachment_id)
                if not self._provider_file_is_fresh(attachment):
                    # Return the pooled connection before waiting on Gemini.
                    await self.session.commit()
                    try:
                        async with asyncio.timeout_at(upload_deadline):
                            uploaded = await self._get_llm_client().aupload_file(
                                path=self._attachment_file_path(attachment.storage_key),
                                mime_type=attachment.mime_type,
                                display_name=attachment.original_filename,
                            )
                        if not uploaded.uri:
                            raise ValueError(
                                f"Attachment {attachment.id} is not ready for Gemini processing"
                            )
                    except Exception as exc:
                        if not is_history:
                            if isinstance(exc, FileNotFoundError):
                                raise ValueError(
                                    "Image is no longer available. Please upload it again."
                                ) from exc
                            raise
                        # One lost image must not block every later turn.
                        logger.warning(
                            "Omitting chat history image attachment_id=%s",
                            attachment.id,
                            exc_info=True,
                        )
                        parts.append(
                            ContentPart(type="text", text="[Image no longer available]")
                        )
                        continue
                    attachment = await update_chat_attachment_provider_ref(
                        self.session,
                        attachment,
                        provider_file_name=uploaded.name,
                        provider_file_uri=uploaded.uri,
                    )

                parts.append(
                    ContentPart(
                        type="image",
                        attachment_id=attachment.id,
                        mime_type=attachment.mime_type,
                        file_uri=attachment.provider_file_uri,
                    )
                )

            built_messages.append(
                ConversationMessage(
                    role=message.role,
                    content=self._summarize_parts(self._normalize_parts(message)),
                    parts=parts,
                )
            )
        return built_messages

    def _chat_message_from_orm(self, db_message) -> ChatMessage:
        parts = []
        for part in getattr(db_message, "parts", []) or []:
            if part.part_type == "text":
                parts.append(ChatMessagePart(type="text", text=part.text_content or ""))
            elif part.part_type == "image":
                mime_type = part.attachment.mime_type if part.attachment else None
                filename = (
                    part.attachment.original_filename if part.attachment else None
                )
                parts.append(
                    ChatMessagePart(
                        type="image",
                        attachment_id=part.attachment_id,
                        mime_type=mime_type,
                        filename=filename,
                    )
                )

        if not parts and db_message.content:
            parts = [ChatMessagePart(type="text", text=db_message.content)]

        return ChatMessage(
            role=db_message.role,
            content=db_message.content,
            parts=parts,
        )

    def _conversation_message_create_from_chat_message(
        self, message: ChatMessage
    ) -> ConversationMessageCreate:
        parts = self._normalize_parts(message)
        return ConversationMessageCreate(
            role=message.role,
            content=self._summarize_parts(parts),
            parts=parts,
        )

    def _split_new_messages(
        self,
        incoming_messages: List[ChatMessage],
        persisted_history: List[ChatMessage],
    ) -> List[ChatMessage]:
        if not persisted_history:
            return incoming_messages

        persisted_signature = [
            self._message_signature(msg) for msg in persisted_history
        ]
        incoming_signature = [self._message_signature(msg) for msg in incoming_messages]

        if (
            len(incoming_signature) >= len(persisted_signature)
            and incoming_signature[: len(persisted_signature)] == persisted_signature
        ):
            return incoming_messages[len(persisted_signature) :]

        return incoming_messages

    def _message_signature(self, message: ChatMessage) -> tuple[Any, ...]:
        parts = []
        for part in self._normalize_parts(message):
            if part.type == "text":
                parts.append(("text", (part.text or "").strip()))
            else:
                parts.append(("image", part.attachment_id))
        return message.role, tuple(parts)

    def _normalize_parts(self, message: ChatMessage) -> List[ChatMessagePart]:
        if message.parts:
            return message.parts

        content = (message.content or "").strip()
        if not content:
            return []

        return [ChatMessagePart(type="text", text=content)]

    def _summarize_parts(self, parts: List[ChatMessagePart]) -> str:
        text_segments = [
            (part.text or "").strip()
            for part in parts
            if part.type == "text" and part.text
        ]
        if text_segments:
            return "\n".join(segment for segment in text_segments if segment)

        image_count = sum(1 for part in parts if part.type == "image")
        if image_count == 1:
            return "Image attachment"
        if image_count > 1:
            return f"{image_count} image attachments"
        return ""

    def _title_from_messages(self, messages: List[ChatMessage]) -> Optional[str]:
        for message in messages:
            if message.role != "user":
                continue
            summary = self._summarize_parts(self._normalize_parts(message))
            if summary:
                return summary[:50] + "..." if len(summary) > 50 else summary
        return None

    def _normalize_incoming_messages(
        self, messages: List[Dict[str, Any]]
    ) -> List[ChatMessage]:
        normalized_messages = [
            ChatMessage.model_validate(message) for message in messages or []
        ]
        invalid_roles = {
            message.role for message in normalized_messages if message.role != "user"
        }
        if invalid_roles:
            invalid_roles_text = ", ".join(sorted(invalid_roles))
            raise ValueError(
                "Chat requests may only include user messages. "
                f"Received unsupported role(s): {invalid_roles_text}."
            )
        return normalized_messages

    @staticmethod
    def _attachment_file_path(storage_key: str) -> Path:
        storage_dir = Path(settings.CHAT_ATTACHMENT_STORAGE_DIR).expanduser().resolve()
        file_path = storage_dir / storage_key
        if storage_dir not in file_path.resolve().parents:
            raise ValueError("Attachment file not found")
        return file_path
