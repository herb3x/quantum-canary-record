"""Final alert headlines (Alert quality, 4 Dec). Code only: fills each headline from the judge's fixed fields
(model A's answer, every field already checked on the page by code) and from what the tool holds (publisher,
tracked dates). The model never writes a headline.
Live check fixes (Alert quality, 4 Dec 20:52; shipped by Build in the update before text alerts go public):
a named release with "release", "production", "cycle" or "during" around it is a plain date; the first letter of
{X} is lower-cased unless it is a name."""
import re

PQ = re.compile(r"post-quantum|quantum|\bPQC\b|ML-DSA|SLH-DSA|FN-DSA|\bLMS\b|\bXMSS\b|Merkle Tree", re.I)
ALG = re.compile(r"\b(ML-DSA(?:-\d+)?|SLH-DSA(?:-[A-Z0-9]+(?:-\d+[a-z]?)?)?|FN-DSA(?:-\d+)?|LMS|XMSS)\b")
URGENT = re.compile(r"immediately|as soon as possible|without delay|at once", re.I)
LEAD = re.compile(r"^(?:across|for|in|on|of|to)\s+", re.I)
YEAR = re.compile(r"(?<!\d)(20\d\d)(?!\d)")

PLAIN_DATE = re.compile(r"^(?:(?:the|by|end|of|late|early|mid|first|second|third|fourth|half|quarter|Q[1-4]|H[12]|"
    r"January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Chrome|Android|\d{1,4}(?:st|nd|rd|th)?)[\s,.-]*)+$", re.I)

# Live check: around a named release ("the Android 17 production release", "during the Chrome 158 release cycle")
PLAIN_DATE_RELEASE = re.compile(r"^(?:(?:the|by|end|of|late|early|mid|first|second|third|fourth|half|quarter|Q[1-4]|H[12]|"
    r"January|February|March|April|May|June|July|August|September|October|November|December|"
    r"release|production|cycle|during|"
    r"Chrome|Android|\d{1,4}(?:st|nd|rd|th)?)[\s,.-]*)+$", re.I)
NAMED_RELEASE = re.compile(r"\b(?:Chrome|Android)\s+\d{1,4}\b", re.I)

def plain_date(s):
    return bool(PLAIN_DATE.match(s) or (NAMED_RELEASE.search(s) and PLAIN_DATE_RELEASE.match(s)))

# Words that start a name, so their capital stays ("Google's post-quantum migration", "Merkle Tree Certificates")
NAMES = {"Google", "Google's", "Microsoft", "Microsoft's", "Cloudflare", "Cloudflare's", "Chrome", "Chrome's", "Android", "Merkle",
         "Let's", "Bitcoin", "Azure", "Windows", "OpenAI", "Anthropic", "Amazon", "Apple", "Gmail", "Workspace", "Cloud",
         "Department", "White", "Federal", "National", "American", "British", "US", "UK", "Android's", "Play"}

# Only these ordinary words lose their capital ("Issuing quantum-safe certificates" -> "issuing ..."). Anything else
# that starts with a capital is taken to be a name and kept ("Firefox", "Entra ID"): a name lower-cased is worse than a
# capital left on an ordinary word.
COMMON = {"all", "every", "each", "entire", "the", "its", "our", "their", "this", "these", "new", "full", "fully", "complete", "completing",
          "issuing", "issue", "issuance", "moving", "migrating", "migration", "transition", "transitioning", "deploying", "deployment",
          "signing", "signatures", "signature", "certificates", "certificate", "products", "product", "services", "service", "systems",
          "internal", "external", "public", "private", "digital", "critical", "key", "keys", "root", "roots", "cryptography", "quantum-safe",
          "quantum-resistant", "post-quantum", "support", "supporting", "use", "using", "authentication", "infrastructure", "most", "any"}

def _lower_first(x):
    w = x.split(" ", 1)[0]
    if re.fullmatch(r"[A-Z][a-z-]+", w) and w.lower() in COMMON:
        return x[0].lower() + x[1:]
    return x

def year(s):
    m = YEAR.search(s or "")
    return int(m.group(1)) if m else None

def what(scope_words, signature_words, signatures_named, scope=""):
    """The thing the date covers, in the page's own words."""
    if scope == "SIGNATURES_OR_CERTIFICATES" and not PQ.search(scope_words):
        # the copied words do not say what moves where: say only that a post-quantum change has a date
        return "a post-quantum %s change" % ("certificate" if re.search(r"certific", signature_words + " " + scope_words, re.I) else "signature")
    x = LEAD.sub("", scope_words.strip())
    x = _lower_first(x)
    x = re.sub(r"\b[Oo]ur\b", "its", x)
    sw = signature_words.strip()
    if len(x) > 60 or re.search(r"\b(will|is|are|be|has|have)\b", x):   # a clause, not a name: fall back to a plain noun
        noun = "certificates" if re.search(r"certific", x + " " + sw, re.I) else "signatures"
        return "post-quantum " + noun
    if PQ.search(x):
        out = x
    else:
        out = "moving %s to post-quantum cryptography" % x
    if signatures_named == "YES" and sw and sw.lower() not in out.lower():
        out += ", including %s" % sw
    return out

def date_alert(org, a, tracked_old):
    """AHEAD_OF_SCHEDULE answer -> (label, headline) or None (silent: a repeat or a later date)."""
    new, old = a["new_date"].strip(), a["old_date"].strip()
    if not plain_date(new):                  # e.g. "2028 plus the standard two-year certificate lifetime": silent
        return None
    w = what(a["scope_words"], a["signature_words"], a["signatures_named"], a.get("scope", ""))
    if old:                                   # the page itself gives the earlier date
        return "AHEAD OF SCHEDULE", "%s moves its date from %s to %s for %s" % (org, old, new, w)
    ny = year(new)
    if tracked_old and ny:
        if ny < tracked_old:                  # earlier than this channel's record; the page does not say so
            return "AHEAD OF SCHEDULE", "%s gives %s for %s; this channel had %s" % (org, new, w, tracked_old)
        return None                            # a repeat or a later date: silent
    return "NEW DEADLINE", "%s gives %s for %s" % (org, new, w)

def milestone(org, a, other_sentence=""):
    if not (PQ.search(a["sentence"]) or PQ.search(other_sentence or "") or PQ.search(a["signature_words"])):
        return None                            # neither judge's sentence says the change is post-quantum: silent
    algs = []
    for s in (a["sentence"], other_sentence):
        for m in ALG.findall(s or ""):
            if m not in algs:
                algs.append(m)
    noun = "certificates" if re.search(r"certific", a["signature_words"] + " " + a["sentence"], re.I) else "signatures"
    algs = [x for x in algs if not any(y != x and y.startswith(x) for y in algs)]
    if algs:
        return "MIGRATION MILESTONE", "%s reports %s (post-quantum) %s now in use" % (org, " and ".join(algs), noun)
    return "MIGRATION MILESTONE", "%s reports post-quantum %s now in use" % (org, noun)

def call(org, a, other_sentence=""):
    signers = [s.strip() for s in a["signers"].split(";") if s.strip()]
    if signers:
        who = ", ".join(signers[:-1]) + " and " + signers[-1] if len(signers) <= 3 else \
              "%s, %s and %s others" % (signers[0], signers[1], NUM.get(len(signers) - 2, str(len(signers) - 2)))
        verb = "call"
    else:
        who, verb = org, "calls"
    m = URGENT.search(a["sentence"]) or URGENT.search(other_sentence or "")
    tail = " " + m.group(0).lower() if m else ""
    return "CALL TO MOVE TO POST-QUANTUM NOW", "%s %s for moving to post-quantum cryptography%s" % (who, verb, tail)

NUM = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine"}

def headline(org, a, other, tracked_old=None):
    t = a["alert"]
    if t == "AHEAD_OF_SCHEDULE":
        return date_alert(org, a, tracked_old)
    if t == "MIGRATION_MILESTONE":
        return milestone(org, a, other.get("sentence", ""))
    if t == "CALL_TO_MIGRATE_NOW":
        return call(org, a, other.get("sentence", ""))
    return None

def render(label, text):
    return "%s: %s\nSource" % (label, text)      # "Source" is a link to the page's address
