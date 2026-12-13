"""Pay provenance and comparable observations, independent of retrieval targets."""
import math
import re
from collections import defaultdict
from statistics import median, quantiles

from pydantic import ValidationError

from .models import SalaryInformation, SalaryStatistics, percentage


# Do not invent hours per week or days worked. Calendar periods are annual equivalents.
ANNUAL = {"year": 1, "quarter": 4, "month": 12, "biweek": 26, "week": 52}
PAY_FIELDS = ("salary_string_raw", "salary_currency", "salary_period", "min_salary",
              "max_salary", "min_annual_salary", "max_annual_salary")


CURRENCY = r"(?:usd|eur|inr|gbp|cad|aud|jpy|chf|[$£€₹¥])"
NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3}|\d+)(?:\.\d+)?(?:\s*k)?"
AMOUNT = rf"(?:{CURRENCY}\s*)?{NUMBER}(?:\s*{CURRENCY})?"
RANGE = re.compile(rf"(?P<low>{AMOUNT})(?:\s*(?:[-–—]|to)\s*(?P<high>{AMOUNT}))?(?:\s*lpa)?")
PAY_LABEL = re.compile(r"\b(?:salary|pay|wages?|compensation|base rate|current range)"
                       r"(?:\s+(?:ranges? from|range|is|of|from|starts at))?[\s:=-]*$")
PERIODS = {"year": r"annual(?:ly)?|year(?:ly)?|yr|annum|lpa", "month": r"month(?:ly)?|mo",
           "week": r"week(?:ly)?|wk", "hour": r"hour(?:ly)?|hr", "day": r"daily|day",
           "biweek": r"biweekly", "quarter": r"quarterly"}


def advertised_pay(raw):
    """Accept standalone pay displays or amounts directly governed by a pay label."""
    if not isinstance(raw, str) or not raw.strip():
        return "unknown", []
    text = " ".join(raw.lower().split()).rstrip(".")
    # Incomplete display labels can accompany native structured provider fields.
    if re.fullmatch(r"(?:annual|hourly|monthly|base|salary|pay) (?:salary )?range:?", text):
        return "employer_disclosed", [(text, None)]
    candidates = []
    estimated = False
    for clause in re.split(r";|\.(?!\d)|\bplus\b|\s+\+\s+", text):
        clause = clause.strip()
        if not clause or re.search(r"\b(?:previous|prior|former) listing\b", clause):
            continue
        if re.search(r"\b(?:estimat\w*|predicted|prediction|est)\b", clause):
            estimated = True
            continue
        if re.search(r"\b(?:salary|pay|compensation|range)\b", clause) and re.search(
                r"\b(?:undisclosed|unavailable|withheld|confidential|not (?:available|disclosed|provided|specified|listed))\b", clause):
            return "unknown", []
        for m in RANGE.finditer(clause):
            before, after = clause[:m.start()].strip(), clause[m.end():].strip()
            if re.match(r",\d", after) or before.endswith(("-", "−")):
                continue
            standalone = not before and text.startswith(clause) and re.search(CURRENCY + r"|lpa", m.group())
            if not standalone and not PAY_LABEL.search(before):
                continue
            suffix = re.split(r",|\band\b|\bwith\b|\bexcluding\b", after)[0].strip()
            if suffix and not re.fullmatch(r"(?:(?:per|a|an)\s+|/\s*)?(?:" + "|".join(PERIODS.values()) + ")", suffix):
                continue
            prefix = re.search(r"\b(?:annual|hourly|monthly|weekly|daily|quarterly)\b(?= (?:base )?(?:pay|salary|wage|compensation))", before)
            candidates.append((" ".join([prefix[0] if prefix else "", m.group(), suffix]), m))
    if candidates:
        return "employer_disclosed", candidates
    return ("predicted" if estimated else "unknown"), []


def source_type(raw):
    return advertised_pay(raw)[0]


def read_pay(row, warnings):
    """Keep original scalar evidence even when the parsed bounds fail validation."""
    evidence = {}
    for key in PAY_FIELDS:
        value = row.get(key)
        if value is None:
            continue
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            value = "invalid"
        if isinstance(value, float) and not math.isfinite(value):
            value = str(value)
        evidence[key] = value
    if not evidence:
        return None, None
    low, high = evidence.get("min_salary"), evidence.get("max_salary")
    period = evidence.get("salary_period")
    if low is None and high is None:
        low, high = evidence.get("min_annual_salary"), evidence.get("max_annual_salary")
        period = "year"
    if low is None and high is None:
        return None, evidence
    currency = evidence.get("salary_currency")
    if isinstance(currency, str):
        currency = currency.strip().upper() or None
    try:
        pay = SalaryInformation(minimum=low, maximum=high, currency=currency, period=period,
                                source=source_type(evidence.get("salary_string_raw")))
    except ValidationError:
        warnings.append(f"Excluded inconsistent compensation for {row['id']}.")
        return None, evidence
    return pay, evidence


def conflicts(raw, pay):
    """Guard comparisons against explicit unit conflicts and unrelated bounds."""
    _, candidates = advertised_pay(raw)
    if len(candidates) != 1:
        return True
    text, match = candidates[0]
    currencies = {c.upper() for c in re.findall(r"usd|eur|inr|gbp|cad|aud|jpy|chf", text)}
    currencies.update(code for symbol, code in (("€", "EUR"), ("£", "GBP"), ("₹", "INR"), ("lpa", "INR"))
                      if symbol in text)
    if pay.currency and (currencies - {pay.currency} or "$" in text and pay.currency not in {"USD", "CAD", "AUD"}):
        return True
    units = {unit for unit, pattern in PERIODS.items() if re.search(rf"\b(?:{pattern})\b", text)}
    if pay.period and units - {pay.period}:
        return True
    if not match:
        return False
    if "lpa" in text and "k" in text:
        return True

    def amount(token):
        value = re.search(NUMBER, token).group().replace(",", "").strip()
        factor = 100000 if "lpa" in text else 1000 if value.endswith("k") else 1
        return float(value.rstrip("k")) * factor

    low = amount(match["low"])
    high = amount(match["high"]) if match["high"] else low
    return (low, high) != (pay.minimum, pay.maximum)


def compensation(jobs, currency):
    """Count disclosures first. Each ad supplies at most one value to one group."""
    samples = defaultdict(dict)
    excluded = defaultdict(list)
    disclosed = predicted = 0
    for job in jobs:
        key, pay = job.posting_id, job.salary
        raw = (job.salary_evidence or {}).get("salary_string_raw")
        source = pay.source if pay else source_type(raw)
        if source == "predicted":
            predicted += 1
            excluded["Estimated pay"].append(key)
            continue
        if source == "unknown":
            reason = "Unverified origin" if pay else "No usable pay information"
            excluded["No clear advertised pay in source text" if raw else reason].append(key)
            continue
        # A raw number can indicate disclosure even if parsing the amount failed.
        if not pay and not re.search(r"\d", raw):
            excluded["No numerical disclosure"].append(key)
            continue
        disclosed += 1
        if not pay:
            excluded["Unparsed or invalid pay"].append(key)
        elif pay.minimum is None or pay.maximum is None:
            excluded["One-sided range"].append(key)
        elif raw and conflicts(raw, pay):
            excluded["Source amount or units conflict with parsed pay"].append(key)
        elif not pay.currency or not pay.period:
            excluded["Missing units"].append(key)
        elif currency and pay.currency != currency:
            excluded["Outside requested currency"].append(key)
        else:
            period = "year" if pay.period in ANNUAL else pay.period
            midpoint = pay.minimum + (pay.maximum - pay.minimum) / 2
            value = midpoint * ANNUAL.get(pay.period, 1)
            if math.isfinite(value) and round(value, 2) > 0:
                samples[pay.currency, period][key] = value
            else:
                excluded["Invalid normalized value"].append(key)

    # On equal counts prefer annual data, then stable currency/period order.
    unit = min(samples, key=lambda k: (-len(samples[k]), k[1] != "year", k),
               default=(currency, None))
    records = samples.pop(unit, {})
    for other in samples.values():
        excluded["Other currency or period"].extend(other)
    values = list(records.values())
    q = quantiles(values, n=4, method="inclusive") if len(values) >= 2 else None
    return SalaryStatistics(
        currency=unit[0], period=unit[1], sample_size=len(values),
        supporting_posting_ids=list(records), disclosed_count=disclosed,
        predicted_count=predicted, disclosure_percentage=percentage(disclosed, len(jobs)),
        exclusions=dict(excluded),
        individual_observation=round(values[0], 2) if len(values) == 1 else None,
        median=round(median(values), 2) if q else None,
        p25=round(q[0], 2) if q else None, p75=round(q[2], 2) if q else None,
    )
