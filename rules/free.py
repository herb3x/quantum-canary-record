"""The freer judges (21 Dec 2026; connected to qc.judge 22 Dec). Each of the two judges reads the page and gives a verdict and,
for an alert, its own headline (judge_prompt_v5.txt). Each then checks the other's headline against the page
(check_prompt_v5.txt). Both read the same rules (channel_rules_v5.txt) and the same facts (judge.facts_block). Code decides
nothing about meaning. It checks only plain facts: the reply is one whole answer, the quote is on the page and new in this
version, the address belongs to the publisher, the page is dated, not old and was read whole, a government date is earlier than those
its body has published, the headline can be sent, names
the publisher first, and the address has not posted this or been held for it already. The judges give each date as its first
and last day; code compares days and never reads the words of a date. Whether another page told the same event is asked of the
judges; qc.onepost stays behind them as a second lock. The bars: docs/bar-free-judges.md, -2.md, -3.md and -4.md. Anything in doubt
is HELD: nothing here can turn a doubt into a post."""
import datetime, json, os, re
from . import onepost, quiet, xpost
from .quiet import norm

HERE = os.path.dirname(os.path.abspath(__file__))
PROMPT = os.path.join(HERE, "judge_prompt_v5.txt")
CHECK = os.path.join(HERE, "check_prompt_v5.txt")
RULES = os.path.join(HERE, "channel_rules_v5.txt")                 # what is news and how a headline is written: one text, in both prompts
VERDICTS = ("POST", "HOLD", "SILENT")
KINDS = ("AHEAD_OF_SCHEDULE", "MIGRATION_MILESTONE", "CALL_TO_MIGRATE_NOW")
REPEATS = ("YES", "NO", "UNSURE", "RESOLVED")                       # RESOLVED: the news this page was held for, now settled
SCOPES = ("WHOLE_ORGANISATION", "SIGNATURES_OR_CERTIFICATES", "GOVERNMENT_DEADLINE")
DAYS = ("date_first", "date_last", "old_first", "old_last")          # YYYY-MM-DD: the new date, and the one it replaces
DATES = ("new_date", "old_date") + DAYS                            # with their words, which are for a person to read
KEPT = DATES + ("brings_forward", "scope", "scope_words")          # what the record keeps with a headline
MAX = 200                                                          # X's own count; with the longest label and the link inside X's 280
QUOTE_MIN = 25
AGE_POST, AGE_HOLD = 3, 30                                         # days (Harvey, 12 and 13 Dec 2026): to here may post, to here is held, older is silent
FIELD_MAX, DATE_MAX, WHY_MAX = 2000, 120, 300                      # no real answer comes near these; they bound every later pattern

# ------------------------------------------------------------------------------------------------- reading a reply
def _line(x):
    """Model text as one line. Half of a character pair cannot be written to a file, so it becomes the mark for a bad character."""
    return re.sub(r"\s+", " ", re.sub("[\ud800-\udfff]", "\ufffd", x)).strip() if isinstance(x, str) else ""

def _json(text):
    """The reply as one JSON object, or None. A code fence is allowed; other text, a second answer or a field given twice is not."""
    try:
        a = json.loads(quiet.unfence((text if isinstance(text, str) else "").strip()), object_pairs_hook=quiet._no_repeats)
    except (ValueError, RecursionError):
        return None
    return a if isinstance(a, dict) else None

# a date field with one of these words, and nothing else, is empty (docs/bar-free-judges-5.md). "unknown" is not one of them
NOTHING = ("none", "none given", "n/a", "na", "n.a", "nil", "null", "empty", "blank", "not given", "not stated", "not applicable",
           "no date", "no earlier date", "-", "--", "\u2013", "\u2014")

def _nothing(x):
    return (x[:-1] if x.endswith(".") else x).strip().lower() in NOTHING

def _kept(a):
    """The KEPT fields of a reply, or None when one is far too long to be an answer."""
    k = {f: _line(a.get(f)) for f in KEPT}
    said = [f for f in DATES if _nothing(k[f])]
    k.update({f: "" for f in said})
    if set(said) & {"old_date", "old_first", "old_last"} and not k["old_date"] and bool(k["old_first"]) != bool(k["old_last"]):
        k["old_date"] = k["old_first"] or k["old_last"]             # half an earlier date: still one without its days, so held
    k["brings_forward"], k["scope"] = k["brings_forward"].upper(), k["scope"] if k["scope"] in SCOPES else ""
    return None if any(len(x) > (DATE_MAX if f in DATES else FIELD_MAX) for f, x in k.items()) else k

def parse(text):
    """-> (answer, None) or (None, why)."""
    a = _json(text)
    if a is None:
        return None, "the reply is not exactly one JSON answer"
    if isinstance(a.get("signers"), list):                          # the names given as a list
        a["signers"] = "; ".join(x for x in a["signers"] if isinstance(x, str))
    kept, a = _kept(a), {k: _line(a.get(k)) for k in ("verdict", "alert", "repeats", "headline", "sentence", "signers", "why")}
    a["verdict"], a["alert"], a["why"] = a["verdict"].upper(), a["alert"].upper(), a["why"][:WHY_MAX]
    a["repeats"] = a["repeats"].upper() if a["repeats"].upper() in REPEATS else ""
    if a["verdict"] not in VERDICTS:
        return None, "the verdict is not POST, HOLD or SILENT"
    if kept is None or any(len(x) > FIELD_MAX for x in a.values()):
        return None, "a field is far too long to be an answer"
    if a["verdict"] == "SILENT":
        a["alert"] = "NONE"
    elif a["verdict"] == "POST" and (a["alert"] not in KINDS or not a["headline"] or not a["sentence"]):
        return None, "an alert without its kind, headline or sentence"
    elif a["alert"] not in KINDS:
        a["alert"] = "NONE"                                        # an unsure judge need not say of what
    return dict(a, **kept), None

def parse_check(text):
    a = _json(text)
    v = _line((a or {}).get("check")).upper()
    if v not in ("OK", "FIX", "NO"):
        return None, "the reply is not exactly one OK, FIX or NO"
    out = {"check": v, "headline": _line(a.get("headline"))[:FIELD_MAX], "why": _line(a.get("why"))[:WHY_MAX]}
    kept, quote = _kept(a), _line(a.get("sentence"))               # what the record should keep with a correction
    if kept is None or len(quote) > FIELD_MAX:
        return None, "a field is far too long to be an answer"
    return dict(out, **{k: x for k, x in dict(kept, sentence=quote).items() if x}), None

def read(rec, parser):
    """A judge's raw record -> (answer, None) or (None, why). A failed reply is never read, even when its text looks good."""
    if not isinstance(rec, dict) or rec.get("err") or rec.get("cut"):
        return None, quiet.failure(rec if isinstance(rec, dict) else None)
    return parser(rec.get("text"))

# ------------------------------------------------------------------------------------------------- the headline
# An allow-list, so that whatever is invisible, turns the text round, or only looks like a Latin letter is out by itself.
_TYPOGRAPHY = set("\u2018\u2019\u201c\u201d\u2010\u2011\u2013\u2014\u2026\u00a7")
_MARKUP = set("<>{}[]\\|`@#$*_~^")
# X and Telegram make a link of any "name.ending"; an ending has two letters or more ("U.S." and "TLS 1.3" have not).
_LINK = re.compile(r"://|[^\s.]\.[^\W\d_]{2}|\d+(?:\.\d+){3}|&#?\w+;")

def headline_faults(h):
    """What makes a line unfit to send, whatever it means. Whether it is TRUE is the other judge's question, never this one's."""
    if not h or len(h) > MAX or xpost.length(h) > MAX:
        return ["the headline is empty or too long for X"]
    if any(not (32 <= ord(c) < 127 or c in _TYPOGRAPHY or c.isalpha() and ord(c) < 0x250) for c in h):
        return ["the headline has a character that is hidden or not plain text"]
    return ["the headline has a link, a tag or markup"] if _LINK.search(h) or _MARKUP & set(h) else []

def names_first(h, page):
    """Is the first watched organisation the headline names the publisher of the page? A line that names none is not."""
    from .judge import SIGNER_NAMES
    me = quiet.family(page.get("publisher"))
    names = dict(SIGNER_NAMES, **{"cisa": "CISA", "cybersecurity and infrastructure security agency": "CISA", norm(page.get("publisher")): me})
    at = [(m.start(), -len(n), quiet.family(org)) for n, org in names.items() if n
          for m in [re.search(r"(?<!\w)%s(?!\w)" % re.escape(n), norm(h))] if m]
    return bool(at) and min(at)[2] == me

def _fiscal(x):
    """"FY28" and "2027/28" written out, so that every year they name is read."""
    x = re.sub(r"\bFY\s?-?['\u2019]?(?:20)?(\d\d)(?!\d)", r"fiscal year 20\1", x or "", flags=re.I)
    return re.sub(r"(?<!\d)20(\d\d)\s?[/\u2010-\u2013-]\s?(\d\d)(?![\d-])",
                  lambda m: "20%s/20%s" % m.groups() if int(m.group(2)) == int(m.group(1)) + 1 else m.group(0), x)

def _years(x):
    """Every number in a text that may be a year, one that the date reader leaves alone (RSA-2048) included."""
    return {int(y) for y in re.findall(r"(?<!\d)(?:19|20|21)\d\d(?!\d)", _fiscal(x))}

def _read_part(page):
    return (page.get("title") or "") + "\n" + (page.get("text") or "")[:quiet.CUT]      # what the judges were shown

def years_unknown(h, page, ctx, a=None):
    """The years in a headline that are not on the page, in a date held for this publisher or in one of its alerts: a number a
    judge made up. a: the answer it goes with. When its quoted sentence names no year, the years of its days are known too."""
    f = quiet.family(page.get("publisher"))
    known = _years(_read_part(page)) | {int(y) for y in ((ctx.get("gov_held") or {}).get(f) or {})}
    for x in [(ctx.get("company") or {}).get(f) or {}] + ((ctx.get("hand_other") or {}).get(f) or []) + own_alerts(page, ctx):
        known |= _years(" ".join(str(x.get(k) or "") for k in ("raw", "new_date", "date_first", "date_last", "headline")))
    if a and not quiet.years(_fiscal(a["sentence"])):
        known |= {int(d[:4]) for f in ("date", "old") for d in onepost.given(a, f) or ()}
    return sorted(_years(h) - known)

def date_faults(a, page, h=""):
    """What is wrong with the days of an answer that gives a deadline, or with the year its headline h names. Days are only
    compared: what the words of a date mean is the judges' work."""
    # an earlier date in words alone, or a YES without one: the answer is half given, and a delay could pass as a new deadline
    half = ["the answer names an earlier date (%s) or brings one forward, without its first and last day" % (a.get("old_date") or "none")] \
        if (a.get("old_date") or a.get("brings_forward") == "YES") and not onepost.given(a, "old") else []
    if a["alert"] != "AHEAD_OF_SCHEDULE":
        return half
    new, day = onepost.given(a), quiet.page_day(page.get("date"))
    if not new:
        return ["a deadline without a usable first and last day"]
    bad = half + (["the date (%s) was over before the page's own" % onepost.say(a)] if day and new[1] < day.isoformat() else [])
    if (a["old_first"] or a["old_last"]) and label(a) != "AHEAD OF SCHEDULE":
        bad.append("the answer gives an earlier date (%s) that the new one (%s) does not bring forward" % (onepost.say(a, "old"), onepost.say(a)))
    named = quiet.years(_fiscal(h))
    if named and not named & {int(new[1][:4]), (datetime.date.fromisoformat(new[1]) + datetime.timedelta(days=1)).year}:
        bad.append("the headline does not name the year of its date (%s)" % onepost.say(a))
    return bad

def dates_apart(kind, x, y):
    """Do two answers to the same news give dates that differ? A deadline is its last day; for other news they need only touch."""
    x, y = onepost.given(x), onepost.given(y)
    return bool(x and y) and (x[1] != y[1] if kind == "AHEAD_OF_SCHEDULE" else x[1] < y[0] or y[1] < x[0])

def headline_unfit(h, a, page, ctx):
    """Every reason not to send this line, a: the answer that would be kept with it."""
    return headline_faults(h) or ["the year %d is not on the page" % y for y in years_unknown(h, page, ctx, a)] + date_faults(a, page, h) \
        + ([] if names_first(h, page) else ["the headline does not name %s first" % page.get("publisher")])

def keep(h, a, whole):
    """What the record keeps with headline h, from answer a. whole: did both judges say it covers the whole organisation?
    Otherwise the record does not say so (an empty scope: not known), and no company-wide date is ever read from it."""
    return dict(a, headline=h, scope="" if a["scope"] == "WHOLE_ORGANISATION" and not whole else a["scope"])

# ------------------------------------------------------------------------------------------------- the page
def facts(a, page):
    """Reasons to hold that need no judgement: the quote the alert rests on must really be on the page."""
    s = norm(a["sentence"])
    if len(s) < QUOTE_MIN:
        return ["the quoted sentence is under %d characters, so it proves nothing" % QUOTE_MIN]
    if s not in norm(_read_part(page)):
        return ["the quoted sentence is not on the page"]
    if page.get("earlier_texts") and not quiet.is_new(a["sentence"], page["earlier_texts"]):
        return ["the quoted sentence was already in an earlier version of this page"]
    return []

def age(page):
    """Days from the page's own date to the day its address was first stored; None when it has no date."""
    day, first = quiet.page_day(page.get("date")), quiet._day(page.get("first_arrived") or page.get("arrived") or "")
    return (first - day).days if day and first else None

def page_facts(page):
    """Reasons to hold that need no judgement: the judges were not shown everything, the page is old or waited, or the
    address is not the publisher's. (Whether it is a repeat or a delay is a judgement: the judges see every date.)"""
    url = page.get("url") or ""
    hold = [w for k, w in (("earlier_missing", "an earlier version of this address could not be read"),
                           ("r1_unknown", "what is new on this page could not be worked out"),
                           ("facts_cut", "the facts shown to the judges were cut"),
                           ("old_format", "the page was queued by an older version of the program")) if page.get(k)]
    if (page.get("queued_hours") or 0) > 24:
        hold.append("the page waited %.0f hours in the queue" % page["queued_hours"])
    if page.get("cite_unclear"):
        hold.append("who published this document cannot be told: %s" % page["cite_unclear"])
    day, came = quiet.page_day(page.get("date")), quiet._day(page.get("arrived") or "")
    if day is None:
        hold.append("the page has no publication date of its own")
    if len(page.get("text") or "") > quiet.CUT:                    # what was not read may take the news back
        hold.append("the page is longer than {:,} characters and only that much was read".format(quiet.CUT))
    if not url.lower().startswith("https://"):
        hold.append("the page's address is not an https:// address")
    if (age(page) or 0) > AGE_POST:                                # first seen late (over AGE_HOLD days: silent, in _decide)
        hold.append("the page was %d days old when it was first seen" % age(page))
    if day and came and day > came:
        hold.append("the page is dated (%s) after the day it arrived" % day.isoformat())
    owner = quiet.owner_of(url)
    if (owner is None or quiet.family(owner) != quiet.family(page.get("publisher"))) and not quiet._cited_on(page):
        hold.append("the page's address is not known to belong to %s" % page.get("publisher"))
    return hold

def not_earlier(page, news, ctx):
    """A US or UK body's deadline that ends in the same year as one the body has already published, or later (Harvey, 18 Dec 2026)."""
    out = (ctx.get("gov_held") or {}).get(quiet.family(page.get("publisher"))) or {}
    first = min((int(y) for y in out), default=9999)
    late = [onepost.say(a) for a in news.values() if a["alert"] == "AHEAD_OF_SCHEDULE" and onepost.given(a) and int(onepost.given(a)[1][:4]) >= first]
    return ["%s has already published %d, and this date (%s) is not in an earlier year" % (page.get("publisher"), first, late[0])] if late else []

def own_alerts(page, ctx):
    """This publisher's alerts that the facts list: waiting to be sent, or posted and still standing."""
    me = quiet.family(page.get("publisher"))
    return [x for x in (ctx.get("waiting") or []) + (ctx.get("standing") or []) if quiet.family(x.get("organisation") or me) == me]

def repeats(page, news, ctx):
    """Reasons to hold from the judges' own answers to: does this repeat an alert, or what this page was held for? One YES is
    enough. An alert of this publisher needs an answer from both. An earlier hold of this address needs a NO or a RESOLVED from
    both, and two RESOLVED when the kind and the last day are the same. A date that ends before the earlier one begins needs none.
    RESOLVED is about a hold only: it is no answer when this address was never held, nor to news this address posted."""
    events = ctx.get("address_events") or []                       # from the record (no outcome) and from this program's memory
    unanswered = ("",) if any(e.get("outcome") == "hold" for e in events) else ("", "RESOLVED")
    who = lambda *said: " and ".join(m for m, a in news.items() if a["repeats"] in said)
    if who("YES"):
        return ["judge %s says it repeats an alert already posted or waiting, or what this page was held for" % who("YES")]
    def earlier(x):
        was, now = onepost.days(x, quiet.rng), [onepost.given(a) for a in news.values()]
        return bool(was) and all(d and d[1] < was[0] for d in now)
    for x in own_alerts(page, ctx) if who(*unanswered) else []:
        if not earlier(x):
            return ["judge %s did not say whether it repeats the alert %s (%s)" % (who(*unanswered), x.get("id") or "waiting to be sent", x.get("headline"))]
    for e in events:
        kind, was = onepost.JUDGE_KIND.get(e.get("type")), onepost.days(e, quiet.rng)
        held, same = e.get("outcome") == "hold", kind in [onepost.JUDGE_KIND.get(a["alert"]) for a in news.values()]
        if e.get("outcome") == "silent" or not (same or held):
            continue
        told = "this address already %s the same kind of news with the same date (%s)" % (
            "was held, on %s, for" % (e.get("seen") or "an earlier day") if held else "gave, while the judge was private," if e.get("private") else "posted",
            onepost.say(e))
        if (same or not kind) and was and was[1] in [(onepost.given(a) or ("", ""))[1] for a in news.values()]:
            if not held:
                return [told]
            if any(a["repeats"] != "RESOLVED" for a in news.values()):
                return [told + ", and not both judges say that what stopped it is now settled"]
        unsaid = who("", "UNSURE" if held else "RESOLVED")
        if unsaid and not earlier(e):
            return [told.replace(" the same kind of news with the same date", " news") + ", and judge %s did not say that this is different" % unsaid]
    return []

def posted_before(page, news, kind, ctx):
    """Reasons to hold from an alert of this address that was withdrawn, or from what was seen while the judge was private."""
    from .pagestore import norm_url
    hold = []
    if norm_url(page.get("url") or "") in (ctx.get("withdrawn_urls") or []):
        hold.append("an alert posted from this address was withdrawn")
    seen = quiet.seen_privately(ctx, page, {"type": kind, "checks": {m: {"answer": a} for m, a in news.items()}})
    if seen:
        hold.append("it repeats something seen while the judge was private, on %s (%s)" % (seen.get("day"), seen.get("url")))
    return hold

def remembered(page, d, day):
    """What this decision leaves in the memory of the page's address: for a post or a hold, the kind, the date and the day, from
    every judge that wanted an alert, with the headline it proposed; for a hold, why. A failed call is not a judgement and leaves nothing."""
    if d["outcome"] not in ("post", "hold") or d.get("failure") or d.get("check_failed"):
        return []
    news = {m: c["answer"] for m, c in d["checks"].items() if c["answer"] and c["answer"]["verdict"] != "SILENT"}
    if d["answer"]:
        news[d["writer"]] = d["answer"]                            # with the date that went out
    known = [a for a in news.values() if a["alert"] in KINDS]
    return [dict(quiet._fields(page, a), type=a["alert"] if a["alert"] in KINDS else "", seen=day, outcome=d["outcome"], page_url=page.get("url"),
                 headline=a["headline"], **({"why": _line("; ".join(d["reasons"]))[:WHY_MAX]} if d["outcome"] == "hold" else {}))
            for a in known or news.values()]

# ------------------------------------------------------------------------------------------------- the decision
LABEL = {"MIGRATION_MILESTONE": "MIGRATION MILESTONE", "CALL_TO_MIGRATE_NOW": "CALL TO MOVE TO POST-QUANTUM NOW"}

def label(a, *_):
    """The label of a headline, from the answer kept with it and nothing else."""
    new, old = onepost.given(a), onepost.given(a, "old")
    return LABEL.get(a["alert"]) or ("AHEAD OF SCHEDULE" if new and old and a.get("brings_forward") == "YES" and new[1] < old[1] else "NEW DEADLINE")

def decide(page, rec_a, rec_b, ctx, ask):
    """The decision for one page. rec_a, rec_b: the judges' raw replies {text} or {err}. ask(m, kind, headline) -> the raw
    reply of judge m to the check of that headline, called only for an alert that could post. -> a dict: outcome (post,
    hold, silent), reasons, type, label, headline (None when nothing may be sent, not even by hand), answer (what the record
    keeps with the headline: its writer's), writer, checks. What the record would keep is put in page["proposed"], for the
    judge who checks it. A fault is a hold."""
    out = {"outcome": "silent", "reasons": [], "label": None, "headline": None, "answer": None, "writer": None, "type": None, "checks": {}}
    try:
        _decide(out, page, rec_a, rec_b, ctx, ask)
    except Exception as e:
        out.update(outcome="hold", failure=True, failure_kind="the program's checks failed (%s)" % type(e).__name__, label=None, headline=None)
        out["reasons"] = [out["failure_kind"]] + out["reasons"]
    return out

def _decide(out, page, rec_a, rec_b, ctx, ask):
    ans = {}
    for m, r in (("A", rec_a), ("B", rec_b)):
        ans[m], why = read(r, parse)
        out["checks"][m] = {"answer": ans[m], "status": "failed" if why else "none" if ans[m]["verdict"] == "SILENT" else "news", "hold": [why] if why else []}
        if why:
            out["reasons"].append("judge %s failed: %s" % (m, why))
    if (age(page) or 0) > AGE_HOLD:                                # silent whatever the judges said: old_page, so nobody is told either
        out.update(old_page=True, reasons=["the page was %d days old when it was first seen: over %d is silent" % (age(page), AGE_HOLD)] + out["reasons"])
        return
    if out["reasons"]:
        kind = re.sub(r"[0-9a-fA-F-]{8,}|\d{5,}", "#", "; ".join(out["reasons"]))      # ids masked: one outage is one kind
        out.update(outcome="hold", failure=True, failure_kind=kind[:300])
        return
    said = {m: ans[m]["verdict"] for m in "AB"}
    say = ["judge %s: %s, %s" % (m, said[m], ans[m]["why"]) for m in "AB"]
    if "POST" not in said.values() and "SILENT" in said.values():
        out["reasons"] = say                                       # both silent, or one unsure and one silent
        return
    news = {m: ans[m] for m in "AB" if said[m] != "SILENT"}
    kinds = {a["alert"] for a in news.values()} - {"NONE"}         # an unsure judge may leave the kind out
    if len(kinds) == 1:
        out["type"] = next(iter(kinds))
    whole = all(a["scope"] == "WHOLE_ORGANISATION" for a in ans.values())
    hold = page_facts(page) + not_earlier(page, news, ctx) + posted_before(page, news, out["type"], ctx) + repeats(page, news, ctx)
    unfit = {}
    for m, a in news.items():                                      # what an unsure judge left empty is not checked
        bad = headline_unfit(a["headline"], a, page, ctx) if a["headline"] else []
        out["checks"][m]["hold"] = (facts(a, page) if a["sentence"] else []) + bad
        unfit[m] = bool(bad)
        hold += ["%s (judge %s)" % (x, m) for x in out["checks"][m]["hold"]]
    if len(kinds) > 1:
        hold.append("the judges see different kinds of news")
    elif len(news) == 2 and dates_apart(out["type"], *news.values()):
        hold.append("the judges give different dates (%s; %s)" % tuple(onepost.say(a) for a in news.values()))
    if set(said.values()) != {"POST"}:                             # one judge's doubt is enough: only two yeses post
        hold.insert(0, "the judges do not agree that it is news" if len(news) < 2 else "not both judges would post it")
    other = {"A": "B", "B": "A"}
    def propose(m, kept):                                          # the line as it would go out, m: who wrote its words
        page["proposed"] = kept
        out.update(writer=m, answer=kept, headline=kept["headline"], label=label(kept))
    # the line a typed yes could still send: the first that is fit, of a judge who would post before one who is unsure
    written = [m for m in sorted(news, key=lambda m: (unfit[m], said[m] != "POST")) if news[m]["headline"] and news[m]["alert"] in KINDS]
    if written:
        propose(written[0], keep(news[written[0]]["headline"], news[written[0]], whole))
        if unfit[written[0]]:
            out["headline"] = None
    if hold:
        out.update(outcome="hold", reasons=hold + say)
        return
    page["own"] = {m: a["headline"] for m, a in ans.items()}       # shown to each judge when it checks the other's (fill_check)
    first = {k: out[k] for k in ("writer", "answer", "headline", "label")}
    tried = _agree(out, ans, page, ctx, ask, propose, other, whole)
    if tried is None:
        out.update(outcome="post", reasons=["both judges stand behind it"] + say)
    else:
        out.update(first, outcome="hold", reasons=["no headline both judges stand behind"] + tried + say)

def _agree(out, ans, page, ctx, ask, propose, other, whole):
    """The words: a headline one judge wrote and the other could not fault, or its correction, passed by the judge who did not
    write it. None when `out` now holds an agreed line, else what was tried. Only a second FIX goes on to the next headline:
    a NO, a failed check or a correction that is unfit ends it."""
    tried = []
    for m in "AB":
        writer, kept = m, keep(ans[m]["headline"], ans[m], whole)
        for _ in range(2):
            by, h = other[writer], kept["headline"]
            propose(writer, kept)
            try:
                rec = ask(by, out["label"], h)
            except Exception as e:
                rec = {"err": type(e).__name__}
            c, why = read(rec, parse_check)
            if c is None:
                out["check_failed"] = True
                return tried + ['"%s": judge %s could not check it (%s)' % (h, by, why)]
            if c["check"] == "OK":
                return None
            tried.append('"%s": judge %s says %s, %s' % (h, by, c["check"], c["why"]))
            if c["check"] == "NO":
                return tried
            # the correction, with the dates and scope its writer gives for it: what is not given is not known. Its proof is the
            # sentence given with it, or else that of the line it corrects: never what its writer quoted for its own headline
            fix = dict(ans[by], **{k: c.get(k, "") for k in KEPT}, sentence=c.get("sentence") or kept["sentence"])
            if norm(c["headline"]) == norm(h) and all(fix[k] == kept[k] for k in DAYS) and not any(c.get(k) and c[k] != kept[k] for k in ("scope", "scope_words")):
                bad = ["the correction changes nothing"]
            else:
                bad = facts(fix, page) + headline_unfit(c["headline"], fix, page, ctx)
                if any(dates_apart(out["type"], fix, a) for a in ans.values()):
                    bad.append("it gives another date (%s)" % onepost.say(fix))
            if bad:
                return tried + ["judge %s's correction cannot be used: %s" % (by, "; ".join(bad))]
            writer, kept = by, keep(c["headline"], fix, whole)
    return tried

# ------------------------------------------------------------------------------------------------- the check prompt, the message
def fill_check(page, fetched, ctx, kind, headline, new=None, by=None):
    """The check prompt: the same page, rules and facts, the proposed alert, what the record will keep with it, and the headline
    that the checking judge (by) wrote itself (cleaned like the page: it is model text)."""
    from . import judge as J
    return J.fill_prompt(J.check_template(), page, fetched, new=new, ctx=ctx, alert=(kind, headline, (page.get("own") or {}).get(by)))

def kept_line(page, headline):
    """The dates and scope the record will keep with this headline, as the checking judge reads them; "" when there is none."""
    k = page.get("proposed") or {}
    if k.get("headline") != headline:
        return ""
    from .judge import _fact
    return "The record will keep: new date %s; earlier date %s; brings it forward: %s; covers %s%s.\n" % (
        _fact(onepost.say(k)), _fact(onepost.say(k, "old")), _fact(k["brings_forward"], 20) or "not said", k["scope"] or "not known",
        ' ("%s")' % _fact(k["scope_words"]) if k["scope_words"] else "")

def describe(d, page):
    """What a private message says of the page and of each judge's answer. The judges' reasons are in d["reasons"]."""
    lines = ["Page: %s" % page.get("url"), "Publisher: %s; title: %s" % (page.get("publisher"), (page.get("title") or "")[:160])]
    for m in "AB":
        a = (d["checks"].get(m) or {}).get("answer")
        if a is None:
            lines.append("Judge %s: no usable answer" % m)
        elif a["verdict"] == "SILENT":
            lines.append("Judge %s: SILENT" % m)
        elif not a["headline"]:
            lines.append("Judge %s: %s, no headline written" % (m, a["verdict"]))
        else:
            lines.append('Judge %s: %s, %s; headline "%s"; quote "%s"; date %s, earlier %s; covers %s "%s"' % (
                m, a["verdict"], a["alert"], a["headline"][:200], a["sentence"][:400], onepost.say(a), onepost.say(a, "old"), a["scope"] or "-", a["scope_words"][:120]))
    return "\n".join(lines)
