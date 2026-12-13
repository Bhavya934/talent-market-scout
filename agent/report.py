"""Reproducible market measures and report assembly."""
import re
from collections import Counter, defaultdict
from datetime import date

from .models import (Coverage, PostingEvidence, EvidenceCount, HiringOutlook, JobPosting, MarketBrief, MarketInsight,
                     MarketStatistics, Recommendations, RunNotes, SalaryBand,
                     SourceReference, percentage)
from .compensation import compensation, read_pay
from .nodes import relevant, request, evaluate
from .skills import canonical
from .formatting import money, pay_range, percent, quantity


def frequencies(groups, n):
    rows = sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0].casefold()))
    return [EvidenceCount(name=name, posting_ids=ids, count=len(ids), percentage=percentage(len(ids), n))
            for name, ids in rows]


def statistics(state):
    evidence = relevant(state)
    jobs = [JobPosting(**j) for j in state["postings"] if j["posting_id"] in evidence]
    stats = measure(jobs, evidence, state["as_of"], state.get("currency"),
                    sum(a["retrieved_count"] for a in state["search_history"]),
                    len(state["postings"]), state["duplicates_removed"],
                    sum(bool(j.description) for j in jobs))
    return {"market_stats": stats.model_dump(mode="json")}


def measure(jobs, evidence, as_of, currency, retrieved, unique, duplicates, descriptions):
    """Compute statistics from verified records independently of model or API access."""
    skills, employers = defaultdict(list), defaultdict(list)
    names = {}
    ages = []
    for job in jobs:
        if job.company:
            name = names.setdefault(("company", job.company.casefold()), job.company)
            employers[name].append(job.posting_id)
        if job.posted_date:
            ages.append((date.fromisoformat(as_of) - job.posted_date).days)
        for skill in evidence[job.posting_id].skills:
            name = names.setdefault(("skill", skill.casefold()), skill)
            skills[name].append(job.posting_id)
    n = len(jobs)
    return MarketStatistics(
        retrieved_count=retrieved, unique_count=unique, duplicates_removed=duplicates,
        relevant_count=n, analyzed_posting_ids=[j.posting_id for j in jobs],
        recency_days=7, recent_count=sum(0 <= age < 7 for age in ages),
        known_posting_dates=len(ages), usable_descriptions=descriptions,
        skills=frequencies(skills, n), top_employers=frequencies(employers, n)[:5],
        compensation=compensation(jobs, currency))


def employers(sources):
    return Counter(s.company.casefold() for s in sources if s.company)


def insight(text, ids, by_id, coverage, field, *, caveats=()):
    """Confidence in this sample finding, using only its own evidence and coverage."""
    count = len(ids)
    firms = employers(by_id[key] for key in ids)
    known = sum(firms.values())
    largest = max(firms.values(), default=0)
    reasons = [f"{quantity(count, 'supporting ad')} across {quantity(len(firms), 'known employer')}.",
               f"{coverage} of {len(by_id)} relevant ads had {field}."]
    low = count < 10
    if low:
        reasons.append("Fewer than 10 observations.")
    if count > 1 and largest * 2 >= count:
        low = True
        reasons.append(f"One employer accounts for {largest} of {count} supporting ads.")
    low = low or known * 2 < count or coverage * 2 < len(by_id)
    if coverage * 2 < len(by_id):
        reasons.append("Most ads lack this evidence.")
    if known < count:
        reasons.append(f"Employer missing for {count - known} supporting ads.")
    limited = (known * 5 < count * 4 or coverage * 5 < len(by_id) * 4
               or largest * 3 >= count or bool(caveats))
    if largest * 3 >= count and largest * 2 < count:
        reasons.append("One employer supplies at least a third of the support.")
    if not low and min(known / count, coverage / len(by_id)) < .8:
        reasons.append("Coverage below 80% limits confidence to Medium.")
    if not low and count < 30:
        reasons.append("Below the 30-ad threshold for high confidence.")
    if not low and not limited and count >= 30:
        reasons.append("Broad support with at least 80% coverage.")
    level = "Low" if low else "Medium" if limited or count < 30 else "High"
    return MarketInsight(finding=text, evidence_ids=ids, supporting_count=count,
                         confidence=level, confidence_reason=" ".join([*reasons, *caveats]))


def classify_outlook(sources, as_of, start, end, partial=False, *, limitations=None):
    """A pressure signal from dated ads only. No targets, budgets or confidence inputs."""
    if not sources:
        return None
    n = len(sources)
    dated = [s for s in sources if s.posted_date and start <= s.posted_date <= end]
    current = [s for s in dated if 0 <= (as_of - s.posted_date).days < 28]
    recent = [s for s in current if (as_of - s.posted_date).days < 7]
    firms, recent_firms = employers(current), employers(recent)
    window = len(current)
    top_three = sum(count for _, count in firms.most_common(3))
    recent_top = sum(count for _, count in recent_firms.most_common(3))
    if limitations is not None:
        limitations.append("Recency uses the last 7 of up to 28 days including the analysis date. "
                           "Short windows and newest-first results can overstate pressure.")
        near_high = (len(recent) >= 19 and len(recent_firms) >= 9 and 2 * len(recent) >= window - 2
                     and (len(recent) <= 20 or len(recent_firms) <= 10 or abs(2 * len(recent) - window) <= 2
                          or abs(2 * recent_top - len(recent)) <= 1))
        near_low = (as_of - start).days >= 27 and abs(10 * len(recent) - window) <= 10
        if not partial and window >= 9 and (near_high or near_low or abs(2 * top_three - window) <= 1):
            limitations.append("Borderline outlook. A single ad, employer or date crossing a cutoff can "
                               "affect the label. Treat the direction as tentative.")
    category = "Competitive"
    if (partial or window < 10 or len(dated) < .8 * n or sum(firms.values()) < .8 * window
            or end != as_of):
        reason = "Tentative classification because current evidence is sparse or incomplete."
    elif top_three * 2 > window:
        reason = f"Uncertain market breadth because the leading employers account for {top_three}/{window} ads."
    elif len(recent) >= 20 and len(recent) * 2 >= window and len(recent_firms) >= 10:
        if recent_top * 2 > len(recent) or sum(recent_firms.values()) < .8 * len(recent):
            reason = "Uncertain breadth of recent demand due to concentrated or missing employer data."
        else:
            category = "Hard to fill"
            reason = (f"{len(recent)}/{window} ads appeared this week across {len(recent_firms)} employers, "
                      "suggesting strong competition for attention.")
    elif (as_of - start).days >= 27 and len(recent) * 10 <= window and len(dated) == n:
        category = "Favourable"
        reason = "Few recent ads across four weeks suggest lower advertising pressure."
    else:
        reason = "The sample shows active advertising with limited evidence of unusually high or low pressure."
    days = min(28, (end - start).days + 1)
    if window and category != "Hard to fill":
        reason = f"{len(recent)}/{window} ads in the {days}-day window appeared this week. {reason}"
    return HiringOutlook(category=category, evidence_ids=[s.posting_id for s in sources], reason=reason)


def coverage_for(stats, sources, notes):
    attempts = notes.search_attempts
    firms = employers(sources)
    top = sum(count for _, count in firms.most_common(3))
    omitted = set(notes.omitted_ids)
    reviewed = {a.posting_id: a.status for a in notes.assessments}
    if (len(omitted) != len(notes.omitted_ids) or not omitted <= reviewed.keys()
            or any(reviewed[k] == "confirmed" for k in omitted)):
        raise ValueError("Omitted IDs must identify distinct unconfirmed ads.")
    counts = Counter(status for key, status in reviewed.items() if key not in omitted)
    tracked = bool(reviewed) or not stats.unique_count
    return Coverage(
        start=min(a.plan.start_date for a in attempts), end=max(a.plan.end_date for a in attempts),
        distinct_employers=len(firms), known_employer_ads=sum(firms.values()),
        top_three_count=top, top_three_percentage=percentage(top, stats.relevant_count),
        analyzed=sum(counts.values()) if tracked else None,
        partial_matches=counts["partial"] if tracked else None,
        rejected=counts["mismatch"] if tracked else None,
        omitted=len(omitted) if tracked else None,
        unprocessed_records=stats.retrieved_count - stats.unique_count - stats.duplicates_removed,
        incomplete=bool(omitted or notes.analysis_warnings or any(a.error for a in attempts)),
        cap_reached=notes.record_cap is not None and stats.retrieved_count >= notes.record_cap)


def compensation_advice(pay, n, by_id, partial):
    """Keep the existing quality gates and explain which one prevents a band."""
    size = pay.sample_size
    firms = employers(by_id[k] for k in pay.supporting_posting_ids)
    if not size:
        reason = "No comparable pay was available."
    elif size < 5:
        reason = "One observation cannot establish a band." if size == 1 else "A band needs at least five comparable ads."
    elif partial:
        reason = "Collection or analysis was incomplete."
    elif pay.p75 - pay.p25 > pay.median:
        reason = "The middle half of pay values spans more than the median."
    elif size * 2 < n:
        reason = f"Only {size} of {n} ads provided comparable pay, below the 50% coverage threshold."
    elif sum(firms.values()) * 2 < size:
        reason = "Fewer than half the comparable ads identify the employer."
    elif max(firms.values(), default=0) * 2 >= size:
        reason = "One employer supplies at least half the pay sample."
    else:
        band = SalaryBand(minimum=pay.p25, maximum=pay.p75, currency=pay.currency, period=pay.period)
        label = pay_range(pay.p25, pay.p75, pay.currency, pay.period)
        return band, f"Compare {label} with the internal range for this level before posting. This is the middle half of the observed pay values."
    return None, reason + " Validate the internal range against more local disclosures for the same level before publishing pay."


def title_advice(req, sources, notes):
    # Do not adopt an employer-specific level or specialization from a modal title.
    base = req.role
    if req.seniority and req.seniority.casefold() not in base.casefold().split():
        base = f"{req.seniority} {base}"
    approved = notes.search_attempts[-1].plan.title_variants
    if any("title_variants" in note and "Edited " in note for note in notes.assumptions):
        choices = [title.casefold() for title in approved]
        if base.casefold() not in choices:
            base = approved[0]
    phrase = re.compile(r"(?<!\w)" + re.escape(base) + r"(?!\w)", re.I)
    count = sum(bool(phrase.search(s.title)) for s in sources)
    if count:
        return base, f"This wording appears in {count} of {len(sources)} confirmed titles."
    return base, "Keep the agreed scope. No confirmed title uses this exact wording."


def skill_advice(req, rows):
    required = {canonical(s).casefold() for s in req.required_skills or []}
    preferred = {canonical(s).casefold(): s for s in req.preferred_skills or []
                 if canonical(s).casefold() not in required}
    core = [r.name for r in rows if r.name.casefold() in required]
    other = [r for r in rows if r.name.casefold() not in required | preferred.keys() and r.count >= 2]
    # Never break a frequency tie at the recommendation cutoff alphabetically.
    slots = max(0, 3 - len(core))
    if len(other) > slots:
        other = [row for row in other if row.count > other[slots].count]
    priority = core[:3] + [r.name for r in other]
    actions = []
    if required:
        actions.append("State the required skills explicitly (" + ", ".join(req.required_skills) +
                       "). The search screened for these skills, so their frequency reflects that filter.")
    if other and len(core) < 3:
        first = other[0]
        if len(core) < 2 and len(other) > 1 and first.count == other[1].count:
            actions.append(f"{first.name} and {other[1].name} each appeared in {first.count} ads. "
                           "Explain which the team uses day to day before requiring both.")
        else:
            actions.append(f"If the team uses {first.name}, describe a typical task involving it "
                           f"and keep supporting tools optional unless needed on day one.")
    if preferred:
        actions.append("Keep preferred skills optional (" + ", ".join(preferred.values()) + ").")
    if not priority and not preferred:
        actions.append("Ask the hiring team which skills are needed on day one before adding screening criteria.")
    return priority, " ".join(actions)


def summary_for(req, stats, coverage, band):
    n, pay = stats.relevant_count, stats.compensation
    market = f"{req.role} in {req.location}"
    if not n:
        return [f"The search confirmed no ads for {market}.",
                "Incomplete evidence prevents a demand estimate." if coverage.incomplete else
                "Check the search terms and geography before drawing conclusions about demand."]
    scope = "The partial sample" if coverage.incomplete else "The sample"
    firms = quantity(coverage.distinct_employers, "identified employer")
    breadth = f" from {firms}" if coverage.distinct_employers else ""
    summary = [f"{scope} includes {quantity(n, 'confirmed ' + req.role + ' ad')}{breadth} in {req.location}."]
    if stats.skills:
        row = stats.skills[0]
        tied = len(stats.skills) > 1 and stats.skills[1].count == row.count
        subject = f"{row.name} and {stats.skills[1].name} each" if tied else row.name
        summary.append(f"{subject} appeared in {row.count} of {n} ads ({percent(row.percentage)}).")
    if band:
        label = pay_range(band.minimum, band.maximum, band.currency, band.period)
        summary.append(f"Use the middle half of {pay.sample_size} comparable pay observations ({label}) to check the proposed range.")
    elif pay.sample_size == 1:
        summary.append("Only one ad provided comparable pay, so validate the budget with additional salary disclosures.")
    elif not pay.sample_size:
        summary.append("No comparable pay was available, so check the internal range before advertising.")
    else:
        summary.append(f"The median across {pay.sample_size} comparable ads was {money(pay.median, pay.currency)} "
                       f"per {pay.period}, but the evidence is too limited to recommend a band.")
    return summary


def compose(req, stats, sources, notes, *, limitations=None):
    """Derive all client-facing claims from the same bounded evidence."""
    coverage = coverage_for(stats, sources, notes)
    n, pay = stats.relevant_count, stats.compensation
    ids = stats.analyzed_posting_ids
    by_id = {s.posting_id: s for s in sources}
    outlook = classify_outlook(sources, notes.analysis_date, coverage.start, coverage.end,
                               coverage.incomplete, limitations=limitations)
    band, pay_action = compensation_advice(pay, n, by_id, coverage.incomplete)
    title, title_reason = title_advice(req, sources, notes) if n else (None, "No confirmed titles to compare.")
    priority, skills = skill_advice(req, stats.skills)
    hiring = "Review partial matches and confirm the search scope before changing the vacancy."
    insights = []
    if n:
        caveats = ["Search or relevance review was incomplete."] if coverage.incomplete else []
        recent = f"{stats.recent_count} of {stats.known_posting_dates} dated ads appeared in the past week." if stats.known_posting_dates else "Posting dates were unavailable."
        breadth = f"These ads listed {quantity(coverage.distinct_employers, 'distinct employer name')}."
        if coverage.distinct_employers:
            leaders = min(3, coverage.distinct_employers)
            breadth += (f" The top {quantity(leaders, 'employer')} accounted for "
                        f"{coverage.top_three_count} of {n} ads ({percent(coverage.top_three_percentage)}).")
        if coverage.cap_reached:
            breadth += f" Retrieval stopped at the {notes.record_cap}-record limit."
        insights.append(insight(f"{recent} {breadth}", ids, by_id, stats.known_posting_dates,
                                "a posting date", caveats=caveats))
        for row in stats.skills[:3]:
            insights.append(insight(f"{row.name} appeared in {row.count} of {n} ads ({percent(row.percentage)}).",
                                    row.posting_ids, by_id, stats.usable_descriptions, "a description",
                                    caveats=caveats))
        if coverage.incomplete or n < 10:
            hiring = "Check a broader sample before changing screening criteria or pay."
        elif coverage.top_three_count * 2 > n:
            hiring = "Compare the role with employers beyond the leading advertisers before copying their requirements."
        elif outlook.category == "Hard to fill":
            hiring = "Lead with the work and location expectations so candidates can compare this vacancy with other recent ads."
        elif len(stats.top_employers) >= 2:
            first, second = stats.top_employers[:2]
            hiring = (f"Compare the level and workplace expectations in ads from {first.name} and "
                      f"{second.name} before finalizing the vacancy.")
        else:
            hiring = "Check recent ads for the same level and work arrangement before finalizing the vacancy."
    if pay.sample_size:
        if pay.sample_size == 1:
            value = money(pay.individual_observation, pay.currency)
            finding = f"One ad supplied a pay observation of {value} per {pay.period}. It cannot establish a market benchmark."
        else:
            finding = f"Median advertised pay was {money(pay.median, pay.currency)} per {pay.period}."
            if pay.p75 - pay.p25 > pay.median:
                caveats = caveats + ["The middle 50% spans more than the median amount."]
        insights.append(insight(finding, pay.supporting_posting_ids, by_id, pay.sample_size,
                                "comparable pay", caveats=caveats))
    gaps = []
    if not n:
        gaps.append("No verified job titles.")
    if not priority:
        gaps.append("Too little evidence to prioritize specific skills over others.")
    if not band:
        gaps.append("No salary band recommended. " + pay_action.split(". ")[0] + ".")
    advice = Recommendations(suggested_title=title, title_reason=title_reason, salary_band=band,
                             pay_action=pay_action, priority_skills=priority, skill_action=skills,
                             hiring_action=hiring, limitations=gaps, evidence_ids=ids)
    return dict(coverage=coverage, summary=summary_for(req, stats, coverage, band),
                status="completed" if n else "insufficient_evidence",
                insights=insights, recommendations=advice, hiring_outlook=outlook)


def verify_brief(brief):
    """Rebuild dated briefs on import to detect changed claims and citations."""
    notes, stats = brief.run_notes, brief.statistics
    if not notes.analysis_date:
        raise ValueError("An analysis date is required.")
    decisions = {a.posting_id: a for a in notes.assessments}
    for source in brief.sources:
        if source.salary_evidence:
            pay, _ = read_pay(dict(source.salary_evidence, id=source.posting_id), [])
            if pay != source.salary:
                raise ValueError("Pay disagrees with the retained salary fields.")
        decision = decisions.get(source.posting_id)
        if decision and (decision.title, decision.location, decision.source_url) != (
                source.title, source.location, source.source_url):
            raise ValueError("Source disagrees with its reviewed advertisement.")
    evidence = {s.posting_id: PostingEvidence(posting_id=s.posting_id, is_relevant=True,
                skills=s.skill_mentions, evidence_snippets=s.skill_mentions) for s in brief.sources}
    rebuilt = measure(brief.sources, evidence, notes.analysis_date.isoformat(), brief.request.currency,
                      stats.retrieved_count, stats.unique_count, stats.duplicates_removed, stats.usable_descriptions)
    if rebuilt != stats:
        raise ValueError("Statistics disagree with source evidence.")
    for key, value in compose(brief.request, stats, brief.sources, notes).items():
        if value != getattr(brief, key):
            raise ValueError(f"Unsupported report field: {key}")


def report(state):
    stats = MarketStatistics(**state["market_stats"])
    req = request(state)
    decisions, evidence = evaluate(state)
    sources = [SourceReference(**{k: j[k] for k in SourceReference.model_fields if k in j and k != "skill_mentions"},
                               skill_mentions=evidence[j["posting_id"]].evidence_snippets)
               for j in state["postings"] if j["posting_id"] in evidence]
    history = state["search_history"]
    target = state["search_plan"]["target_count"]
    n = stats.relevant_count
    limits = ["Ads indicate advertised demand. They cannot establish candidate supply, actual hires or time to hire.",
              "A single opening may appear in multiple locations. This sample does not measure all vacancies."]
    if any(a["error"] for a in history) or state.get("analysis_warnings"):
        limits.append("Incomplete retrieval or analysis. Missing evidence cannot establish zero market demand.")
    if n < target:
        limits.append(f"Only {n} of {target} requested relevant postings were verified.")
    if n < 10:
        limits.append("Small sample. Treat conclusions as tentative.")
    if stats.usable_descriptions < n:
        limits.append("Incomplete descriptions may understate skill frequency.")
    if stats.compensation.sample_size < n:
        limits.append("Ads with comparable pay may differ from those without it.")
    reviewed = {p["posting_id"] for b in state["batch_results"] for p in b["postings"]}
    notes = RunNotes(skill_metric="positive_mentions", analysis_date=state["as_of"], record_cap=state.get("budget"),
                     analysis_warnings=sorted(state.get("analysis_warnings", [])),
                     omitted_ids=[a.posting_id for a in decisions if a.posting_id not in reviewed],
                     assessments=decisions, original_request=state["original_request"],
                     clarifications=state["clarifications"], search_attempts=history,
                     search_expansions=state["search_expansions"], postings_analyzed=n,
                     duplicates_removed=stats.duplicates_removed,
                     assumptions=state["assumptions"] + [
                         "Only confirmed ads contribute to market figures. Skill extraction covers up to six mentions in the first 4,000 characters.",
                         "Skill counts include positive mentions and preferences, not just mandatory qualifications.",
                         "Pay amounts or range labels in source text are disclosure proxies. Estimates, unverified amounts and one-sided pay are excluded from comparisons.",
                         "Use range midpoints and inclusive quartiles. Annual factors for weeks, biweeks, months and quarters are 52, 26, 12 and 4.",
                         "Keep hourly and daily pay separate. Use requested currency or largest comparable group without FX conversion."],
                     warnings=state["warnings"], limitations=limits)
    result = MarketBrief(request=req, statistics=stats, run_notes=notes, sources=sources,
                         **compose(req, stats, sources, notes, limitations=notes.limitations))
    return {"brief": result.model_dump(mode="json")}
