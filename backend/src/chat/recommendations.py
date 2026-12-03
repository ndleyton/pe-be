import re
from dataclasses import dataclass
from typing import Any

from src.exercises.substitution_service import ExerciseSubstitutionService


_MIN_SCORE = 0.45
_STRONG_SCORE = 0.75
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_QUOTED_RE = re.compile(r'["“]([^"“”]+)["”]')
# Filler and generic request words that would otherwise count as name/description matches.
_STOPWORDS = frozenset(
    "a an the for to of and or in on at with my me i you your some any can could "
    "please recommend suggest give find show want need looking good best new "
    "routine routines program programs plan plans workout workouts "
    "day days week weeks per minute minutes "
    "no not without avoid except".split()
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

# Names used by the recommendation tools and by stored exercise equipment.
_EQUIPMENT_TERMS = {
    **ExerciseSubstitutionService.KNOWN_EQUIPMENT_KEYWORDS,
    "cable": {"cable", "cables", "cable machine", "cable machines"},
    "kettlebell": {"kettlebell", "kettlebells", "kettle bell", "kettle bells", "kb"},
    "ez bar": {"ez bar", "e z curl bar", "ez curl bar", "e z bar"},
    "pull-up bar": {
        *ExerciseSubstitutionService.KNOWN_EQUIPMENT_KEYWORDS["pull-up bar"],
        *("pull up", "pull ups", "pullup", "pullups"),
        *("chin up", "chin ups", "chinup", "chinups"),
    },
    "bodyweight": {"bodyweight", "body weight", "bw", "body only", "calisthenics"},
    "gym": {"gym", "gyms"},
}
_EQUIPMENT_BY_TERM = {
    " ".join(_TOKEN_RE.findall(term)): equipment
    for equipment, terms in _EQUIPMENT_TERMS.items()
    for term in terms
}
# Longest first, so "smith machine" is not also read as "machine".
_EQUIPMENT_TERM = "|".join(sorted(_EQUIPMENT_BY_TERM, key=len, reverse=True))
_EQUIPMENT_RE = re.compile(rf"\b(?:{_EQUIPMENT_TERM})\b")
# Library descriptions such as "no barbell or machines needed" or "barbell-free".
_UNUSED_EQUIPMENT_RE = re.compile(
    rf"\b(?:no|without)\s+(?:any\s+|a\s+)?(?:{_EQUIPMENT_TERM})\b"
    rf"(?:\s+(?:or|nor)\s+(?:{_EQUIPMENT_TERM})\b)*"
    rf"|\b(?:{_EQUIPMENT_TERM})\s+free\b(?!\s+weights?\b)"
)
_GENERIC_EXERCISE_WORDS = frozenset(
    "exercise movement variation work training any all heavy".split()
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
    available_equipment: tuple[str, ...] = ()
    excluded_equipment: tuple[str, ...] = ()
    excluded_exercises: tuple[str, ...] = ()
    days_per_week: int | None = None
    session_length_minutes: int | None = None
    constraints: str | None = None


@dataclass(frozen=True)
class RankedRecommendation:
    summary: dict[str, Any]
    score: float
    reason: str
    # Limits the stored data could not confirm, so this is never a strong match.
    unverified: tuple[str, ...] = ()

    @property
    def is_strong(self) -> bool:
        return self.score >= _STRONG_SCORE and not self.unverified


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


def _find_equipment(text: str | None) -> set[str]:
    return {
        _EQUIPMENT_BY_TERM[term] for term in _EQUIPMENT_RE.findall(_normalize(text))
    }


def _without_unused_equipment(text: str | None) -> str:
    return _UNUSED_EQUIPMENT_RE.sub(" ", _normalize(text))


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif word.endswith(("sses", "shes", "ches", "xes")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    if word.endswith("ing") and re.search("[aeiou]", word[:-3]):
        word = word[:-3]
        if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "ls":
            word = word[:-1]
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


def _stems(text: str | None) -> list[str]:
    return [_stem(word) for word in _normalize(text).split()]


_GENERIC_EXERCISE_STEMS = frozenset(map(_stem, _GENERIC_EXERCISE_WORDS))


def _exercise_stems(term: str) -> list[str]:
    return [stem for stem in _stems(term) if stem not in _GENERIC_EXERCISE_STEMS]


def _has_exercise(text: str | None, term: str) -> bool:
    wanted = _exercise_stems(term)
    words = _stems(text)
    # "pull ups" and "pullups" are the same exercise.
    known = {*words, *(a + b for a, b in zip(words, words[1:]))}
    return bool(wanted) and (set(wanted) <= known or "".join(wanted) in known)


def _remove_exclusions(text: str | None, filters: RecommendationFilters) -> str:
    """Drop excluded terms, so that "no bands" earns no points for bands."""
    excluded = set(filters.excluded_equipment)
    words = _EQUIPMENT_RE.sub(
        lambda match: (
            " " if _EQUIPMENT_BY_TERM[match.group()] in excluded else match.group()
        ),
        _normalize(text),
    ).split()
    for term in filters.excluded_exercises:
        wanted = _exercise_stems(term)
        variants = [wanted, ["".join(wanted)]] if wanted else []
        for variant in variants:
            size = len(variant)
            start = 0
            while start + size <= len(words):
                if [_stem(word) for word in words[start : start + size]] == variant:
                    del words[start : start + size]
                else:
                    start += 1
    return " ".join(words)


def _check_limits(
    summary: dict[str, Any],
    preview_key: str,
    filters: RecommendationFilters,
    exclusions_known: bool,
) -> tuple[str, ...] | None:
    """Return the limits that could not be checked, or None if one is broken."""
    exercises: list[tuple[str | None, str]] = summary.get("exercises", [])
    text = _without_unused_equipment(_candidate_text(summary, preview_key))
    title = f"{summary.get('name') or ''} {summary.get('category') or ''}"
    stated = _find_equipment(text)
    required = set(stated)
    equipment_known = bool(exercises)
    for equipment, name in exercises:
        found = _find_equipment(equipment) | _find_equipment(name)
        required |= found
        if equipment and not _find_equipment(equipment):
            required.add(_normalize(equipment))
        elif not found:
            equipment_known = False

    if required & set(filters.excluded_equipment):
        return None
    available = set(filters.available_equipment)
    if available and required - available - {"bodyweight", "gym"}:
        return None
    if available and "gym" in stated and available <= {"bodyweight"}:
        return None
    names = [title, *(name for _, name in exercises), *summary.get(preview_key, [])]
    if any(
        _has_exercise(name, term)
        for term in filters.excluded_exercises
        for name in names
    ):
        return None

    unverified = []
    if (available or filters.excluded_equipment) and not equipment_known:
        unverified.append("equipment")
    if filters.excluded_exercises and not (exercises and exclusions_known):
        unverified.append("excluded exercises")
    if filters.constraints:
        unverified.append("other limits")
    return tuple(unverified)


def _only_asks_for_frequency(filters: RecommendationFilters) -> bool:
    days = filters.days_per_week
    if days is None or any(
        (
            filters.goal,
            filters.experience_level,
            filters.available_equipment,
            filters.excluded_equipment,
            filters.excluded_exercises,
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
    unverified: tuple[str, ...],
) -> RankedRecommendation:
    query = _remove_exclusions(filters.query, filters)
    goal = _remove_exclusions(filters.goal, filters)
    experience_level = _remove_exclusions(filters.experience_level, filters)
    query_text = " ".join(
        str(part)
        for part in (
            query,
            goal,
            experience_level,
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

    candidate_normalized = _without_unused_equipment(
        _candidate_text(summary, preview_key)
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
        unverified=unverified,
    )


def rank_recommendations(
    summaries: list[dict[str, Any]],
    filters: RecommendationFilters,
    *,
    preview_key: str,
    limit: int,
    is_program: bool = False,
) -> list[RankedRecommendation]:
    # An exclusion that matches no exercise at all may just be worded differently.
    exercise_names = {
        name for summary in summaries for _, name in summary.get("exercises", [])
    }
    exclusions_known = all(
        any(_has_exercise(name, term) for name in exercise_names)
        for term in filters.excluded_exercises
    )
    ranked = [
        _score_candidate(
            summary,
            filters,
            preview_key=preview_key,
            is_program=is_program,
            unverified=unverified,
        )
        for summary in summaries
        if (
            unverified := _check_limits(summary, preview_key, filters, exclusions_known)
        )
        is not None
    ]
    ranked.sort(
        key=lambda item: (
            not item.unverified,
            item.score,
            int(item.summary.get("times_used") or 0),
            -int(item.summary.get("id") or 0),
        ),
        reverse=True,
    )
    return [item for item in ranked if item.score >= _MIN_SCORE][:limit]
