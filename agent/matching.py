"""Deterministic checks alongside Gemini's occupation judgment."""
import re

from .geography import geography, matches_location as matches_location
from .models import Assessment
from .skills import mention


def words(text):
    return set(re.findall(r"[\w+#]+", text.casefold().replace("back-end", "backend").replace("front-end", "frontend")))


def assess(job, row, req, plan):
    bad, unknown, proof = [], [], []
    title = job["title"]
    text = title + "\n" + (job.get("description") or "")
    display = job.get("location")
    outcome, location_reason = geography(plan, job, req, text)
    if outcome == "partial":
        unknown.append(location_reason)
    elif outcome == "mismatch":
        bad.append(location_reason)
    if job.get("posted_date") and not plan["start_date"] <= str(job["posted_date"]) <= plan["end_date"]:
        bad.append("Outside date window")
    if row is None:
        unknown.append("Analysis unavailable")
    elif not row.is_relevant:
        bad.append("Semantic relevance rejected")
    variants = plan["title_variants"]
    if not any(words(v) and words(v) <= words(title) for v in variants):
        unknown.append("Title outside search variants")
    generic = {"engineer", "developer", "analyst", "specialist", "senior", "junior", "manager"}
    anchors = words(req.role) - generic
    if anchors and not anchors.intersection(words(title)) and not mention(req.role, text):
        unknown.append("Occupation unverified")
    if re.search(r"\b(recruiter|trainer|instructor)\b", title, re.I) and not (
            words(req.role) & {"recruiter", "trainer", "instructor"}):
        bad.append("Different occupation")
    if req.seniority:
        level = re.search(r"\b(senior|sr|junior|jr|staff|mid.level|principal|lead)\b", title, re.I)
        value = level.group() if level else job.get("seniority")
        def norm(s):
            s = s.lower().replace("_", "-")
            return {"sr": "senior", "jr": "junior"}.get(s, s)
        if value and norm(value) != norm(req.seniority):
            bad.append("Seniority conflict")
        elif not value and not mention(req.seniority, text):
            unknown.append("Seniority unverified")
        else:
            proof.append("Seniority " + (value or req.seniority))
    allowed = [req.work_mode] if req.work_mode else req.allowed_modes
    if allowed:
        modes = set()
        if job.get("work_mode"):
            modes.add(job["work_mode"])
        for name, pattern in (("Hybrid", "hybrid"), ("Remote", "remote"), ("On-site", "on[ -]?site")):
            if re.search(r"\b" + pattern + r"\b", title + " " + (display or ""), re.I):
                modes.add(name)
        if not modes:
            for name in ("Hybrid", "Remote", "On-site"):
                if mention(name, text):
                    modes.add(name)
        if not modes:
            unknown.append("Work mode unverified")
        elif modes.isdisjoint(allowed):
            bad.append("Work mode conflict")
        elif len(modes) > 1:
            unknown.append("Conflicting work modes")
        else:
            proof.extend(modes)
    if req.employment_type:
        kinds = [x.replace("_", " ") for x in job.get("employment_statuses", [])]
        kind = req.employment_type.lower().replace("-", " ")
        if kind in kinds or (not kinds and mention(kind, text.replace("-", " "))):
            proof.append(kind)
        else:
            (bad if kinds else unknown).append("Employment type " + kind + " unsupported")
    if req.minimum_years is not None or req.maximum_years is not None:
        years = re.search(r"\b(\d+)(?:\s*[-–]\s*(\d+))?\+?\s*(?:years?|yrs?)\b(?: of)?(?: relevant)?(?: work)? experience", text, re.I)
        if not years:
            unknown.append("Experience unverified")
        elif (int(years[1]) < (req.minimum_years or 0) or
              req.maximum_years is not None and int(years[2] or years[1]) > req.maximum_years):
            bad.append("Experience conflict " + years.group())
        else:
            proof.append(years.group())
    for label, skills in (("Required", req.required_skills), ("Preferred", req.preferred_skills)):
        for skill in skills or []:
            found = mention(skill, text, required=label == "Required")
            if found:
                proof.append(label + " skill " + found)
            elif label == "Required":
                unknown.append("Unverified skill " + skill)
    for term in req.exclusions or []:
        metadata = [job.get("company"), job.get("work_mode"), job.get("seniority"),
                    *job.get("employment_statuses", [])]
        if mention(term.replace("-", " "), (text + "\n" + "\n".join(filter(None, metadata))).replace("_", " ").replace("-", " ")):
            bad.append("Excluded term " + term)
    if not bad and not unknown:
        proof.insert(0, location_reason)
        proof.insert(0, "Semantic role and title match")
    return Assessment(posting_id=job["posting_id"], title=title, location=display,
                      source_url=job.get("source_url"), duplicates=job.get("duplicates", []),
                      status="mismatch" if bad else "partial" if unknown else "confirmed",
                      reasons=bad + unknown + proof)
