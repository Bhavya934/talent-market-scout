# How Talent Market Scout builds a brief

A customer success manager asks how to advertise a Data Analyst role in New York City.
In the [saved run](samples/clear_run/brief.md), 12 of 15 confirmed ads mentioned SQL.
That supports describing how the team uses SQL. Five annual observations put the median
at $82,000, with too little pay coverage to recommend a band.

## Architecture and human review

A LangGraph StateGraph routes specific requests directly to planning. For “Engineer in Texas,”
the agent asks which discipline the user means. A call to `interrupt()` pauses execution.
MemorySaver preserves typed state under a thread ID. `Command(resume=...)` resumes that
thread with the original input and answer. Two unresolved rounds end the run.

Gemini proposes search terms. Browser users approve or edit each plan before Gemini
orders all titles through the bound TheirStack tool. The CLI offers the same review pause.
An optional LangGraph Store saves currency and work mode. When relevant ads fall short,
the agent can expand the window twice by 30 days while retaining earlier evidence.

## Web sessions and checkpoints

There are no login accounts. A random persistent profile cookie stands in for a local user.
Its SHA-256 digest selects a per-profile LangGraph Store snapshot containing only opted-in
currency and work mode. A second random session cookie plus the profile owns the run. Both
are HttpOnly and SameSite Strict. Use separate profiles on a shared computer. This HTTP
server binds only to loopback. Cookies are host-scoped and other local services on the same
host must be trusted. A shared browser profile is a shared identity.

The tab creates a random request ID before sending a start and keeps it in sessionStorage.
A repeated start with that ID returns the latest view. Opening a fresh tab starts independently.
A duplicated tab can inherit the current ID. One-time tokens prevent a second resume.
A server-generated LangGraph thread ID and MemorySaver belong to each graph. Clarification
and review are separate interrupt nodes. Replaying them rebuilds the prompt without repeating
planning or retrieval. Five invalid plan submissions stop a review. Two unresolved clarification
rounds stop the request. An invalid answer before resume leaves the token usable.

A short registry lock covers lookup and store access. A per-request lock protects each graph
invocation. Concurrent submissions get a running response and the browser polls status only.
At most four web invocations and three model calls run concurrently per process. The 64-entry
registry releases the graph at completion and expires paused runs and cached views 30 minutes
after their last transition. Polling does not extend the deadline. Closing a tab cannot cancel
an in-flight provider call. Refresh restores the last committed view. A server restart drops
all checkpoints and views. Profile files survive until forgotten or removed locally.
Invalid preference snapshots fall back to empty defaults. CLI runs use their own local store.

## Failure recovery

TheirStack uses 5-second connect and 25-second read timeouts. Retry a page once on connection
failure, timeout, HTTP 429, 500, 502, 503 or 504. Wait two seconds or follow Retry-After
(seconds or HTTP date). A wait above ten seconds stops retrieval instead of retrying early.
Invalid responses and permanent errors including 400, 401, 402, 403 and 422 stop immediately.
See [TheirStack errors](https://theirstack.com/en/docs/api-reference/errors). A lost response
can still cost credits. Five pages per search, three searches and one retry per page bound
the HTTP calls at 30. Only successful, sparse results can trigger up to two expansions.
Malformed records or failed pages retain prior valid records with a partial warning.

Gemini has a 60-second client timeout. Each model invocation gets one transient retry after
three seconds. An explicit quota or resource limit stops that invocation immediately. Invalid structured
output receives one correction prompt with compact Pydantic field and error types. Invalid
tool calls get one correction before execution. Neither fallback invents facts. An initial
planning failure stops the run. A failed expansion can return earlier evidence with warnings.

Each Send worker verifies the entire ID set. A failed batch produces a warning with its first
ID and size. Successful batches merge by posting ID and report order follows retrieval order.
Sorted warnings, per-posting checks and the incomplete-analysis flag expose gaps. Confidence
and outlook use the existing partial-data safeguards. No failed batch triggers fresh retrieval.
Ad text is untrusted and only goes to the extraction chain without tools. Grounding and
validation reduce erroneous claims but semantic model errors remain possible.


## Evidence and uncertainty

### From request to search

The original text and clarification turns stay in state. Gemini resolves a typed HiringRequest.
The graph retains the occupation, location hierarchy, years, seniority, required and preferred
skills, exclusions, employment type, work mode and currency. The review pause shows the
interpretation. A geography change clears stale city, region and country names. Original
input, accepted plan values and edited field names remain in the report. Currency affects
comparison only. A clarification can correct earlier details.
The latest explicit correction wins. An omitted, null or empty skill list cannot erase existing
requirements. A changed value needs support in the answer, such as a named level or a number
of years. Review warnings flag ignored proposals. Match additions by alias, apply explicit
removals and use the question to interpret a short reply such as “no preference”.
The approved plan controls editable fields, then clarification answers and the original request.
Opted-in defaults fill remaining gaps. Multiple acceptable modes are checked locally.
Review the extracted scope because unusual corrections can still be misunderstood.

Gemini proposes related titles and calls a bound tool. Python enforces the approved title
set, country, dates, work mode, budget and prior IDs. Each posting keeps the index of the
attempt that retrieved it. Later title edits apply to new searches. Explicitly edited titles
and dates survive automatic expansion. Up to two retries extend unlocked windows by 30 days,
allow additional title synonyms and drop the initial description prefilter. Run notes explain
each change. Mandatory evidence checks continue on every retry. If a full target of ads lacks
only work mode evidence despite the provider filter, stop with partial results to limit spending.

The [TheirStack schema](https://api.theirstack.com/openapi.json) supports job_title_or,
job_country_code_or, job_location_pattern_or, posted_at_gte/lte, job_id_not, workplace_types_or,
employment_statuses_or and job_description_contains_or. Use workplace types instead of the
deprecated remote flag. Filter full-time and part-time when specified. Initially search for
any required term or alias, then verify every requirement locally. Preferred skills never narrow
retrieval. The provider also supports title exclusions and title-derived seniority. Local
checks allow broader wording and avoid assuming every exclusion refers to a title.

[Search jobs](https://theirstack.com/en/docs/api-reference/jobs/search_jobs_v1) documents
POST /v1/jobs/search, inclusive ISO dates and string arrays for title and description terms.
Commas risk HTTP 422. Replace them with spaces before review and deduplication. Each title
matches all its words in any order. Alternatives are ORed. No title-list cap is specified there.
Keep pages 0–4 at up to 25 records each. The deprecated job_location_pattern_or still appears
as a regex filter. Verify it live before release. Migrating to job_location_or requires resolving
catalog IDs and testing ambiguous locations, with extra lookups for uncached names.

### Evidence decisions

Gemini evaluates semantic fit. Python checks title tokens and occupation terms, dated ads,
country codes, visible place components, work mode, seniority, employment, explicit years,
required skills and unwanted terms. Compare cities and regions within the same location segment.
Country-wide searches can use provider country codes. Exact place components work for unfamiliar
names. A small alias table handles alternate spellings and US states. Ambiguity goes to the
clarification prompt. Missing mandatory evidence produces partial matches. Conflicts or a
negative semantic judgment produce mismatches. Only confirmed IDs enter statistics and advice.
The report records each decision, its reasons and alternate citations. Title synonyms without
shared occupation terms, unrecognized locations, complex negations and unusual experience
language may need review. A positive skill mention does not establish proficiency.

### Geographic coverage

The [TheirStack job schema](https://api.theirstack.com/openapi.json) describes individual
offices in `locations`. The adapter keeps the original display text and pairs each office's
name and administrative division with its own country code. It also accepts older city
and state fields. Employer headquarters and relocation offers do not establish a job location.
The [search endpoint](https://theirstack.com/en/docs/api-reference/jobs/search_jobs_v1)
marks the existing pattern filter as deprecated. It still serves as a broad prefilter.
Local checks decide eligibility without a catalog lookup or extra provider call.

In `agent/geography.py`, names are compared within one office. A compatible office can
qualify a multi-office ad. Explicit conflicts across individual structured and displayed
locations require review. Missing details and broader labels are partial evidence.
An explicit conflicting jurisdiction excludes the office. Remote status alone supplies
no location. Bind residency and exclusion cues on either side of a jurisdiction list.
Explicit exclusions override wider eligibility. Unknown mandatory places need review.
Explicit nationwide eligibility can cover another office location. Conflicting structured
evidence and uncertain commuting limits require review. Complex exceptions,
unusual lists and places outside the small mapping can require manual review.

US state codes and names are interchangeable in US context. NYC and SF are city aliases.
The [five boroughs](https://www.nyc.gov/site/communityboards/about/the-boroughs.page)
belong to New York City, and [East Elmhurst](https://www.nyc.gov/site/nypd/bureaus/patrol/precincts/115th-precinct.page)
belongs to Queens. Containment goes upward only. New York State never proves a particular
city. Metro areas require explicit matching labels. Other supported relationships include
San Francisco in California, London in England, Hyderabad in Telangana, Mumbai in Maharashtra,
Chennai in Tamil Nadu, Bengaluru (Bangalore) in Karnataka and Gurugram (Gurgaon) in Haryana.

The saved New York run predates this matcher. Its location text also includes a missed
New York office in a comma-separated list. The two borough or neighbourhood cases and
this office pass the new geographic check. Original rejected-ad descriptions, employer
and pay records and extracted skill evidence are unavailable for a full replay.

### Duplicate policy

Keep the first record for a provider ID or canonical URL. Ignore known tracking parameters,
retain vacancy parameters and fragments. Across sites require matching normalized employer,
title and location plus identical copy or at least 90% intersection over union of four-word
phrases for descriptions of 40+ words with unchanged numbers. Conflicting structured work mode,
pay or employment prevents a content merge. Dates alone cannot distinguish a repost. This
heuristic may conflate identical templates or miss rewritten ads. Record every merged ID,
URL and reason, including retries.

### Skill evidence

LangGraph Send distributes extraction batches to at most three concurrent workers.
Append-only reducers combine results before routing. Each batch fits 200 ads and 20,000
text characters. Gemini sees up to 4,000 characters per ad. Python verifies IDs, keeps up to six literal
skill matches per ad and merges common aliases. Match positive title or description mentions only.
Bounded clause checks reject common negations. Positive mentions include alternatives,
preferences and team usage. Mandatory screening looks for a qualification, instruction or
compact skills list. Short lists can be ambiguous and unfamiliar prose may be missed. Preserve literal spelling in sources, then count each canonical skill once per posting.
Token boundaries distinguish Java, JavaScript, C-family names, React Native and SQL dialects.
Short forms use capitalization and context checks. Requested skills get priority. Missing
text, truncation and the six-skill cap can understate demand.

## How to read the outlook

These are uncalibrated screening rules for advertising pressure. Ads cannot establish candidate
supply, time to hire or actual hiring difficulty. A target changes retrieval and can change
which ads arrive. With the same ads, dates and search status, changing the target has no effect.

Use up to the latest 28 searched days so expansion cannot dilute a recent week. Zero relevant
ads gives no outlook. Otherwise use **Competitive** as a tentative default for partial searches
or failed batches, historical windows, fewer than ten current ads, under 80% valid in-window
dates across all ads or under 80% known employers in the current window. Also flag uncertainty
when the top three firms supply over half the current ads. A handful of campaigns can dominate.

- **Hard to fill** needs 20+ ads in the last seven days accounting for at least half the current
  sample across 10+ recent employers. Require 80% employer coverage and no top-three majority
  that week too. The volume and breadth floors guard against a handful of ads driving the result.
- **Favourable** needs all dates valid, a full four-week search and at most 10% in the last week.
  Under steady activity one week would account for about 25%. The two cutoffs leave room for noise.
- Other samples stay **Competitive**. Short windows, newest-first sampling and provider limits
  can inflate apparent recency. New briefs warn near recency, breadth or concentration
  cutoffs. This flags sensitivity without changing the category or predicting candidate supply.

## From evidence to a client brief

Python constructs the summary, advice and outlook. It retains the requested occupation
and seniority, respects edited titles and counts confirmed titles containing the suggested
wording. Required skills take priority. Up to three supported skills are highlighted.
Additional suggestions require repeated mentions and preferred skills remain optional.
If a frequency tie crosses the three-skill limit, the tied additional skills stay in the
frequency table without an arbitrary priority ranking.
A filter for mandatory skills already favours ads mentioning them.

Each dated MarketBrief recalculates statistics from its source records and checks
the narrative, confidence, recommendations and references before export. The run notes
preserve the search attempts and review outcomes. Coverage separates successful reviews,
partial matches, mismatches, omitted IDs and records that could not be normalized.
The legacy postings_analyzed and analyzed_posting_ids fields refer to confirmed ads.
Coverage.analyzed counts all successfully reviewed ads. Employer names are grouped
case-insensitively without inferring corporate ownership.

Markdown and the browser share formatted pay, disclosure and coverage values. Numbered
references lead to posting IDs, original skill mentions and source URLs. The JSON keeps
salary fields and exclusion reasons. The checks establish internal consistency.
Without storing full ads, a reviewer cannot replay the semantic decisions or text-based
duplicate detection from the export alone.

## Confidence in a finding

Count unique verified supporters for each finding separately. Below ten is Low because a single
record carries over a tenth of the sample. At ten allow Medium and at thirty allow High, where
one record contributes about 3%. These labels describe sample support without statistical guarantees.

Check known employers among supporters and field coverage among all relevant ads (dates for demand,
descriptions for skills, eligible observations for pay). Below half coverage or one firm supplying
at least half the support forces Low. Below 80% coverage, a firm supplying at least a third,
or partial search or analysis caps confidence at Medium. These screens distinguish majority gaps
from material minorities. Pay alone also gets that cap when the middle half spans more than the
median, a warning that roles or units may be heterogeneous. Each finding records its rationale.

## Pay evidence and arithmetic

The [TheirStack schema](https://api.theirstack.com/openapi.json) separates salary_string_raw
from parsed min_salary and max_salary in salary_period units. Keep these fields, salary_currency
and both annual bounds in JSON. Use annual bounds only when both native amounts are absent.
When a period is missing, keep the observation out of the comparison unless only annual bounds are supplied.

Accept standalone monetary displays or amounts attached to a pay label. Compare both endpoints
in order after expanding k or Indian LPA notation. A point must match both bounds. Check stated
currency and period before grouping. Separate bonuses and company figures from base pay.
A dedicated range label with structured bounds remains a weaker proxy when digits are absent.
One-sided and unparsed monetary disclosures count toward disclosure. Conflicting amounts or units
stay out of comparisons. Divide by all relevant ads, leaving the rate undefined for zero ads. This proxy
can misclassify source text. English estimate or prediction markers count separately. Exclude these,
unknown origins, invalid bounds, missing units and one-sided values from statistics. Record excluded IDs
by reason. Equal endpoints represent a point value. Each eligible ad contributes one midpoint.

Annualize weeks ×52, biweeks ×26, months ×12 and quarters ×4 assuming continuous pay. Keep hour
and day separate to avoid guessing schedules. Filter by requested currency, then take the largest
currency-period group without exchange conversion. Break ties by annual first, then lexical order.
One observation stands alone. For two or more, sort values and interpolate at zero-based positions
(n − 1) × 0.25, 0.5 and 0.75, rounding results to two decimals. The middle half can guide a band
from five values, the first size with distinct interior quartile ranks. Withhold it for partial
collection or analysis, majority coverage gaps, a firm supplying half or more, or excessive spread.
Small bands remain exploratory.


## Next improvements

Calibrate outlook rules against hiring outcomes, improve cross-site duplicate detection and add
persistent checkpoints. Larger samples and a review of salary provenance would improve pay guidance.
