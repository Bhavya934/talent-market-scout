# Talent Market Scout

## Architecture

A hiring manager needs to know what competing employers advertise and how much evidence supports a recommendation. I built a LangGraph StateGraph that turns a hiring question into a brief with links to individual postings. The command line and browser use the same graph.

Typed state carries the original request, clarification answers, search history and evidence between nodes. Pydantic validates data at each boundary. I separated interpretation, retrieval, analysis and reporting so a reviewer can trace a conclusion back to the search that produced it.

Gemini proposes title variants and calls a LangChain tool. Python checks the arguments against the plan and limits the number of records fetched from TheirStack. The graph distributes unique ads across parallel analysis batches. Gemini assesses semantic fit and suggests skills. Python checks negation, optional wording and remote residency limits before counting matches. Only confirmed ads contribute to statistics. Computing counts, pay quartiles and confidence rules in Python makes results reproducible for the same evidence.

## Human-in-the-loop

“Engineer in Texas” leaves the discipline open. When Gemini identifies ambiguity that would change the search, a clarification node calls `interrupt()` with up to three questions. An in-memory checkpointer saves the graph state under a unique thread ID. `Command(resume=...)` returns the answer to that thread. I check proposed changes against the answer to preserve unrelated requirements. Two unresolved rounds stop the run.

The browser also pauses for plan approval before spending job credits. CLI users can opt into this step. Reviewers can adjust titles, location, dates and budgeted target. Keeping retrieval in a separate node avoids repeating a search when a review resumes.

## Failure modes

Sparse results can trigger up to two broader searches while mandatory checks remain in place. Incomplete descriptions can hide valid matches. I check both salary bounds against stated amounts. Unusual wording can hide restrictions. Semantic matching can also misinterpret specialized roles. Rate limits or failed batches can reduce coverage, so the brief flags incomplete evidence.

In New York City, 12 of 15 confirmed Data Analyst ads mentioned SQL. Five comparable ads had a median of $82,000 per year. With pay available for only a third of the sample, I withheld a salary recommendation. The outlook flags borderline advertising pressure in new runs. Candidate availability and time to hire remain unknown. Restarting the server loses paused workflows.

## What I would build next

I would review false matches against recruiter-labelled examples, verify salary provenance across sources and compare outlook labels with actual hiring outcomes. For longer reviews, I would persist checkpoints with an explicit retention policy.
