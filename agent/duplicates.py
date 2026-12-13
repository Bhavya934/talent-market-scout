"""Group ads conservatively and retain alternate citations."""
import re
from urllib.parse import parse_qsl, urlencode, urlsplit


def canonical_url(url):
    if not url:
        return None
    parts = urlsplit(str(url))
    query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                   if not k.lower().startswith("utm_") and k.lower() not in {"gclid", "fbclid", "msclkid"})
    return parts.netloc.lower(), parts.path.rstrip("/"), urlencode(query), parts.fragment


def identity(job):
    def words(key):
        return " ".join(re.findall(r"[\w+#]+", (job.get(key) or "").casefold()))
    company = re.sub(r"(?: (?:inc|llc|ltd|limited|pvt|corp))+$", "", words("company"))
    title = re.sub(r"\bsr\b", "senior", re.sub(r"\bjr\b", "junior", words("title")))
    return company, title, words("location")


def same_copy(a, b):
    first, second = a.get("description"), b.get("description")
    if not first or not second:
        return False
    if any(a.get(k) and b.get(k) and a[k] != b[k] for k in ("work_mode", "salary", "employment_statuses")):
        return False
    x, y = first.casefold().split(), second.casefold().split()
    if x == y:
        return True
    if min(len(x), len(y)) < 40 or re.findall(r"\d+", first) != re.findall(r"\d+", second):
        return False
    # Four-word phrases retain order and discount tiny boilerplate edits.
    def phrases(words):
        return set(zip(words, words[1:], words[2:], words[3:]))
    u, v = phrases(x), phrases(y)
    return len(u & v) >= .9 * len(u | v)


def deduplicate(existing, incoming):
    jobs, ids, urls, groups = [], {}, {}, {}
    for item in existing + incoming:
        job = dict(item, duplicates=list(item.get("duplicates", [])))
        key, url, group = job["posting_id"], canonical_url(job.get("source_url")), identity(job)
        match = ids.get(key) or urls.get(url)
        reason = "Provider ID" if key in ids else "Canonical URL"
        if not match and all(group):
            match = next((j for j in groups.get(group, []) if same_copy(j, job)), None)
            reason = "Employer, title, location and matching copy"
        if match:
            match["duplicates"].append(dict(posting_id=key, source_url=job.get("source_url"), reason=reason))
        else:
            match = job
            jobs.append(job)
            groups.setdefault(group, []).append(job)
        for ref in [job, *job["duplicates"]]:
            ids[ref["posting_id"]] = match
            link = canonical_url(ref.get("source_url"))
            if link:
                urls[link] = match
    return jobs, len(existing) + len(incoming) - len(jobs)
