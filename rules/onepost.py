"""One event posts once (Harvey, 7 Dec 2026; Tests' definition and bar, step-tests.md "One event posts once").

An event is one fact: WHO did WHAT KIND of thing to WHICH THING and, where there is a date, WHICH DATE. A later alert
is the same event as one already posted only if all four are the same. If any differs, or this code cannot tell, it is a
different event and posts (Harvey's rule: a miss loses trust; a repeat is noisy but not wrong).

The memory is the posted alerts in the signed record (so every server holds the same memory, takeover included), plus
the seeds below: what was made public or held by hand before this code existed. A hold never touches the channel or X:
it is a private message to Harvey and a private log line, and Harvey can post a held alert after all.

Pure functions only; the engine calls `decide`. Nothing here reads the network or the clock."""
import re, calendar, datetime
from .dates import normalise

# ------------------------------------------------------------------------------------------------------------- who
FAMILY = {                                   # parts of one organisation count as one (Tests' organisation_families)
    "google": "Google", "google chrome": "Google", "google cloud": "Google", "google trust services": "Google", "chrome": "Google",
    "white house": "White House", "the white house": "White House", "white house (omb)": "White House", "omb": "White House",
    "department of war": "Department of War", "us department of defense": "Department of War", "department of defense": "Department of War",
    "let's encrypt": "Let's Encrypt", "isrg": "Let's Encrypt", "microsoft": "Microsoft", "cloudflare": "Cloudflare",
    "openai": "OpenAI", "anthropic": "Anthropic", "nsa": "NSA", "nist": "NIST", "uk ncsc": "UK NCSC", "ncsc": "UK NCSC",
    "gsa": "GSA", "login.gov": "GSA", "us federal pki": "GSA", "ca/browser forum": "CA/Browser Forum", "ccadb": "CCADB", "bitcoin": "Bitcoin",
    "amazon": "Amazon", "apple": "Apple", "oracle": "Oracle"}
GOVERNMENT = {"White House": "US", "NIST": "US", "NSA": "US", "Department of War": "US", "GSA": "US", "CISA": "US", "UK NCSC": "UK"}
NAMES = {                                    # how each organisation is written inside a sentence
    "Google": r"\bgoogle\b", "Microsoft": r"\bmicrosoft\b", "Cloudflare": r"\bcloudflare\b", "OpenAI": r"\bopenai\b",
    "Anthropic": r"\banthropic\b", "Let's Encrypt": r"\blet['’]s encrypt\b|\bisrg\b", "NSA": r"\bnsa\b|national security agency",
    "NIST": r"\bnist\b", "UK NCSC": r"\bncsc\b", "White House": r"white house|\bomb\b", "Department of War": r"department of (war|defense)",
    "Amazon": r"\bamazon\b", "Apple": r"\bapple\b", "Oracle": r"\boracle\b", "GSA": r"\bgsa\b"}

def family(org):
    o = (org or "").strip().lower()
    return FAMILY.get(o, (org or "").strip())

def named_in(text):
    t = (text or "").lower()
    return {f for f, rx in NAMES.items() if re.search(rx, t)}

# ------------------------------------------------------------------------------------------------------------- what kind
CLASSICAL = re.compile(r"\b(ECDSA|RSA|EdDSA|Ed25519|elliptic[- ]curve|P-256|P-384|classical)\b", re.I)
REMOVED = re.compile(r"\b(removed|no longer (?:has|uses|accepts|supports|trusts)|retired|withdrawn|dropped)\b", re.I)
JUDGE_KIND = {"AHEAD_OF_SCHEDULE": "date", "AHEAD OF SCHEDULE": "date", "NEW_DEADLINE": "date", "NEW DEADLINE": "date",
              "CALL_TO_MIGRATE_NOW": "call", "CALL TO MOVE TO POST-QUANTUM NOW": "call",
              "MIGRATION_MILESTONE": "milestone", "MIGRATION MILESTONE": "milestone"}
KEY_KIND = {"pq_added": {"pq_in_use"}, "issuer_out_of_test": {"pq_in_use"}, "classical_removed": {"removed"},
            "swap": {"pq_in_use", "removed"}, "emergency_revocation": {"emergency"}}

# ------------------------------------------------------------------------------------------------------------- which thing
WHOLE = {"D-GOOG-1", "D-MSFT-1", "D-CF-4"}   # the tracked milestones that cover a whole organisation
KEY_THING = {                                # phrases a page uses for the signing role a key watcher reads, and the words that
    "N-CUP": (["update response", "component and extension update", "component updater", "chrome browser cup"], ["chrome", "component"]),
    "N-TIME": (["network time", "network-time"], ["chrome"]),          # must also be on the page (review: an Android
    "N-SEED": (["variations seed", "experiment configuration", "experiment-configuration"], ["chrome"])}   # "update signing" is not Chrome's)
GENERIC = set("the a an of and or for to in on by with its our their all across post quantum post-quantum pqc quantum-safe "
              "quantum-resistant cryptography cryptographic migration migrate transition products services product service "
              "infrastructure systems system own this that these from will be is are".split())
ALG = re.compile(r"\b(ML-DSA-\d+|SLH-DSA[-\w]*|FN-DSA[-\w]*|ML-KEM-\d+|ECDSA|RSA|Ed25519)\b", re.I)

def _words(s):
    w = set()
    for t in re.findall(r"[a-z0-9][a-z0-9'-]*", (s or "").lower()):
        if t in GENERIC or len(t) < 2:
            continue
        w.add(t[:-1] if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else t)
    return w

# ------------------------------------------------------------------------------------------------------------- which date
HALF = re.compile(r"\b(?:the\s+)?(first|second|1st|2nd)\s+half\s+of\s+(20\d\d)\b|\bH([12])\s+(20\d\d)\b", re.I)
CALL_WINDOW_DAYS = 7

def date_range(raw):
    """(earliest, latest) as ISO days, or None when there is no date this code can read."""
    s = (raw or "").strip()
    if not s:
        return None
    m = HALF.search(s)
    if m:
        first = (m.group(1) or "").lower() in ("first", "1st") or m.group(3) == "1"
        y = int(m.group(2) or m.group(4))
        return ("%d-01-01" % y, "%d-06-30" % y) if first else ("%d-07-01" % y, "%d-12-31" % y)
    return normalise(s)

def given(x, f="date"):
    """The (first, last) day that a judge's answer, or what is kept of it, gives for its date (f "date") or for the earlier one
    ("old"), as YYYY-MM-DD. None unless both are real days, in order."""
    d = x.get(f + "_first"), x.get(f + "_last")
    try:
        ok = all(re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", v) and datetime.date.fromisoformat(v) for v in d) and d[0] <= d[1]
    except (TypeError, ValueError):
        return None
    return d if ok else None

def days(x, words=date_range):
    """(first, last) day of the date of an answer, an alert or a held date: the days given, if any; else, for what was recorded
    before the judges gave days, what the reader `words` makes of its words. None when there are none."""
    r = given(x) or words(x.get("new_date") or x.get("raw") or "")
    return r and (str(r[0]), str(r[1]))

def say(x, f="date"):
    """A date as a person or a judge reads it: its words, when there are any, and its days."""
    w = x.get("old_date") if f == "old" else x.get("new_date") or x.get("raw")
    d = " to ".join(dict.fromkeys(given(x, f) or ()))
    return "%s (%s)" % (w, d) if w and d else w or d or "none"

def _day(seen):
    m = re.search(r"(20\d\d)-(\d\d)-(\d\d)", seen or "")
    return calendar.timegm((int(m.group(1)), int(m.group(2)), int(m.group(3)), 0, 0, 0)) / 86400.0 if m else None

# ------------------------------------------------------------------------------------------------------------- the event
def event(c):
    """A candidate or posted alert as Tests' fields (path judge / plan_date / key) -> the event this code compares."""
    p = c.get("path")
    e = {"path": p, "org": family(c.get("organisation")), "source": c.get("source"), "seen": c.get("seen"), "sentence": c.get("sentence") or "",
         "names": set(), "signers": set(), "kinds": set(), "whole": None, "scope": c.get("scope") or "", "thing_words": set(),
         "date_raw": c.get("new_date") or "", "days": days(c), "id": c.get("id"), "role": c.get("role") or "", "key": c.get("key") or "", "milestone_id": c.get("milestone_id")}
    if p == "judge":
        k = JUDGE_KIND.get(c.get("type"), "unknown")
        if k == "milestone":
            if REMOVED.search(e["sentence"]):
                k = "removed"
            elif CLASSICAL.search(e["sentence"]):
                k = "unknown"                             # names the old algorithm without saying it was removed: cannot tell (review)
            else:
                k = "pq_in_use"
        e["kinds"] = {k}
        e["names"] = named_in(e["sentence"]) - {e["org"]}
        e["signers"] = {family(s) for s in re.split(r"[;,]", c.get("signers") or "") if s.strip()}
        e["whole"] = e["scope"] == "WHOLE_ORGANISATION"
        e["thing_words"] = _words(c.get("scope_words"))
        e["thing_text"] = ((c.get("scope_words") or "") + " " + e["sentence"]).lower()
        e["algs"] = {a.upper() for a in ALG.findall((c.get("signature_words") or "") + " " + e["sentence"])}
    elif p == "plan_date":
        e["kinds"] = {"date"}
        e["whole"] = bool(c.get("whole_organisation_milestone")) or c.get("milestone_id") in WHOLE
        e["thing_words"] = _words(c.get("milestone"))
    elif p == "key":
        e["kinds"] = set(KEY_KIND.get(c.get("step"), {"unknown:" + str(c.get("step"))}))
        e["algs"] = {a.upper() for a in ALG.findall(e["key"])}
    else:
        e["kinds"] = {"unknown"}
    return e

def same_who(a, b):
    if a["org"] and a["org"] == b["org"]:
        return True
    if a["scope"] == b["scope"] == "GOVERNMENT_DEADLINE" and GOVERNMENT.get(a["org"]) and GOVERNMENT.get(a["org"]) == GOVERNMENT.get(b["org"]):
        return True                                       # a deadline a government sets for others: the government
    if a["path"] == b["path"] == "judge":                 # one statement made together
        if b["org"] in a["names"] and a["org"] in b["names"]:
            return True                                   # each page's sentence names the other page's organisation
        if a["signers"] and a["signers"] == b["signers"]:
            return True
    return False

def same_thing(a, b):
    pa, pb = a["path"], b["path"]
    if pa == pb == "key":                                 # the same change seen at two watched places (the same change at one
        if a["source"] == b["source"]:                    # place is already one alert: the engine identifies it by what changed)
            return False
        return bool(a["key"]) and a["key"] == b["key"] and a["role"] == b["role"]
    if "key" in (pa, pb):
        k, j = (a, b) if pa == "key" else (b, a)
        if j["path"] != "judge":
            return False
        phrases, context = KEY_THING.get(k["source"], ([], []))
        if not any(ph in j["thing_text"] for ph in phrases) or not any(c in j["thing_text"] for c in context):
            return False                                  # cannot tell that the page means this key: post
        if k.get("algs") and j.get("algs") and not (k["algs"] & j["algs"]):
            return False                                  # a different algorithm: another key
        return True
    if pa == pb == "plan_date":
        return a["milestone_id"] == b["milestone_id"]
    if a["whole"] or b["whole"]:
        return bool(a["whole"] and b["whole"])            # the whole organisation and a part differ
    if pa == "plan_date" or pb == "plan_date":            # a part: every distinctive word of the milestone is on the page
        pl, jd = (a, b) if pa == "plan_date" else (b, a)
        return bool(pl["thing_words"]) and pl["thing_words"] <= _words(jd.get("thing_text", ""))
    if not a["thing_words"] and not b["thing_words"]:
        return a["kinds"] == b["kinds"] == {"call"}       # a call has no thing; anything else without words: cannot tell
    if not a["thing_words"] or not b["thing_words"]:
        return False
    return a["thing_words"] == b["thing_words"]          # exactly the same named thing; a vaguer or narrower one is not (review)

def same_date(a, b):
    """b is the later alert. The same when its date is the same, vaguer or later; earlier or ending sooner is new."""
    if a["kinds"] == b["kinds"] == {"call"}:
        da, db = _day(a["seen"]), _day(b["seen"])
        return da is not None and db is not None and abs(db - da) <= CALL_WINDOW_DAYS
    if a["days"] and b["days"]:
        return b["days"][1] >= a["days"][1]
    # no days on either side: a change with no date, or a date in words that cannot be read (a named release)
    return not (a["days"] or b["days"]) and a["date_raw"].strip().lower() == b["date_raw"].strip().lower()

def same_event(earlier, later):
    """(True, why) only if all four parts are the same; otherwise (False, the first part that differs)."""
    if not same_who(earlier, later):
        return False, "who"
    if not later["kinds"] <= earlier["kinds"] or "unknown" in earlier["kinds"] | later["kinds"]:   # a swap after "added" is new (review)
        return False, "kind"
    if not same_thing(earlier, later):
        return False, "thing"
    if not same_date(earlier, later):
        return False, "date"
    return True, "same"

def decide(candidate, memory):
    """candidate: Tests' fields. memory: list of (label, fields) of what is already posted or held by hand.
    Returns (\"post\", None) or (\"hold\", label of the earlier alert it repeats)."""
    c = event(candidate)
    day = (candidate.get("seen") or "")[:10]
    for label, fields in memory:
        if fields.get("seed") and not (day and (fields.get("seen") or "") < day):
            continue                                      # a seed is history: it holds only what is met after its own day
        ok, _ = same_event(event(fields), c)
        if ok:
            return "hold", label
    return "post", None

# ------------------------------------------------------------------------------------------------------------- the memory
# A record entry -> Tests' fields. New entries carry them ("event"); older ones are read from what they hold.
KEY_STEP = {"M1_pq_added": "pq_added", "A2_action_before_window": "pq_added", "M2_classical_removed": "classical_removed",
            "M2_classical_removed_no_overlap": "swap", "E2_classical_removed_no_overlap": "emergency_revocation",
            "E1_compromise_coded_revocation": "emergency_revocation", "M6_pq_programme_issuer_trusted": "issuer_out_of_test"}
DATE_RULES = ("A1_date_moved_earlier", "M5_first_date_published")
NOT_ALERTS = ("correction", "also_posted_as", "reset", "note")

def fields_from_entry(e):
    """The fields this module compares, for a record entry (or an entry's body before it is appended). None if the
    entry is not an alert."""
    if e.get("type") in NOT_ALERTS:
        return None
    if isinstance(e.get("event"), dict):
        return dict(e["event"], id=e.get("id"))
    f = e.get("facts") or {}
    seen = e.get("published_utc") or ""
    if e.get("rule") == "J_text_judge":
        j = f.get("judge") or {}
        # what was kept with the headline, or the answer of the judge whose words were posted (22 Dec 2026); before that, A
        a = (j.get("kept") if j.get("writer") else None) or j.get(j.get("writer") or "A") or {}
        s = lambda k: a.get(k) if isinstance(a.get(k), str) else ""
        return {"path": "judge", "organisation": e.get("organisation"), "source": e.get("target_id"), "type": (f.get("judge") or {}).get("both") or s("alert"),
                "new_date": s("new_date"), "old_date": s("old_date"), "date_first": s("date_first"), "date_last": s("date_last"), "scope": s("scope"), "scope_words": s("scope_words"), "sentence": s("sentence"),
                "signature_words": s("signature_words"), "signers": s("signers"), "page_url": f.get("page_url") or "", "seen": seen, "id": e.get("id")}
    if e.get("rule") in DATE_RULES and f.get("date_id"):
        return {"path": "plan_date", "organisation": e.get("organisation"), "source": e.get("target_id"), "milestone_id": f.get("date_id"),
                "milestone": f.get("milestone") or "", "whole_organisation_milestone": f.get("date_id") in WHOLE,
                "old_date": f.get("old_raw") or "", "new_date": f.get("new_raw") or "", "seen": seen, "id": e.get("id")}
    if e.get("rule") in KEY_STEP:
        key = f.get("base_id") or ""                         # a signer-list issuer: the same issuer in two watched copies
        return {"path": "key", "organisation": e.get("organisation"), "source": e.get("target_id"), "role": e.get("role") or "",
                "step": KEY_STEP[e["rule"]], "key": key, "seen": seen, "id": e.get("id")}
    return {"path": "other", "organisation": e.get("organisation"), "source": e.get("target_id"), "rule": e.get("rule"), "seen": seen, "id": e.get("id")}

# What was public or held by hand before this code: Tests' request (QC-2026-0003 is in the record itself).
GOVERNMENT_SEEDS = [   # the judge's government repeat list (qc.judge.PUBLISHED), with the systems each date covers.
    # Scope words are Build's reading of the published documents, not checked word for word. A seed only ever holds a later
    # alert when the four parts match, and only one met after the seed's own day; a date the page moves earlier still posts.
    ("White House", "December 31, 2031", "all HVAs and high impact systems", "2026-06-22", "EO 14412: digital signatures"),
    ("White House", "December 31, 2030", "all HVAs and high impact systems", "2026-06-22", "EO 14412: key establishment"),
    ("UK NCSC", "2035", "organisations migration complete", "2025-03-20", "NCSC timelines"),
    ("UK NCSC", "2031", "organisations highest-priority migration", "2025-03-20", "NCSC timelines"),
    ("UK NCSC", "2028", "organisations discovery and assessment", "2025-03-20", "NCSC timelines"),
    ("NSA", "2033", "National Security Systems", "2022-09-07", "CNSA 2.0"),
]
KNOWN_DATES_DAY = "2026-12-03"        # the day Cloudflare and Let's Encrypt announced the four held dates

def seeds(cfg):
    """The memory's starting point, beside the record: dates announced and held by hand (each tracked page's
    known_dates, since 7843676) and the government repeat list."""
    out = []
    for t in (cfg or {}).get("targets", []):
        for did, raw in sorted((t.get("known_dates") or {}).items()):
            out.append(("held since 7843676: %s %s" % (did, raw), {"path": "plan_date", "organisation": t.get("organisation"), "source": t["id"],
                        "milestone_id": did, "milestone": (t.get("milestones") or {}).get(did) or did, "whole_organisation_milestone": did in WHOLE,
                        "old_date": "", "new_date": raw, "seen": KNOWN_DATES_DAY, "seed": True}))
    for org, date, scope, day, why in GOVERNMENT_SEEDS:
        out.append(("government repeat list: %s %s (%s, %s)" % (org, date, why, day), {"path": "judge", "organisation": org, "type": "AHEAD_OF_SCHEDULE",
                    "new_date": date, "old_date": "", "scope": "GOVERNMENT_DEADLINE", "scope_words": scope, "sentence": "", "signers": "", "seen": day, "seed": True}))
    return out

def unsent_ids(entries):
    """Alerts in the record that never reached the channel, by the signed note the posting server made when it gave them up
    (qc.cluster, _note_given_up). They count as posted nowhere."""
    return {e.get("about") for e in entries or [] if e.get("type") == "note" and (e.get("facts") or {}).get("never_sent") is True}

def memory(entries, cfg):
    """(label, fields) of every alert already posted in the record, less any withdrawn by a correction or never sent, plus the seeds."""
    withdrawn = {e.get("corrects") for e in entries if e.get("type") == "correction"}
    withdrawn |= {e.get("about") for e in entries if e.get("type") == "note" and (e.get("facts") or {}).get("withdrawn")}   # quiet-v1 (R8)
    withdrawn |= unsent_ids(entries)
    out = [(e["id"], f) for e in entries if e.get("id") not in withdrawn for f in [fields_from_entry(e)] if f and f.get("path") != "other"]
    return out + seeds(cfg)

def joint(earlier, later):
    """True when two alerts were matched as one statement made together by two organisations (bar line G)."""
    a, b = event(earlier), event(later)
    return a["path"] == b["path"] == "judge" and a["org"] != b["org"] and same_who(a, b) and not (a["scope"] == b["scope"] == "GOVERNMENT_DEADLINE")
