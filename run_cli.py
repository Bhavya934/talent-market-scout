"""Interactive local Talent Market Scout."""
import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.types import Command

from agent.graph import build_graph
from agent.models import MarketBrief
from agent.nodes import ModelUnavailable, Workflow
from agent.presentation import markdown
from agent.preferences import LocalStore
from agent.state import initial_state


def export(brief, directory):
    directory.mkdir(parents=True, exist_ok=False)
    for name, text in {
        "brief.json": brief.model_dump_json(indent=2, ensure_ascii=True),
        "brief.md": markdown(brief),
        "clarifications.json": json.dumps(brief.run_notes.model_dump()["clarifications"], indent=2),
    }.items():
        (directory / name).write_text(text, encoding="utf-8")


def run(app, query, read=input, review=False, use_preferences=False):
    config = {"configurable": {"thread_id": uuid4().hex}, "recursion_limit": 48, "max_concurrency": 3}
    start = dict(initial_state(query), review_plan=review or use_preferences, use_preferences=use_preferences)
    state = app.invoke(start, config)
    while state.get("__interrupt__"):
        questions = state["__interrupt__"][0].value
        if isinstance(questions, dict):
            print(json.dumps(questions, indent=2))
            raw = read("Enter to approve, JSON edits, or cancel: ").strip()
            answer = None if raw.lower() == "cancel" else json.loads(raw or "{}")
            if answer is None:
                raise ValueError("Search cancelled.")
            answer = {"edits": answer}
        else:
            answer = read("\n".join(questions) + "\n> ").strip()
            if not answer:
                raise ValueError("No clarification provided.")
        state = app.invoke(Command(resume=answer), config)
    if state.get("stop_reason"):
        raise ValueError(state["stop_reason"])
    return MarketBrief.model_validate(state["brief"])


def configured_workflow(target, budget):
    load_dotenv()
    for name in ("GOOGLE_API_KEY", "THEIRSTACK_API_KEY", "LLM_MODEL"):
        if not os.getenv(name, "").strip():
            raise ModelUnavailable(f"Missing {name}. Configure it in .env before starting a live search.")
    model = ChatGoogleGenerativeAI(model=os.environ["LLM_MODEL"], api_key=os.environ["GOOGLE_API_KEY"],
                                   temperature=0, max_retries=0, timeout=60)
    return Workflow(model, os.environ["THEIRSTACK_API_KEY"], target, budget)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", nargs="?")
    parser.add_argument("--review", action="store_true", help="Review each search before spending job credits")
    parser.add_argument("--use-preferences", action="store_true", help="Review with local saved defaults")
    parser.add_argument("--target", type=int, default=10)
    parser.add_argument("--budget", type=int, default=15, help="Maximum returned records per run")
    parser.add_argument("--out", type=Path, default=Path("runs") / uuid4().hex[:10])
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Choose a new output directory.")
    flow = configured_workflow(args.target, args.budget)
    store = LocalStore("runs/preferences.json" if args.use_preferences else None)
    brief = run(build_graph(flow, store), args.query or input("Hiring request: "),
                review=args.review, use_preferences=args.use_preferences)
    export(brief, args.out)
    print(" ".join(brief.summary))
    print(brief.status, args.out)
    for warning in brief.run_notes.warnings:
        print("Warning:", warning)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("Cancelled.")
    except Exception as exc:
        # Provider exceptions can contain sensitive request details.
        reason = str(exc) if isinstance(exc, ModelUnavailable) else "Check inputs, configuration and provider access."
        raise SystemExit(f"Run stopped: {reason}") from None
