"""Learning item types supported by the content extraction pipeline."""

SUPPORTED_ADDITIONAL_TYPES = frozenset(
    {"assignment", "practice_exercise", "quiz"}
)
ADDITIONAL_TYPES = frozenset(
    {*SUPPORTED_ADDITIONAL_TYPES, "other", "unknown"}
)
