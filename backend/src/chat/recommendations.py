import re
from dataclasses import dataclass
from typing import Any

from src.exercises.substitution_service import ExerciseSubstitutionService


_MIN_SCORE = 0.45
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_QUOTED_RE = re.compile(r'["“]([^"“”]+)["”]')
# Filler and generic request words that would otherwise count as name/description matches.
_STOPWORDS = frozenset(
    "a an the for to of and or in on at with my me i you your some any can could "
    "please recommend suggest give find show want need looking good best new "
    "routine routines program programs plan plans workout workouts "
    "day days week weeks per minute minutes".split()
)

_SPLIT_PHRASES = {
    "full body": ("full body", "total body"),
    "upper lower": ("upper lower", "upper/lower"),
    "push pull legs": ("push pull legs", "ppl", "push/pull/legs"),
    "push": ("push",),
    "pull": ("pull",),
    "legs": ("legs", "leg"),
    "arms": ("arms", "arm"),
    "cardio": ("cardio", "conditioning"),
    "mobility": ("mobility", "stretching"),
}
_GOAL_PHRASES = {
    "hypertrophy": ("hypertrophy", "muscle", "bodybuilding", "size"),
    "strength": ("strength", "strong", "powerlifting"),
    "beginner": ("beginner", "new", "novice"),
    "advanced": ("advanced",),
    "intermediate": ("intermediate",),
    "powerbuilding": ("powerbuilding",),
    "glutes": ("glutes", "glute"),
    "arms": ("arms", "biceps", "triceps"),
    "shoulders": ("shoulders", "delts", "deltoids"),
    "back": ("back", "lats"),
    "chest": ("chest", "pecs"),
}
_EQUIPMENT_PHRASES = {
    "dumbbell": ("dumbbell", "dumbbells", "db"),
    "machine": ("machine", "machines"),
    "barbell": ("barbell", "barbells"),
    "bodyweight": ("bodyweight", "body weight", "calisthenics"),
    "home": ("home", "minimal equipment"),
    "gym": ("gym", "commercial gym", "full gym"),
}

_EXCLUDABLE_EQUIPMENT = {
    **ExerciseSubstitutionService.KNOWN_EQUIPMENT_KEYWORDS,
    "bodyweight": {"bodyweight", "body weight", "bw", "calisthenics"},
    "gym": {"gym", "gyms"},
}
_EXCLUDABLE_TERM = "|".join(
    sorted(
        {
            re.escape(term.replace("-", " "))
            for phrases in (
                _EXCLUDABLE_EQUIPMENT,
                _SPLIT_PHRASES,
                _GOAL_PHRASES,
                _EQUIPMENT_PHRASES,
            )
            for terms in phrases.values()
            for term in terms
        },
        key=len,
        reverse=True,
    )
)
_EXCLUSION_RE = re.compile(
    # "no barbell", "don't have access to a barbell", "without any machines"
    r"\b(?:no|not|non|without|avoid|avoiding|exclude|excluding|except|never|cant|"
    r"cannot|dont|doesnt|wont|skip|lack|lacking)\s+"
    r"(?:(?:have|has|having|use|using|want|need|like|do|doing|own|include|including|"
    r"require|requires|requiring|involve|involving|access|to|for|any|a|an|the|my)\s+)*"
    rf"(?:{_EXCLUDABLE_TERM})\b"
    # "... or machines", "..., machines, or cables", "... and machines"
    rf"(?:(?:\s*,\s*(?:{_EXCLUDABLE_TERM})\b)*(?:\s*,?\s+(?:or|nor|and)\s+|\s*/\s*)"
    rf"(?:(?:any|a|an|the)\s+)?(?:{_EXCLUDABLE_TERM})\b(?!\s+only\b))*"
    # "barbell-free"
    rf"|\b(?:{_EXCLUDABLE_TERM})\s+free\b(?!\s+weights?\b)"
)
_SCHEDULE_WORDS = frozenset(
    "one two three four five six seven times weekly schedule split train training "
    "session sessions that is have has do exactly".split()
)


@dataclass(frozen=True)
class RecommendationFilters:
    query: str
    goal: str | None = None
    experience_level: str | None = None
    equipment: str | None = None
    days_per_week: int | None = None
    session_length_minutes: int | None = None
    constraints: str | None = None


@dataclass(frozen=True)
class RankedRecommendation:
    summary: dict[str, Any]
    score: float
    reason: str


def _normalize(value: str | None) -> str:
    return " ".join(_TOKEN_RE.findall((value or "").casefold()))


def _tokens(value: str | None) -> set[str]:
    return set(_TOKEN_RE.findall((value or "").casefold())) - _STOPWORDS


def _contains_any(normalized_text: str, phrases: tuple[str, ...]) -> bool:
    haystack = f" {normalized_text} "
    return any(f" {_normalize(phrase)} " in haystack for phrase in phrases)


def _detect_features(text: str, phrase_map: dict[str, tuple[str, ...]]) -> set[str]:
    normalized = _normalize(text)
    return {
        feature
        for feature, phrases in phrase_map.items()
        if _contains_any(normalized, phrases)
    }


def _split_exclusions(text: str | None) -> tuple[str, str]:
    """Return the text without its exclusions, and the exclusions themselves."""
    cleaned = re.sub(r"['’]", "", (text or "").casefold())
    cleaned = re.sub(r"[-\s]+", " ", cleaned)
    excluded = " ".join(match.group() for match in _EXCLUSION_RE.finditer(cleaned))
    return _EXCLUSION_RE.sub(" ", cleaned), excluded


def excluded_equipment(filters: RecommendationFilters) -> set[str]:
    return {
        equipment
        for text in (
            filters.query,
            filters.goal,
            filters.equipment,
            filters.constraints,
        )
        for equipment in _detect_features(
            _split_exclusions(text)[1], _EXCLUDABLE_EQUIPMENT
        )
    }


def _has_excluded_equipment(
    summary: dict[str, Any], preview_key: str, excluded: set[str]
) -> bool:
    # Candidates may describe what they leave out ("no barbell needed").
    texts = [_candidate_text(summary, preview_key), *summary.get("equipment", [])]
    return any(
        _detect_features(_split_exclusions(text)[0], _EXCLUDABLE_EQUIPMENT) & excluded
        for text in texts
    )


def _only_asks_for_frequency(filters: RecommendationFilters) -> bool:
    days = filters.days_per_week
    if days is None or any(
        (
            filters.goal,
            filters.experience_level,
            filters.equipment,
            filters.constraints,
            filters.session_length_minutes,
            _QUOTED_RE.search(filters.query),
        )
    ):
        return False
    return not _tokens(filters.query) - _SCHEDULE_WORDS - {str(days), f"{days}x"}


def _candidate_text(summary: dict[str, Any], preview_key: str) -> str:
    preview = " ".join(str(item) for item in summary.get(preview_key, []) or [])
    return " ".join(
        str(part)
        for part in (
            summary.get("name"),
            summary.get("description"),
            summary.get("author"),
            summary.get("category"),
            summary.get("source_label"),
            preview,
        )
        if part
    )


def _score_candidate(
    summary: dict[str, Any],
    filters: RecommendationFilters,
    *,
    preview_key: str,
    is_program: bool,
) -> RankedRecommendation:
    query, _ = _split_exclusions(filters.query)
    goal, _ = _split_exclusions(filters.goal)
    experience_level, _ = _split_exclusions(filters.experience_level)
    equipment, _ = _split_exclusions(filters.equipment)
    constraints, _ = _split_exclusions(filters.constraints)
    query_text = " ".join(
        str(part)
        for part in (
            query,
            goal,
            experience_level,
            equipment,
            constraints,
            f"{filters.days_per_week} day" if filters.days_per_week else None,
            (
                f"{filters.session_length_minutes} minute"
                if filters.session_length_minutes
                else None
            ),
        )
        if part
    )
    query_tokens = _tokens(query_text)
    name_tokens = _tokens(summary.get("name"))
    description_tokens = _tokens(summary.get("description"))
    category_tokens = _tokens(summary.get("category"))
    author_tokens = _tokens(summary.get("author"))
    source_tokens = _tokens(summary.get("source_label"))
    preview_tokens = _tokens(" ".join(summary.get(preview_key, []) or []))

    raw_score = 0.0
    reasons: list[str] = []

    name_overlap = query_tokens & name_tokens
    name = _normalize(summary.get("name"))
    # Quoting a name is explicit, so it counts even when every word is filler.
    name_quoted = bool(name) and name in {
        _normalize(quoted) for quoted in _QUOTED_RE.findall(filters.query)
    }
    if name_overlap or name_quoted:
        name_score = min(8.0, 4.0 * len(name_overlap))
        # Filler is ignored, so short names like "Leg Day" need credit for full matches.
        name_words = {token for token in name_tokens if not token.isdigit()}
        if name_words and name_words <= name_overlap:
            name_score = max(name_score, 6.0)
        if name_quoted or (" " in name and _contains_any(_normalize(query), (name,))):
            name_score = 8.0
        raw_score += name_score
        reasons.append("name match")

    category_overlap = query_tokens & category_tokens
    if category_overlap:
        raw_score += 3.0
        reasons.append("category match")

    requested_source = _tokens(query) & (author_tokens | source_tokens)
    if requested_source:
        raw_score += 2.0
        reasons.append("source match")

    description_overlap = query_tokens & description_tokens
    if description_overlap:
        raw_score += min(4.0, 2.0 * len(description_overlap))
        reasons.append("description match")

    preview_overlap = query_tokens & preview_tokens
    if preview_overlap:
        raw_score += min(3.0, 1.0 * len(preview_overlap))
        reasons.append(
            "program preview match" if is_program else "exercise preview match"
        )

    if str(summary.get("visibility", "")).endswith("public"):
        raw_score += 0.5
    if summary.get("is_readonly"):
        raw_score += 0.5

    times_used = int(summary.get("times_used") or 0)
    raw_score += min(1.0, times_used / 20)

    candidate_normalized = _normalize(
        _split_exclusions(_candidate_text(summary, preview_key))[0]
    )
    query_features = (
        _detect_features(query_text, _SPLIT_PHRASES)
        | _detect_features(query_text, _GOAL_PHRASES)
        | _detect_features(query_text, _EQUIPMENT_PHRASES)
    )
    candidate_features = (
        _detect_features(candidate_normalized, _SPLIT_PHRASES)
        | _detect_features(candidate_normalized, _GOAL_PHRASES)
        | _detect_features(candidate_normalized, _EQUIPMENT_PHRASES)
    )
    feature_matches = query_features & candidate_features
    if feature_matches:
        raw_score += min(6.0, 2.0 * len(feature_matches))
        reasons.append("matches " + ", ".join(sorted(feature_matches)[:3]) + " intent")

    equipment_features = _detect_features(equipment, _EQUIPMENT_PHRASES)
    if equipment_features and not (equipment_features & candidate_features):
        raw_score -= 3.0

    goal_features = _detect_features(
        f"{goal} {experience_level}",
        _GOAL_PHRASES,
    )
    if goal_features and not (goal_features & candidate_features):
        raw_score -= 3.0

    frequency_matches = False
    if is_program and filters.days_per_week is not None:
        weekly_frequency = int(summary.get("weekly_frequency") or 0)
        frequency_matches = weekly_frequency == filters.days_per_week
        if frequency_matches:
            raw_score += 4.0
            reasons.append(f"{weekly_frequency}-day match")
        elif weekly_frequency:
            raw_score -= min(3.0, abs(weekly_frequency - filters.days_per_week))

    if filters.session_length_minutes is not None:
        session = filters.session_length_minutes
        express_requested = session <= 35
        express_candidate = _contains_any(
            candidate_normalized,
            ("express", "quick", "30 minute", "30 min", "short"),
        )
        if express_requested and express_candidate:
            raw_score += 2.0
            reasons.append("session length match")
        elif express_requested:
            raw_score -= 1.0

    score = max(0.0, min(1.0, raw_score / 16.0))
    if frequency_matches and _only_asks_for_frequency(filters):
        score = max(score, _MIN_SCORE)
    if not reasons:
        reasons.append("closest public library match")

    return RankedRecommendation(
        summary=summary,
        score=score,
        reason="; ".join(reasons[:3]).capitalize() + ".",
    )


def rank_recommendations(
    summaries: list[dict[str, Any]],
    filters: RecommendationFilters,
    *,
    preview_key: str,
    limit: int,
    is_program: bool = False,
) -> list[RankedRecommendation]:
    excluded = excluded_equipment(filters)
    ranked = [
        _score_candidate(
            summary,
            filters,
            preview_key=preview_key,
            is_program=is_program,
        )
        for summary in summaries
        if not (excluded and _has_excluded_equipment(summary, preview_key, excluded))
    ]
    ranked.sort(
        key=lambda item: (
            item.score,
            int(item.summary.get("times_used") or 0),
            -int(item.summary.get("id") or 0),
        ),
        reverse=True,
    )
    return [item for item in ranked if item.score >= _MIN_SCORE][:limit]
