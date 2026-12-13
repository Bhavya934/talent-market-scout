"""Canonical names only after locating a positive mention in the supplied text."""
import re

GROUPS = {
    "PostgreSQL": ["Postgres"], "JavaScript": ["JS"], "TypeScript": ["TS"],
    "AWS": ["Amazon Web Services"], "Kubernetes": ["K8s"], "React": ["React.js", "React JS"],
    "Node.js": ["NodeJS"], "Machine Learning": ["ML"], "Artificial Intelligence": ["AI"],
    "GCP": ["Google Cloud Platform"], "Excel": ["Microsoft Excel"], "Go": ["Golang"],
}
NAMES = {alias.casefold(): name for name, variants in GROUPS.items() for alias in [name, *variants]}


def canonical(skill):
    return NAMES.get(skill.casefold(), skill)


def positive_context(left, right, required):
    """Limit modifiers to the current clause and coordinated skill lists."""
    boundary = r"[.;\n]|\b(?:but|however|whereas|although|while)\b"
    before = re.split(boundary, left.lower())[-1].replace("-", " ")
    # A completed predicate ends a modifier's scope, unlike a comma in a skill list.
    before = re.split(r"\b(?:required|needed|necessary|optional|preferred|essential)\s*,\s*", before)[-1]
    after = re.split(boundary, right.lower())[0].replace("-", " ")
    optional = r"(?:preferred|optional|desirable|beneficial|advantageous|helpful|a plus|an advantage|nice to have)"
    # A concession may express a preference even when experience isn't necessary.
    if re.match(r"[^.;\n]{0,38}\b(?:but|although)\s+(?:familiarity with )?(?:it )?(?:is )?(?:considered )?"
                + optional, right.lower()):
        return not required
    if re.search(r"\b(?:training in|migrat\w* from|instead of|rather than|excluding)\s*$", before):
        return False
    if re.search(r"\b(?:no|without|never|not|don't|doesn't)\s+(?:(?:require|need|use|expect|need for)\s+)?"
                 r"(?:(?:any|prior|previous|experience|knowledge|background|familiarity|required|needed|of|with|in|using)\s+)*$", before):
        return False
    if re.search(r"\b(?:no|without|not (?:require|use|need|expect))\s+[^,]{1,35}(?:,|\bor\b|\band\b)\s*$", before):
        return False
    predicate = re.sub(r"^(?:\s*(?:and |or |, *)[\w+#]+){0,4}\s*"
                       r"(?:(?:knowledge|skills?|experience|proficiency)\s+)?(?:(?:is|are)\s+)?", "", after)
    if re.match(r"(?:unnecessary|no longer|not(?! (?:the )?only)|isn't|aren't|never)\b", predicate):
        return False
    if not required:
        return True
    # An alternative or preference is a mention, not independent screening evidence.
    if (re.match(r"(?:(?:would be|considered|a) )?" + optional + r"\b", predicate)
            or re.search(r"\b" + optional + r"(?: skills?)?[: ]+\s*[^,]{0,25}$", before)
            or re.search(r"\b(?:either|one of|or)\s+[^.;]{0,35}$", before)
            or re.match(r"(?:,\s*[\w+#]+)*,?\s+or\b", after)):
        return False
    # Qualification lists and direct candidate instructions are screening evidence.
    # Narrative descriptions of a team's stack still count in mention frequencies.
    if re.match(r"not (?:the )?only\b", predicate):
        return False
    if re.match(r"(?:required|essential|mandatory|necessary|needed|a must|the primary requirement)\b", predicate):
        return True
    if re.search(r"\b(?:must|require[ds]?|minimum|proficien\w*|experience (?:in|with)|skills?|qualifications?)\b[^.;]{0,45}$", before):
        return not re.search(r"\b(?:migrat\w* from|using|uses?)\b", before)
    # Compact lists such as "SQL, Excel" have no prose predicate.
    return bool(re.fullmatch(r"(?:[\w+#]+(?:,| and)\s*)*", before.strip())
                and re.fullmatch(r"(?:(?:,| and)\s+[\w+#]+)*", after.rstrip()))


def mention(skill, text, *, required=False):
    name = canonical(skill)
    variants = [name, *GROUPS.get(name, [])]
    pattern = "|".join(map(re.escape, sorted(variants, key=len, reverse=True)))
    for m in re.finditer(r"(?<![\w+#])(?:" + pattern + r")(?![\w+#])", text, re.I):
        token = m.group()
        left, right = text[max(0, m.start()-65):m.start()], text[m.end():m.end()+85]
        if name == "React" and re.match(r"[\s-]+native\b", right, re.I):
            continue
        if token.casefold() == "java" and re.match(r"\s+script\b", right, re.I):
            continue
        if token.casefold() == "c" and left.lower().endswith("objective-"):
            continue
        if token.casefold() in {"go", "r", "c", "ts", "ml", "ai"}:
            if token not in ("Go", "GO", "R", "C", "TS", "ML", "AI"):
                continue
            if re.match(r"\s+(?:to|home|above|beyond|live|the|and d)\b|&D", right, re.I):
                continue
            if token in ("Go", "GO", "R", "C", "TS") and not re.search(
                    r"programming|language|developer|engineer|skills?|experience|proficien|"
                    r"python|sql|analytics|statistics|typescript|react|golang|coding|C\+\+|C#",
                    left + right, re.I):
                continue
        if positive_context(left, right, required):
            return token
    return None
