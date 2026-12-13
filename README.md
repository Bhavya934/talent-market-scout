# Talent Market Scout

Talent Market Scout turns a hiring question into a brief on advertised skills, pay and hiring competition. Each finding links to the job postings behind it.

The CLI and browser share one LangGraph workflow. Gemini interprets requests, plans searches and extracts skills. A LangChain tool retrieves jobs from TheirStack. Pydantic validates the evidence and Python computes the statistics.

[Clear request](samples/clear_run/brief.md) · [Clarification example](samples/ambiguous_run/brief.md) · [One-page write-up](WRITEUP.md) · [Design notes](DESIGN.md)

## Run locally

Use Python 3.10 or newer. The commands below use PowerShell and the direct dependency versions tested on Python 3.10.11. The unpinned equivalents are in `requirements.txt`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-tested.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

In the local .env file set GOOGLE_API_KEY from [Google AI Studio](https://aistudio.google.com/apikey),
THEIRSTACK_API_KEY from the [TheirStack dashboard](https://app.theirstack.com/), and LLM_MODEL
to a Gemini model supporting native structured output and tool calling. The samples used
gemini-3.1-flash-lite. Keep keys private. Run from the project root.

### Local browser interface

```powershell
.\.venv\Scripts\python.exe run_web.py
```

Open [the local workspace](http://127.0.0.1:8765/). Both saved reports work without keys or API calls.

1. Enter a hiring request, target and record cap. Answer any clarification questions.
2. Check the requirements, titles, geography, dates, work mode and currency before approving. Separate titles with semicolons. Cancel and rephrase if a mandatory requirement is missing.
3. Review any proposed expansion. Only titles can change at this step.
4. Download the JSON or Markdown report. Check warnings for missing pages or failed analysis batches.

Reload the same tab to recover a pause or report within 30 minutes of the last step. Unsaved edits are lost. After a connection failure, use **Check request status** to avoid repeating a search. Restarting the server clears active sessions.

The local server has no user accounts. Use separate browser profiles to keep saved defaults private. You can save currency and work mode during review and opt in on a later request. **Forget** removes the profile's preferences.

### Command line

```powershell
.\.venv\Scripts\python.exe run_cli.py "Data Analyst in New York City, United States" --target 4 --budget 5 --review
.\.venv\Scripts\python.exe run_cli.py "Engineer in Texas" --target 4 --budget 5
```

CLI review is optional. Press Enter to approve or type a JSON edit such as
`{"target_count":3,"title_variants":["Data Analyst"]}`. Type cancel to stop.
`--use-preferences` enables review with the separate CLI preference file, if present.

Answer clarification questions together on one line. The small commands above conserve credits.
Exports go to a fresh runs subdirectory unless you pass --out with a new directory.
Each folder contains brief.json, brief.md and clarifications.json. Input and ads go to
external APIs. Avoid personal or confidential information. Local exports include user answers.

## Saved runs · 13 December 2026

Both examples used live Gemini and TheirStack with the graph's automatic planning path.
Open them from the home screen without using credits. The full inputs and outcomes are in each
JSON file. New searches can return different ads and model decisions.

| Request | Target / cap | Retrieved / unique | Confirmed | Employer names | Leading skills | Comparable pay |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| [New York City](samples/clear_run/brief.json) | 21 / 25 | 25 / 25 | 15 | 13 | SQL 12 (80%) | 5 (33.33%) |
| [Texas](samples/ambiguous_run/brief.json) | 20 / 24 | 20 / 20 | 20 | 14 | Java and Python 9 each (45%) | 1 (5%) |

**Clear request.** “Data Analyst in New York City, United States. Any seniority and work mode.
Report advertised pay in USD.” The agent skipped clarification. It retrieved 21 ads and then
four more after extending the search from 30 to 60 days. The overlapping searches reported
597 and 1,327 matches. Ten ads failed the original location check. The current matcher
recognizes three more eligible locations, including the Bronx and East Elmhurst. The saved
report preserves the original results because excluded ads lack the full evidence needed
to repeat the analysis. The record cap stopped further retrieval.
The median was $82,000 per year. Only five of 15 ads had comparable pay, below the 50%
coverage required for a band.

**Ambiguous request.** “Engineer in Texas” paused for the engineering discipline.
The [actual question and scripted answer](samples/ambiguous_run/clarifications.json) show
how the same thread resumed for statewide software engineering, any level or work mode,
pay in USD. One 30-day search returned 20 of 3,810 matches. One disclosed range had an
annual midpoint of $171,450. That single observation cannot establish a band.

The exports were regenerated offline from these runs after normalizing additional skill
spellings and refining report wording. The original source mentions, job IDs, decisions
and pay fields are preserved. The examples contain limited citations and omit full job
descriptions. Review [TheirStack's data-use terms](https://theirstack.com/en/docs/legal/terms-and-conditions)
before sharing exports or redistributing data.

## Cost controls

Live runs consume Gemini quota and TheirStack credits. The default goal is 10 relevant jobs
and the default budget caps successfully returned raw records at 15 across searches.
[TheirStack charges per job returned](https://theirstack.com/en/docs/api-reference/jobs/search_jobs_v1).
Timed-out requests can reach the provider and still incur charges. Check your
[TheirStack plan](https://theirstack.com/en/docs/pricing/plans) and Gemini billing first.
One strategy retrieves up to five pages of 25. The target must fit the budget, at most 375.
Run offline tests without API keys or credits using

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Workflow

```mermaid
flowchart LR
    D[Load defaults] --> U[Understand]
    U -->|Unclear| Q[Pause for answers]
    Q -->|Resume same thread| U
    U -->|Ready| P[Plan]
    U -->|Still unclear after two rounds| E[Stop]
    P -->|Review enabled| R[Approve or edit]
    R -->|Cancel| E
    R --> S[Search tool]
    P -->|Failed expansion| T[Statistics]
    S -->|No new ads| A[Combine verified evidence]
    P -->|Automatic| S
    S -->|Send| W[Parallel extraction workers]
    W --> A[Combine verified evidence]
    A -->|Sparse and budget available, twice at most| P
    A --> T[Statistics]
    T --> B[Validated brief]
```

- agent/state.py holds the shared TypedDict. agent/models.py validates data at boundaries.
- agent/graph.py wires routing and checkpoints. agent/nodes.py runs prompts from agent/prompts.py.
- agent/tools.py calls the [TheirStack API](https://theirstack.com/en/docs/api-reference).
  Each attempt records its actual title choices, date window, provider total when available,
  retrieved count and retries. Never add overlapping provider totals.
- agent/report.py calculates figures and constructs the brief. agent/presentation.py prepares
  Markdown and shared display values. Both run_web.py and run_cli.py use the same validated brief.

## Reading the results

Provider totals can overlap across searches. Skill and disclosure percentages use unique, confirmed ads as the denominator. Skill mentions include preferences. The report lists mandatory requirements separately. Check individual decisions in `run_notes.assessments` for new runs.

The outlook describes advertising pressure. A small sample, employer concentration or incomplete analysis can reduce confidence. A single comparable salary cannot establish a band. See [the methodology](DESIGN.md) for geographic matching, pay normalization and confidence thresholds.

If evidence is insufficient, the report can omit the outlook. Check search status before interpreting an empty result. An unresolved request or unrecoverable planning error stops the CLI before export.
