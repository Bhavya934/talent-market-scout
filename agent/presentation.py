"""Read-only display helpers shared by the CLI and web report."""
import re

from .formatting import money, pay_range, percent


def display(brief):
    s, notes, c = brief.statistics, brief.run_notes, brief.coverage
    pay = s.compensation
    date = notes.analysis_date or notes.search_attempts[0].plan.end_date
    window = f"{c.start} to {c.end}" if c else "See search history"
    coverage = [f"{s.retrieved_count} retrieved", f"{s.duplicates_removed} duplicates removed",
                f"{s.unique_count} unique", f"{s.relevant_count} confirmed"]
    if c and c.analyzed is not None:
        coverage += [f"{c.analyzed} successfully reviewed", f"{c.partial_matches} partial",
                     f"{c.rejected} rejected", f"{c.omitted} omitted from analysis",
                     f"{c.unprocessed_records} unusable records"]
    if notes.record_cap:
        coverage.append(f"Record cap {notes.record_cap}" + (" reached" if c and c.cap_reached else ""))
    disclosure = (f"{pay.disclosed_count} of {s.relevant_count} confirmed ads included apparent pay "
                  f"disclosures ({percent(pay.disclosure_percentage)})." if s.relevant_count else
                  "No confirmed ads to assess for pay.")
    disclosure += f" Comparable observations: {pay.sample_size}. Estimates excluded: {pay.predicted_count}."
    amounts = []
    if pay.sample_size:
        disclosure += f" Figures use {pay.currency} and the midpoint of each range."
    if pay.sample_size == 1:
        source = next(src for src in brief.sources if src.posting_id == pay.supporting_posting_ids[0])
        label = "Single observation"
        if source.salary and source.salary.minimum != source.salary.maximum:
            label = "Single range midpoint"
        amounts.append((label, f"{money(pay.individual_observation, pay.currency)} per {pay.period}"))
    elif pay.sample_size:
        amounts = [(label, f"{money(value, pay.currency)} per {pay.period}") for label, value in
                   (("25th percentile", pay.p25), ("Median", pay.median), ("75th percentile", pay.p75))]
    labels = {"employer_disclosed": "apparent disclosure", "predicted": "estimate", "unknown": "unverified"}
    source_pay = {}
    for source in brief.sources:
        p = source.salary
        if p:
            source_pay[source.posting_id] = (pay_range(p.minimum, p.maximum, p.currency, p.period)
                                             + f" ({labels[p.source]})")
    return dict(date=str(date), window=window, coverage=coverage, disclosure=disclosure,
                employer_note="Counts use reported names. Name variants can split one employer across entries.",
                disclosure_rate=percent(pay.disclosure_percentage), amounts=amounts, source_pay=source_pay)


def clean(value):
    """Keep untrusted labels on one line and out of Markdown links and HTML."""
    text = " ".join(str(value).split())
    return re.sub(r"([\\`*_|\[\]<>])", r"\\\1", text)


def markdown(brief):
    s, notes, req = brief.statistics, brief.run_notes, brief.request
    pay, advice, c = s.compensation, brief.recommendations, brief.coverage
    view = display(brief)
    numbers = {src.posting_id: i for i, src in enumerate(brief.sources, 1)}

    def refs(ids):
        return ", ".join(str(numbers[k]) for k in ids)

    lines = ["# Talent Market Brief", "",
             f"**{clean(req.role)} · {clean(req.location)}** · Analyzed {view['date']}", "",
             "## Executive summary", "", " ".join(clean(t) for t in brief.summary), ""]
    if c and c.incomplete:
        lines.extend(["> **Incomplete evidence.** See the limitations before using these figures.", ""])
    lines += ["## Market snapshot", "", f"Search period: {view['window']}", "",
              "| Confirmed ads | Known employers | Ads in past week | Pay disclosure |",
              "| ---: | ---: | ---: | ---: |",
              f"| {s.relevant_count} | {c.distinct_employers if c else '—'} | {s.recent_count} | {view['disclosure_rate']} |",
              "", "## Hiring outlook", ""]
    outlook = brief.hiring_outlook
    lines.append(f"**{outlook.category}** — {outlook.reason}" if outlook else "Insufficient evidence.")
    if brief.insights:
        lines += ["", "## Market demand", "", clean(brief.insights[0].finding)]
    lines += ["", "## Compensation", "", view["disclosure"]]
    for label, amount in view["amounts"]:
        lines.append(f"\n**{label}** · {amount}")
    if pay.sample_size:
        lines.append(f"\n{brief.insights[-1].confidence} confidence · Sources {refs(pay.supporting_posting_ids)}")
    if not advice.salary_band:
        lines.append("\nNo salary band recommended.")
    lines += ["", "## Recommendations", ""]
    if advice.suggested_title:
        lines.append(f"- **Title** — {clean(advice.suggested_title)}. {clean(advice.title_reason or '')}".rstrip())
    lines.append("- **Skills to emphasize** — " + (", ".join(map(clean, advice.priority_skills)) or "Insufficient evidence"))
    for label, action in (("Job description", advice.skill_action), ("Pay", advice.pay_action),
                          ("Hiring approach", advice.hiring_action)):
        if action:
            lines.append(f"- **{label}** — {clean(action)}")
    skill_heading = "Most mentioned skills" if brief.run_notes.skill_metric else "Most requested skills"
    for heading, rows in [(skill_heading, s.skills[:8]), ("Leading employers", s.top_employers)]:
        if rows:
            lines += ["", "## " + heading, ""]
            if heading == "Leading employers":
                lines += [view["employer_note"], ""]
            lines += ["| Name | Ads | Share of confirmed ads | Sources |",
                      "| --- | ---: | ---: | --- |"]
            for r in rows:
                ids = refs(r.posting_ids) if r.count <= 8 else "See evidence index"
                lines.append(f"| {clean(r.name)} | {r.count} | {percent(r.percentage)} | {ids} |")
    lines += ["", "## Evidence and limitations", ""]
    for i in brief.insights:
        lines.append(f"- **{i.confidence}** · {clean(i.finding)} {i.confidence_reason}")
    lines += ["", *("- " + clean(t) for t in notes.warnings + notes.limitations)]
    lines += ["", "## Sources", "", "<details><summary>Numbered ads and pay evidence</summary>", ""]
    for src in brief.sources:
        title = clean(src.title)
        link = f"[{title}](<{src.source_url}>)" if src.source_url else title
        lines.append(f"{numbers[src.posting_id]}. {link} · {clean(src.company or 'Unknown employer')} · "
                     f"{clean(src.location or 'Location unavailable')} · {src.posted_date or 'Undated'} · {clean(src.posting_id)}")
        if src.salary:
            lines.append("    - Pay: " + view["source_pay"][src.posting_id])
        if src.skill_mentions:
            lines.append("    - Mentions: " + ", ".join(map(clean, src.skill_mentions)))
    lines += ["", "</details>", "", "<details><summary>Evidence index and confidence references</summary>", ""]
    for i in brief.insights:
        lines.append(f"- {clean(i.finding)} Sources {refs(i.evidence_ids)}")
    for r in s.skills + s.top_employers:
        lines.append(f"- {clean(r.name)} · {r.count} ({percent(r.percentage)}) · Sources {refs(r.posting_ids)}")
    if pay.sample_size == 1:
        lines.append(f"- Individual observation: {pay.individual_observation:,.2f} {pay.currency}/{pay.period}.")
    for reason, ids in pay.exclusions.items():
        lines.append(f"- {reason} ({len(ids)}) · Sources {refs(ids)}")
    lines += ["", "</details>", "", "## Run notes and technical appendix", "",
              " · ".join(view["coverage"]), "", f"Original request: {clean(notes.original_request)}"]
    if not notes.clarifications:
        lines.append("\nNo clarification needed.")
    for turn in notes.clarifications:
        lines += ["", "**Questions** " + clean(" ".join(turn.questions)), "", "**Answer** " + clean(turn.answer)]
    lines += ["", "<details><summary>Requirements, searches and match decisions</summary>", ""]
    for key, value in req.model_dump(exclude_none=True).items():
        lines.append(f"- {key.replace('_', ' ')}: {clean(', '.join(value) if isinstance(value, list) else value)}")
    lines += ["", f"Search expansions: {notes.search_expansions}. Provider totals can overlap.", ""]
    for i, attempt in enumerate(notes.search_attempts, 1):
        plan = attempt.plan
        total = attempt.provider_total if attempt.provider_total is not None else "unknown"
        lines += [f"### Search {i} · {attempt.provider} · {attempt.status}", "",
                  f"- {clean(', '.join(plan.title_variants))} in {clean(plan.location)} ({plan.country_code.upper()})",
                  f"- {plan.start_date} to {plan.end_date} · {plan.work_mode or 'All work modes'}",
                  f"- Target {plan.target_count} · Provider matches {total} · Returned {attempt.retrieved_count} · Retries {attempt.retry_count}"]
        if plan.description_terms:
            lines.append("- Description filter: " + clean(", ".join(plan.description_terms)))
        if plan.employment_filter:
            lines.append("- Employment filter: " + clean(plan.employment_filter))
        if attempt.error:
            lines.append("- " + clean(attempt.error))
        lines.append("")
    lines += ["### Assumptions", "", *("- " + clean(t) for t in notes.assumptions)]
    if notes.assessments:
        lines += ["", "### Match checks", ""]
        for item in notes.assessments:
            status = "omitted" if item.posting_id in notes.omitted_ids else item.status
            lines.append(f"- {clean(item.posting_id)} · {clean(item.title)} · {status} · " + clean(", ".join(item.reasons)))
            for ref in item.duplicates:
                lines.append(f"  - Duplicate {clean(ref.posting_id)} ({clean(ref.reason)})")
    return "\n".join([*lines, "", "</details>", ""])
