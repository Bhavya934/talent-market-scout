"""Plan review happens in its own node so resuming never repeats planning."""
from datetime import date

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from .models import SearchPlan, HiringRequest
from .preferences import Preferences


def load_preferences(state, runtime: Runtime):
    """Snapshot once so interrupt replay cannot pick up another preference change."""
    if not state.get("use_preferences"):
        return {"saved_defaults": {}}
    try:
        if not getattr(runtime.store, "unavailable", False):
            return {"saved_defaults": Preferences(**runtime.store.read()).model_dump(exclude_none=True)}
    except (OSError, ValueError, TypeError):
        pass
    return {"saved_defaults": {}, "warnings": state["warnings"] + ["Saved preferences unavailable. Review the plan."]}


def review(state):
    prior = state["search_plan"]
    expansion = state["search_expansions"]
    saved = state["saved_defaults"] if not expansion else {}
    saved = {k: v for k, v in saved.items() if k not in state.get("cleared_defaults", [])}
    if state.get("allowed_modes"):
        saved.pop("work_mode", None)
    proposed = dict(prior, currency=state.get("currency") or saved.get("currency"))
    proposed["work_mode"] = prior["work_mode"] or saved.get("work_mode")
    requirements = {k: state[k] for k in HiringRequest.model_fields if state.get(k) is not None}
    message = dict(requirements=requirements, kind="plan", plan=proposed, expansion=expansion,
                   budget=state["budget"], error=None)
    for _ in range(5):
        reply = interrupt(message.copy())
        if reply is None:
            return {"stop_reason": "Search cancelled before fetching this plan."}
        try:
            edits = dict(reply["edits"])
            if set(edits) - {"title_variants", "location", "country_code", "start_date", "end_date",
                             "work_mode", "currency", "target_count"}:
                raise ValueError
            if edits.get("location", prior["location"]) != prior["location"]:
                edits["country_wide"] = False
            currency = edits.pop("currency", proposed["currency"])
            plan = SearchPlan.model_validate({**prior, "work_mode": proposed["work_mode"], **edits})
            preferences = Preferences(currency=currency, work_mode=plan.work_mode)
            if plan.target_count > message["budget"] or plan.end_date > date.fromisoformat(state["as_of"]):
                raise ValueError
            fixed = {k: v for k, v in prior.items() if k != "title_variants"}
            if expansion and (currency != proposed["currency"] or
                              plan.model_dump(mode="json", exclude={"title_variants"}) != fixed):
                raise ValueError
            break
        except (ValueError, TypeError, KeyError):
            message["error"] = ("Edit titles only for an expansion." if expansion else
                                "Check titles, location, country, dates, currency and target within budget.")
    else:
        return {"stop_reason": "Too many invalid edits. Start again with a valid plan."}
    approved = dict(plan.model_dump(mode="json"), currency=currency)
    changes = [key for key in approved if approved[key] != proposed[key]]
    note = f"Approved search {expansion + 1}."
    if changes:
        note += " Edited " + ", ".join(changes) + "."
    if saved:
        note += " Saved defaults available for review."
    geo = {}
    if "location" in changes or "country_code" in changes:
        geo = dict(city=None, region=None, country=None)
    return dict(**geo, country_code=plan.country_code,
                allowed_modes=None if plan.work_mode else state.get("allowed_modes"),
                locked_titles=state.get("locked_titles", False) or "title_variants" in changes,
                locked_dates=state.get("locked_dates", False) or bool({"start_date", "end_date"} & set(changes)),
                search_plan=plan.model_dump(mode="json"), location=plan.location if geo else state["location"],
                assumptions=state["assumptions"] + [note], **preferences.model_dump())
