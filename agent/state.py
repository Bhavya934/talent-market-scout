"""Shared state for one hiring request, checkpointed by LangGraph per thread.

Updates replace fields except the two append-only parallel analysis channels.
"""

from operator import add
from typing import Annotated, TypedDict


class Clarification(TypedDict):
    questions: list[str]
    answer: str


class InitialState(TypedDict):
    original_request: str
    clarifications: list[Clarification]
    search_expansions: int
    postings: list[dict[str, object]]
    duplicates_removed: int
    assumptions: list[str]
    warnings: list[str]


class AgentState(InitialState, total=False):
    """Fields below appear as their producing nodes finish."""

    # Understanding reads the original request and all clarification turns.
    # Planning reads the resolved preferences once no questions remain.
    role: str | None
    location: str | None
    seniority: str | None
    work_mode: str | None
    allowed_modes: list[str] | None
    currency: str | None
    country: str | None
    country_code: str | None
    region: str | None
    city: str | None
    required_skills: list[str] | None
    preferred_skills: list[str] | None
    exclusions: list[str] | None
    employment_type: str | None
    minimum_years: int | None
    maximum_years: int | None
    cleared_defaults: list[str]
    locked_titles: bool
    locked_dates: bool
    pending_questions: list[str]
    stop_reason: str
    seen_ids: list[int]
    as_of: str
    review_plan: bool
    budget: int
    use_preferences: bool
    saved_defaults: dict[str, str | None]

    # Planning supplies title variants, location, date range and target count.
    # Fetching records each attempt, including failures and provider totals.
    search_plan: dict[str, object]
    search_history: list[dict[str, object]]

    # Analysis reads unique relevant postings. Reporting combines extracted
    # evidence and Python statistics into one brief for both export formats.
    batch_results: Annotated[list[dict[str, object]], add]
    analysis_warnings: Annotated[list[str], add]
    market_stats: dict[str, object]
    brief: dict[str, object]


def initial_state(request: str) -> AgentState:
    """Start a fresh run. Resume an existing thread without reinitializing."""
    if not request.strip():
        raise ValueError("A hiring request is required.")

    return {
        "original_request": request,
        "clarifications": [],
        "search_expansions": 0,
        "postings": [],
        "duplicates_removed": 0,
        "assumptions": [],
        "warnings": [],
    }
