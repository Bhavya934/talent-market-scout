# Talent Market Scout

## Architecture

The browser and CLI share one LangGraph workflow. Typed state keeps the original hiring request, clarification answers, search attempts and posting IDs together so a reviewer can trace each finding to the ads behind it.

```mermaid
flowchart LR
    A[Interpret] -->|Unclear| B[Ask recruiter]
    B -->|Resume| A
    A -->|Ready| C[Plan and fetch<br/>TheirStack ads]
    C --> D[Parallel analysis<br/>and verification]
    D -->|Sparse results| C
    D --> E[Compute stats<br/>and build brief]
```

Gemini proposes job titles and calls a LangChain search tool. Python checks the arguments against the plan and caps retrieval. LangGraph distributes unique ads across parallel batches. Gemini assesses fit and extracts skills. Python checks the wording of each requirement and calculates skill frequencies, pay quartiles and confidence from confirmed matches. Pydantic validates the final brief.

## Human-in-the-loop

“Engineer in Texas” could mean several disciplines. The graph calls `interrupt()` with up to three questions and saves state under a thread ID. In the sample run, the scripted answer specified software engineering. `Command(resume=...)` continued the same thread, preserving the statewide search. Two unresolved rounds stop the run.

Browser users review titles, location, dates and target count before retrieval. CLI users can opt in. A separate retrieval node prevents the review step from repeating a paid search.

## Failure modes

Incomplete descriptions can hide qualifications or remote work restrictions. Sparse results can trigger two broader searches while mandatory requirements stay fixed. Failed batches reduce coverage, which the brief flags.

In New York City, 12 of 15 confirmed Data Analyst ads mentioned SQL. Only five had comparable pay. Their median was $82,000 per year, but coverage fell below the 50% threshold for recommending a salary band. Advertising activity alone cannot establish candidate availability or time to hire.

## What I would build next

I would compare matching decisions with recruiter labels and test the outlook against actual hiring outcomes. I would also persist checkpoints with a retention limit so reviewers could resume after a server restart.
