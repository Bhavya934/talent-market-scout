import json
import re
import time
from datetime import date, timedelta
from threading import BoundedSemaphore

from langgraph.types import interrupt, Send
from pydantic import BaseModel, StrictBool, ValidationError

from . import prompts
from .models import BatchAnalysis, ClarificationDecision, HiringRequest, SearchPlan
from .tools import make_search
from .duplicates import deduplicate
from .matching import assess
from .geography import GROUPS as PLACE_ALIASES, US_STATES
from .skills import canonical, mention, GROUPS


def unrestricted(text):
    """Fields the user explicitly left open, including opt-outs from saved defaults."""
    labels = {"seniority": "seniority|level", "currency": "currency",
              "work_mode": "work mode|work arrangement", "employment_type": "employment type",
              "minimum_years": "experience|minimum experience", "maximum_years": "experience|maximum experience"}
    return {key for key, label in labels.items()
            if re.search(r"\b(?:any|no preference for|remove the) (?:" + label + r")\b", text, re.I)}


def supports_field(key, value, answer, state):
    """An extracted value needs evidence in the answer to change an established fact."""
    if key in ("minimum_years", "maximum_years"):
        words = "zero one two three four five six seven eight nine ten eleven twelve".split()
        numbers = {str(words.index(t)) for t in re.findall(r"\w+", answer) if t in words}
        return (str(value) in numbers or bool(re.search(rf"\b{value}\b", answer))) and (
            bool(re.search(r"\b(?:years?|yrs?|experience)\b", answer)) or len(answer.split()) == 1)
    if key == "allowed_modes":
        return all(supports_field("work_mode", mode, answer, state) or mode == state.get("work_mode")
                   for mode in value)
    normalized = value.casefold().replace("-", " ")
    if key == "country_code":
        return bool(re.search(rf"\b{value.upper()}\b", state["clarifications"][-1]["answer"]))
    if key == "role":
        old = set(re.findall(r"\w+", (state.get("role") or "").casefold()))
        added = set(re.findall(r"\w+", normalized)) - old
        return bool(added) and added <= set(re.findall(r"\w+", answer))
    if key in ("location", "region", "city"):
        normalized = normalized.split(",")[0]
        aliases = [alias for group in PLACE_ALIASES.values() for alias in group.get(normalized, ())]
        if normalized in US_STATES and re.search(rf"\b{US_STATES[normalized]}\b", state["clarifications"][-1]["answer"]):
            return True
        if any(re.search(rf"\b{re.escape(alias)}\b", answer) for alias in aliases):
            return True
    return bool(re.search(r"(?<!\w)" + re.escape(normalized) + r"(?!\w)", answer.replace("-", " ")))


def merge_answer(state, update, warnings=None):
    """Merge supported edits only. Missing proposals have no deletion authority."""
    turn = state["clarifications"][-1]
    answer = turn["answer"].casefold().strip(" .!?")
    result = update.model_dump()
    ignored = []
    named_place = any(value and supports_field("city", value, answer, state)
                      for value in (update.city, update.region, update.location))
    for key, value in result.items():
        if key in ("required_skills", "preferred_skills", "exclusions"):
            continue
        prior = state.get(key)
        if value is None or value == prior:
            result[key] = prior
        elif not supports_field(key, value, answer, state):
            # An unresolved role or geographic hierarchy may require model normalization.
            hierarchy = key in ("country", "country_code", "region") and named_place
            if state.get("country_code") and update.country_code != state["country_code"]:
                hierarchy = False
            if prior is not None or (key not in ("role", "location") and not hierarchy):
                result[key] = prior
                ignored.append(key)

    merge_location(state, update, result)
    questions = " ".join(turn.get("questions", [])).casefold()
    relaxed = unrestricted(answer)
    if re.fullmatch(r"(?:i (?:don't|do not) have a |no )preference|any|either", answer):
        for field, cue in (("city", "city"), ("work_mode", "work mode|remote|hybrid"),
                           ("currency", "currency"), ("seniority", "seniority")):
            if re.search(rf"\b(?:{cue})\b", questions):
                relaxed.add(field)
    if result["region"] and ("city" in relaxed or "anywhere" in answer and result["region"].casefold() in answer):
        result.update(location=result["region"], city=None)
    relaxed.discard("city")

    merge_terms(state, result, answer, ignored)
    if ignored and warnings is not None:
        warnings.append("Ignored unsupported clarification changes. Review " + ", ".join(sorted(set(ignored))) + ".")
    return result, apply_relaxations(state, update, result, answer, relaxed)


def merge_location(state, update, result):
    """Keep parent and child location fields consistent when the scope changes."""
    if result["country"] != state.get("country") and update.country_code:
        result["country_code"] = update.country_code
    if state.get("country_code") and result["country_code"] != state["country_code"]:
        result.update(city=update.city, region=update.region, country=update.country, location=update.location)
    if result["city"] and result["city"] != state.get("city") and result["location"] == state.get("location"):
        result["location"] = result["city"]
    if state.get("city") and result["location"] != state.get("location") and result["city"] == state["city"]:
        result["city"] = None if result["location"] == result["region"] else result["location"]


def apply_relaxations(state, update, result, answer, relaxed):
    cleared = set(state.get("cleared_defaults", []))
    for key in relaxed:
        result[key] = None
        if key == "work_mode":
            result["allowed_modes"] = None
        if key in {"currency", "work_mode"}:
            cleared.add(key)
    if re.search(r"\bremote (?:is )?also (?:acceptable|fine|ok)\b", answer):
        prior = state.get("work_mode")
        if prior and prior != "Remote":
            result["allowed_modes"] = [prior, "Remote"]
            result["work_mode"] = None
    if result["allowed_modes"] and update.allowed_modes and not update.work_mode:
        result["work_mode"] = None
    if result["work_mode"]:
        result["allowed_modes"] = None
    return sorted(cleared)


def merge_terms(state, result, answer, ignored):
    """Preserve list entries unless the answer explicitly addresses them."""
    optional = []
    for key in ("required_skills", "preferred_skills", "exclusions"):
        merged = {}
        previous = state.get(key) or []
        additions = result[key] or []
        if key == "preferred_skills":
            additions = additions + optional
        for term in previous + additions:
            name = canonical(term)
            aliases = "|".join(re.escape(x.casefold()) for x in [name, *GROUPS.get(name, [])])
            token = rf"(?<!\w)(?:{aliases})(?![\w+#])"
            if term not in previous and not re.search(token, answer):
                ignored.append(key)
                continue
            removal = (r"(?:remove|drop|replace|swap|forget|instead of|no need for|"
                       r"(?:no longer|don't|do not) (?:need|require))")
            if re.search(r"\b" + removal + r" (?:the )?" + token, answer):
                continue
            if re.search(token + r"(?: experience| knowledge)? (?:(?:is |are )?(?:no longer|not) "
                         r"(?:necessary|required|needed|mandatory)|(?:can|may) be (?:removed|dropped))\b", answer):
                continue
            if key == "required_skills" and re.search(token + r"(?: is| as)? (?:optional|preferred)", answer):
                optional.append(term)
                continue
            merged.setdefault(name.casefold(), term)
        result[key] = list(merged.values()) or None
    mandatory = {canonical(t).casefold() for t in result["required_skills"] or []}
    result["preferred_skills"] = [t for t in result["preferred_skills"] or []
                                  if canonical(t).casefold() not in mandatory] or None


class ModelUnavailable(RuntimeError):
    """Safe message for exhausted provider retries."""


MODEL_SLOTS = BoundedSemaphore(3)


def invoke_model(chain, prompt):
    """Retry only transient provider failures. Never log the provider payload."""
    for attempt in range(2):
        try:
            with MODEL_SLOTS:
                return chain.invoke(prompt)
        except Exception as exc:
            if isinstance(exc, ValidationError):
                raise
            if re.search(r"quota|RESOURCE_EXHAUSTED|daily limit", str(exc), re.I):
                raise ModelUnavailable("Gemini rate or quota limit reached. Wait and check quota before retrying.") from None
            transient = isinstance(exc, (TimeoutError, ConnectionError)) or re.search(
                r"\b(429|500|502|503|504|DEADLINE_EXCEEDED|UNAVAILABLE|timed out|timeout)\b",
                str(exc), re.I)
            if not transient:
                if isinstance(exc, ValueError):
                    raise
                raise ModelUnavailable("Gemini request failed. Check model access and configuration.") from None
            if attempt:
                raise ModelUnavailable("Model temporarily unavailable") from None
            time.sleep(3)


def payload(instruction, data):
    return instruction + "\nInput data:\n" + json.dumps(data, ensure_ascii=False)


def request(state):
    return HiringRequest(**{k: state.get(k) for k in HiringRequest.model_fields})


class Extraction(BaseModel):
    posting_id: str
    is_relevant: StrictBool
    skills: list[str]


class ExtractionBatch(BaseModel):
    postings: list[Extraction]


def ground(batch, texts, priorities=(), *, batched=False):
    """Resolve short IDs and copy only literal skill mentions from source text."""
    records = []
    for row in batch.postings:
        if row.posting_id not in texts:
            raise ValueError("Unknown posting ID.")
        key, text = texts[row.posting_id]
        quotes = []
        # Location is the second line of a batched ad, never a skill source.
        lines = text.split("\n", 2)
        content = lines[0] + "\n" + lines[2] if batched and len(lines) == 3 else text
        for skill in [*priorities, *row.skills]:
            if not 1 <= len(skill.strip()) <= 80:
                continue
            match = mention(skill.strip(), content)
            if match and canonical(match).casefold() not in {canonical(x).casefold() for x in quotes} and len(quotes) < 6:
                quotes.append(match)
        records.append(dict(posting_id=key, is_relevant=row.is_relevant, skills=quotes,
                            evidence_snippets=quotes))
    if len(records) != len(texts):
        raise ValueError("Missing posting IDs.")
    result = BatchAnalysis(postings=records)
    result.verify_against(dict(texts.values()))
    return result


def batches(jobs, max_chars=20000):
    """Bound both record count and text size independently."""
    texts = {}
    size = 0
    for job in jobs:
        text = "\n".join(job.get(k) or "" for k in ("title", "location", "description"))[:4000]
        if texts and (len(texts) >= 200 or size + len(text) > max_chars):
            yield texts
            texts, size = {}, 0
        texts[job["posting_id"]] = text
        size += len(text)
    if texts:
        yield texts


def distribute(state):
    done = {p["posting_id"] for b in state.get("batch_results", []) for p in b["postings"]}
    pending = (j for j in state["postings"] if j["posting_id"] not in done)
    return [Send("analyze", {"texts": texts, "request": request(state).model_dump(),
                             "titles": state["search_plan"]["title_variants"]})
            for texts in batches(pending)] or "collect"


def collect(state):
    warnings = sorted(state.get("analysis_warnings", []))
    return {"warnings": list(dict.fromkeys(state["warnings"] + warnings))}


def evaluate(state):
    evidence = BatchAnalysis.merge([BatchAnalysis.model_validate(x) for x in state["batch_results"]])
    req = request(state)
    decisions = []
    for job in state["postings"]:
        index = job.get("search_index")
        plan = state["search_history"][index]["plan"] if index is not None else state["search_plan"]
        decisions.append(assess(job, evidence.get(job["posting_id"]), req, plan))
    return decisions, {a.posting_id: evidence[a.posting_id] for a in decisions if a.status == "confirmed"}


def relevant(state):
    return evaluate(state)[1]


class Workflow:
    def __init__(self, model, key, target, budget, tool_factory=make_search):
        if not 1 <= target <= budget <= 375:
            raise ValueError("Require 1 <= target <= budget <= 375.")
        self.model, self.key = model, key
        self.target, self.budget = target, budget
        self.tool_factory = tool_factory

    def generate(self, schema, instruction, data, check=None):
        chain = self.model.with_structured_output(schema, method="json_schema")
        prompt = payload(instruction, data)
        for attempt in range(2):
            try:
                result = schema.model_validate(invoke_model(chain, prompt))
                return check(result) if check else result
            except ValueError as exc:
                if attempt:
                    raise ModelUnavailable("Gemini returned invalid structured data twice. Try a clearer request.") from None
                feedback = "Return complete JSON with each supplied posting ID exactly once."
                if isinstance(exc, ValidationError):
                    issues = exc.errors(include_input=False, include_url=False)
                    feedback = ", ".join(f"{e['loc'][:3]} {e['type']}" for e in issues[:4])[:240]
                prompt += "\nCorrect these validation errors: " + feedback

    def understand(self, state):
        data = dict(original=state["original_request"], answers=state["clarifications"])
        if state["clarifications"]:
            data["established"] = request(state).model_dump(exclude_none=True)
        decision = self.generate(ClarificationDecision, prompts.UNDERSTAND, data)
        if decision.needs_clarification and len(state["clarifications"]) >= 2:
            return {"stop_reason": "Still ambiguous after two rounds. Specify an occupation and location."}
        resolved = decision.request.model_dump()
        cleared = sorted(unrestricted(state["original_request"]) & {"work_mode", "currency"})
        warnings = list(state.get("warnings", []))
        if state["clarifications"]:
            resolved, cleared = merge_answer(state, decision.request, warnings)
        return dict(**HiringRequest(**resolved).model_dump(), pending_questions=decision.questions,
                    cleared_defaults=cleared, warnings=warnings)

    def ask(self, state):
        questions = state["pending_questions"]
        answer = interrupt(questions)
        return dict(clarifications=state["clarifications"] + [dict(questions=questions, answer=answer)])

    def plan(self, state):
        try:
            return self._plan(state)
        except ModelUnavailable as exc:
            if not state.get("search_history"):
                raise
            return {"analysis_warnings": ["Expansion stopped. " + str(exc)],
                    "warnings": state["warnings"] + ["Expansion stopped. " + str(exc)]}

    def _plan(self, state):
        history = state.get("search_history", [])
        expansion = len(history)
        today = date.fromisoformat(state.get("as_of") or date.today().isoformat())
        first = history[0]["plan"] if history else None
        start = (date.fromisoformat(first["start_date"]) - timedelta(days=30 * expansion)
                 if first else today - timedelta(days=29))
        if first and state.get("locked_dates"):
            start = date.fromisoformat(first["start_date"])
        end = date.fromisoformat(first["end_date"]) if first else today
        target = first["target_count"] if first else self.target
        req = request(state)
        data = dict(request=req.model_dump(), previous=[a["plan"] for a in history],
                    start_date=start.isoformat(), end_date=end.isoformat(), target_count=target)
        proposed = self.generate(SearchPlan, prompts.PLAN, data)
        fields = proposed.model_dump()
        fields["location"] = req.city or req.region or req.location
        # Retain disambiguating qualifiers even if extraction omitted a separate region.
        if req.city and req.location and req.location.casefold().startswith(req.city.casefold() + ","):
            fields["location"] = req.location
        fields["country_wide"] = bool(req.country and req.country.casefold() == fields["location"].casefold())
        kind = (req.employment_type or "").lower().replace("-", "_").replace(" ", "_")
        fields["employment_filter"] = kind if kind in ("full_time", "part_time") else None
        terms = []
        if not history:
            for skill in req.required_skills or []:
                name = canonical(skill)
                terms.extend([name, *GROUPS.get(name, [])])
        fields["description_terms"] = list(dict.fromkeys(terms)) or None
        fields["country_code"] = req.country_code or proposed.country_code
        titles = [req.role, *proposed.title_variants]
        if history:
            last = history[-1]["plan"]
            fields["country_code"] = last["country_code"]
            titles = last["title_variants"] + ([] if state.get("locked_titles") else titles)
        fields["title_variants"] = titles
        fields.update(start_date=start, end_date=end, target_count=target, work_mode=req.work_mode)
        plan = SearchPlan(**fields)
        notes = state["assumptions"][:]
        if history:
            changes = []
            if last.get("description_terms"):
                changes.append("removed the description prefilter while retaining mandatory skill checks")
            if start.isoformat() != last["start_date"]:
                changes.append("extended the window by 30 days")
            if plan.title_variants != last["title_variants"]:
                changes.append("proposed additional title variants")
            notes.append(f"Search {expansion + 1} after too few confirmed matches. "
                         + (", ".join(changes) or "Kept approved filters and requested unseen IDs") + ".")
        return dict(country_code=plan.country_code, assumptions=notes,
                    search_plan=plan.model_dump(mode="json"), search_expansions=expansion,
                    as_of=today.isoformat(), budget=self.budget)

    def remaining(self, state):
        return self.budget - sum(a["retrieved_count"] for a in state.get("search_history", []))

    def search(self, state):
        plan = SearchPlan.model_validate(state["search_plan"])
        need = plan.target_count - len(relevant(state) if state.get("batch_results") else {})
        limit = min(125, need, self.remaining(state))
        prior = state.get("seen_ids", [])
        tool = self.tool_factory(self.key, plan, limit, prior)
        chain = self.model.bind_tools([tool], tool_choice=tool.name)
        prompt = payload(prompts.SEARCH, state["search_plan"])
        for attempt in range(2):
            try:
                calls = getattr(invoke_model(chain, prompt), "tool_calls", None)
            except ValueError:
                calls = None
            except ModelUnavailable as exc:
                if not state.get("search_history"):
                    raise
                return {"analysis_warnings": ["Expansion stopped. " + str(exc)]}
            prompt += "\nReturn one search_jobs call with only titles, a list of approved strings."
            if (isinstance(calls, list) and len(calls) == 1 and isinstance(calls[0], dict)
                    and calls[0].get("name") == tool.name and isinstance(calls[0].get("args"), dict)
                    and set(calls[0]["args"]) == {"titles"}):
                args = calls[0]["args"]
                titles = args.get("titles")
                if (isinstance(titles, list) and titles
                        and all(t in plan.title_variants for t in titles)):
                    ordered = list(dict.fromkeys(titles + plan.title_variants))
                    result = tool.invoke({"titles": ordered})
                    break
        else:
            message = "Gemini could not produce a valid search call. Review the plan and try again."
            if not state.get("search_history"):
                raise ModelUnavailable(message)
            return {"analysis_warnings": [message]}
        incoming = [dict(job, search_index=len(state.get("search_history", []))) for job in result["jobs"]]
        jobs, removed = deduplicate(state["postings"], incoming)
        info = result["attempt"]
        warnings = state["warnings"] + result["warnings"]
        if info["error"]:
            warnings.append(info["error"])
        return dict(postings=jobs, seen_ids=prior + result["ids"], warnings=warnings,
                    duplicates_removed=state["duplicates_removed"] + removed,
                    search_history=state.get("search_history", []) + [info])

    def analyze(self, task):
        indexed = {f"ad{i}": pair for i, pair in enumerate(task["texts"].items())}
        ads = {k: text for k, (_, text) in indexed.items()}
        priorities = (task["request"].get("required_skills") or []) + (task["request"].get("preferred_skills") or [])
        try:
            batch = self.generate(ExtractionBatch, prompts.EXTRACT,
                                  dict(request=task["request"], approved_titles=task.get("titles"), ads=ads),
                                  lambda b: ground(b, indexed, priorities, batched=True))
        except Exception as exc:
            reason = str(exc) if isinstance(exc, ModelUnavailable) else "Batch validation failed."
            warning = f"{reason} Excluded {len(ads)} ads in batch starting at {next(iter(task['texts']))}."
            return {"analysis_warnings": [warning]}
        return {"batch_results": [batch.model_dump(mode="json")]}

    def route(self, state):
        last = state["search_history"][-1]
        checked = sum(len(batch["postings"]) for batch in state["batch_results"])
        decisions, confirmed = evaluate(state)
        # A full page lacking mode metadata despite the workplace filter is inconclusive.
        if (state.get("work_mode") and len(decisions) >= state["search_plan"]["target_count"]
                and all(a.reasons == ["Work mode unverified"] for a in decisions)):
            return "statistics"
        if (not state.get("analysis_warnings") and checked == len(state["postings"]) and last["status"] in ("success", "empty")
                and len(confirmed) < state["search_plan"]["target_count"]
                and self.remaining(state) > 0 and state["search_expansions"] < 2):
            return "plan"
        return "statistics"
