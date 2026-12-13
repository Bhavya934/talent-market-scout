"""Conservative location matching for one advertised office at a time."""
import re

US_STATES = dict(zip(
    ("Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|"
     "Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|"
     "Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|"
     "New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|"
     "Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|"
     "West Virginia|Wisconsin|Wyoming").lower().split("|"),
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split(),
    strict=True,
))

COUNTRIES = {"india": "in", "germany": "de", "deutschland": "de", "canada": "ca",
             "united states": "us", "usa": "us", "us": "us", "uk": "gb",
             "united kingdom": "gb", "australia": "au", "france": "fr", "pakistan": "pk"}
STATES = {abbr.lower(): name for name, abbr in US_STATES.items()}
GROUPS = {
    "us": {"new york city": ("nyc",), "bronx": ("the bronx",), "san francisco": ("sf",),
           "new york": ("new york state",)},
    "in": {"bengaluru": ("bangalore",), "gurugram": ("gurgaon",)},
}
# Directed edges only. A parent never proves a particular child.
PARENTS = {
    "us": {"east elmhurst": "queens", "queens": "new york city", "bronx": "new york city",
           "brooklyn": "new york city", "manhattan": "new york city", "staten island": "new york city",
           "new york city": "new york", "san francisco": "california"},
    "in": {"hyderabad": "telangana", "mumbai": "maharashtra", "chennai": "tamil nadu",
           "bengaluru": "karnataka", "gurugram": "haryana"},
    "gb": {"london": "england"},
}
REGIONS = {"us": set(US_STATES), "in": set(PARENTS["in"].values()), "gb": {"england"}}
UNSPECIFIED = {"remote", "virtual", "worldwide", "anywhere", "travel", "hybrid", "on-site"}


def normalize(value):
    return " ".join(value.casefold().replace(".", "").strip(" ,").split())


def canonical(value, country):
    key = normalize(value)
    if country == "us" and key in STATES:
        return STATES[key]
    for name, others in GROUPS.get(country, {}).items():
        if key in others:
            return name
    return key


def aliases(place, country="us"):
    """Search broadly, then require a verified location on each result."""
    name = canonical(place, country)
    variants = [name, *GROUPS.get(country, {}).get(name, ())]
    if country == "us" and name in US_STATES:
        variants.append(US_STATES[name].lower())
    if country == "us" and name == "new york city":
        variants.append("new york")
    for child in PARENTS.get(country, {}):
        if name in ancestors(child, country):
            variants.append(child)
    return tuple(variants)


def ancestors(place, country):
    parents = PARENTS.get(country, {})
    result = []
    while place in parents:
        place = parents[place]
        result.append(place)
    return result


def segments(display):
    # Split repeated City, ST pairs without treating a state as another city.
    display = re.sub(r"\b([A-Z]{2}),\s+(?=[^,;]+,\s*[A-Z]{2}\b)", r"\1; ", display or "")
    return [s.strip(" ,") for s in re.split(r"[;|/]|\s+or\s+", display, flags=re.I) if s.strip(" ,")]


def parts(label):
    label = re.sub(r"^(?:remote|hybrid|on[- ]site)\s*(?:anywhere )?(?:in\b|within\b|[-:])\s*(?:the )?",
                   "", label or "", flags=re.I)
    pieces = re.split(r"[,()]|\s+-\s+", label)
    return [normalize(re.sub(r"\s+\d{5}(?:-\d{4})?$", "", x.strip()))
            for x in pieces if normalize(x) not in UNSPECIFIED | {""}]


def compare(target, country, label, region=None, *, wide=False, coded=False):
    """Return support, conflict or insufficient evidence for one office."""
    requested, raw = parts(target), parts(label)
    if not requested or not raw:
        return "partial"
    regions = REGIONS.get(country, set())
    values = [canonical(x, country) for x in raw]
    goal = canonical(requested[0], country)
    if (country == "us" and requested[0] == "new york" and len(requested) > 1
            and canonical(requested[1], country) == "new york"):
        goal = "new york city"
    if country == "us" and raw[0] == "new york" and "new york" in values[1:]:
        values[0] = "new york city"
    nations = {COUNTRIES[x] for x in raw if x in COUNTRIES}
    for x in raw:
        if x in COUNTRIES.values() and not (country == "us" and x in STATES):
            nations.add(x)
    if nations - {country} or (country == "gb" and {"ontario", "on"}.intersection(raw)):
        return "mismatch"
    if any(x in COUNTRIES and COUNTRIES[x] != country for x in requested):
        return "partial"
    if wide or COUNTRIES.get(requested[0]) == country or requested[0] == country:
        return "confirmed" if coded or nations or regions.intersection(values) else "partial"
    places = [v for x, v in zip(raw, values) if x not in COUNTRIES and x != country]
    if not places:
        return "partial"
    first = places[0]
    required = {canonical(x, country) for x in requested[1:] if x not in COUNTRIES and x != country}
    if region:
        required.add(canonical(region, country))
    if goal in regions:
        required.add(goal)
    lineage = ancestors(first, country)
    explicit = regions.intersection(places)
    expected = regions.intersection(ancestors(goal, country)) | (required & regions)
    if explicit and expected and not expected <= explicit:
        return "mismatch"
    if len(explicit) > 1:
        return "partial"
    if first != goal and any(re.search(r"\b(?:metro(?:politan)?|ncr)\b", x) for x in (first, goal)):
        return "partial"
    if first in ancestors(goal, country):
        return "partial"
    if goal not in [first, *lineage] and goal not in regions:
        return "partial" if first in regions else "mismatch"
    if country == "us" and goal in {"portland", "austin"} and not (required & regions and explicit):
        return "partial"
    if goal in {"london", "hyderabad"} and not (coded or nations or explicit):
        return "partial"
    if not required.issubset(set(places) | set(lineage)):
        return "partial"
    return "confirmed"


def matches_location(location, country, display):
    return any(compare(location, country.lower(), s) == "confirmed" for s in segments(display))


def geography(plan, job, req, text):
    country, target = plan["country_code"], plan["location"]
    codes = job.get("country_codes") or []
    if codes and country not in codes:
        return "mismatch", "Country conflict"
    region = req.region if req.city else None
    if country == "us" and normalize(target.split(",")[0]) == "new york":
        if req.city and normalize(req.city) == "new york":
            target = "New York City"
        elif not req.region and normalize(target) == "new york":
            return "partial", "Clarify New York City versus New York State"
    wide = plan.get("country_wide", False) or COUNTRIES.get(normalize(target)) == country
    display = job.get("location") or ""
    remote = (req.work_mode == "Remote" or job.get("work_mode") == "Remote"
              or bool(re.search(r"\bremote\b", display + "\n" + text, re.I)))
    eligibility = None
    if remote:
        eligibility = residency(country, target, region, wide, text + "\n" + display)
        if eligibility and eligibility[0] != "confirmed":
            return eligibility

    def best(offices):
        outcomes = []
        for label, code in offices:
            if code and code != country:
                outcomes.append(("mismatch", f"{label} ({code})"))
                continue
            for item in segments(label):
                result = compare(target, country, item, region, wide=wide, coded=bool(code) or country in codes)
                outcomes.append((result, item))
        return min(outcomes, key=lambda x: ("confirmed", "partial", "mismatch").index(x[0]),
                   default=("partial", "unavailable"))

    structured = job.get("locations") or []
    status, label = best([(display, None)])
    if structured:
        other, office = best((x["label"], x.get("country_code")) for x in structured)
        if {other, status} == {"confirmed", "mismatch"} and (len(structured) == 1 or other == "mismatch"):
            return "partial", f"Conflicting locations ({office} versus {display})"
        if other != "partial" or status == "partial":
            status, label = other, office
    if eligibility and status != "confirmed":
        if structured and other == "mismatch":
            return "partial", "Remote eligibility conflicts with structured location"
        return eligibility
    if wide and country in codes and status == "partial":
        return "confirmed", "Provider country " + country.upper()
    reason = {"confirmed": "Location supports", "partial": "Location insufficient for",
              "mismatch": "Location conflicts with"}[status]
    return status, f"{reason} {target} ({label})"


PLACE = "|".join(map(re.escape, sorted(set(US_STATES) | set(COUNTRIES), key=len, reverse=True)))
# Keep postal abbreviations case-sensitive so conjunctions like "or" are not Oregon.
PLACE = rf"(?:(?i:{PLACE})|{'|'.join(US_STATES.values())})\b"
PLACES = rf"{PLACE}(?:(?:,\s*(?:(?i:and|or) )?| (?i:and|or) ){PLACE})*"
PERSON = r"(?:residents?|applicants?|candidates?|employees?)"
RESIDENCE = (r"(?:must|required to) (?:currently )?(?:reside in|live in|be based in|be located in|"
             r"be (?:legal )?residents? of)|(?:only open|open only|restricted|limited) to residents? of")
EXCLUSION = (rf"(?:except(?: for)?|excluding|cannot reside in|not (?:available|open) (?:in|to))"
             rf"(?: {PERSON})?(?: (?:located|based|living))?(?: in| of)?")
REMOTE_AREA = r"remote(?:ly)?(?: (?:position|role))?(?: available)? (?:anywhere in|across|within|restricted to|in|to)"
PREFIX = re.compile(rf"\b(?:(?P<exclude>{EXCLUSION})|(?P<required>{RESIDENCE})|{REMOTE_AREA})\s+(?:the )?", re.I)
NEGATIVE = r"(?:(?:are |is )?(?:not eligible|ineligible|excluded)|(?:cannot|may not) apply)"
MANDATORY = r"(?:(?:is |are )?(?:required|mandatory)|only)"


def restrictions(text):
    """Bind jurisdiction lists to either a preceding or a following eligibility cue."""
    for cue in PREFIX.finditer(text):
        places = re.match(PLACES, text[cue.end():])
        if places or cue["required"] or cue["exclude"]:
            yield places[0] if places else None, bool(cue["exclude"])
    for places in re.finditer(rf"\b{PLACES}", text):
        left, right = text[max(0, places.start()-40):places.start()], text[places.end():]
        if re.search(rf"\b(?:{PERSON}|residency) (?:in|of) $", left, re.I):
            subject = right
        else:
            subject = re.sub(rf"^ (?:{PERSON}|residency)\b", "", right, flags=re.I)
            if subject == right and not re.match(r"[- ]only\b", right, re.I):
                continue
        if re.match(rf"[- ]{NEGATIVE}\b", subject, re.I):
            yield places[0], True
        elif re.match(rf"[- ]{MANDATORY}\b", subject, re.I):
            yield places[0], False


def residency(country, target, region, wide, text):
    """Explicit employee restrictions take priority over an office or remote flag."""
    scope = {canonical(p, country) for p in parts(target)}
    for place in list(scope):
        scope.update(ancestors(place, country))
    if region:
        scope.add(canonical(region, country))
    text = re.sub(r"\bU\.S\.(?:A\.)?", "US", text, flags=re.I)
    permitted = False
    uncertain = bool(re.search(r"\b(?:commuting distance|must commute|location restrictions unspecified)\b", text, re.I))
    text = re.sub(r"\b(or|and) in (?=[A-Z])", r"\1 ", " ".join(text.split()))
    for label, excluded in restrictions(text):
        if not label:
            uncertain = True
            continue
        names = {normalize(p) for p in re.findall(PLACE, label)}
        states = {STATES.get(p, p) for p in names if p in STATES or p in US_STATES}
        nations = {COUNTRIES[p] for p in names if p in COUNTRIES}
        matches = bool(states & scope) if states and country == "us" else country in nations
        if excluded:
            if matches:
                return "mismatch", "Remote exclusion " + label
            continue
        if not matches and country == "us" and states and not scope.intersection(US_STATES):
            if not wide:
                uncertain = True
        elif not matches:
            return "mismatch", "Remote restriction " + label
        permitted = True
    if uncertain:
        return "partial", "Remote eligibility needs verification"
    if permitted:
        return "confirmed", "Remote eligibility includes " + target
    return None
