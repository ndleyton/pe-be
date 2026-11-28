import logging
import json
from decimal import Decimal
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from google import genai
from google.genai import types
from langfuse import Langfuse

from src.core.config import settings
from src.core.llm_tracing import get_langfuse_client, start_langfuse_trace
from src.workouts.crud import get_workout_by_id
from src.exercises.crud import get_exercise_type_stats, get_exercises_for_workout
from src.exercises.intensity_units import (
    are_intensity_units_compatible,
    convert_intensity_value,
)

logger = logging.getLogger(__name__)


class WorkoutRecapService:
    @staticmethod
    def _serialize_metric_value(value: Decimal | int | float | None) -> int | float:
        if value is None:
            return 0

        if isinstance(value, Decimal):
            if value == value.to_integral_value():
                return int(value)
            return float(value)

        if isinstance(value, int):
            return value

        if value.is_integer():
            return int(value)
        return value

    @staticmethod
    def _get_display_intensity_unit(stats: dict, current_sets: list) -> str | None:
        intensity_unit = stats.get("intensityUnit") or {}
        abbreviation = intensity_unit.get("abbreviation")
        if abbreviation:
            return abbreviation

        for exercise_set in current_sets:
            set_unit = getattr(exercise_set, "intensity_unit", None)
            set_abbreviation = getattr(set_unit, "abbreviation", None)
            if set_abbreviation:
                return set_abbreviation

        return None

    @staticmethod
    def _get_display_intensity_value(
        exercise_set,
        *,
        target_unit: str | None,
    ) -> Decimal | None:
        if not are_intensity_units_compatible(
            getattr(exercise_set, "intensity_unit", None), target_unit
        ):
            return None
        converted_intensity = convert_intensity_value(
            getattr(exercise_set, "intensity", None),
            getattr(exercise_set, "intensity_unit", None),
            target_unit,
        )
        return converted_intensity

    @staticmethod
    def _get_langfuse_client() -> Optional[Langfuse]:
        return get_langfuse_client()

    @staticmethod
    async def generate_recap(
        session: AsyncSession,
        workout_id: int,
        user_id: int,
        *,
        raise_on_error: bool = False,
    ) -> Optional[str]:
        """Generate a recap; strict callers own the final commit and receive errors.

        Commits before calling Gemini to return the pooled connection, so callers
        must not have uncommitted writes pending.
        """
        workout = await get_workout_by_id(session, workout_id, user_id)
        if not workout:
            return None

        exercises = await get_exercises_for_workout(session, workout_id)
        if not exercises:
            return "No exercises found for this workout."

        # 1. Gather deterministic metrics
        metrics = []
        exercises_by_type = {}
        for exercise in exercises:
            exercises_by_type.setdefault(exercise.exercise_type_id, []).append(exercise)

        for exercise_type_exercises in exercises_by_type.values():
            exercise = exercise_type_exercises[0]
            stats = await get_exercise_type_stats(
                session, exercise.exercise_type_id, user_id, metrics_version=2
            )

            # Current session stats
            current_sets = [
                s
                for current_exercise in exercise_type_exercises
                for s in current_exercise.exercise_sets
                if s.deleted_at is None and s.done
            ]
            display_intensity_unit = WorkoutRecapService._get_display_intensity_unit(
                stats, current_sets
            )

            sets_by_side = {}
            for exercise_set in current_sets:
                side = exercise_set.side or "both"
                sets_by_side.setdefault(side, []).append(exercise_set)

            exercise_notes = list(
                dict.fromkeys(
                    item.notes for item in exercise_type_exercises if item.notes
                )
            )
            for side_index, (side, side_sets) in enumerate(sets_by_side.items()):
                current_sets_with_display_intensity = [
                    (
                        exercise_set,
                        WorkoutRecapService._get_display_intensity_value(
                            exercise_set,
                            target_unit=display_intensity_unit,
                        ),
                    )
                    for exercise_set in side_sets
                ]

                current_sets_with_display_intensity = [
                    (exercise_set, intensity)
                    for exercise_set, intensity in current_sets_with_display_intensity
                    if intensity is not None
                ]

                # Find the "top set" using the same display unit as the historical stats.
                top_set = max(
                    current_sets_with_display_intensity,
                    key=lambda item: (item[1], item[0].reps or 0),
                    default=None,
                )

                current_top_intensity = top_set[1] if top_set else Decimal("0")
                current_top_set_reps = top_set[0].reps or 0 if top_set else 0
                current_total_sets = len(side_sets)
                current_total_reps = sum(s.reps or 0 for s in side_sets)
                current_total_volume = sum(
                    intensity_value * (exercise_set.reps or 0)
                    for exercise_set, intensity_value in current_sets_with_display_intensity
                )

                # Compare only earlier sessions with measurements for this side.
                prior_sessions = [
                    item["sideBreakdown"][side]
                    for item in stats.get("sessions", [])
                    if side in item.get("sideBreakdown", {})
                    and item["workoutId"] != workout.id
                    and item["date"]
                    < (workout.start_time or workout.created_at).isoformat()
                ]
                prev_session = prior_sessions[-1] if prior_sessions else None

                metric = {
                    "exercise_name": exercise.exercise_type.name,
                    "side": side,
                    "intensity_unit": display_intensity_unit,
                    "current": {
                        "sets": current_total_sets,
                        "total_reps": current_total_reps,
                        "top_set_intensity_achieved": WorkoutRecapService._serialize_metric_value(
                            current_top_intensity
                        ),
                        "top_set_reps": current_top_set_reps,
                        "total_volume": WorkoutRecapService._serialize_metric_value(
                            current_total_volume
                        ),
                    },
                    "is_pr": False,
                }

                excluded_sets = len(side_sets) - len(
                    current_sets_with_display_intensity
                )
                if excluded_sets:
                    metric["load_excluded_sets"] = excluded_sets
                if top_set is None:
                    # Unknown load is not a measured zero.
                    for field in (
                        "top_set_intensity_achieved",
                        "top_set_reps",
                        "total_volume",
                    ):
                        del metric["current"][field]

                # Shared context belongs to the exercise, so include it only once.
                if side_index == 0 and exercise_notes:
                    metric["exercise_notes"] = "\n".join(exercise_notes)

                # Include set-level notes if any exist
                set_notes = [s.notes for s in side_sets if s.notes]
                if set_notes:
                    metric["set_notes"] = set_notes

                if prev_session:
                    metric["previous"] = {
                        "max_intensity": prev_session["maxWeight"],
                        "volume": prev_session["totalVolume"],
                    }
                    # A weight PR must exceed all earlier records for this side.
                    previous_max = max(
                        Decimal(str(item["maxWeight"])) for item in prior_sessions
                    )
                    if top_set is not None and current_top_intensity > previous_max:
                        metric["is_pr"] = True
                    # Volume is comparable only when neither side omitted any loads.
                    volume_comparable = not excluded_sets and not prev_session.get(
                        "loadExcludedSets"
                    )
                    if not volume_comparable:
                        metric["volume_comparison_unavailable"] = True
                        metric["previous"].pop("volume", None)
                    elif current_total_volume > Decimal(
                        str(prev_session["totalVolume"])
                    ):
                        metric["volume_increased"] = True
                else:
                    metric["is_new_side"] = True

                metrics.append(metric)

        # 2. Build prompt
        prompt = f"""You are a supportive and expert fitness coach. Your task is to provide a short, evidence-linked recap of a user's workout.
Use the following structured metrics to highlight PRs, volume deltas, and progress.

Workout Name: {workout.name}
Workout Notes: {workout.notes or "None"}

Metrics:
{json.dumps(metrics, indent=2)}

Guidelines:
- Keep it concise (2-4 sentences).
- Each exercise metric includes `intensity_unit` when a unit is available. Use that unit for any specific numbers you mention.
- Use `top_set_intensity_achieved` and `top_set_reps` for specific set highlights (e.g. "165 lbs for 6 reps").
- Use `sets` and `total_reps` for general volume highlights.
- Load metrics exclude sets with missing loads or incompatible/unknown units. When `load_excluded_sets` is present, load metrics cover only eligible sets; missing load metrics are unknown, not zero. When `volume_comparison_unavailable` is present, do not compare volume with previous sessions and never claim a volume regression or drop.
- Each metric describes one `side`. Keep left, right, and both-side comparisons separate; name the side when highlighting a PR. A new side is not evidence of a PR.
- Mention specific improvements (e.g., "Volume increased by 10%", "New PR on Bench Press").
- Incorporate qualitative feedback from workout/exercise/set notes if present (e.g., if the user noted a set "felt easy", suggest increasing weight).
- Be encouraging but grounded in data.
- Suggest one actionable small step for next time (e.g., "Try to add 2.5kg to your top set").
- Do not use placeholders.

Recap:"""

        # 3. Call Gemini
        if not settings.GOOGLE_AI_KEY:
            logger.warning("GOOGLE_AI_KEY not configured, cannot generate recap")
            if raise_on_error:
                raise RuntimeError("AI recap unavailable (API key missing).")
            return "AI recap unavailable (API key missing)."

        langfuse = WorkoutRecapService._get_langfuse_client()
        trace = None
        try:
            if langfuse:
                trace = start_langfuse_trace(
                    langfuse,
                    name="workout-recap",
                    user_id=str(user_id),
                    metadata={
                        "model": settings.WORKOUT_RECAP_MODEL,
                        "service": "workout-recap",
                        "workout_id": workout_id,
                        "exercise_count": len(exercises),
                        "workout_name": workout.name,
                    },
                )

            client = genai.Client(api_key=settings.GOOGLE_AI_KEY)
            await session.commit()
            response = await client.aio.models.generate_content(
                model=settings.WORKOUT_RECAP_MODEL,
                contents=[prompt],
                config=types.GenerateContentConfig(
                    temperature=0.7,
                    max_output_tokens=300,
                ),
            )
            if raise_on_error and not (response.text or "").strip():
                raise RuntimeError("AI recap generation returned no text")
            recap_text = (
                response.text.strip() if response.text else "Could not generate recap."
            )

            if trace:
                trace.start_observation(
                    name="workout-recap-generation",
                    as_type="generation",
                    model=settings.WORKOUT_RECAP_MODEL,
                    input=[{"role": "user", "content": prompt}],
                    output=recap_text,
                    metadata={
                        "temperature": 0.7,
                        "max_tokens": 300,
                    },
                ).end()
                trace.update(
                    output={"recap": recap_text},
                    metadata={"status": "success"},
                )

            # 4. Save to workout, which may have been deleted during generation
            workout = await get_workout_by_id(session, workout_id, user_id)
            if not workout:
                return None
            workout.recap = recap_text
            if raise_on_error:
                await session.flush()
            else:
                await session.commit()

            return recap_text
        except Exception as e:
            if trace:
                trace.update(
                    level="ERROR",
                    status_message=str(e),
                    metadata={
                        "status": "error",
                        "error": str(e),
                    },
                )
            logger.exception("Error generating workout recap")
            if raise_on_error:
                raise
            return f"Error generating recap: {str(e)}"
        finally:
            if trace:
                trace.end()
