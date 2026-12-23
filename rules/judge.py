"""The model judge. It reads each new or changed page the page store keeps, asks two AI models (A Sonnet 5.6 and B
gpt-6.3-astra, both at effort "high") for a verdict and a headline, has each check the other's headline (qc.free,
instructions 5, docs/bar-free-judges.md, -2.md and -3.md), and writes the answers, the checks, the decision and the cost to a private log.
In private mode it sends Harvey the alert it WOULD have posted, as a private Telegram message marked as such.

22 Dec 2026: qc.free decides in place of qc.quiet's meaning rules (quiet-v1, below, is the design before it; its state,
context and saved files are still used). When Sonnet 5.6 refuses, the same prompt is asked once of Sonnet 5.5. Every call's
worst case is on disk before the call is made, and becomes its real cost when the call ends.

Round 3 (owner, 13 Dec 2026): TWO models only. The Opus shadow reader is switched off: it is not called, no cost is
reserved for it, and `status` says so. Its code path is kept behind one constant, SHADOW_READER (False); the settings key
"shadow_until" that the install used to write is no longer read and the install removes it.

It cannot post. It is given one function to send a message, and that function sends only to the owner's private chat.
It never writes the record, the evidence or the observation log (those are what the publisher makes public).

Safety (each has a test that fails without it, tests/test_judge_live.py): an error, a timeout, a refused or cut-off answer,
or the two models disagreeing means nothing is sent and a private line is logged; a monthly spending stop; only the
server that is posting calls the models; a page judged by one server is not paid for again by another; the keys are read
from files readable only by the program and never printed or logged.

quiet-v1 (13 Dec 2026, until 22 Dec): the live decision was qc.quiet.decide (rules R1 to R8 as amended by the owner), run in a
separate process with a time limit, with judge instructions 3.3 to 4.4. The safety rules above stay: an error, a timeout, a refused,
cut-off or doubled answer never posts; it is now HELD, which means a private message to the owner with the page and the
failure (R8, at most one message per kind of failure every six hours, the rest listed), instead of a log line alone.
`decide`, `check` and `would_post` below are kept unchanged for the patch-test comparison only; the live path does not use them.
Round 3: instructions 4.0 add a block of facts built by code from the channel's own state (`facts_block`) and four fixed
questions (timing, actor, status, covered) that qc.quiet maps to an outcome.

Reading rules and checks are those of the patch test (tools/judge_v3_2/qc_judge32.py), copied here unchanged:
the answer is the last JSON object with "alert"; the quoted sentence and scope words must be on the page; joint calls need
two watched signers; a date alert needs both models' dates to agree; the dated repeat list, which does not silence a page
that itself moves a deadline earlier.

  python -m qc.judge keycheck <node.json>             are the two keys accepted? (a free request to each service)
  python -m qc.judge status <node.json>
  python -m qc.judge accept <node.json> <pages.json> <out.json> [--yes]    acceptance run on given pages (costs money)"""
import os, re, sys, json, time, hashlib, threading, datetime, urllib.request, urllib.error, email.utils
from concurrent.futures import ThreadPoolExecutor
from . import fill
from . import free
from . import onepost
from . import score_table_v2
from .alert import clip

HERE = os.path.dirname(os.path.abspath(__file__))
# quiet-v1 (13 Dec 2026): instructions 3.3 = 3.2 plus ruling 3 (a customer option is not the organisation's own date) and,
# for an edited page, the list of its new sentences (R1). 3.2 is kept unchanged beside it.
# Round 3 (13 Dec 2026): instructions 4.0 = the facts block built by code and the four reading questions (JUDGE-V4-DESIGN).
# 3.3 and 3.2 are kept unchanged beside it.
# Round 4 (13 Dec 2026): instructions 4.1 = 4.0 with the dry run's and the review's wording fixes (SOFT, OWN and
# CUSTOMER_OPTION, joint statements, finals of drafts, progress reports, the allowed values). 4.0 is kept beside it.
# Round 24 (21 Dec 2026): instructions 4.4 = 4.3 plus three questions for the headline (part, conditions, noun). 4.3 is kept.
# 22 Dec 2026: instructions 5, the freer judges (qc.free): the verdict and the check of the other's headline, and the channel's
# rules, which both include word for word. 4.4 is kept.
PROMPT_FILE, PROMPT_SHA = free.PROMPT, "10504804a5182473"
CHECK_FILE, CHECK_SHA = free.CHECK, "55c9d81aefc7ab91"
RULES_FILE, RULES_SHA = free.RULES, "c746fe779f12f2fc"
PROMPT_FILE_V4_4, PROMPT_SHA_V4_4 = os.path.join(HERE, "judge_prompt_v4_4.txt"), "c2af71624866393f"        # round 24
PROMPT_FILE_V4_3, PROMPT_SHA_V4_3 = os.path.join(HERE, "judge_prompt_v4_3.txt"), "94c9ec8ae3506cf6"        # round 10
PROMPT_FILE_V4_2, PROMPT_SHA_V4_2 = os.path.join(HERE, "judge_prompt_v4_2.txt"), "9c266181442969e9"
PROMPT_FILE_V4_1, PROMPT_SHA_V4_1 = os.path.join(HERE, "judge_prompt_v4_1.txt"), "3f8fadcddca052f4"
PROMPT_FILE_V4_0, PROMPT_SHA_V4_0 = os.path.join(HERE, "judge_prompt_v4_0.txt"), "38c5ddbd6b8a3d4c"
PROMPT_FILE_V3_3, PROMPT_SHA_V3_3 = os.path.join(HERE, "judge_prompt_v3_3.txt"), "3cd766d616a79816"
PROMPT_FILE_V3_2, PROMPT_SHA_V3_2 = os.path.join(HERE, "judge_prompt_v3_2.txt"), "d09ff405a28a5f48"
SCORE_SHA = "49afb4eecdbd363f"
TYPES = ("AHEAD_OF_SCHEDULE", "MIGRATION_MILESTONE", "CALL_TO_MIGRATE_NOW")
WATCHED = ("Google, Microsoft, Cloudflare, OpenAI, Anthropic, Let's Encrypt, CA/Browser Forum, CCADB, NSA, NIST, "
           "Department of War (formerly Department of Defense), GSA, White House (including OMB), UK NCSC, Bitcoin")
CUT = 60000
MAX_OUT = 16000
# stand_in: asked once, with the same prompt, when the model refuses (22 Dec 2026). Astra has none: its refusal holds the page.
MODELS = {"A": {"model": "claude-sonnet-5-6", "api": "anthropic", "effort": "high", "stand_in": "claude-sonnet-5-5"},
          "B": {"model": "gpt-6.3-astra", "api": "openai", "effort": "high"},
          "O": {"model": "claude-opus-5-5", "api": "anthropic", "effort": "medium", "shadow": True}}
# The one place the Opus shadow reader is switched (owner, 13 Dec 2026: two models only). False: never called, nothing
# reserved for it, not asked in an acceptance run, not checked by keycheck. Removing it is deleting "O" above and this line.
SHADOW_READER = False
ACTIVE = ("A", "B", "O") if SHADOW_READER else ("A", "B")
# US$ per million tokens, input and output, read on the providers' own pages on 4 Dec 2026. Sonnet 5.6 and Astra 6.3 read 22 Dec 2026
# (5.5 and 6.2 are kept to price saved answers). judge.json may override.
PRICES = {"claude-sonnet-5-6": [2.0, 10.0], "gpt-6.3-astra": [8.0, 40.0], "claude-opus-5-5": [4.0, 20.0],
          "claude-sonnet-5-5": [2.0, 10.0], "gpt-6.2-astra": [8.0, 40.0]}
API = {"anthropic": "https://api.anthropic.com/v1/messages", "openai": "https://api.openai.com/v1/responses"}
CHECK = {"anthropic": "https://api.anthropic.com/v1/models?limit=1000", "openai": "https://api.openai.com/v1/models"}
PUBLISHER = {"The White House": "White House", "US Office of Management and Budget": "White House", "Google Cloud": "Google",
             "Google Chrome": "Google", "cisa.gov": "CISA"}
GOV = {"NSA", "NIST", "White House", "Department of War", "GSA", "UK NCSC", "CISA"}
# Government dates already published, with the day each was first published (pack v3, unchanged). The two 2022 days are
# from memory, not checked.
PUBLISHED = {"NIST": {2030: "2024-11-12", 2035: "2024-11-12"},
             "UK NCSC": {2028: "2025-03-20", 2031: "2025-03-20", 2035: "2025-03-20"},
             "White House": {2030: "2026-06-22", 2031: "2026-06-22", 2035: "2022-05-04"},
             "NSA": {y: "2022-09-07" for y in range(2025, 2034)},
             "Department of War": {2030: "2026-06-23", 2031: "2026-06-23"}}
# Round 4 (B4): what each published government deadline covers, as the facts block shows it to the judges (Build's reading
# of the published documents; the same sources as onepost.GOVERNMENT_SEEDS).
PUBLISHED_COVERS = {
    "NIST": {2030: ["RSA and elliptic-curve algorithms in federal use deprecated (NIST IR 8547)"],
             2035: ["RSA and elliptic-curve algorithms in federal use disallowed (NIST IR 8547)"]},
    "UK NCSC": {2028: ["all organisations: discovery and migration plan"], 2031: ["all organisations: highest-priority migration"],
                2035: ["all organisations: complete migration"]},
    "White House": {2030: ["federal high value assets and high impact systems: key establishment (Executive Order 14412)"],
                    2031: ["federal high value assets and high impact systems: digital signatures (Executive Order 14412)"],
                    2035: ["US federal systems: mitigating quantum risk (National Security Memorandum 10)"]},
    "NSA": {y: ["National Security Systems (CNSA 2.0 schedule, by system type)"] for y in range(2025, 2034)},
    "Department of War": {2030: ["the Department's high-impact systems"], 2031: ["the entire force (all Department systems)"]}}
ALIASES = {"google": "Google", "microsoft": "Microsoft", "cloudflare": "Cloudflare", "openai": "OpenAI", "anthropic": "Anthropic",
           "let's encrypt": "Let's Encrypt", "isrg": "Let's Encrypt", "ca/browser forum": "CA/Browser Forum", "ccadb": "CCADB",
           "nsa": "NSA", "national security agency": "NSA", "nist": "NIST", "department of war": "Department of War",
           "department of defense": "Department of War", "gsa": "GSA", "general services administration": "GSA",
           "white house": "White House", "omb": "White House", "office of management and budget": "White House",
           "ncsc": "UK NCSC", "uk ncsc": "UK NCSC", "bitcoin": "Bitcoin"}
# Round 10 (B15): the full official names of the watched organisations and government bodies, and the organisation names
# the configuration uses. Read for signers only (never for the thing a sentence names), and only as whole words.
FULL_NAMES = {"national cyber security centre": "UK NCSC", "the national cyber security centre": "UK NCSC",
              "uk national cyber security centre": "UK NCSC", "national institute of standards and technology": "NIST",
              "u.s. national institute of standards and technology": "NIST", "us national institute of standards and technology": "NIST",
              "dod": "Department of War", "dow": "Department of War", "u.s. department of defense": "Department of War",
              "us department of defense": "Department of War", "u.s. department of war": "Department of War",
              "us department of war": "Department of War", "the department of war": "Department of War",
              "the department of defense": "Department of War", "the white house": "White House",
              "the national security agency": "NSA", "u.s. national security agency": "NSA",
              "internet security research group": "Let's Encrypt", "google chrome": "Google", "google cloud": "Google",
              "microsoft corporation": "Microsoft", "cloudflare, inc.": "Cloudflare", "anthropic pbc": "Anthropic",
              "u.s. general services administration": "GSA", "office of the national cyber director": "White House"}
SIGNER_NAMES = dict(ALIASES, **FULL_NAMES)

def name_on(n, hay):
    """Round 10 (B15): the name n, normalised, is in the normalised text hay as whole words."""
    n = norm(n)
    return bool(n) and re.search(r"(?<![\w])" + re.escape(n) + r"(?![\w])", hay) is not None

from .pagestore import QV      # round 4 (M2): the queue and outbox format; a line or file without it was written by older code
EXPIRE = 24 * 3600            # a queued page older than this when a server takes over posting is logged, not judged
SAME_URL_WINDOW = 3600        # a page another server judged up to an hour before this server stored it counts as judged

def sha16(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]

def _approved(path, sha):
    raw = open(path, "rb").read()                        # the text checked is the text used
    if hashlib.sha256(raw).hexdigest()[:16] != sha:
        raise RuntimeError("judge instructions fingerprint does not match %s" % sha)
    return raw.decode("utf-8")

def check_template():
    return _approved(CHECK_FILE, CHECK_SHA)

def rules_text():
    """The channel's rules, as both prompts include them."""
    return _approved(RULES_FILE, RULES_SHA)

def template():
    """The verdict instructions. Raises, so the judge does not start, if they, the check's, the rules or the score table were changed."""
    check_template()
    rules_text()
    if sha16(score_table_v2.__file__) != SCORE_SHA:
        raise RuntimeError("score table fingerprint does not match %s" % SCORE_SHA)
    return _approved(PROMPT_FILE, PROMPT_SHA)

def template_v4():
    """Instructions 4.4, for the tools that ask or price the questions qc.quiet decides on (tools/judge_v4_*.py, judge_feed.py)."""
    return _approved(PROMPT_FILE_V4_4, PROMPT_SHA_V4_4)

# ---------------------------------------------------------------------------------------------------- the patch test's rules
def fill_prompt(tpl, page, fetched, new=None, ctx=None, alert=None):
    """One pass over the template, so text inside a page can never be taken for a placeholder.
    new: for a page judged before, its sentences that are new in this version (R1); listed among the facts.
    ctx: the state the rules read (qc.quiet.context), for instructions 4.0's facts block (`facts_block`).
    alert: (kind, headline, the checking judge's own headline), for the check of a headline: model text, so cleaned like a fact.
    A template with a place for the channel's rules (instructions 5) gets them, and the fuller facts."""
    # Page text can never close the page section (any spacing or case of the tag, F-43) or forge the [NEW] or [REMOVED] marker
    # (any spacing, case or bracket form, S9): both are neutralised in the title and the text.
    listed, body, full = "", clean(page["text"][:CUT]), "{RULES}" in tpl
    if new:
        # Only a fixed line goes among the facts; the new sentences are marked inside the page text, which stays untrusted.
        # S13: the places are found in the page text as stored (so a page's own "[ new ]" cannot hide a new sentence), with
        # a mark the page cannot contain (control characters are taken out first); the page's own markers are then
        # neutralised and the code's marks become [NEW].
        listed = ("- This page was judged before. The sentences new in this version are marked [NEW] in the page text below "
                  "(the marker is not part of the sentence).\n") if not full else (
                  "- An earlier version of this page was read before. The sentences new in this version are marked [NEW] in the page text "
                  "below (the marker is not part of the sentence). Only marked text can be news.\n")
        raw = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", page["text"][:CUT])
        marked = mark_all_new(raw, new, mark="\x00")
        body = clean(marked).replace("\x00 ", "[NEW] ")
        if full and "\x00" not in marked:                   # never a promise of marks that are not there: held, whatever they say
            listed, page["r1_unknown"] = "", True
    if full and page.get("removed"):                        # a draft may have become final by losing the words that said so
        listed += ("- The lines marked [REMOVED] at the end of the page text are sentences of the version read before that are not in this "
                   "one: taken out, or reworded. If they said until now that something was a draft or a test, that it became final can be news too.\n")
        body += "\n" + "".join("\n[REMOVED] " + clean(x[:300]) for x in page["removed"][:10])
    v = {"PUBLISHER": page["publisher"], "GOV": page["gov"], "WATCHED": WATCHED, "FETCHED": fetched,
         "TITLE": clean(page["title"]), "BODY": body, "NEW": listed}
    if "{FACTS}" in tpl:
        info = {}
        v["FACTS"] = facts_block(page, fetched, ctx or {}, listed, info=info, full=full)
        if info.get("cut"):
            page["facts_cut"] = True                     # round 16: a page whose facts block was cut is HELD
    if alert is not None:
        v.update(KIND=_fact(alert[0]), HEADLINE=_fact(alert[1], 400), KEPT=free.kept_line(page, alert[1])
                 + ("Your own headline for this page was: %s\n" % _fact(alert[2], 400) if alert[2] else ""))
    if full:
        v["RULES"] = rules_text()
    return re.sub(r"\{([A-Z]+)\}", lambda m: v.get(m.group(1), m.group(0)), tpl)

# Instructions 4.0: the facts block. Built by code only, from the configuration and the channel's own state (the signed
# record, the dates held, the government dates published), never from the page being judged. Every value is cleaned
# (one line, no page tag, no [NEW]-like marker, no braces) and capped; the whole block is at most FACTS_MAX characters:
# the oldest standing alerts are dropped first, then the block is cut at a line.
# Instructions 5 (full): every standing and waiting alert, the recent ones of other publishers, the dates of the same country's
# other bodies, the page's earlier holds, and what could not be read or was not shown. Nothing is dropped without `cut`.
FACTS_MAX = 3000
FACTS_MAX_FULL = 12000
RECENT_DAYS = 30                                          # how far back the alerts of other publishers are shown
FACT_ITEM_MAX = 220
STANDING_MAX = 10

def _fact(x, n=FACT_ITEM_MAX):
    x = clean(re.sub(r"\s+", " ", str(x or ""))).replace("{", "(").replace("}", ")").replace("<", "(").replace(">", ")")
    x = x.strip()
    return x if len(x) <= n else x[:n - 3].rstrip() + "..."

def _gov_dates(ctx, org, most):
    """A body's published dates on one line, each with the day it was published and what it covers (at most `most` things)."""
    g, cov = (ctx.get("gov_held") or {}).get(org) or {}, (ctx.get("gov_covers") or {}).get(org) or {}
    what = lambda y: "; ".join(_fact(c, 120) for c in (cov.get(y) or cov.get(str(y)) or [])[:most])
    groups = {}                                           # years with the same day and the same "covers" on one line
    for y, d in sorted((int(y), d) for y, d in g.items())[:30]:
        groups.setdefault((_fact(d, 20), what(y)), []).append(str(y))
    return "; ".join("%s (published %s%s)" % (", ".join(v), d, (", covers: " + w) if w else "") for (d, w), v in groups.items())

def _alert_line(x):
    return "  - %s, %s: %s" % ("decided, waiting to be sent" if x.get("waiting") else _fact(x.get("day"), 20), _fact(x.get("label"), 40), _fact(x.get("headline")))

def facts_block(page, fetched, ctx, new_line="", info=None, full=False):
    from . import quiet
    most = FACTS_MAX_FULL if full else FACTS_MAX
    org = quiet.family(page.get("publisher"))
    gov = page.get("gov") == "yes"
    try:
        pday = quiet.page_day(page.get("date"))
    except Exception:
        pday = None                                       # F-29: an impossible date never stops the step
    head = ["- Publisher of this page: %s" % _fact(page.get("publisher")),
            "- Publisher is a US or UK government body: %s" % _fact(page.get("gov")),
            "- Watched organisations: %s" % WATCHED,
            "- Date the page was fetched: %s" % _fact(fetched, 40),
            "- The page's own date: %s" % (pday.isoformat() if pday else "none")]
    held = (ctx.get("company") or {}).get(org)
    if held:
        head.append("- Company-wide date this channel holds for %s: %s (%s)" % (
            _fact(org, 60), _fact(onepost.say(held), 100) if full else _fact(held.get("raw"), 60), ("announced or posted %s" % _fact(held["day"], 20)) if held.get("day")
            else "held by hand or from its plan page; day not recorded"))
    else:
        head.append("- Company-wide date this channel holds for %s: %s" % (_fact(org, 60), "could not be read just now" if full and (
            org in (ctx.get("plan_unreadable") or [])) else "none"))
    if gov:
        head.append("- Government deadlines %s has already published: %s" % (_fact(org, 60), _gov_dates(ctx, org, 9 if full else 2) or "none"))
        if full:
            land = dict(onepost.GOVERNMENT, **(ctx.get("gov_country") or {}))
            head += ["- Government deadlines %s, of the same country, has already published: %s" % (_fact(o, 60), _gov_dates(ctx, o, 9))
                     for o in sorted(ctx.get("gov_held") or {}) if o != org and land.get(o) and land.get(o) == land.get(org)]
    other = (ctx.get("hand_other") or {}).get(org) or []
    if other:
        head.append("- Other dates this channel holds for %s: %s" % (_fact(org, 60), "; ".join(
            "%s for %s" % (_fact(x.get("raw"), 40), _fact(x.get("covers"), 120)) for x in other[:6])))
    alerts = [x for x in ctx.get("standing") or [] if quiet.family(x.get("organisation") or org) == org][:None if full else STANDING_MAX]
    rest = []
    if full:
        if len(page.get("text") or "") > CUT:
            head.append("- The page is longer than the {:,} characters shown below. The rest was not read.".format(CUT))
        held = {"on %s, %s, date %s, %s" % (_fact(e.get("seen"), 20), _fact(e.get("type"), 40) or "kind not stated", _fact(onepost.say(e), 100),
                'headline proposed then: "%s"' % _fact(e["headline"]) if e.get("headline") else "no headline proposed")
                + (', held because: "%s"' % _fact(e["why"], 300) if e.get("why") else ""): 1      # in order, each once
                for e in ctx.get("address_events") or [] if e.get("outcome") == "hold"}
        if held:
            head.append("- This page was held before, not posted: %s" % "; ".join(list(held)[-5:]))
        shown = {x.get("headline") for x in alerts + (ctx.get("others") or [])}       # sent while this was put together: listed once
        wait = [dict(x, waiting=True) for x in ctx.get("waiting") or [] if x.get("headline") not in shown]
        alerts = [x for x in wait if quiet.family(x.get("organisation")) == org] + alerts
        rest = [x for x in wait if quiet.family(x.get("organisation")) != org] + recent_others(ctx, fetched)
    title = "Alerts this channel has posted%s for %s that still stand" % (" or is about to post" if full else "", _fact(org, 60))
    tail = [new_line.rstrip("\n")] if new_line else []
    def build(n):
        lines = list(head)
        if alerts[:n]:
            lines.append("- %s (most recent first):" % title)
            lines += [_alert_line(x) for x in alerts[:n]]
        else:
            lines.append("- %s: none" % title)
        if rest:
            lines.append("- Other publishers' alerts of the last %d days, posted or about to be:" % RECENT_DAYS)
            lines += [_alert_line(x) for x in rest]
        return "\n".join(lines + tail) + "\n"
    n = len(alerts)
    out = build(n)
    while len(out) > most and n > 0:
        n -= 1
        out = build(n)
        if full and info is not None:
            info["cut"] = True
    if len(out) > most:
        # Round 16 (B7a): the [NEW] line (the tail) is never the part cut: the held facts are cut instead, and the page is
        # marked so that it is HELD (the judges did not see every fact).
        t = ("\n".join(tail) + "\n") if tail else ""
        out = out[:most - len(t)].rsplit("\n", 1)[0] + "\n" + t
        if info is not None:
            info["cut"] = True
    return out

def recent_others(ctx, day):
    """The alerts of other publishers posted in the RECENT_DAYS before a day: those the facts list."""
    since = _day_before(day, RECENT_DAYS)
    return [x for x in ctx.get("others") or [] if (x.get("day") or "") >= since]

def _day_before(day, n):
    try:
        return (datetime.date.fromisoformat(str(day)[:10]) - datetime.timedelta(days=n)).isoformat()
    except ValueError:
        return ""

PAGE_TAG = re.compile(r"<\s*/?\s*page", re.I)    # round 10 (A9): "<", an optional "/" and "page", whatever follows
NEW_LIKE = re.compile(r"[\[［【〔(（]\s*(new|removed)\s*[\]］】〕)）]", re.I)

def clean(x):
    return NEW_LIKE.sub(lambda m: "(%s)" % m.group(1).lower(), PAGE_TAG.sub("[tag removed]", x or ""))

def mark_all_new(body, new, mark="[NEW]"):
    """Put the [NEW] marker before the place each new sentence (normalised, as qc.quiet compares them) starts in the page
    text: the whole sentence is matched, after the same normalising of spaces, quotes and dashes (F-28), so an old
    sentence that starts the same way is never marked. Linear in the page text per sentence; the text is at most CUT."""
    from .quiet import norm_map, norm
    nb, where = norm_map(body)
    at = set()
    for x in sorted(set(new), key=len, reverse=True):
        n = norm(x)
        k = nb.find(n) if n else -1
        while k >= 0 and where[k] in at:
            k = nb.find(n, k + 1)
        if k >= 0:
            at.add(where[k])
    for i in sorted(at, reverse=True):
        body = body[:i] + mark + " " + body[i:]
    return body

_Q = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "“": '"', "”": '"', "„": '"',
                    "‟": '"', "″": '"', "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-",
                    "−": "-", " ": " ", "​": None, "‌": None, "‍": None, "﻿": None, "­": None})
def norm(s):
    return re.sub(r"\s+", " ", (s or "").translate(_Q)).strip().lower()

def years(v):
    return set(int(y) for y in re.findall(r"(?<!\d)(20\d\d)(?!\d)", str(v) if v is not None else ""))

def numbers(v):
    return set(int(n) for n in re.findall(r"\d+", str(v) if v is not None else ""))

def dates_agree(x, y):
    yx, yy = years(x), years(y)
    if yx or yy:
        return bool(yx & yy)
    return bool(numbers(x) & numbers(y))

def parse(text):
    from .quiet import unfence
    t = (text or "").strip()
    alone = unfence(t)                                   # linear (F-34); the same reading as the patch test's fence pattern
    try:
        a = json.loads(alone)
        if isinstance(a, dict) and "alert" in a:
            return a, False
    except Exception:
        pass
    dec, found, end = json.JSONDecoder(), [], -1
    for i, ch in enumerate(t):
        if ch != "{" or i < end:
            continue
        try:
            obj, j = dec.raw_decode(t, i)
        except Exception:
            continue
        end = j
        if isinstance(obj, dict) and "alert" in obj:
            found.append(obj)
    return (found[-1], True) if found else (None, False)

def check(rec, page):
    """One model's answer, checked against the page by code. yes, type, why (for a no), skipped, sig, answer."""
    out = {"yes": False, "type": None, "why": "", "skipped": False, "sig": False, "signer_check": None, "answer": None}
    if rec is None or rec.get("err"):
        out["why"] = "error"; return out
    if rec.get("cut"):
        out["why"] = "cut short"; return out
    a, out["skipped"] = parse(rec.get("text"))
    out["answer"] = a
    if a is None:
        out["why"] = "no answer line"; return out
    t = a.get("alert")
    if t == "NONE":
        out["why"] = "NONE"; return out
    if t not in TYPES:
        out["why"] = "unknown type"; return out
    hay = norm(page["title"] + "\n" + page["text"])
    s = a.get("sentence") if isinstance(a.get("sentence"), str) else ""
    if len(s.strip()) < 25 or norm(s) not in hay:
        out["why"] = "sentence not found"; return out
    gov = page["gov"] == "yes"
    if t == "AHEAD_OF_SCHEDULE":
        scope = a.get("scope")
        ok_scope = scope in ("WHOLE_ORGANISATION", "SIGNATURES_OR_CERTIFICATES") or (scope == "GOVERNMENT_DEADLINE" and gov)
        sw = a.get("scope_words") if isinstance(a.get("scope_words"), str) else ""
        if not ok_scope or len(sw.strip()) < 3 or norm(sw) not in hay:
            out["why"] = "scope check"; return out
    if t == "CALL_TO_MIGRATE_NOW" and not gov:
        names = [x.strip() for x in str(a.get("signers") or "").split(";") if x.strip()]
        watched = {SIGNER_NAMES.get(norm(n)) for n in names if name_on(n, hay) and SIGNER_NAMES.get(norm(n))}   # round 10 (B15)
        out["signer_check"] = len(watched) >= 2
        if not out["signer_check"]:
            out["why"] = "signers check"; return out
    sn = str(a.get("signatures_named") or "").upper() == "YES"
    sw = a.get("signature_words") if isinstance(a.get("signature_words"), str) else ""
    out["sig"] = sn and len(sw.strip()) > 0 and norm(sw) in hay
    out["yes"], out["type"] = True, t
    return out

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
def page_day(page):
    v = page.get("date") or ""
    try:
        return email.utils.parsedate_to_datetime(v).date().isoformat()
    except Exception:
        m = re.search(r"(20\d\d)-(\d\d)-(\d\d)", v)
        if m:
            return m.group(0)
        m = re.search(r"(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (20\d\d)", v)
        return "%s-%02d-%02d" % (m.group(3), MONTHS.index(m.group(2)) + 1, int(m.group(1))) if m else None

def page_year(page):
    y = re.findall(r"(?<!\d)(20\d\d)(?!\d)", page.get("date") or "")
    return int(y[0]) if y else None

def moved_earlier(a, b):
    """The patch test's change: both models give an old date, and every year of each one's new date is earlier than a
    year of its old date (the page itself states a move earlier)."""
    def one(x):
        o, n = years((x or {}).get("old_date")), years((x or {}).get("new_date"))
        return bool(o and n and all(y < max(o) for y in n))
    return one(a) and one(b)

def repeat(page, a):
    ys, known, day = years(a.get("new_date")), PUBLISHED.get(page["publisher"], {}), page_day(page) or "9999-12-31"
    return bool(page["gov"] == "yes" and ys and all(y in known and known[y] < day for y in ys))

def decide(page, A, B, tracked_old=None):
    """Both models' records -> the decision. tracked_old: the year this channel tracks for the publisher, if any."""
    ja, jb = check(A, page), check(B, page)
    r = {"a": ja, "b": jb, "post": False, "repeat": False, "kept_by_move": False, "date_stop": False, "score": None, "type": None, "why": ""}
    if not (ja["yes"] and jb["yes"]):
        r["why"] = "A %s, B %s" % (ja["type"] or ja["why"], jb["type"] or jb["why"])
        return r
    if ja["type"] != jb["type"]:
        r["why"] = "disagree: A %s, B %s" % (ja["type"], jb["type"]); return r
    a = ja["answer"]
    if ja["type"] == "AHEAD_OF_SCHEDULE":
        if not dates_agree(a.get("new_date"), jb["answer"].get("new_date")):
            r["date_stop"], r["why"] = True, "dates differ"; return r
        if repeat(page, a):
            if moved_earlier(a, jb["answer"]):
                r["kept_by_move"] = True
            else:
                r["repeat"], r["why"] = True, "repeat of a published government date"; return r
    r["post"], r["type"], r["why"] = True, ja["type"], "both agree"
    old = a.get("old_date") or (str(tracked_old) if tracked_old else "")
    r["score"] = score_table_v2.score(ja["type"], page["gov"] == "yes", old, a.get("new_date") or "", page_year(page), ja["sig"] and jb["sig"])[0]
    return r

def would_post(page, d, tracked_old=None):
    """(label, headline) from Alert quality's fill.py, or None when one of its three silence rules applies."""
    if not d["post"]:
        return None
    a = {k: (d["a"]["answer"].get(k) if isinstance(d["a"]["answer"].get(k), str) else "") for k in
         ("alert", "sentence", "scope", "scope_words", "old_date", "new_date", "signatures_named", "signature_words", "signers")}
    other = {"sentence": d["b"]["answer"].get("sentence") if isinstance(d["b"]["answer"].get("sentence"), str) else ""}
    return fill.headline(page["publisher"], a, other, tracked_old)

_ISO = r"""
import sys, json
sys.path.insert(0, sys.argv[1])
from qc import fill
x = json.load(sys.stdin)
print(json.dumps(fill.headline(x["org"], x["a"], x["other"], x["tracked"])))
"""

TEMPLATE_TIMEOUT = 10.0

def would_post_isolated(page, d, tracked_old=None, timeout=None):
    """would_post, run in a separate process with a time limit: an odd date in a model's answer can make a template's
    pattern run for a very long time, and that must never hold up the program that posts the public alerts."""
    import subprocess
    if not d["post"]:
        return None
    a = {k: (d["a"]["answer"].get(k) if isinstance(d["a"]["answer"].get(k), str) else "") for k in
         ("alert", "sentence", "scope", "scope_words", "old_date", "new_date", "signatures_named", "signature_words", "signers")}
    other = {"sentence": d["b"]["answer"].get("sentence") if isinstance(d["b"]["answer"].get("sentence"), str) else ""}
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        p = subprocess.run([sys.executable, "-I", "-c", _ISO, here], input=json.dumps({"org": page["publisher"], "a": a, "other": other,
                           "tracked": tracked_old}), capture_output=True, text=True, timeout=timeout or TEMPLATE_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise TimeoutError("templates")
    if p.returncode != 0:
        raise RuntimeError("templates failed")
    h = json.loads(p.stdout)
    return tuple(h) if h else None

_NISO = r"""
import sys, json, re
sys.path.insert(0, sys.argv[1])
from qc import quiet
x = json.load(sys.stdin)
heads = [re.compile(h) for h in x["heads"]]
print(json.dumps([s for s in quiet.new_sentences(x["text"], x["earlier"]) if not any(h.match(s) for h in heads)]))
"""

# Lines the page store writes around a watched page's added blocks: never page text, so never "new" (F-04).
DIFF_HEADS = [r'^change to the watched page ".*"', r"^blocks added(, under the heading .*)?:$"]

def new_isolated(text, earlier, heads=None, timeout=None):
    """R1's comparison (qc.quiet.new_sentences) in a separate process with a time limit (F-35): it grows with the square
    of the page's size and must never hold up the program. None if it did not finish."""
    import subprocess
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        p = subprocess.run([sys.executable, "-I", "-c", _NISO, here], input=json.dumps({"text": text, "earlier": earlier, "heads": heads or []}),
                           capture_output=True, text=True, timeout=timeout or TEMPLATE_TIMEOUT * 3)
        if p.returncode != 0:
            return None
        return json.loads(p.stdout)
    except Exception:
        return None

_BISO = r"""
import sys, json, datetime
sys.path.insert(0, sys.argv[1])
from qc import pagebody
day, new = datetime.date.fromisoformat(sys.argv[2]), open(sys.argv[3], "rb").read()
print(json.dumps(any(pagebody.only_around(new, open(f, "rb").read(), day) for f in sys.argv[4:])))
"""

def raw_file(text_file):
    """The stored page a stored text was made from: pages/text/<sha>.txt -> pages/raw/<sha>."""
    d, f = os.path.split(text_file)
    return os.path.join(os.path.dirname(d), "raw", f[:-4] if f.endswith(".txt") else f)

def only_around_isolated(text_file, earlier_files, day, timeout=None):
    """Repeat readings (21 Dec 2026): qc.pagebody.only_around in a separate process with a time limit. True if the page
    differs from one of these earlier versions only outside its article. Any fault is False: the page is judged as before."""
    import subprocess
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        p = subprocess.run([sys.executable, "-I", "-c", _BISO, here, day, raw_file(text_file)] + [raw_file(f) for f in earlier_files],
                           capture_output=True, text=True, timeout=timeout or TEMPLATE_TIMEOUT * 3)
        return p.returncode == 0 and json.loads(p.stdout) is True
    except Exception:
        return False

# ---------------------------------------------------------------------------------------------------- the two services
class Caller:
    """Calls one model. The key is held in memory only, sent in a header, and never put in any message this returns."""
    def __init__(self, keys, timeout=900.0, opener=None, retries=3, sleep=time.sleep):
        self.keys, self.timeout, self.retries, self.sleep = dict(keys), timeout, retries, sleep
        self.opener = opener or urllib.request.build_opener()
    def _clean(self, s):
        s = str(s)
        for k in self.keys.values():
            if k:
                s = s.replace(k, "[key]")
        return s[:300]
    def __call__(self, m, prompt, model=None):
        spec = dict(MODELS[m], model=model or MODELS[m]["model"])
        api, key = spec["api"], self.keys.get(spec["api"])
        if not key:
            return {"err": "no key", "s": 0.0, "in": 0, "out": 0, "effort": spec["effort"]}
        if api == "anthropic":
            body = {"model": spec["model"], "max_tokens": MAX_OUT, "output_config": {"effort": spec["effort"]},
                    "messages": [{"role": "user", "content": prompt}]}
            heads = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        else:
            body = {"model": spec["model"], "input": prompt, "max_output_tokens": MAX_OUT, "reasoning": {"effort": spec["effort"]}}
            heads = {"Authorization": "Bearer " + key, "content-type": "application/json"}
        data = json.dumps(body).encode()
        t0, code, err = time.time(), None, None
        for attempt in range(self.retries + 1):
            t0 = time.time()
            req = urllib.request.Request(API[api], data=data, headers=heads)
            try:
                with self.opener.open(req, timeout=self.timeout) as r:
                    d = json.loads(r.read().decode("utf-8", "replace")); code = 200
                    break
            except urllib.error.HTTPError as e:
                code = e.code
                try:
                    err = json.loads(e.read().decode("utf-8", "replace"))
                except Exception:
                    err = {}
                if code in (429, 500, 502, 503, 504, 529) and attempt < self.retries:
                    ra = e.headers.get("retry-after") if e.headers else None
                    self.sleep(min(60.0, float(ra) if ra and ra.isdigit() else 5.0 * 2 ** attempt)); continue
                msg = (err.get("error") or {}).get("message") if isinstance(err.get("error"), dict) else err.get("error")
                return {"err": self._clean("http %s %s" % (code, msg or "")), "http": str(code), "s": round(time.time() - t0, 2), "in": 0, "out": 0, "effort": spec["effort"]}
            except Exception as e:
                # A timeout or dropped connection is not retried: the service may have finished, and billed, the answer.
                return {"err": self._clean(type(e).__name__), "unknown_cost": True, "s": round(time.time() - t0, 2), "in": 0, "out": 0, "effort": spec["effort"]}
        secs = round(time.time() - t0, 2)
        u = d.get("usage", {}) or {}
        det = u.get("output_tokens_details") or {}
        used = {"in": u.get("input_tokens"), "out": u.get("output_tokens")}
        if not all(isinstance(x, int) for x in used.values()):         # an answer that does not say what it used
            used = {"in": 0, "out": 0, "unknown_cost": True}
        if api == "anthropic":
            text = "".join(c.get("text", "") for c in d.get("content", []) if c.get("type") == "text")
            return {"text": text, "s": secs, **used, "think": det.get("thinking_tokens"),
                    "effort": spec["effort"], "cut": d.get("stop_reason") != "end_turn", "stop": d.get("stop_reason")}
        text = "".join(c.get("text", "") for item in d.get("output", []) if item.get("type") == "message"
                       for c in item.get("content", []) if c.get("type") == "output_text")
        reason = (d.get("incomplete_details") or {}).get("reason")
        return {"text": text, "s": secs, **used, "think": det.get("reasoning_tokens"),
                "effort": spec["effort"], "cut": d.get("status") != "completed", "stop": reason or d.get("status")}
    def check_keys(self):
        """A free request to each service with its key. {api: 'accepted' | 'refused (...)' | 'missing'}."""
        out = {}
        for api in ("anthropic", "openai"):
            key = self.keys.get(api)
            if not key:
                out[api] = "missing"; continue
            heads = {"x-api-key": key, "anthropic-version": "2023-06-01"} if api == "anthropic" else {"Authorization": "Bearer " + key}
            try:
                with self.opener.open(urllib.request.Request(CHECK[api], headers=heads), timeout=20) as r:
                    if r.status != 200:
                        out[api] = "refused (%s)" % r.status; continue
                    try:
                        listed = {m.get("id") for m in json.loads(r.read().decode("utf-8", "replace")).get("data", [])}
                    except Exception:
                        listed = None
                    want = sorted({x for m in ACTIVE if MODELS[m]["api"] == api for x in names(m)})
                    gone = [m for m in want if listed is not None and m not in listed]
                    out[api] = ("accepted, but this key is not offered %s" % ", ".join(gone)) if gone else "accepted (%s offered)" % ", ".join(want)
            except urllib.error.HTTPError as e:
                out[api] = "refused (http %s)" % e.code
            except Exception as e:
                out[api] = "not reached (%s)" % self._clean(type(e).__name__)
        return out

def cost(rec, model, prices, prompt=None):
    """US$ for one answer. An answer whose usage is unknown (a timeout or a dropped connection) is counted at its worst case
    when the prompt is known, because the service may have billed it."""
    p = prices.get(model, [0.0, 0.0])
    if rec.get("unknown_cost") and prompt is not None:
        return worst_of(prompt, model, prices)
    return (rec.get("in", 0) * p[0] + rec.get("out", 0) * p[1]) / 1e6

def worst_of(prompt, model, prices):
    return (0.4 * len(prompt) * prices[model][0] + MAX_OUT * prices[model][1]) / 1e6

def worst_case(prompt, models, prices):
    return sum(worst_of(prompt, MODELS[m]["model"], prices) for m in models)

def names(m):
    """The models that may answer for judge m, in the order they are asked."""
    return [x for x in (MODELS[m]["model"], MODELS[m].get("stand_in")) if x]

NOT_ASKED = "not asked: the spending stop"

def one_call(call, m, model, prompt, prices):
    """One reply, with the model that gave it and what it cost. Never raises: a fault is an error, counted at its worst case."""
    try:
        r = dict((call(m, prompt) if model == MODELS[m]["model"] else call(m, prompt, model=model)) or {"err": "no answer"})
    except Exception as e:
        r = {"err": type(e).__name__, "s": 0.0, "in": 0, "out": 0, "unknown_cost": True}
    r.update(model=model, cost=cost(r, model, prices, prompt))
    return r

def ask_judge(call, m, prompt, prices, reserve, settle, first=None):
    """One question to judge m. A refusal, and only a refusal, is asked once more, unchanged, of the stand-in. Before each call
    reserve(worst case) counts it, or says False: then the call is not made. After it settle(worst case, real cost).
    first: the main model's reply, already made and counted. -> the last reply, with the model that gave it, the cost of all
    the calls, and the refusals before it (`earlier`). Never raises."""
    tried = [first] if first else []
    for model in names(m)[len(tried):]:
        if tried and (tried[-1].get("err") or tried[-1].get("stop") != "refusal"):
            break
        w = worst_of(prompt, model, prices)
        if not reserve(w):
            tried.append({"err": NOT_ASKED, "model": model, "cost": 0.0, "s": 0.0, "in": 0, "out": 0})
            break
        r = one_call(call, m, model, prompt, prices)
        settle(w, r["cost"])
        tried.append(r)
    out = dict(tried[-1], cost=sum(r["cost"] for r in tried))
    return dict(out, earlier=tried[:-1]) if tried[:-1] else out

def read_key(path):
    try:
        return open(path).read().strip()
    except OSError:
        return ""

# ---------------------------------------------------------------------------------------------------- the live judge
class Judge:
    """Holds the queue position, what has been judged (here and by the other servers) and the month's spending.
    step() judges one page; it is called only while this server is posting."""
    def __init__(self, workdir, me, settings, keys, notify, send_peers, clock=time.time, caller=None, tracked=lambda org: None, settings_file=None,
                 is_poster=lambda: True, context=None, hand_over=lambda: False):
        self.hand_over_to = hand_over             # is there another server a waiting alert can be handed to?
        self.me, self.settings, self.clock, self.is_poster = me, settings, clock, is_poster
        # quiet-v1: the state the rules read (held company-wide dates, government dates held, alerts already posted from
        # each address), computed by the node from the signed record, the configuration and the plan pages, for every page.
        self.context = context
        self.settings_file, self._settings_mtime = settings_file, None      # re-read when it changes: the public switch takes effect without a restart
        self.dir = os.path.join(workdir, "judge")
        os.makedirs(self.dir, exist_ok=True)
        self.queue_file = os.path.join(workdir, "pages", "judge.jsonl")
        self.send_peers, self.tracked = send_peers, tracked
        self.tpl = template()
        self.prices = dict(PRICES, **(settings.get("prices") or {}))
        self.call = caller or Caller(keys)
        self.has_keys = bool(keys.get("anthropic")) and bool(keys.get("openai"))
        self._secrets = [k for k in keys.values() if k and len(k) >= 8]      # scrubbed from anything written or sent, whatever its source
        raw_notify = notify
        self.notify = lambda text: raw_notify(clip(self._scrub(text)))
        self.lock = threading.Lock()
        self.state_file = os.path.join(self.dir, "state.json")
        s = json.load(open(self.state_file)) if os.path.exists(self.state_file) else {}
        self.offset = s.get("offset", 0)
        self.done = s.get("done", {})                 # page key -> when judged (by any server)
        self.urls = s.get("urls", {})                 # address -> when last judged (by any server)
        self.spent = s.get("spent", {})               # server -> {month: US$}; each server's own running total, as last heard
        self.sent = list(s.get("sent", []))           # would-be alerts already sent to Harvey (label + headline), oldest first
        self.pending = s.get("pending")               # a page whose model calls were under way when the program stopped
        self.last_beat = 0.0
        self.alarmed = s.get("alarmed", {})
        self.counts = s.get("counts", {"judged": 0, "would_post": 0, "expired": 0, "budget_stops": 0})
        self.announced = list(s.get("announced", []))     # whole-organisation dates seen announced and logged (R4), from every server
        self.r8 = s.get("r8", {})                         # R8 messages: kind -> {"last": t, "waiting": [[address, t]]} (rate limit)
        for st in self.r8.values():
            st["waiting"] = [w if isinstance(w, list) else [w, st.get("last", 0)] for w in st.get("waiting", [])]
        self.too_old = [x if isinstance(x, list) else [x, 0] for x in s.get("too_old", [])]   # T8: [address, t] not judged, told in one message
        self.too_old_sent = s.get("too_old_sent", 0)       # when the last T8 list was sent (by any server)
        for k in self.DAILY:
            setattr(self, k, self._pairs(s.get(k)))
        self.lone_sent = s.get("lone_sent", 0)             # when the once-a-day lists were last told
        self.addr = s.get("addr", {})                      # R1 (F-02): address -> events decided from it (posted, held or silenced)
        self.forgotten = s.get("forgotten", [])            # R4 (F-25): announced dates the owner removed: [{org, raw, until}]
        self.seen_private = list(s.get("seen_private", []))  # round 18 (C): would-posts while private (hold a later repeat only)
        self.clear = s.get("clear", {})                    # page key -> when both judges read it here and neither saw an alert
        self.pool = ThreadPoolExecutor(3)
        self.outbox = os.path.join(self.dir, "outbox")                       # public alerts waiting for the posting thread
        os.makedirs(self.outbox, exist_ok=True)
        # 22 Dec 2026 (docs/bar-two-servers.md, B): copies of alerts waiting on the other server, kept until they are posted or
        # settled there. The server that posts moves them to its own outbox. settled: outbox file id -> when it ended unposted.
        self.copies = os.path.join(self.dir, "waiting")
        os.makedirs(self.copies, exist_ok=True)
        self.settled = s.get("settled", {})
        if self.settings_file:
            self.reload()                                              # the file as it is now, not as it was when first read
        if self.pending:
            self._interrupted()
    def _interrupted(self):
        """The program stopped while a page was being judged. The money reserved stays counted, the page is neither judged nor
        paid for again here, and the owner is told, unless its alert had already been handed over (it is then still sent)."""
        p, now = self.pending, self.clock()
        if not any(e.get("page_key") == p.get("key") for e in self._handed_over()):
            self._log({"t": _iso(now), "server": self.me, "key": p.get("key"), "url": p.get("url"), "outcome": "interrupted",
                       "why": "the program stopped while the models were answering; up to US$%.2f counted as spent; "
                       "the page is not judged again" % p.get("reserved", 0.0)})
            try:
                self.notify("[judge, private] HELD, NOT POSTED: the program stopped while the judges were reading this page, so it was "
                            "lost. It is not judged again on this server and nothing was posted. Page: %s" % (p.get("url") or p.get("key")))
            except Exception:
                pass
        if p.get("key"):
            self.done[p["key"]] = now
        self.pending = None; self._save()
    def _handed_over(self):
        """Every entry of the outbox that can be read, waiting or already dealt with, and those handed to the other server."""
        for p in [os.path.join(d, n) for d in (self.outbox, self.copies) for n in os.listdir(d)]:
            try:
                e = json.load(open(p, encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(e, dict):
                yield e
    # -- shared state ---------------------------------------------------------------------------------------------
    def month(self, now=None):
        return time.strftime("%Y-%m", time.gmtime(self.clock() if now is None else now))
    def month_spent(self, now=None):
        m = self.month(now)
        return sum(v.get(m, 0.0) for v in self.spent.values())
    def reload(self):
        """Re-read the settings file (it is small) on every check, so a switch is never missed. True if read, False if
        unreadable for the moment (then the public switch counts as unknown: nothing goes public, nothing is dropped)."""
        if not self.settings_file:
            return True
        try:
            raw = open(self.settings_file, "rb").read()
            if raw != self._settings_mtime:
                s = json.loads(raw)
                self.settings = dict(s, shadow_until=self.settings.get("shadow_until") or s.get("shadow_until"))
                self._settings_mtime = raw
            return True
        except Exception:
            return False
    def public_state(self):
        """True only when the settings say exactly true (Harvey's typed yes); False when they say anything else;
        None when the file cannot be read right now."""
        if not self.reload():
            return None
        return self.settings.get("public") is True
    def public(self):
        """Public posting is on only when the settings say exactly true. Off by default; unreadable means off."""
        return self.public_state() is True
    def cap(self):
        return float(self.settings.get("monthly_cap", 0) or 0)
    def shadow_on(self, now=None):
        if not SHADOW_READER:
            return False                                  # two models only (owner, 13 Dec 2026)
        until = self.settings.get("shadow_until")
        return bool(until) and time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock() if now is None else now)) < until
    def _save(self):
        tmp = self.state_file + ".tmp"
        cut = self.clock() - 30 * 86400                     # forget what is a month old: the queue expires after a day anyway
        self.done = {k: v for k, v in self.done.items() if v >= cut}
        self.urls = {k: v for k, v in self.urls.items() if v >= cut}
        self.clear = {k: v for k, v in self.clear.items() if v >= cut}
        self.settled = {k: v for k, v in self.settled.items() if v >= cut}
        if len(self.addr) > self.ADDR_KEEP:               # the addresses decided longest ago are forgotten first
            for u in sorted(self.addr, key=lambda u: max(e.get("seen") or "" for e in self.addr[u]))[:len(self.addr) - self.ADDR_KEEP]:
                del self.addr[u]
        json.dump({"offset": self.offset, "done": self.done, "clear": self.clear, "urls": self.urls, "spent": self.spent, "sent": self.sent[-2000:], "pending": self.pending,
                   "alarmed": self.alarmed, "counts": self.counts, "announced": self.announced[-500:], "r8": self.r8, "too_old": self.too_old,
                   "too_old_sent": self.too_old_sent, "addr": self.addr, "forgotten": self.forgotten,
                   **self._daily_lists(), "seen_private": self.seen_private[-500:],
                   "settled": self.settled},
                  open(tmp, "w"))
        os.replace(tmp, self.state_file)
    def _scrub(self, s):
        for k in self._secrets:
            s = s.replace(k, "[key]")
        return s
    def _log(self, rec):
        with open(os.path.join(self.dir, "log.jsonl"), "a", encoding="utf-8", errors="replace") as f:
            f.write(self._scrub(json.dumps(rec, sort_keys=True, ensure_ascii=False)) + "\n")
    def on_peer(self, m):
        """Another server judged pages: never pay for them again, and count its spending against the month's stop."""
        again = {}
        with self.lock:
            # First the alerts waiting there, on this disk; a fault here stops before the pages count as judged.
            for i, t in (m.get("settled") or {}).items():
                self.settled[i] = max(self.settled.get(i, 0), t)
                self._drop_copy(i)
            for e in m.get("waiting") or []:
                i = str(e.get("id") or "")
                if i in self.settled:
                    again[i] = self.settled[i]                    # the other server has not heard how it ended
                elif re.fullmatch(r"[0-9a-f]{24}", i) and not self._mine(i):
                    self._write_entry(self.copies, i, {k: v for k, v in e.items() if k != "id"})
            for k, t in (m.get("keys") or {}).items():
                self.done[k] = max(self.done.get(k, 0), t)
            for u, t in (m.get("urls") or {}).items():
                self.urls[u] = max(self.urls.get(u, 0), t)
            for x in m.get("forgotten") or []:
                self._forget(x)
            for x in m.get("announced") or []:
                self._announce(x)
            for u, evs in (m.get("addr") or {}).items():
                for e in evs or []:
                    self._remember(u, e)
            for x in m.get("seen_private") or []:                 # round 18 (C): a takeover holds the same repeats
                self._seen_private(x)
            for kind, st in (m.get("r8") or {}).items():          # F-30: a takeover finds the pages still to be told
                mine = self.r8.setdefault(kind, {"last": 0, "waiting": []})
                last = max(mine.get("last", 0), st.get("last", 0))
                have = {(w[0], w[1]) for w in mine["waiting"]}
                both = mine["waiting"] + [list(w) for w in st.get("waiting") or [] if (w[0], w[1]) not in have]
                mine["last"], mine["waiting"] = last, [w for w in both if w[1] >= last]
            self.too_old_sent = max(self.too_old_sent, m.get("too_old_sent") or 0)
            have = {(w[0], w[1]) for w in self.too_old}
            self.too_old = [w for w in self.too_old + [list(w) for w in m.get("too_old") or [] if (w[0], w[1]) not in have]
                            if w[1] >= self.too_old_sent]
            self.lone_sent = max(self.lone_sent, m.get("lone_sent") or 0)
            for k in self.DAILY:
                mine = getattr(self, k)
                setattr(self, k, [w for w in mine + [w for w in self._pairs(m.get(k)) if w not in mine] if w[1] >= self.lone_sent])
            frm, mon = m.get("from"), m.get("month")
            if frm and mon and frm != self.me:
                self.spent.setdefault(frm, {})[mon] = max(self.spent.get(frm, {}).get(mon, 0.0), float(m.get("spent") or 0.0))
            self._save()
        if again:
            self._tell_peers({"settled": again})
    # -- alerts waiting to be sent, held on both servers ------------------------------------------------------------
    def _tell_peers(self, x):
        try:
            self.send_peers(dict({"type": "judged", "from": self.me, "keys": {}, "urls": {}}, **x))
        except Exception:
            pass
    def _mine(self, i):
        """Is this alert in this server's own outbox, waiting or already dealt with?"""
        return any(n.startswith(i + ".json") and not n.endswith(".tmp") for n in os.listdir(self.outbox))
    def _write_entry(self, folder, i, entry):
        p = os.path.join(folder, i + ".json")
        with open(p + ".tmp", "w", encoding="utf-8", errors="replace") as f:
            f.write(self._scrub(json.dumps(entry, ensure_ascii=False)))
            f.flush(); os.fsync(f.fileno())
        os.replace(p + ".tmp", p)
    def _drop_copy(self, i):
        try:
            os.remove(os.path.join(self.copies, i + ".json"))
        except OSError:
            pass
    @staticmethod
    def _read_entries(folder):
        """Every waiting alert in a folder, with its id. One that cannot be read is left out here (outbox_items reports it)."""
        out = []
        for n in sorted(os.listdir(folder)):
            if n.endswith(".json"):
                try:
                    e = json.load(open(os.path.join(folder, n), encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(e, dict):
                    out.append(dict(e, id=n[:-5]))
        return out
    def waiting(self):
        """The alerts decided and not yet sent, as every report and heartbeat repeats them to the other server."""
        return list({e["id"]: e for d in (self.outbox, self.copies, self.outbox) for e in self._read_entries(d)}.values())
    def pass_on(self, in_record):
        """This server is not posting: what waits in its outbox goes to the server that posts, and stays here as a copy. A
        copy whose page is in the signed record is done with: the record sends it if it was not sent."""
        moved = []
        for e in self._read_entries(self.outbox):
            f = e["id"] + ".json"
            os.replace(os.path.join(self.outbox, f), os.path.join(self.copies, f))
            moved.append(e)
        for e in self._read_entries(self.copies):
            if in_record(e):
                self._drop_copy(e["id"])
        if moved:
            self._tell_peers({"waiting": moved})
    def take_up(self, in_record):
        """This server is posting: the copies it holds join its own outbox, each one once, never one that ended already."""
        for n in sorted(os.listdir(self.copies)):
            i = n[:-5]
            if not n.endswith(".json"):
                continue
            if i in self.settled or self._mine(i):
                self._drop_copy(i)
                continue
            try:
                e = json.load(open(os.path.join(self.copies, n), encoding="utf-8"))
            except (OSError, ValueError):
                e = {}                                           # outbox_items sets it aside and tells the owner
            if e and in_record(e):
                self._drop_copy(i)
            else:
                os.replace(os.path.join(self.copies, n), os.path.join(self.outbox, n))
    def _seen_private(self, x):
        """Round 18 (C): keep one privately-seen would-post, once."""
        if isinstance(x, dict) and x not in self.seen_private:
            self.seen_private.append({k: x.get(k) for k in ("org", "type", "new_date", "date_first", "date_last", "scope", "algs", "url", "day", "signers")})   # round 23 (F): signers
    def _announce(self, x):
        """Keep one whole-organisation date seen announced (R4), once; not one the owner removed (F-25)."""
        if isinstance(x, dict) and x.get("org") and x.get("raw") and not self._removed(x) and not any(
                (y.get("org"), y.get("raw"), y.get("url")) == (x.get("org"), x.get("raw"), x.get("url")) for y in self.announced):
            self.announced.append({k: x.get(k) for k in ("org", "raw", "day", "url")})
    @staticmethod
    def _orgkey(o):
        from .onepost import family
        return re.sub(r"[^a-z0-9]", "", family(o or "").lower())         # S1: "lets encrypt" is "Let's Encrypt"
    @staticmethod
    def _rawkey(r):
        return re.sub(r"^(?:by|in|before|until|from)\s+", "", re.sub(r"\s+", " ", str(r or "").strip().lower()).rstrip("."))
    def _removed(self, a):
        return any(self._orgkey(f.get("org")) == self._orgkey(a.get("org"))
                   and (f.get("raw") in (None, "") or self._rawkey(f.get("raw")) == self._rawkey(a.get("raw")))
                   and (a.get("day") or "") <= (f.get("until") or "") for f in self.forgotten)
    def _forget(self, x):
        if isinstance(x, dict) and x.get("org") and not any(
                {k: f.get(k) for k in ("org", "raw", "until", "rid")} == {k: x.get(k) for k in ("org", "raw", "until", "rid")} for f in self.forgotten):
            self.forgotten.append({k: x.get(k) for k in ("org", "raw", "until", "rid")})
        self.announced = [a for a in self.announced if not self._removed(a)]
    def forget_announced(self, org, raw=None, now=None, rid=None, made=None):
        """The owner's command (F-25): a whole-organisation date seen announced no longer counts as held (all of the
        organisation's, or only `raw`), on every server. A later announcement of it counts again.
        S1 (round 4): a request (`rid`, the same on every server) is applied once in the whole cluster: a server that takes
        over finds it in the shared list and does nothing again. It reaches back only to the day the owner made it (`made`),
        never to a later announcement. Organisation and date match without regard to case or a leading "by". Returns the
        entry with `removed` (the dates taken out) and `already` (done before, by this or another server)."""
        now = self.clock() if now is None else now
        with self.lock:
            if rid and any(f.get("rid") == rid for f in self.forgotten):
                return {"org": org, "raw": raw or None, "rid": rid, "removed": [], "already": True}
            until = _iso(made if isinstance(made, (int, float)) and 0 < made <= now else now)[:10]
            x = {"org": org, "raw": raw or None, "until": until, "rid": rid}
            before = list(self.announced)
            self._forget(x); self._save()
            gone = [a for a in before if a not in self.announced]
        try:
            self.send_peers({"type": "judged", "from": self.me, "keys": {}, "urls": {}, "forgotten": [x]})
        except Exception:
            pass
        return dict(x, removed=gone, already=False)
    ADDR_KEEP, ADDR_EVENTS = 5000, 20
    ADDR_SHARE_DAYS, ADDR_SHARE = 30, 400                  # S10: what each heartbeat repeats of the address memory
    def _remember(self, u, e):
        """R1 (F-02): an event decided from an address, kept (and repeated to the other servers) so a later version of the
        page that names it again is silent."""
        if not u or not isinstance(e, dict):
            return
        evs = self.addr.setdefault(u, [])
        k = lambda x: (x.get("type"), (x.get("sentence") or "").strip().lower(), x.get("new_date"), x.get("date_last") or "", x.get("signers"), x.get("outcome"), x.get("why") or "")
        same = [x for x in evs if k(x) == k(e)]
        if not same:
            evs.append(e)
            del evs[:-self.ADDR_EVENTS]
        elif e.get("private"):
            # Round 23b (G17): "seen privately" (a would-post that ended unsent) survives the merge from a peer. It only ever
            # turns ON (a HOLD of a later version), never off.
            for x in same:
                x["private"] = True
    def _share(self, recent=None):
        """F-30, F-36: what every server must hold alike, sent to the others with every report and every heartbeat: the
        announced dates and the owner's removals, the events decided per address (recent: only those addresses), and the
        R8 and T8 lists still to be told (so a server that takes over tells them)."""
        if recent is not None:
            addr = {u: self.addr[u] for u in recent if u in self.addr}
        else:                                               # S10 (round 4): 30 days, the most recent ADDR_SHARE addresses
            last = lambda evs: max((e.get("seen") or "") for e in evs) if evs else ""
            since = _iso(self.clock() - self.ADDR_SHARE_DAYS * 86400)[:10]
            fresh = sorted(((last(evs), u) for u, evs in self.addr.items() if last(evs) >= since), reverse=True)[:self.ADDR_SHARE]
            addr = {u: self.addr[u] for _, u in fresh}
        return {"waiting": self.waiting(), "settled": {i: t for i, t in self.settled.items() if t >= self.clock() - 3 * EXPIRE},
                "announced": self.announced[-500:], "forgotten": self.forgotten, "addr": addr, "r8": self.r8,
                "seen_private": self.seen_private[-500:],
                "too_old": self.too_old, "too_old_sent": self.too_old_sent, **self._daily_lists()}
    # R8: nothing lost silently, and a persistent failure does not send a message per page for ever. The first page of a
    # kind of failure is told at once; later pages of the same kind are gathered and told together, at most one message per
    # kind every R8_EVERY seconds, one day (listing up to 20 addresses and the count).
    R8_EVERY = 24 * 3600                                 # round 8: at most once a day after the first
    R8_NEW_MAX = 6                                       # round 10 (B17): new reasons told at once, at most this many a day
    def _r8(self, kind, url, text, now):
        fresh = kind not in self.r8
        st = self.r8.setdefault(kind, {"last": 0, "waiting": []})
        recent = sum(1 for x in self.r8.values() if now - x.get("last", 0) < self.R8_EVERY)
        if fresh and recent >= self.R8_NEW_MAX:          # a storm of distinct reasons: gathered, told by the flush
            st["last"] = now - self.R8_EVERY + 3600       # within the hour
            st["waiting"].append([url or "(no address)", now])
        elif now - st["last"] >= self.R8_EVERY:
            more = [w[0] for w in st["waiting"]]
            st["last"], st["waiting"] = now, []
            extra = ("\n\nAlso since the last message, %d other page(s) for the same reason:\n%s" % (len(more), "\n".join(more[:20]))
                     + ("\n(and %d more)" % (len(more) - 20) if len(more) > 20 else "")) if more else ""
            self.notify("[judge, private] HELD, NOT POSTED: %s%s" % (text, extra))
        else:
            st["waiting"].append([url or "(no address)", now])
    def _r8_flush(self, now):
        for kind, st in self.r8.items():
            if st["waiting"] and now - st["last"] >= self.R8_EVERY:
                more = [w[0] for w in st["waiting"]]
                st["last"], st["waiting"] = now, []
                self.notify("[judge, private] HELD, NOT POSTED: %d page(s) since the last message, for the same reason (%s):\n%s%s"
                            % (len(more), kind, "\n".join(more[:20]), "\n(and %d more)" % (len(more) - 20) if len(more) > 20 else ""))
        if self.too_old:
            self.notify("[judge, private] NOT JUDGED: %d page(s) waited more than a day in the queue and are more than 14 days old "
                        "(rule T8). Their addresses:\n%s" % (len(self.too_old), "\n".join(w[0] for w in self.too_old[:50])))
            self.too_old, self.too_old_sent = [], now
    def _alarm(self, what, text, now):
        key = "%s %s" % (what, self.month(now))
        if self.alarmed.get(key):
            return
        self.alarmed[key] = True
        self.notify("[judge, private] %s" % text)
    # -- the queue ------------------------------------------------------------------------------------------------
    def _next(self):
        if not os.path.exists(self.queue_file):
            return None
        with open(self.queue_file, "rb") as f:
            f.seek(self.offset)
            line = f.readline()
        if not line.endswith(b"\n"):
            return None                                          # nothing new, or a line still being written
        self.offset += len(line)
        try:
            x = json.loads(line.decode("utf-8"))
        except Exception:
            x = None
        return x if isinstance(x, dict) and x.get("key") else {"bad": True}
    LONE_EVERY = 86400
    DAILY = {"lone": "pages where the judges disagreed (one was unsure, the other saw no alert) and nothing was posted",
             "part_read": "pages longer than {:,} characters. Only that much of each was read, with no alert in it; the rest was not read".format(CUT),
             "repeated": "pages that neither judge would post, at least one of them as a repeat of an alert"}
    @staticmethod
    def _pairs(xs):
        return [list(x) for x in xs or [] if isinstance(x, (list, tuple)) and len(x) == 2]      # [address, when judged]
    def _daily_lists(self):
        return dict({k: getattr(self, k)[-500:] for k in self.DAILY}, lone_sent=self.lone_sent)
    def _daily(self, now):
        """Once a day, the lists above: silent by rule, but told, so that a real miss is visible. A list is sent only when it
        names a page; they are shared between servers."""
        if not self.lone_sent:
            self.lone_sent = now
            return
        if now - self.lone_sent < self.LONE_EVERY:
            return
        for k, what in self.DAILY.items():
            ads = sorted({w[0] for w in getattr(self, k)})
            if ads:
                self.notify("[judge, private] Daily: %s: %d\n%s%s" % (what, len(ads), "\n".join(ads[:50]), "\n(and %d more)" % (len(ads) - 50) if len(ads) > 50 else ""))
            setattr(self, k, [])
        self.lone_sent = now
        self._save()
    def step(self, is_poster, now=None):
        """Judge at most one queued page. Only the server that is posting calls the models. Returns the log line or None."""
        if not is_poster:
            return None
        now = self.clock() if now is None else now
        with self.lock:
            self._daily(now)
            item = self._next()
            if item is None:
                if self.too_old:                                 # T8: one message for the pages not judged, once the queue is read
                    self._r8_flush(now); self._save()
                return None
            if item.get("bad"):                                  # F-47: never dropped without a word
                self._r8("unreadable queue line", None, "a line of the judge's queue could not be read, so the page it named was not "
                         "judged (the page store's index has it)", now)
                self._save(); return None
            key, url = item["key"], item.get("norm") or item.get("url")
            if key in self.done:                                 # judged here or by another server
                rec = {"t": _iso(now), "server": self.me, "key": key, "url": item.get("url"), "outcome": "skipped", "why": "already judged"}
                self._log(rec); self._save(); return rec
            if url in self.urls and self.urls[url] >= item.get("t", now) - SAME_URL_WINDOW:
                self.done[key] = now                             # another server judged the same address around then
                rec = {"t": _iso(now), "server": self.me, "key": key, "url": item.get("url"), "outcome": "skipped",
                       "why": "the same address was judged by another server within the hour"}
                self._log(rec); self._save(); return rec
            if now - item.get("t", now) > EXPIRE:
                # T8 (quiet-v1, F2): a page that waited more than a day is judged and anything it would post is HELD, if it is
                # no more than 14 days old; an older one is not judged and is listed in one message to the owner.
                from . import quiet
                utc = lambda x: datetime.datetime.fromtimestamp(x, datetime.timezone.utc).date()      # F-47: UTC, not server time
                try:
                    day = quiet.page_day(item.get("date"))      # F-29: an impossible date never stops the step
                except Exception:
                    day = None
                day = day or utc(item.get("t", now))
                if (utc(now) - day).days > 14:
                    rec = {"t": _iso(now), "server": self.me, "key": key, "url": item.get("url"), "outcome": "expired",
                           "why": "queued more than a day and more than 14 days old: not judged, listed for the owner (T8)"}
                    self.counts["expired"] += 1; self.too_old.append([item.get("url") or key, now]); self._log(rec); self._save()
                    return rec
                item = dict(item, queued_hours=(now - item.get("t", now)) / 3600.0)
            # The page has left the queue: from here until it is finished it is `pending`, so whichever thread saves next, a stop
            # at any moment is found at the next start and the owner is told which page was lost.
            job = self.pending = {"key": key, "url": item.get("url"), "month": self.month(now), "now": now, "reserved": 0.0, "spent": 0.0}
        return self._judge(item, now, job)
    # -- money: counted on disk before each call, replaced by the real cost after it ---------------------------------
    def _count(self, job, x):
        mine = self.spent.setdefault(self.me, {})
        mine[job["month"]] = round(mine.get(job["month"], 0.0) + x, 6)
        job["reserved"] = round(job["reserved"] + x, 6)          # what this page has counted so far: calls paid and calls under way
        self._save()
    def _reserve(self, job, worst):
        """False, and nothing counted, when `worst` would pass the month's stop: the call is then not made."""
        with self.lock:
            if self.cap() <= 0 or self.month_spent(job["now"]) + worst > self.cap():
                return False
            # job is `pending` since the page left the queue: both go to the disk together
            self._count(job, worst)
            return True
    def _settle(self, job, worst, real):
        with self.lock:
            job["spent"] += real
            self._count(job, real - worst)
    def _judge(self, item, now, job):
        """Judge one page. A fault anywhere holds the page: nothing posts, the owner is told, the next page is still judged."""
        rec = {"t": _iso(now), "server": self.me, "key": item["key"], "url": item.get("url"), "kind": item.get("kind"),
               "target": item.get("target"), "publisher": item.get("publisher"), "title": (item.get("title") or "")[:200]}
        try:
            out = self._judge_page(item, now, rec, job)
        except Exception as e:
            why = "error in the checks: %s" % type(e).__name__
            rec.update(outcome="nothing", why=why, cost=round(job["spent"], 6))
            self._r8("error in the checks", item.get("url"), "the program's checks failed on this page (%s), so nothing was posted: %s"
                     % (type(e).__name__, item.get("url")), now)
            out = self._finish(item, rec, now)
        with self.lock:                                          # only now is the page finished
            self.pending = None
            self._save()
        return out
    def _judge_page(self, item, now, rec, job):
        page = {"publisher": item["publisher"], "gov": item["gov"], "title": item.get("title") or "", "text": item.get("text") or "",
                "date": item.get("date") or "", "url": item.get("url"), "cited_on": item.get("cited_on"),
                "cite_unclear": item.get("cite_unclear")}
        lost = False
        if not page["text"] and item.get("text_file"):
            try:
                page["text"] = open(item["text_file"], encoding="utf-8").read()
            except OSError:
                page["text"], lost = "", True
        # R1: the earlier versions of this address that were judged (an earlier page text, or its feed summary). An edit is
        # judged only on its new sentences; a version with no new sentence is not sent to the models at all. An earlier
        # version that cannot be read makes anything this page would post a HOLD (F-22), never a page judged as first seen.
        earlier, missing = [x for x in (item.get("earlier_texts") or []) if isinstance(x, str)], False
        for f in item.get("earlier_files") or []:
            try:
                earlier.append(open(f, encoding="utf-8").read())
            except OSError:
                missing = True
        # F-01: T2 is measured from when the channel first stored this address (kept by the page store), for every version.
        page.update(earlier_texts=earlier, earlier_missing=missing, kind=item.get("kind"),
                    first_seen=not earlier and not item.get("changed") and item.get("kind") != "diff",
                    arrived=_iso(item.get("t", now)), first_arrived=_iso(item.get("first_t") or item.get("t", now)),
                    queued_hours=item.get("queued_hours") or 0, old_format=item.get("qv") != QV)
        if not page["text"].strip():
            rec.update(outcome="no text", why="the stored page has no readable text")
            if lost:                                             # F-22: a stored text that cannot be read is told
                self._r8("page text unreadable", page["url"], "the stored text of this page could not be read, so it was not "
                         "judged: %s" % page["url"], now)
            return self._finish(item, rec, now)
        new = None
        if earlier:
            from . import quiet
            new = new_isolated(page["text"], earlier, DIFF_HEADS if item.get("kind") == "diff" else None)
            # The other way round: what the last version said that this one does not (a watched page's change holds added text
            # only, and a feed's summary is not a version of the page).
            gone = [] if item.get("kind") == "diff" or not item.get("changed", True) else new_isolated(earlier[-1], [page["text"]])
            page["removed"] = [x for x in gone or [] if quiet.QUALIFIER.search(x)]
            if new is None or gone is None:                      # F-35: not worked out in time: judged whole, anything it would post HELD
                page["r1_unknown"] = True
            elif page["removed"]:                                # "draft" and the like taken out: read, even if nothing was added
                pass
            elif not new:
                from .pagestore import norm_url
                u0 = item.get("norm") or norm_url(page.get("url") or "")
                with self.lock:
                    held = [e for e in self.addr.get(u0, []) if e.get("outcome") == "hold"]
                if held:                                         # round 10 (B14): text removed from a page with a held event
                    rec.update(outcome="held", why="R1 (B14): the held page changed (no new sentence; text removed or moved)")
                    self._r8("held page changed: %s" % u0, page["url"], "the held page changed: this version adds no sentence "
                             "but differs from the one held (text removed or moved), so it was not judged again. Look at it "
                             "before any post-held: %s\nThe held sentence: %s" % (page["url"], (held[-1].get("sentence") or "")[:300]), now)
                    return self._finish(item, rec, now)
                rec.update(outcome="silent", why="R1: no sentence of this version is new (judged before)")
                return self._finish(item, rec, now)
            elif self.settings.get("page_skip") is True and self._only_around(item, page):                  # repeat readings (21 Dec 2026)
                rec.update(outcome="silent", why="only the parts around the article changed (menus, footer, links to other pages); "
                           "both judges read an earlier version and saw no alert")
                return self._finish(item, rec, now)
            elif len(page["text"]) > CUT and mark_all_new(page["text"][:CUT], new, mark="\x00") == page["text"][:CUT]:
                rec.update(outcome="nothing", why="all the new text is after the first %d characters: not read, listed for the owner" % CUT)
                with self.lock:
                    self.part_read.append([page.get("url") or item["key"], now])
                return self._finish(item, rec, now)
        if not self.has_keys:
            rec.update(outcome="not judged", why="no AI keys on this server")
            self._r8("judge not started", page["url"], "the judges are not started on this server (no AI keys), so this page "
                     "was not judged: %s" % page["url"], now)
            return self._finish(item, rec, now, judged=False)
        ctx, ctx_ok = self._context(item, page)                  # before the prompt: instructions 4.0 show the judges these facts
        fetched = time.strftime("%Y-%m-%d", time.gmtime(item.get("t", now)))
        prompt = fill_prompt(self.tpl, page, fetched, new=new, ctx=ctx)
        models = ["A", "B"]
        reserve, settle = (lambda w: self._reserve(job, w)), (lambda w, real: self._settle(job, w, real))
        worst = worst_case(prompt, models, self.prices)
        if not reserve(worst):
            rec.update(outcome="budget stop", why="month's spending US$%.2f + up to US$%.2f for this page would pass the stop of US$%.2f"
                       % (self.month_spent(now), worst, self.cap()))
            self.counts["budget_stops"] += 1
            self._alarm("budget", "The monthly spending stop of US$%.2f is reached: pages are logged but not judged until next month "
                        "(or until the stop is raised)." % self.cap(), now)
            self._r8("spending stop", page["url"], "the monthly spending stop is reached, so this page was not judged: %s" % page["url"], now)
            return self._finish(item, rec, now, judged=False)
        if self.shadow_on(now):
            if reserve(worst_case(prompt, ["O"], self.prices)):
                models.append("O")
            else:
                rec["opus_skipped"] = "near the monthly spending stop: Opus is dropped first"
        futs = {m: self.pool.submit(one_call, self.call, m, MODELS[m]["model"], prompt, self.prices) for m in models}
        answers, checks = {m: fu.result() for m, fu in futs.items()}, []
        for m, r in answers.items():                             # the money is written by this thread alone, with no call under way
            settle(worst_of(prompt, r["model"], self.prices), r["cost"])
        answers = {m: ask_judge(self.call, m, prompt, self.prices, reserve, settle, first=r) for m, r in answers.items()}
        def ask(m, kind, headline):
            """qc.free's cross-check: judge m on the other judge's words, reserved and paid for like the verdicts."""
            r = ask_judge(self.call, m, free.fill_check(page, fetched, ctx, kind, headline, new=new, by=m), self.prices, reserve, settle)
            checks.append((m, kind, headline, r))
            return r
        d = free.decide(page, answers["A"], answers["B"], ctx, ask)
        return self._decide_and_tell(item, page, rec, d, answers, checks, job, now, ctx_ok)
    def _only_around(self, item, page):
        """Repeat readings: this version differs only outside its article from a version both judges read here with no
        alert seen. Never for an address with any event decided from it or a version that is missing."""
        from .pagestore import norm_url
        u = item.get("norm") or norm_url(page.get("url") or "")
        if item.get("kind") != "page" or not item.get("text_file") or page.get("earlier_missing"):
            return False
        with self.lock:
            if self.addr.get(u):
                return False
            clear = set(self.clear)
        read = []
        for f in item.get("earlier_files") or []:
            try:
                h = hashlib.sha256(open(f, encoding="utf-8").read().encode("utf-8")).hexdigest()[:16]
            except OSError:
                return False
            if "page:%s:%s" % (u, h) in clear:
                read.append(f)
        return bool(read) and only_around_isolated(item["text_file"], read, page["arrived"][:10])
    def _context(self, item, page):
        """(ctx, ok): the state the rules read for this page (qc.quiet.context, supplied by the node), with the events this
        server has decided from the address (R1, F-02). ok False when it could not be read: nothing it would post posts."""
        from .pagestore import norm_url
        from . import quiet
        waiting = self._decided()                                # before the record: one sent meanwhile is then in one or the other
        try:
            ctx = self.context(page) if self.context else {"gov_held": {k: dict(v) for k, v in PUBLISHED.items()},
                                                           "gov_covers": {k: dict(v) for k, v in PUBLISHED_COVERS.items()},
                                                           "gov_country": quiet.config_countries()}
            ok = True
        except Exception:
            ctx, ok = {"plan_unreadable": [quiet.family(page.get("publisher"))]}, False
        u = item.get("norm") or norm_url(page.get("url") or "")
        unsent = {k for k in ctx.get("unsent_pages") or [] if k}  # 22 Dec 2026: what never reached the channel was not posted here either
        with self.lock:                                          # R1 (F-02): events posted (record) and held or silenced (here)
            ctx = dict(ctx, address_events=list(ctx.get("address_events") or []) + [
                           e for e in self.addr.get(u, []) if not (e.get("outcome") == "post" and e.get("key") in unsent)],
                       seen_private=list(self.seen_private),  # round 18 (C)
                       waiting=waiting)
        return ctx, ok
    def _decided(self):
        """The alerts decided and not yet sent, on this server or the other, as the facts show them. A page held by a rule is not one."""
        out = []
        for e in self.waiting():
            if e.get("held") is False and not e.get("hold") and e.get("line") and e.get("qv") == QV:
                k = e.get("kept") or e.get((e.get("writer") or "A").lower()) or {}
                out.append({"organisation": e.get("publisher"), "day": _iso(e.get("t") or 0)[:10], "label": e.get("label"), "headline": e.get("headline"),
                            "type": e.get("news") or k.get("alert"), **{x: k.get(x) or "" for x in ("new_date", "date_first", "date_last")}})
        return out
    def _logged(self, r, parser):
        """One reply as the private log keeps it: the model that gave it, what it said, what it used and cost."""
        a, why = free.read(r, parser)
        out = {"model": r.get("model"), "effort": r.get("effort"), "answer": a, "failed": why, "in": r.get("in", 0), "out": r.get("out", 0),
               "thinking": r.get("think"), "seconds": r.get("s"), "error": r.get("err"), "cut": r.get("cut"), "stop": r.get("stop"),
               "cost": round(r.get("cost", 0.0), 6), "text": (r.get("text") or "")[:4000]}
        if r.get("earlier"):                                     # the refusals before it (`cost` covers them too)
            out["earlier"] = [{"model": x.get("model"), "stop": x.get("stop"), "in": x.get("in", 0), "out": x.get("out", 0),
                               "cost": round(x.get("cost", 0.0), 6)} for x in r["earlier"]]
        return out
    def _decide_and_tell(self, item, page, rec, d, answers, checks, job, now, ctx_ok=True):
        """What qc.free decided (d), carried out: logged, and told to the owner or handed to the posting thread. A hold goes to the
        owner privately with the reason and both answers (through the engine's held list when public, so post-held can post
        it). The switches are read here, after the last call."""
        from . import quiet
        from .pagestore import norm_url
        u = item.get("norm") or norm_url(page.get("url") or "")
        public = self.public()
        live = public and self.is_poster()
        if public and self.hand_over_to():                       # stopped posting meanwhile: handed to the server that posts
            live = True
        if not ctx_ok and d["outcome"] in ("post", "hold"):          # round 14: the reason is told on a hold too
            d["outcome"] = "hold"; d["reasons"] = d["reasons"] + ["the dates and alerts this channel holds could not be read right now"]
        rec["answers"] = {}
        for m, r in answers.items():
            j = d["checks"].get(m) or {}
            x = self._logged(r, free.parse)
            rec["answers"][m] = dict(x, alert=(x["answer"] or {}).get("alert"), passes_checks=not j.get("hold"), why="; ".join(j.get("hold") or []),
                                     status=j.get("status"), shadow=bool(MODELS[m].get("shadow")))
        rec["checks"] = [dict(self._logged(r, free.parse_check), by=m, label=kind, headline=h) for m, kind, h, r in checks]
        calls = list(answers.items()) + [(m, r) for m, _, _, r in checks]
        rec.update(decision={"post": d["outcome"] == "post", "outcome": d["outcome"], "type": d.get("type"), "why": "; ".join(d["reasons"]),
                             "reasons": d["reasons"], "label": d.get("label"), "headline": d.get("headline")},
                   cost=round(job["spent"], 6), seconds=round(max([a.get("s") or 0 for a in answers.values()] + [0]), 2))
        for m, r in calls:
            if r.get("http") in ("401", "403"):
                self._alarm("key-" + MODELS[m]["api"], "The %s service refused the key (http %s). Nothing is judged until the key is replaced."
                            % (MODELS[m]["api"], r["http"]), now)
        with self.lock:
            if d.get("old_page"):
                pass                                          # over 30 days old: the private log only, not even the daily lists
            elif d["outcome"] == "silent":
                if all(c["status"] == "none" for c in d["checks"].values()):
                    if item.get("kind") == "page":
                        self.clear[item["key"]] = now         # repeat readings: a later version may be compared with this one
                    if len(page["text"]) > CUT:
                        self.part_read.append([page.get("url") or item["key"], now])
                    if any(c["answer"]["repeats"] == "YES" for c in d["checks"].values()):
                        self.repeated.append([page.get("url") or item["key"], now])
                else:                                         # one judge unsure, the other silent
                    self.lone.append([page.get("url") or item.get("key"), now])
            # Round 16 (item 9): a judged page never writes a held date. A date is held only from a public post (the signed
            # record, which quiet.company_dates reads) or by the owner's hand; a page that ends HOLD or SILENT, or is held
            # later by the engine (stop switch, same event) or by a failed context read, writes nothing. The announced list
            # is kept only for dates other servers already sent and for the owner's removals (forget).
            for e in free.remembered(page, d, _iso(now)[:10]):
                self._remember(u, dict(e, private=not public, key=item["key"]))   # round 21 (10b): seen while private
            if d["outcome"] == "post" and not public:          # round 18 (C): private would-post: remembered to HOLD a repeat
                for x in quiet.private_seen(page, d, _iso(now)[:10]):
                    self._seen_private(x)
        line = fill.render(d["label"], d["headline"]) if d.get("headline") else None
        if line is not None:
            rec["would_post"] = line.replace("\nSource", "\nSource: %s" % page["url"])
        rec["outcome"] = {"post": "would post", "hold": "held", "silent": "nothing"}[d["outcome"]]
        detail = free.describe(d, page)
        # 22 Dec 2026 (bar B): the alert is on this disk first; then one message tells the other server both that the page is
        # done and what waits because of it. So the page is never known as done without its alert.
        mine = self._hand_to_poster(item, page, d, answers, checks, detail, line, now) if live and d["outcome"] != "silent" else None
        out = self._finish(item, rec, now, waiting=mine)
        if d["outcome"] == "hold" and line is None:              # nothing a typed yes could post: the page and the reason
            kind = d.get("failure_kind")
            text = "%s\n\n%s" % ("; ".join(d["reasons"]), detail)
            if kind:
                self._r8(kind, page["url"], text, now)
            elif not live:
                self.notify("[judge, private] HELD, NOT POSTED: %s" % text)
        if line is None or d["outcome"] == "silent":
            with self.lock:
                self._save()
            return out
        tag = line.split("\n")[0]
        if tag in self.sent:                                     # F1: told, never a reason on its own to drop an alert
            rec["already_sent"] = True
        if tag in self.sent and not live:    # (public: the engine tells it, once: F-41)
            self.notify("[judge, private] NOTE: this headline was sent before (%s). The wording alone no longer blocks it: the "
                        "same-event check decides. Page: %s" % (tag, page["url"]))
        if live:
            with self.lock:                                      # public: already with the posting thread (_hand_to_poster)
                self.sent.append(tag); self.counts["queued_public"] = self.counts.get("queued_public", 0) + 1
        else:
            with self.lock:
                self.sent.append(tag)
                k = "would_post" if d["outcome"] == "post" else "held"             # F-47: a hold is not counted as a would-post
                self.counts[k] = self.counts.get(k, 0) + 1
            if d["outcome"] == "hold":
                self.notify("PRIVATE, NOT POSTED. HELD by a rule: %s\n\nThe alert it would be:\n%s\n\n%s" % ("; ".join(d["reasons"]), rec["would_post"], detail))
            else:
                self.notify("PRIVATE, NOT POSTED. The judge would have posted this:\n\n%s\n\n%s, \"%s\". Sonnet: %s. Astra: %s."
                            % (rec["would_post"], page["publisher"], page["title"][:120], *(d["checks"][m]["answer"]["verdict"] for m in "AB")))
        with self.lock:
            self._save()
        return out
    def _hand_to_poster(self, item, page, d, answers, checks, detail, line, now):
        """Public: handed to the posting thread, which puts it in the signed record and the channel (or holds it: a rule's hold,
        the same event, or the stop switch) and sends Harvey a private copy. This thread never posts. Returns the waiting
        alert as it is on the disk."""
        if line is None:
            # F-37: into the engine's held list too, so `held` shows it; post-held refuses it (there is no alert to post).
            # A failure is told by a rate-limited message, so the engine does not tell it again.
            return self._outbox({"key": item["key"], "line": None, "hold_only": True, "page_key": item["key"], "t": now, "target": item.get("target"),
                                 "publisher": page["publisher"], "title": page["title"], "url": page["url"], "hold": "; ".join(d["reasons"]),
                                 "held": True, "qv": QV,
                                 "detail": detail, "tell": not d.get("failure_kind")}, "hold\n" + item["key"])
        tag = line.split("\n")[0]
        a, b = d["checks"]["A"]["answer"], d["checks"]["B"]["answer"]
        # "writer": whose answer the record keeps the date and thing from (the judge whose words are posted); "news": its kind
        entry = {"key": item["key"], "line": tag, "page_key": item["key"], "label": d["label"], "headline": d["headline"], "t": now,
                 "target": item.get("target"), "publisher": page["publisher"], "title": page["title"], "url": page["url"], "text": page["text"],
                 "a": a, "b": b, "a_type": a.get("alert"), "b_type": b.get("alert"), "score": None,
                 "writer": d["writer"], "news": d["answer"]["alert"], "models": {m: answers[m]["model"] for m in ("A", "B")},
                 "checked": [{"by": m, "model": r["model"], "check": (free.read(r, free.parse_check)[0] or {}).get("check") or "failed"}
                             for m, _, _, r in checks],
                 "kept": d["answer"], "prompt": PROMPT_SHA, "check_prompt": CHECK_SHA, "rules": RULES_SHA, "score_table": SCORE_SHA,
                 "hold": "; ".join(d["reasons"]) if d["outcome"] == "hold" else None, "detail": detail,
                 "held": d["outcome"] == "hold", "qv": QV}           # S8: an explicit flag; M2: this version's format
        return self._outbox(entry, tag + "\n" + item["key"])
    def _outbox(self, entry, name):
        i = hashlib.sha256(name.encode("utf-8")).hexdigest()[:24]
        self._write_entry(self.outbox, i, entry)
        return dict(entry, id=i)
    def heartbeat(self, now=None, every=300.0):
        """Every server, posting or not, repeats its own spending this month to the others every few minutes, so a server
        that takes over knows the month's total even if a report after a page was lost."""
        now = self.clock() if now is None else now
        if now - self.last_beat < every:
            return False
        self.last_beat = now
        if self.is_poster():
            with self.lock:
                self._r8_flush(now); self._save()
        mon = self.month(now)
        try:
            with self.lock:
                share = self._share()
            self.send_peers(dict({"type": "judged", "from": self.me, "keys": {}, "urls": {}, "month": mon, "spent": self.spent.get(self.me, {}).get(mon, 0.0)},
                                 **share))
        except Exception:
            pass
        return True
    def _finish(self, item, rec, now, judged=True, waiting=None):
        with self.lock:
            mon = self.month(now)
            mine = self.spent.setdefault(self.me, {})
            rec["month_spent"] = round(self.month_spent(now), 4)
            url = item.get("norm") or item.get("url")
            if judged:
                self.done[item["key"]] = now                     # (addresses are kept only from other servers' reports)
                self.counts["judged"] += 1
            self._log(rec); self._save()
            msg = dict({"type": "judged", "from": self.me, "keys": {item["key"]: now} if judged else {}, "urls": {url: now} if judged and url else {},
                        "month": mon, "spent": mine.get(mon, 0.0)}, **self._share(recent=[url]))
            if waiting and waiting["id"] not in {e["id"] for e in msg["waiting"]}:
                msg["waiting"].append(waiting)                   # sent on by the posting thread meanwhile: still named with its page
        try:
            self.send_peers(msg)
        except Exception:
            pass
        return rec
    # -- public alerts: read and cleared by the posting thread only --------------------------------------------------
    def outbox_items(self):
        out, old, ended = [], [], {}
        for n in sorted(os.listdir(self.outbox)):
            if n.endswith(".json"):
                try:
                    e = json.load(open(os.path.join(self.outbox, n), encoding="utf-8"))
                except Exception:                                  # unreadable: set aside and said, never left to block or vanish
                    try:
                        os.replace(os.path.join(self.outbox, n), os.path.join(self.outbox, n + ".unreadable"))
                    except OSError:
                        pass
                    self.notify("[judge, private] A waiting alert could not be read and was set aside (%s); nothing was posted." % n)
                    continue
                if not isinstance(e, dict) or e.get("qv") != QV:
                    # M2 (round 4): written by an older version (before this install). Never published: moved aside to
                    # outbox/old-format/ and listed for the owner in one message.
                    d = os.path.join(self.outbox, "old-format")
                    os.makedirs(d, exist_ok=True)
                    try:
                        os.replace(os.path.join(self.outbox, n), os.path.join(d, n))
                    except OSError:
                        continue
                    e = e if isinstance(e, dict) else {}
                    ended[n[:-5]] = self.clock()
                    old.append("%s (%s)" % (str(e.get("line") or "?")[:200], str(e.get("url") or n)[:200]))
                    with self.lock:
                        self._log({"t": _iso(self.clock()), "server": self.me, "key": e.get("key"), "url": e.get("url"),
                                   "outcome": "set aside, older format", "line": e.get("line")})
                    continue
                out.append(dict(e, _file=n))
        if old:
            with self.lock:                                        # settled, so the other server's copy is dropped and not told again
                self.settled.update(ended); self._save()
            self._tell_peers({"settled": ended})
            self.notify("[judge, private] NOT POSTED: %d alert(s) waiting from before this install, in the older format, were set "
                        "aside and will never be posted (outbox/old-format/):\n%s" % (len(old), "\n".join(old[:30])) +
                        ("\n(and %d more)" % (len(old) - 30) if len(old) > 30 else ""))
        return sorted(out, key=lambda e: e.get("t", 0))
    def outbox_done(self, entry, outcome, alert_id=None, now=None):
        now = self.clock() if now is None else now
        try:
            os.replace(os.path.join(self.outbox, entry["_file"]), os.path.join(self.outbox, entry["_file"] + "." + outcome.split()[0]))
        except OSError:
            pass
        with self.lock:
            if outcome.startswith("posted"):
                self.counts["posted_public"] = self.counts.get("posted_public", 0) + 1
            # Round 19 (4): a would-post handed over while public that ends with nothing sent (the stop switch held it past a
            # day, public posting was switched off, or this server stopped posting) is remembered like a private would-post:
            # its one use is to HOLD a later repeat.
            from . import quiet
            if outcome.startswith(UNSENT) and entry.get("line") and not entry.get("hold") and not entry.get("hold_only") \
                    and isinstance(entry.get("a"), dict) and isinstance(entry.get("b"), dict):
                self._seen_private(quiet.seen_entry(entry.get("publisher") or "", entry["a"], entry["b"], entry.get("url"), _iso(now)[:10], kept=entry.get("kept")))
                # Round 23 (G): the address no longer counts as POSTED (a later version would be silenced as "already
                # posted"): its events are marked as seen privately, so a later version is HELD, never silent
                from .pagestore import norm_url
                for e in self.addr.get(entry.get("norm") or norm_url(entry.get("url") or ""), []):
                    if e.get("outcome") == "post":
                        e["private"] = True
            self._log({"t": _iso(now), "server": self.me, "key": entry.get("key"), "url": entry.get("url"), "outcome": outcome,
                       "alert": alert_id, "line": entry.get("line")})
            i = str(entry["_file"])[:-5]
            ended = {i: now} if alert_id is None and not outcome.startswith("already in the record") else {}
            self.settled.update(ended)
            self._save()
        if ended:                                                # posted ones are known by the record, which the other server
            self._tell_peers({"settled": ended})                 # holds too: a lost message then never loses the alert
    def status(self, now=None):
        return {"keys": self.has_keys, "public": self.public(), "waiting_to_post": len([n for n in os.listdir(self.outbox) if n.endswith(".json")]), "month": self.month(now), "month_spent": round(self.month_spent(now), 2), "cap": self.cap(),
                "shadow_until": self.settings.get("shadow_until") if SHADOW_READER else None, "shadow_on": self.shadow_on(now),
                "shadow": "on" if SHADOW_READER else "off (two models only)", "counts": dict(self.counts)}

UNSENT = ("dropped", "private again", "not posted, this server stopped")   # round 19 (4): outbox endings with nothing sent

def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))

class OwnerOnly:
    """The only way the judge can send anything: to the owner's private chat. A channel or any other chat is refused."""
    def __init__(self, post, owner):
        self._post, self.owner = post, owner
    def __call__(self, text):
        return self._post(self.owner, text)
    def to(self, chat, text):
        if chat != self.owner:
            raise PermissionError("the judge may send only to the owner's private chat")
        return self._post(chat, text)

def report(workdir, me, max_text=300):
    """What the judge did on this server since install, from its private log: pages judged, every page either judge said
    yes to (both answers), would-be and posted alerts, errors, spending. Plain text; no key is in the log."""
    p = os.path.join(workdir, "judge", "log.jsonl")
    rows = []
    if os.path.exists(p):
        for l in open(p, encoding="utf-8"):
            try:
                rows.append(json.loads(l))
            except Exception:
                pass
    st = json.load(open(os.path.join(workdir, "judge", "state.json"))) if os.path.exists(os.path.join(workdir, "judge", "state.json")) else {}
    out = ["== %s: the judge's private log, %s to %s ==" % (me, rows[0]["t"] if rows else "-", rows[-1]["t"] if rows else "-")]
    from collections import Counter
    c = Counter(r.get("outcome") for r in rows)
    judged = [r for r in rows if r.get("answers")]
    out.append("pages judged here (models called): %d. Outcomes: %s" % (len(judged), ", ".join("%s %d" % (k, v) for k, v in sorted(c.items(), key=lambda x: -x[1])) or "none"))
    errs = [(r, m, a) for r in judged for m, a in list(r["answers"].items()) + [(c["by"] + " (check)", c) for c in r.get("checks") or []]
            if a.get("error") or a.get("cut") or a.get("failed")]
    out.append("errors, timeouts or answers not ending normally: %d" % len(errs))
    for r, m, a in errs[:20]:
        out.append("  %s %s %s %s: %s" % (r["t"], m, (r.get("title") or "")[:60], r.get("url"), a.get("error") or (
            "cut short (%s)" % a.get("stop") if a.get("cut") else a["failed"])))
    spent = st.get("spent") or {}
    out.append("spending (US$), each server's own total as last heard here: %s" % (
        "; ".join("%s %s" % (srv, ", ".join("%s %.2f" % (mo, v) for mo, v in sorted(ms.items()))) for srv, ms in sorted(spent.items())) or "none"))
    wants = lambda x: x.get("alert") not in (None, "NONE") or (x.get("answer") or {}).get("verdict") == "HOLD"
    yes = [r for r in judged if any(wants(r["answers"].get(m) or {}) for m in ("A", "B"))]
    out.append("")
    out.append("Every page Sonnet or Astra said yes to (%d):" % len(yes))
    for r in yes:
        out.append("- %s | %s | %s | %s" % (r["t"], r.get("publisher"), (r.get("title") or "")[:90], r.get("url")))
        for m, name in (("A", "Sonnet"), ("B", "Astra"), ("O", "Opus, logged only")):
            a = r["answers"].get(m)
            if not a:
                continue
            ans = a.get("answer") or {}
            if ans.get("verdict"):                               # instructions 5: the judge's own verdict and headline
                name = "%s: %s" % (name, ans["verdict"])
                if ans.get("headline"):
                    name += ' "%s"' % ans["headline"][:max_text]
            out.append("    %s: %s%s; sentence: \"%s\"; dates %s -> %s" % (name, ans.get("alert"), "" if a.get("passes_checks") else " (failed checks: %s)" % a.get("why"),
                       (ans.get("sentence") or "")[:max_text], onepost.say(ans, "old"), onepost.say(ans)))
        for c in r.get("checks") or []:
            k = c.get("answer") or {}
            out.append('    %s checked "%s": %s%s' % ({"A": "Sonnet", "B": "Astra"}.get(c.get("by")), (c.get("headline") or "")[:max_text], k.get("check") or
                       "failed (%s)" % c.get("failed"), "".join(", %s" % k[x] for x in ("headline", "why") if k.get(x))))
        dec = r.get("decision") or {}
        out.append("    decision: %s (%s); outcome: %s%s" % ("post" if dec.get("post") else "nothing", dec.get("why"), r.get("outcome"),
                   ("; line: " + r["would_post"].split("\n")[0]) if r.get("would_post") else ""))
    lines = [r for r in rows if r.get("would_post") or r.get("outcome", "").startswith("posted")]
    out.append("")
    out.append("Would-be or posted alerts (%d):" % len(lines))
    for r in lines:
        out.append("- %s %s%s" % (r["t"], (r.get("would_post") or r.get("line") or "").split("\n")[0], ("  [posted as %s]" % r["alert"]) if r.get("alert") else ""))
    return "\n".join(out)

def settings_path(nc):
    return nc.get("judge_file") or os.path.join(os.path.dirname(nc.get("token_file") or "/etc/qc/bot_token"), "judge.json")

def settings_for(nc):
    d = os.path.dirname(nc.get("token_file") or "/etc/qc/bot_token")
    path = settings_path(nc)
    s = json.load(open(path)) if os.path.exists(path) else None
    keys = {"anthropic": read_key(nc.get("anthropic_key_file") or os.path.join(d, "anthropic_key")),
            "openai": read_key(nc.get("openai_key_file") or os.path.join(d, "openai_key"))}
    return s, keys

# ---------------------------------------------------------------------------------------------------- command line
def accept(nc, pages_file, out_file, yes=False, cap=12.0, caller=None, log=print, models=ACTIVE):
    """Acceptance run: each judge's verdict on the given pages, asked with the live judge's own instructions, prices and stand-in
    (fill_prompt, ask_judge), with no queue, no Telegram and no effect on the month's spending. Every answer goes to out_file.
    A question starts only when its worst case (a refusal and the stand-in included) fits under the limit."""
    settings, keys = settings_for(nc)
    tpl = template()
    prices = dict(PRICES, **((settings or {}).get("prices") or {}))
    call = caller or Caller(keys)
    pages = json.load(open(pages_file))
    pages = pages["pages"] if isinstance(pages, dict) else pages
    store = json.load(open(out_file)) if os.path.exists(out_file) else {"answers": {}, "meta": {}}
    bad = lambda r: r.get("err") or r.get("cut")
    todo = [(p, m) for p in pages for m in models
            if p["id"] + "|" + m not in store["answers"] or bad(store["answers"][p["id"] + "|" + m])]    # errors are asked again
    if not todo:
        log("acceptance run: already complete, %d answers" % len(store["answers"])); return store
    if not yes:
        log("Nothing sent: --yes not given."); return store
    if store.get("meta", {}).get("prompt", PROMPT_SHA) != PROMPT_SHA or store.get("meta", {}).get("rules", RULES_SHA) != RULES_SHA:
        log("STOPPED: %s holds answers to other instructions. Give a new file." % out_file); return store
    # answers asked again: their earlier cost still counts, as does a call that was under way when an earlier run was stopped
    total = store.get("meta", {}).get("cost", 0.0) + store.get("meta", {}).get("reserved", 0.0)
    def save():                                               # written whole, then renamed: never half a file
        store["meta"] = {"cost": round(total, 6), "reserved": round(sum(f[1] for f in futs), 6), "models": MODELS, "prompt": PROMPT_SHA, "rules": RULES_SHA}
        with open(out_file + ".tmp", "w") as f:
            json.dump(store, f)
        os.replace(out_file + ".tmp", out_file)
    # S12 (round 4): the facts block of the live judge's default state (the government deadlines published), never "nothing held".
    from . import quiet
    actx = {"gov_held": {k: dict(v) for k, v in PUBLISHED.items()}, "gov_covers": {k: dict(v) for k, v in PUBLISHED_COVERS.items()},
            "gov_country": quiet.config_countries()}
    prompts = {p["id"]: fill_prompt(tpl, p, "2026-12-03", ctx=actx) for p in pages}
    futs, i = [], 0
    def one(p, m):
        return p, m, ask_judge(call, m, prompts[p["id"]], prices, lambda w: True, lambda w, real: None)     # reserved below, whole
    with ThreadPoolExecutor(8) as pool:
        while i < len(todo) or futs:
            while i < len(todo) and len(futs) < 8:
                p, m = todo[i]
                w = sum(worst_of(prompts[p["id"]], x, prices) for x in names(m))
                if total + sum(f[1] for f in futs) + w > cap:
                    break
                futs.append([None, w]); save()                    # on disk before the call is made
                futs[-1][0] = pool.submit(one, p, m); i += 1
            if not futs:
                log("STOPPED at the US$%.2f limit of the acceptance run: %d calls not made." % (cap, len(todo) - i)); break
            p, m, r = futs[0][0].result()
            futs.pop(0)
            total += r["cost"]
            store["answers"][p["id"] + "|" + m] = r
            save()                                                # after every answer: what was spent is never forgotten
            if len(store["answers"]) % 30 == 0:
                log("  %d answers, US$%.2f" % (len(store["answers"]), total))
    save()
    log("acceptance run: %d answers, US$%.2f" % (len(store["answers"]), total))
    return store

def main(argv):
    if len(argv) < 3:
        print(__doc__); return 64
    cmd, nc = argv[1], json.load(open(argv[2]))
    settings, keys = settings_for(nc)
    if cmd == "keycheck":
        r = Caller(keys).check_keys()
        names = {"anthropic": "Anthropic key", "openai": "OpenAI key"}
        for api in ("anthropic", "openai"):
            print("%s: %s: %s" % (nc["me"], names[api], r[api]))
        return 0 if all(v.startswith("accepted (") for v in r.values()) else 1
    if cmd == "status":
        p = os.path.join(nc["workdir"], "judge", "state.json")
        s = json.load(open(p)) if os.path.exists(p) else {}
        print(json.dumps(s.get("counts", {})))
        return 0
    if cmd == "accept":
        models = next((a.split("=", 1)[1] for a in argv if a.startswith("--models=")), "".join(ACTIVE))
        cap = float(next((a.split("=", 1)[1] for a in argv if a.startswith("--cap=")), "12"))
        accept(nc, argv[3], argv[4], yes="--yes" in argv, cap=min(cap, 12.0), models=tuple(m for m in models if m in ACTIVE))
        return 0
    if cmd == "report":
        print(report(nc["workdir"], nc["me"]))
        return 0
    print(__doc__); return 64

if __name__ == "__main__":
    sys.exit(main(sys.argv))
