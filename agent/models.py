"""Validated requests, evidence, statistics and reports for the hiring workflow."""

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import (
    BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, field_validator, model_validator,
)

from .skills import canonical

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
WorkMode = Literal["Remote", "Hybrid", "On-site"]
Currency = Annotated[str, Field(pattern="^[A-Z]{3}$")]
Count = Annotated[int, Field(strict=True, ge=0)]
Amount = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
PayPeriod = Literal["hour", "day", "week", "biweek", "month", "quarter", "year"]


class HiringRequest(BaseModel):
    """Extract only stated preferences. Leave unresolved details null."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    role: NonBlank | None = None
    location: NonBlank | None = None
    seniority: NonBlank | None = None
    work_mode: WorkMode | None = None
    allowed_modes: list[WorkMode] | None = Field(default=None, min_length=2, max_length=3)
    currency: Currency | None = None
    country: NonBlank | None = None
    country_code: str | None = Field(default=None, pattern="^[a-z]{2}$")
    region: NonBlank | None = None
    city: NonBlank | None = None
    required_skills: list[NonBlank] | None = None
    preferred_skills: list[NonBlank] | None = None
    exclusions: list[NonBlank] | None = None
    employment_type: NonBlank | None = None
    minimum_years: Count | None = None
    maximum_years: Count | None = None

    @model_validator(mode="after")
    def valid_constraints(self):
        if self.allowed_modes and (self.work_mode or len(set(self.allowed_modes)) != len(self.allowed_modes)):
            raise ValueError("Specify one work mode or distinct alternatives.")
        if self.minimum_years is not None and self.maximum_years is not None and self.maximum_years < self.minimum_years:
            raise ValueError("Invalid experience range.")
        return self


class ClarificationDecision(BaseModel):
    """Ask focused questions only when ambiguity would change the search."""

    model_config = ConfigDict(extra="forbid", strict=True)

    request: HiringRequest
    needs_clarification: bool
    questions: list[NonBlank] = Field(max_length=3, description="Empty when ready to search.")

    @model_validator(mode="after")
    def check_routing(self) -> "ClarificationDecision":
        if self.needs_clarification != bool(self.questions):
            raise ValueError("Ask one to three questions if clarification is needed, otherwise none.")
        if not self.needs_clarification and not (self.request.role and self.request.location):
            raise ValueError("Planning requires both a role and a location.")
        if len({q.casefold() for q in self.questions}) != len(self.questions):
            raise ValueError("Clarification questions must be distinct.")
        return self


class SearchPlan(BaseModel):
    """Search parameters for one strategy, independent of API pagination."""

    model_config = ConfigDict(extra="forbid")

    title_variants: list[NonBlank] = Field(min_length=1)
    location: NonBlank
    country_code: str = Field(pattern="^[a-z]{2}$", description="Lowercase country code, e.g. in")
    start_date: date
    end_date: date
    target_count: int = Field(strict=True, gt=0, description="Target unique relevant postings")
    work_mode: WorkMode | None = None

    description_terms: list[NonBlank] | None = None
    country_wide: bool = False
    employment_filter: Literal["full_time", "part_time"] | None = None

    @field_validator("title_variants", "description_terms")
    @classmethod
    def provider_terms(cls, titles: list[str] | None) -> list[str] | None:
        if titles is None:
            return None
        unique = {}
        for title in titles:
            # TheirStack rejects literal commas. Keep all words in one alternative.
            title = re.sub(r"[\s,]+", " ", title).strip()
            if not any(c.isalnum() for c in title):
                raise ValueError("A search term needs at least one letter or number.")
            unique.setdefault(title.casefold(), title)
        return list(unique.values())

    @model_validator(mode="after")
    def check_dates(self) -> "SearchPlan":
        if self.start_date > self.end_date:
            raise ValueError("Search start date must not exceed end date.")
        return self


class SearchAttempt(BaseModel):
    """One search outcome including technical retries. Store only sanitized errors."""

    model_config = ConfigDict(extra="forbid")

    plan: SearchPlan
    provider: NonBlank
    status: Literal["success", "empty", "partial", "failed"]
    provider_total: Count | None = None
    retrieved_count: Count
    retry_count: Count = 0
    error: NonBlank | None = None

    @model_validator(mode="after")
    def check_outcome(self) -> "SearchAttempt":
        if (self.status in ("success", "partial")) != (self.retrieved_count > 0):
            raise ValueError("Only successful or partial searches return records.")
        if (self.status in ("partial", "failed")) != (self.error is not None):
            raise ValueError("Only partial or failed searches require an error.")
        if self.status == "failed" and self.provider_total is not None:
            raise ValueError("A failed search has no verified provider total.")
        return self


class SalaryInformation(BaseModel):
    """Preserve one-sided ranges. Use JobPosting.salary=None for absent pay."""

    model_config = ConfigDict(extra="forbid")

    minimum: Amount | None = None
    maximum: Amount | None = None
    currency: Currency | None = None
    period: PayPeriod | None = None
    source: Literal["employer_disclosed", "predicted", "unknown"] = "unknown"

    @model_validator(mode="after")
    def check_bounds(self) -> "SalaryInformation":
        if self.minimum is None and self.maximum is None:
            raise ValueError("At least one salary bound is required.")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("Minimum salary must not exceed maximum salary.")
        return self


class Duplicate(BaseModel):
    posting_id: NonBlank
    source_url: HttpUrl | None = None
    reason: NonBlank


class JobLocation(BaseModel):
    """Keep jurisdiction attached to its own office in multi-location ads."""

    label: NonBlank
    country_code: str | None = None


class JobPosting(BaseModel):
    """Normalized advertisement. The provider adapter supplies a stable posting ID."""

    model_config = ConfigDict(extra="forbid")

    posting_id: NonBlank
    provider: NonBlank
    title: NonBlank
    company: NonBlank | None = None
    location: NonBlank | None = None
    search_index: Count | None = None
    locations: list[JobLocation] = Field(default_factory=list)
    country_codes: list[str] = Field(default_factory=list)
    work_mode: WorkMode | None = None
    seniority: NonBlank | None = None
    employment_statuses: list[str] = Field(default_factory=list)
    duplicates: list[Duplicate] = Field(default_factory=list)
    description: NonBlank | None = None
    posted_date: date | None = None
    source_url: HttpUrl | None = None
    salary: SalaryInformation | None = None
    salary_evidence: dict[str, str | float | None] | None = None


class PostingEvidence(BaseModel):
    """Extract explicit skills and verbatim supporting text for one supplied ID."""

    model_config = ConfigDict(extra="forbid", strict=True)

    posting_id: NonBlank
    is_relevant: bool
    skills: list[NonBlank]
    evidence_snippets: list[NonBlank]

    @field_validator("skills")
    @classmethod
    def normalize_skills(cls, skills: list[str]) -> list[str]:
        unique = {}
        for skill in skills:
            name = canonical(skill)
            unique.setdefault(name.casefold(), name)
        return list(unique.values())

    @model_validator(mode="after")
    def check_support(self) -> "PostingEvidence":
        if self.skills and not self.evidence_snippets:
            raise ValueError("Extracted skills require supporting text.")
        return self


class BatchAnalysis(BaseModel):
    """Return one result per input posting, including irrelevant postings."""

    model_config = ConfigDict(extra="forbid")
    postings: list[PostingEvidence] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def check_ids(self) -> "BatchAnalysis":
        if len({p.posting_id for p in self.postings}) != len(self.postings):
            raise ValueError("Duplicate posting ID within batch.")
        return self

    def verify_against(self, texts: dict[str, str]) -> None:
        """Check against exactly the texts supplied to this extraction call."""
        if {p.posting_id for p in self.postings} != texts.keys():
            raise ValueError("Batch contains unknown IDs or omitted input postings.")
        for posting in self.postings:
            if any(s not in texts[posting.posting_id] for s in posting.evidence_snippets):
                raise ValueError(f"Unverified quote for {posting.posting_id}")

    @staticmethod
    def merge(batches: list["BatchAnalysis"]) -> dict[str, PostingEvidence]:
        merged = {}
        for batch in batches:
            for posting in batch.postings:
                if merged.setdefault(posting.posting_id, posting) != posting:
                    raise ValueError(f"Conflicting evidence for {posting.posting_id}")
        return merged


def percentage(count: int, total: int) -> float | None:
    return round(100 * count / total, 2) if total else None


class EvidenceCount(BaseModel):
    """A named skill or employer with unique supporting IDs."""

    model_config = ConfigDict(extra="forbid")
    name: NonBlank
    posting_ids: list[NonBlank] = Field(min_length=1)
    count: Count
    percentage: float = Field(ge=0, le=100, strict=True, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_count(self) -> "EvidenceCount":
        if self.count != len(self.posting_ids) or self.count != len(set(self.posting_ids)):
            raise ValueError("Count must match unique supporting IDs.")
        return self


class SalaryStatistics(BaseModel):
    """Comparable employer-disclosed observations only. Predictions are counted separately."""

    model_config = ConfigDict(extra="forbid")
    currency: Currency | None = None
    period: PayPeriod | None = None
    sample_size: Count
    supporting_posting_ids: list[NonBlank]
    disclosed_count: Count
    predicted_count: Count
    disclosure_percentage: float | None = Field(ge=0, le=100, strict=True, allow_inf_nan=False)
    individual_observation: Amount | None = None
    exclusions: dict[str, list[NonBlank]] = Field(default_factory=dict)
    p25: Amount | None = None
    median: Amount | None = None
    p75: Amount | None = None

    @model_validator(mode="before")
    @classmethod
    def read_legacy_singleton(cls, data):
        if (isinstance(data, dict) and data.get("sample_size") == 1
                and "individual_observation" not in data and data.get("median") is not None):
            return dict(data, individual_observation=data["median"], median=None)
        return data

    @model_validator(mode="after")
    def check_sample(self) -> "SalaryStatistics":
        ids = self.supporting_posting_ids
        if not (len(set(ids)) == len(ids) == self.sample_size <= self.disclosed_count):
            raise ValueError("Invalid salary sample or duplicate supporting IDs.")
        if self.sample_size and (not self.currency or not self.period):
            raise ValueError("A salary sample requires comparable units.")
        if (self.sample_size == 1) != (self.individual_observation is not None):
            raise ValueError("Only a singleton has an individual observation.")
        if (self.sample_size >= 2) != (self.median is not None):
            raise ValueError("Report a median only for two or more observations.")
        if self.p25 is not None or self.p75 is not None:
            if (self.sample_size < 2 or self.p25 is None or self.p75 is None
                    or not self.p25 <= self.median <= self.p75):
                raise ValueError("Invalid or unsupported salary quartiles.")
        elif self.sample_size >= 2:
            raise ValueError("Report both quartiles for multiple observations.")
        return self


class MarketStatistics(BaseModel):
    """Python-generated figures for one deduplicated set of relevant ads."""

    model_config = ConfigDict(extra="forbid")
    retrieved_count: Count
    duplicates_removed: Count
    unique_count: Count
    relevant_count: Count
    analyzed_posting_ids: list[NonBlank]
    recency_days: int = Field(strict=True, gt=0)
    recent_count: Count
    known_posting_dates: Count
    usable_descriptions: Count
    top_employers: list[EvidenceCount]
    skills: list[EvidenceCount]
    compensation: SalaryStatistics

    @model_validator(mode="after")
    def check_evidence(self) -> "MarketStatistics":
        ids = set(self.analyzed_posting_ids)
        n = self.relevant_count
        if not (len(ids) == len(self.analyzed_posting_ids) == n <= self.unique_count):
            raise ValueError("Relevant count must match unique analyzed IDs.")
        if self.unique_count + self.duplicates_removed > self.retrieved_count:
            raise ValueError("More records accounted for than retrieved.")
        if not self.recent_count <= self.known_posting_dates <= n or self.usable_descriptions > n:
            raise ValueError("Invalid posting coverage.")
        pay = self.compensation
        if pay.exclusions:
            excluded = [key for group in pay.exclusions.values() for key in group]
            if (len(excluded) + pay.sample_size != n or
                    set(excluded).union(pay.supporting_posting_ids) != ids):
                raise ValueError("Each posting must be included or excluded exactly once.")
        if (pay.disclosed_count + pay.predicted_count > n
                or not ids.issuperset(pay.supporting_posting_ids)
                or pay.disclosure_percentage != percentage(pay.disclosed_count, n)):
            raise ValueError("Salary evidence does not match analyzed postings.")
        for rows in (self.skills, self.top_employers):
            if len({row.name.casefold() for row in rows}) != len(rows):
                raise ValueError("Duplicate skill or employer.")
            for row in rows:
                if not ids.issuperset(row.posting_ids) or row.percentage != percentage(row.count, n):
                    raise ValueError(f"Invalid supporting IDs or percentage for {row.name}")
        return self


class ReportModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MarketInsight(ReportModel):
    finding: NonBlank
    confidence: Literal["High", "Medium", "Low"]
    confidence_reason: NonBlank = "Legacy report without a recorded confidence rationale."
    supporting_count: Count
    evidence_ids: list[NonBlank] = Field(min_length=1)

    @model_validator(mode="after")
    def check_support(self) -> "MarketInsight":
        if not self.supporting_count == len(self.evidence_ids) == len(set(self.evidence_ids)):
            raise ValueError("Insight count must match unique citations.")
        # Sample size sets a ceiling. Weak or biased evidence can lower confidence.
        if self.supporting_count < {"Low": 1, "Medium": 10, "High": 30}[self.confidence]:
            raise ValueError("Too few observations for this confidence level.")
        return self


class SalaryBand(ReportModel):
    minimum: Amount
    maximum: Amount
    currency: Currency
    period: Literal["hour", "day", "week", "month", "year"]

    @model_validator(mode="after")
    def check_range(self) -> "SalaryBand":
        if self.minimum > self.maximum:
            raise ValueError("Recommended salary range is reversed.")
        return self


class Recommendations(ReportModel):
    title_reason: NonBlank | None = None
    pay_action: NonBlank | None = None
    skill_action: NonBlank | None = None
    hiring_action: NonBlank | None = None
    suggested_title: NonBlank | None
    salary_band: SalaryBand | None
    priority_skills: list[NonBlank]
    evidence_ids: list[NonBlank]
    limitations: list[NonBlank]

    @model_validator(mode="after")
    def check_gaps(self) -> "Recommendations":
        sections = (self.suggested_title, self.salary_band, self.priority_skills)
        if not all(sections) and not self.limitations:
            raise ValueError("Explain unavailable recommendations.")
        if any(sections) and not self.evidence_ids:
            raise ValueError("Recommendations require evidence.")
        return self


class HiringOutlook(ReportModel):
    category: Literal["Favourable", "Competitive", "Hard to fill"]
    reason: NonBlank = Field(pattern=r"^[^\r\n]+$")
    evidence_ids: list[NonBlank] = Field(min_length=1)


class ClarificationTurn(ReportModel):
    questions: list[NonBlank] = Field(min_length=1, max_length=3)
    answer: NonBlank


class Assessment(ReportModel):
    posting_id: NonBlank
    title: NonBlank
    location: str | None
    source_url: HttpUrl | None
    status: Literal["confirmed", "partial", "mismatch"]
    reasons: list[NonBlank]
    duplicates: list[Duplicate] = Field(default_factory=list)


class RunNotes(ReportModel):
    skill_metric: Literal["positive_mentions"] | None = Field(default=None, exclude_if=lambda value: value is None)
    analysis_date: date | None = None
    record_cap: Count | None = None
    analysis_warnings: list[NonBlank] = Field(default_factory=list)
    omitted_ids: list[NonBlank] = Field(default_factory=list)
    assessments: list[Assessment] = Field(default_factory=list)
    original_request: NonBlank
    clarifications: list[ClarificationTurn]
    search_attempts: list[SearchAttempt] = Field(min_length=1)
    search_expansions: int = Field(strict=True, ge=0, le=2)
    postings_analyzed: Count
    duplicates_removed: Count
    assumptions: list[NonBlank]
    warnings: list[NonBlank]
    limitations: list[NonBlank]


class SourceReference(ReportModel):
    """Compact citation without the full job description."""

    posting_id: NonBlank
    provider: NonBlank
    title: NonBlank
    company: NonBlank | None = None
    source_url: HttpUrl | None = None
    posted_date: date | None = None
    location: NonBlank | None = None
    salary: SalaryInformation | None = None
    salary_evidence: dict[str, str | float | None] | None = None
    skill_mentions: list[NonBlank] = Field(default_factory=list)


class Coverage(ReportModel):
    """Separate confirmed evidence from processing outcomes and collection limits."""
    start: date
    end: date
    distinct_employers: Count
    known_employer_ads: Count
    top_three_count: Count
    top_three_percentage: float | None = Field(ge=0, le=100)
    analyzed: Count | None
    partial_matches: Count | None
    rejected: Count | None
    omitted: Count | None
    unprocessed_records: Count
    incomplete: bool
    cap_reached: bool


class MarketBrief(ReportModel):
    """Assemble in Python and validate before rendering either export format."""

    summary: list[NonBlank] = Field(min_length=2, max_length=3, description="One sentence per entry")
    status: Literal["completed", "insufficient_evidence"]
    request: HiringRequest
    statistics: MarketStatistics
    insights: list[MarketInsight]
    recommendations: Recommendations
    hiring_outlook: HiringOutlook | None
    run_notes: RunNotes
    sources: list[SourceReference]
    coverage: Coverage | None = None

    @model_validator(mode="after")
    def check_report(self) -> "MarketBrief":
        stats, notes, advice = self.statistics, self.run_notes, self.recommendations
        if not self.request.role or not self.request.location:
            raise ValueError("Reports require a resolved role and location.")
        if (notes.postings_analyzed != stats.relevant_count
                or notes.duplicates_removed != stats.duplicates_removed
                or sum(a.retrieved_count for a in notes.search_attempts) != stats.retrieved_count):
            raise ValueError("Run notes and statistics disagree.")

        ids = set(stats.analyzed_posting_ids)
        if notes.assessments:
            checked = {a.posting_id for a in notes.assessments}
            confirmed = {a.posting_id for a in notes.assessments if a.status == "confirmed"}
            if len(checked) != len(notes.assessments) or len(checked) != stats.unique_count or confirmed != ids:
                raise ValueError("Match decisions must account for every job and agree with statistics.")
            if sum(len(a.duplicates) for a in notes.assessments) != stats.duplicates_removed:
                raise ValueError("Duplicate references disagree with the removal count.")
        elif notes.analysis_date and stats.unique_count:
            raise ValueError("Dated briefs require a decision for every unique ad.")
        if len(self.sources) != len(ids) or {s.posting_id for s in self.sources} != ids:
            raise ValueError("Provide exactly one source per analyzed posting.")
        if self.status == "completed":
            if not self.insights or self.hiring_outlook is None:
                raise ValueError("A completed brief requires insights and a hiring outlook.")
        elif self.hiring_outlook is not None or not notes.limitations:
            raise ValueError("Explain insufficient evidence and omit the outlook.")

        citations = [advice.evidence_ids] + [i.evidence_ids for i in self.insights]
        if self.hiring_outlook:
            citations.append(self.hiring_outlook.evidence_ids)
        for refs in citations:
            if len(refs) != len(set(refs)) or not ids.issuperset(refs):
                raise ValueError("Unknown or duplicate citation.")

        supported = {row.name.casefold() for row in stats.skills
                     if set(row.posting_ids).intersection(advice.evidence_ids)}
        if any(skill.casefold() not in supported for skill in advice.priority_skills):
            raise ValueError("Priority skills must appear in cited postings.")
        band, pay = advice.salary_band, stats.compensation
        if band and ((band.minimum, band.maximum, band.currency, band.period)
                     != (pay.p25, pay.p75, pay.currency, pay.period)
                     or not set(advice.evidence_ids).issuperset(pay.supporting_posting_ids)):
            raise ValueError("Salary advice must cite and match the disclosed interquartile range.")
        # Earlier exports predate analysis_date and the reproducible narrative.
        if notes.analysis_date or self.coverage or notes.record_cap is not None:
            from .report import verify_brief
            verify_brief(self)
        return self
