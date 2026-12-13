"""TheirStack adapter. Keep authentication and spending limits outside model control."""
import re
import time
from math import ceil
from email.utils import parsedate_to_datetime

import requests
from langchain_core.tools import tool
from pydantic import ValidationError

from .geography import aliases, COUNTRIES
from .compensation import read_pay
from .models import JobLocation, JobPosting, SearchAttempt

URL = "https://api.theirstack.com/v1/jobs/search"


def clean(value):
    if isinstance(value, str):
        return value.strip() or None
    return None


def normalize(row, warnings):
    key = row.get("id")
    if type(key) is not int or not clean(row.get("job_title")) or row.get("has_blurred_data"):
        warnings.append("Skipped an incomplete or obscured advertisement.")
        return None
    pay, salary_evidence = read_pay(row, warnings)
    mode = ("Hybrid" if row.get("hybrid") is True else "Remote" if row.get("remote") is True
            else "On-site" if row.get("remote") is False and row.get("hybrid") is False else None)
    codes = row.get("country_codes")
    codes = codes if isinstance(codes, list) and codes else [row.get("country_code")]
    statuses = row.get("employment_statuses")
    location = clean(row.get("location")) or clean(row.get("long_location")) or clean(row.get("short_location"))
    offices = []
    places = row.get("locations")
    for place in places if isinstance(places, list) else []:
        if not isinstance(place, dict):
            continue
        kind, name = clean(place.get("type")), clean(place.get("name"))
        city = name if kind == "city" else clean(place.get("city"))
        region = (clean(place.get("admin1_name")) or (name if kind == "region" else None)
                  or clean(place.get("state")) or clean(place.get("state_code")))
        code = clean(place.get("country_code"))
        nation = clean(place.get("country")) or (name if kind == "country" else None)
        label = ", ".join(filter(None, [city, region, nation]))
        if label or code:
            offices.append(JobLocation(label=label or code, country_code=code.lower() if code else None))
    if not offices and location:
        long_name, state = clean(row.get("long_location")), clean(row.get("state_code"))
        if long_name and long_name != location:
            offices.append(JobLocation(label=long_name))
        elif state and not re.search(r"[,;/|]", location):
            offices.append(JobLocation(label=f"{location}, {state}"))
    if not location:
        location = "; ".join(x.label for x in offices) or None
    fields = dict(
        locations=offices, country_codes=sorted({x.strip().lower() for x in codes if clean(x)}), work_mode=mode,
        seniority=clean(row.get("seniority")),
        employment_statuses=[x for x in statuses if clean(x)] if isinstance(statuses, list) else [],
        posting_id=f"theirstack:{key}", provider="TheirStack", title=row["job_title"],
        company=clean(row.get("company")), location=location,
        description=clean(row.get("description")), posted_date=clean(row.get("date_posted")),
        source_url=clean(row.get("final_url")) or clean(row.get("url")) or clean(row.get("source_url")),
        salary=pay, salary_evidence=salary_evidence,
    )
    try:
        return JobPosting(**fields)
    except ValidationError as exc:
        for issue in exc.errors():
            name = issue["loc"][0]
            if name not in ("posted_date", "source_url"):
                raise
            warnings.append(f"Ignored invalid {name} for {key}.")
            fields[name] = None
        return JobPosting(**fields)


def retry_delay(response):
    header = getattr(response, "headers", {}).get("Retry-After")
    if not header:
        return 2
    try:
        return max(0, int(header))
    except (TypeError, ValueError):
        try:
            return max(0, ceil(parsedate_to_datetime(header).timestamp() - time.time()))
        except (ValueError, TypeError, OverflowError):
            return 2


ERRORS = {400: "Check search filters", 401: "Check API credentials",
          402: "Insufficient credits. Check the record cap and quota",
          403: "Access denied. Check permissions", 422: "Invalid search parameters",
          429: "Rate limit reached. Wait before starting another search"}


def fetch(plan, key, limit, excluded, post=requests.post):
    locations = aliases(plan.location.split(",")[0], plan.country_code)
    query = dict(job_title_or=plan.title_variants, job_country_code_or=[plan.country_code.upper()],
                 job_location_pattern_or=[re.escape(x).replace("\\ ", " ") for x in locations],
                 posted_at_gte=plan.start_date.isoformat(), posted_at_lte=plan.end_date.isoformat(),
                 job_id_not=excluded)
    if plan.description_terms:
        query["job_description_contains_or"] = plan.description_terms
    if plan.employment_filter:
        query["employment_statuses_or"] = [plan.employment_filter]
    if plan.country_wide or COUNTRIES.get(plan.location.lower()) == plan.country_code:
        query.pop("job_location_pattern_or")
    if plan.work_mode:
        query["workplace_types_or"] = [plan.work_mode.lower().replace("-", "_")]
    rows, warnings = [], []
    total = error = None
    retries = 0
    # Keep the page width fixed. Shrinking the last page while retaining an
    # offset can make the provider interpret a second page as a sixth page.
    pages = ceil(limit / 25)
    size = limit // pages
    for page in range(pages):
        body = dict(query, limit=size, page=page, include_total_results=page == 0)
        records = []
        for attempt in range(2):
            delay = 2
            try:
                response = post(URL, headers={"Authorization": f"Bearer {key}"}, json=body,
                                timeout=(5, 25), allow_redirects=False)
                status = response.status_code
                if status == 200:
                    data = response.json()
                    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
                        error = "Malformed job response"
                        break
                    records = data["data"]
                    if len(records) > size:
                        error = "Unexpected page size"
                        break
                    if page == 0:
                        meta = data.get("metadata") or {}
                        count = meta.get("total_results") if isinstance(meta, dict) else None
                        if type(count) is int and count >= len(records):
                            total = count
                    rows.extend(records)
                    error = None
                    break
                error = f"TheirStack HTTP {status}. " + ERRORS.get(status, "Search service unavailable")
                if status not in (429, 500, 502, 503, 504):
                    break
                delay = retry_delay(response)
                if delay > 10:
                    error += ". Provider requested a longer wait"
                    break
            except (requests.Timeout, requests.ConnectionError) as exc:
                error = "TheirStack timeout" if isinstance(exc, requests.Timeout) else "TheirStack connection failed"
            except ValueError:
                error = "Invalid TheirStack JSON"
                break
            except requests.RequestException:
                error = "TheirStack request failed"
                break
            if attempt == 0:
                retries += 1
                time.sleep(delay)
        if error or len(records) < size or (total is not None and len(rows) >= total):
            break
    jobs, ids = [], []
    for row in rows:
        if not isinstance(row, dict):
            warnings.append("Skipped malformed job record.")
            continue
        if type(row.get("id")) is int:
            ids.append(row["id"])
        try:
            job = normalize(row, warnings)
        except (ValueError, TypeError, OverflowError):
            warnings.append("Skipped invalid job fields.")
            continue
        if job:
            jobs.append(job.model_dump(mode="json"))
    if len(jobs) < len(rows):
        error = error or "Some records could not be normalized"
    status = ("partial" if rows else "failed") if error else ("success" if rows else "empty")
    result = SearchAttempt(plan=plan, provider="TheirStack", status=status, provider_total=total,
                           retrieved_count=len(rows), retry_count=retries, error=error)
    return dict(attempt=result.model_dump(mode="json"), jobs=jobs, ids=ids, warnings=warnings)


def make_search(key, plan, limit, excluded):
    @tool
    def search_jobs(titles: list[str]) -> dict:
        """Search TheirStack using all approved title variants in relevance order."""
        selected = list(dict.fromkeys(titles))
        if not selected or set(selected) != set(plan.title_variants):
            raise ValueError("Choose only titles from the plan.")
        actual = plan.model_copy(update={"title_variants": selected})
        return fetch(actual, key, limit, excluded)
    return search_jobs
