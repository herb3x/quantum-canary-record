"""The model judge, PRIVATE mode (step 11, 4 Dec). It reads each new or changed page the page store keeps, asks two AI
models (A Sonnet 5.5 and B gpt-6.2-astra, both at effort "high") the questions of judge instructions 3.2, and writes the
answers, the decision, the score and the cost to a private log. When both agree and the templates produce a line, it sends
Harvey the alert it WOULD have posted, as a private Telegram message marked as such. Opus 5.5 (effort "medium") also
reads every page for the first month and is logged only: it never affects a decision.

It cannot post. It is given one function to send a message, and that function sends only to the owner's private chat.
It never writes the record, the evidence or the observation log (those are what the publisher makes public).

Safety (each has a test that fails without it, tests/test_judge_live.py): an error, a timeout, a refused or cut-off answer,
or the two models disagreeing means nothing is sent and a private line is logged; a monthly spending stop; only the
server that is posting calls the models; a page judged by one server is not paid for again by another; the keys are read
from files readable only by the program and never printed or logged.

Reading rules and checks are those of the patch test (tools/judge_v3_2/qc_judge32.py), copied here unchanged:
the answer is the last JSON object with "alert"; the quoted sentence and scope words must be on the page; joint calls need
two watched signers; a date alert needs both models' dates to agree; the dated repeat list, which does not silence a page
that itself moves a deadline earlier.

  python -m qc.judge keycheck <node.json>             are the two keys accepted? (a free request to each service)
  python -m qc.judge status <node.json>
  python -m qc.judge accept <node.json> <pages.json> <out.json> [--yes]    acceptance run on given pages (costs money)"""
import os, re, sys, json, time, hashlib, threading, urllib.request, urllib.error, email.utils
from concurrent.futures import ThreadPoolExecutor
from . import fill
from . import score_table_v2

HERE = os.path.dirname(os.path.abspath(__file__))
PROMPT_FILE, PROMPT_SHA = os.path.join(HERE, "judge_prompt_v3_2.txt"), "d09ff405a28a5f48"
SCORE_SHA = "49afb4eecdbd363f"
TYPES = ("AHEAD_OF_SCHEDULE", "MIGRATION_MILESTONE", "CALL_TO_MIGRATE_NOW")
WATCHED = ("Google, Microsoft, Cloudflare, OpenAI, Anthropic, Let's Encrypt, CA/Browser Forum, CCADB, NSA, NIST, "
           "Department of War (formerly Department of Defense), GSA, White House (including OMB), UK NCSC, Bitcoin")
CUT = 60000
MAX_OUT = 16000
MODELS = {"A": {"model": "claude-sonnet-5-5", "api": "anthropic", "effort": "high"},
          "B": {"model": "gpt-6.2-astra", "api": "openai", "effort": "high"},
          "O": {"model": "claude-opus-5-5", "api": "anthropic", "effort": "medium", "shadow": True}}
# US$ per million tokens, input and output, read on the providers' own pages on 4 Dec 2026. judge.json may override.
PRICES = {"claude-sonnet-5-5": [2.0, 10.0], "gpt-6.2-astra": [8.0, 40.0], "claude-opus-5-5": [4.0, 20.0]}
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
ALIASES = {"google": "Google", "microsoft": "Microsoft", "cloudflare": "Cloudflare", "openai": "OpenAI", "anthropic": "Anthropic",
           "let's encrypt": "Let's Encrypt", "isrg": "Let's Encrypt", "ca/browser forum": "CA/Browser Forum", "ccadb": "CCADB",
           "nsa": "NSA", "national security agency": "NSA", "nist": "NIST", "department of war": "Department of War",
           "department of defense": "Department of War", "gsa": "GSA", "general services administration": "GSA",
           "white house": "White House", "omb": "White House", "office of management and budget": "White House",
           "ncsc": "UK NCSC", "uk ncsc": "UK NCSC", "bitcoin": "Bitcoin"}
EXPIRE = 24 * 3600            # a queued page older than this when a server takes over posting is logged, not judged
SAME_URL_WINDOW = 3600        # a page another server judged up to an hour before this server stored it counts as judged

def sha16(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]

def template():
    if sha16(PROMPT_FILE) != PROMPT_SHA:
        raise RuntimeError("judge instructions fingerprint does not match %s" % PROMPT_SHA)
    if sha16(score_table_v2.__file__) != SCORE_SHA:
        raise RuntimeError("score table fingerprint does not match %s" % SCORE_SHA)
    return open(PROMPT_FILE, encoding="utf-8").read()

# ---------------------------------------------------------------------------------------------------- the patch test's rules
def fill_prompt(tpl, page, fetched):
    """One pass over the template, so text inside a page can never be taken for a placeholder."""
    clean = lambda x: re.sub(r"(?i)</?page>", "[tag removed]", x or "")
    v = {"PUBLISHER": page["publisher"], "GOV": page["gov"], "WATCHED": WATCHED, "FETCHED": fetched,
         "TITLE": clean(page["title"]), "BODY": clean(page["text"][:CUT])}
    return re.sub(r"\{(PUBLISHER|GOV|WATCHED|FETCHED|TITLE|BODY)\}", lambda m: v[m.group(1)], tpl)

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
    t = (text or "").strip()
    m = re.fullmatch(r"```[a-zA-Z]*\s*\n?(.*?)\n?\s*```", t, re.S)
    alone = m.group(1).strip() if m else t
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
        watched = {ALIASES.get(norm(n)) for n in names if norm(n) in hay and ALIASES.get(norm(n))}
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
    def __call__(self, m, prompt):
        spec = MODELS[m]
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
        if api == "anthropic":
            text = "".join(c.get("text", "") for c in d.get("content", []) if c.get("type") == "text")
            return {"text": text, "s": secs, "in": u.get("input_tokens", 0), "out": u.get("output_tokens", 0), "think": det.get("thinking_tokens"),
                    "effort": spec["effort"], "cut": d.get("stop_reason") != "end_turn", "stop": d.get("stop_reason")}
        text = "".join(c.get("text", "") for item in d.get("output", []) if item.get("type") == "message"
                       for c in item.get("content", []) if c.get("type") == "output_text")
        reason = (d.get("incomplete_details") or {}).get("reason")
        return {"text": text, "s": secs, "in": u.get("input_tokens", 0), "out": u.get("output_tokens", 0), "think": det.get("reasoning_tokens"),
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
                    want = sorted({v["model"] for v in MODELS.values() if v["api"] == api})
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
        return (len(prompt) * 0.4 * p[0] + MAX_OUT * p[1]) / 1e6
    return (rec.get("in", 0) * p[0] + rec.get("out", 0) * p[1]) / 1e6

def worst_case(prompt, models, prices):
    return sum((0.4 * len(prompt) * prices[MODELS[m]["model"]][0] + MAX_OUT * prices[MODELS[m]["model"]][1]) / 1e6 for m in models)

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
                 is_poster=lambda: True):
        self.me, self.settings, self.clock, self.is_poster = me, settings, clock, is_poster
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
        self.notify = lambda text: raw_notify(self._scrub(text))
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
        self.pool = ThreadPoolExecutor(3)
        self.outbox = os.path.join(self.dir, "outbox")                       # public alerts waiting for the posting thread
        os.makedirs(self.outbox, exist_ok=True)
        if self.settings_file:
            self.reload()                                              # the file as it is now, not as it was when first read
        if self.pending:                              # stopped mid-call: the reservation stays counted; the page is not paid for twice
            self._log({"t": _iso(self.clock()), "server": self.me, "key": self.pending.get("key"), "url": self.pending.get("url"),
                       "outcome": "interrupted", "why": "the program stopped while the models were answering; up to US$%.2f counted as spent; "
                       "the page is not judged again" % self.pending.get("reserved", 0.0)})
            self.pending = None; self._save()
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
        until = self.settings.get("shadow_until")
        return bool(until) and time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock() if now is None else now)) < until
    def _save(self):
        tmp = self.state_file + ".tmp"
        cut = self.clock() - 30 * 86400                     # forget what is a month old: the queue expires after a day anyway
        self.done = {k: v for k, v in self.done.items() if v >= cut}
        self.urls = {k: v for k, v in self.urls.items() if v >= cut}
        json.dump({"offset": self.offset, "done": self.done, "urls": self.urls, "spent": self.spent, "sent": self.sent[-2000:], "pending": self.pending,
                   "alarmed": self.alarmed, "counts": self.counts}, open(tmp, "w"))
        os.replace(tmp, self.state_file)
    def _scrub(self, s):
        for k in self._secrets:
            s = s.replace(k, "[key]")
        return s
    def _log(self, rec):
        with open(os.path.join(self.dir, "log.jsonl"), "a") as f:
            f.write(self._scrub(json.dumps(rec, sort_keys=True, ensure_ascii=False)) + "\n")
    def on_peer(self, m):
        """Another server judged pages: never pay for them again, and count its spending against the month's stop."""
        with self.lock:
            for k, t in (m.get("keys") or {}).items():
                self.done[k] = max(self.done.get(k, 0), t)
            for u, t in (m.get("urls") or {}).items():
                self.urls[u] = max(self.urls.get(u, 0), t)
            frm, mon = m.get("from"), m.get("month")
            if frm and mon and frm != self.me:
                self.spent.setdefault(frm, {})[mon] = max(self.spent.get(frm, {}).get(mon, 0.0), float(m.get("spent") or 0.0))
            self._save()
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
            return json.loads(line.decode("utf-8"))
        except Exception:
            return {"bad": True}
    def step(self, is_poster, now=None):
        """Judge at most one queued page. Only the server that is posting calls the models. Returns the log line or None."""
        if not is_poster:
            return None
        now = self.clock() if now is None else now
        with self.lock:
            item = self._next()
            if item is None:
                return None
            if item.get("bad"):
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
                rec = {"t": _iso(now), "server": self.me, "key": key, "url": item.get("url"), "outcome": "expired",
                       "why": "queued more than a day before this server started posting"}
                self.counts["expired"] += 1; self._log(rec); self._save()
                return rec
        return self._judge(item, now)
    def _judge(self, item, now):
        page = {"publisher": item["publisher"], "gov": item["gov"], "title": item.get("title") or "", "text": item.get("text") or "",
                "date": item.get("date") or "", "url": item.get("url")}
        if not page["text"] and item.get("text_file"):
            try:
                page["text"] = open(item["text_file"], encoding="utf-8").read()
            except OSError:
                page["text"] = ""
        rec = {"t": _iso(now), "server": self.me, "key": item["key"], "url": item.get("url"), "kind": item.get("kind"),
               "target": item.get("target"), "publisher": page["publisher"], "title": page["title"][:200]}
        if not page["text"].strip():
            rec.update(outcome="no text", why="the stored page has no readable text")
            return self._finish(item, rec, now, 0.0)
        if not self.has_keys:
            rec.update(outcome="not judged", why="no AI keys on this server")
            return self._finish(item, rec, now, 0.0, judged=False)
        prompt = fill_prompt(self.tpl, page, time.strftime("%Y-%m-%d", time.gmtime(item.get("t", now))))
        models = ["A", "B"]
        worst = worst_case(prompt, models, self.prices)
        if self.cap() <= 0 or self.month_spent(now) + worst > self.cap():
            rec.update(outcome="budget stop", why="month's spending US$%.2f + up to US$%.2f for this page would pass the stop of US$%.2f"
                       % (self.month_spent(now), worst, self.cap()))
            self.counts["budget_stops"] += 1
            self._alarm("budget", "The monthly spending stop of US$%.2f is reached: pages are logged but not judged until next month "
                        "(or until the stop is raised)." % self.cap(), now)
            return self._finish(item, rec, now, 0.0, judged=False)
        if self.shadow_on(now):
            if self.month_spent(now) + worst_case(prompt, ["A", "B", "O"], self.prices) <= self.cap():
                models.append("O")
            else:
                rec["opus_skipped"] = "near the monthly spending stop: Opus is dropped first"
        worst = worst_case(prompt, models, self.prices)
        mon = self.month(now)
        with self.lock:                                          # counted before the calls, so a stop mid-call cannot hide spending
            mine = self.spent.setdefault(self.me, {})
            mine[mon] = round(mine.get(mon, 0.0) + worst, 6)
            self.pending = {"key": item["key"], "url": item.get("url"), "reserved": round(worst, 6), "month": mon}
            self._save()
        futs = {m: self.pool.submit(self.call, m, prompt) for m in models}
        answers = {}
        for m, fu in futs.items():
            try:
                answers[m] = fu.result()
            except Exception as e:
                answers[m] = {"err": type(e).__name__, "s": 0.0, "in": 0, "out": 0, "unknown_cost": True}
        spent = sum(cost(answers[m], MODELS[m]["model"], self.prices, prompt) for m in answers)
        with self.lock:                                          # the reservation becomes the real cost
            mine[mon] = round(mine.get(mon, 0.0) - worst + spent, 6)
            self.pending = None
            self._save()
        try:
            return self._decide_and_tell(item, page, rec, answers, models, spent, now)
        except Exception as e:                                   # a fault in the checks: nothing is sent; the page is logged with its cost
            rec.update(outcome="nothing", why="error in the checks: %s" % type(e).__name__, cost=round(spent, 6))
            return self._finish(item, rec, now, 0.0)
    def _decide_and_tell(self, item, page, rec, answers, models, spent, now):
        tracked = None
        try:
            tracked = self.tracked(page["publisher"])
        except Exception:
            tracked = None
        d = decide(page, answers["A"], answers["B"], tracked)
        rec["answers"] = {}
        for m in models:
            r, j = answers[m], (d["a"] if m == "A" else d["b"] if m == "B" else check(answers[m], page))
            rec["answers"][m] = {"model": MODELS[m]["model"], "effort": r.get("effort"), "alert": (j["answer"] or {}).get("alert"),
                                 "passes_checks": j["yes"], "why": j["why"], "answer": j["answer"], "reasons_skipped": j["skipped"],
                                 "in": r.get("in", 0), "out": r.get("out", 0), "thinking": r.get("think"), "seconds": r.get("s"),
                                 "error": r.get("err"), "cut": r.get("cut"), "stop": r.get("stop"), "cost": round(cost(r, MODELS[m]["model"], self.prices, None), 6),
                                 "shadow": bool(MODELS[m].get("shadow")), "text": (r.get("text") or "")[:4000]}
        rec.update(decision={"post": d["post"], "type": d["type"], "why": d["why"], "date_rule_stopped": d["date_stop"],
                             "repeat_rule_silenced": d["repeat"], "repeat_rule_not_applied_move_earlier": d["kept_by_move"]},
                   score=d["score"], tracked_year=tracked, cost=round(spent, 6), seconds=round(max([a.get("s") or 0 for a in answers.values()] or [0]), 2))
        for m in ("A", "B"):
            if answers[m].get("http") in ("401", "403"):
                self._alarm("key-" + MODELS[m]["api"], "The %s service refused the key (http %s). Nothing is judged until the key is replaced."
                            % (MODELS[m]["api"], answers[m]["http"]), now)
        line = None
        if d["post"]:
            try:
                h = would_post_isolated(page, d, tracked)
            except TimeoutError:
                h = None; rec["why_silent"] = "the templates took too long on this answer"
            if h is None:
                rec["outcome"], rec["why"] = "silent", "both agree, but a silence rule of the templates applies"
            else:
                line = fill.render(*h)
                rec["outcome"], rec["would_post"] = "would post", line.replace("\nSource", "\nSource: %s" % page["url"])
        else:
            rec["outcome"] = "nothing"
        out = self._finish(item, rec, now, 0.0)                  # the cost was counted above
        if line is not None:
            tag = line.split("\n")[0]
            if tag in self.sent:
                rec["already_sent"] = True
            elif self.public() and self.is_poster():
                # Public: handed to the posting thread, which puts it in the signed record and the channel (or holds it
                # while the stop switch is on) and sends Harvey a private copy. This thread never posts.
                with self.lock:
                    self.sent.append(tag); self.counts["queued_public"] = self.counts.get("queued_public", 0) + 1
                label, headline = h
                entry = {"key": item["key"], "line": tag, "page_key": item["key"], "label": label, "headline": headline, "t": now, "target": item.get("target"),
                         "publisher": page["publisher"], "title": page["title"], "url": page["url"], "text": page["text"],
                         "a": d["a"]["answer"], "b": d["b"]["answer"], "a_type": d["a"]["type"], "b_type": d["b"]["type"], "score": d["score"],
                         "models": {m: MODELS[m]["model"] for m in ("A", "B")}, "prompt": PROMPT_SHA, "score_table": SCORE_SHA}
                p = os.path.join(self.outbox, hashlib.sha256(tag.encode("utf-8")).hexdigest()[:24] + ".json")
                with open(p + ".tmp", "w", encoding="utf-8") as f:
                    f.write(self._scrub(json.dumps(entry, ensure_ascii=False)))
                os.replace(p + ".tmp", p)
                with self.lock:
                    self._save()
            else:
                with self.lock:
                    self.sent.append(tag); self.counts["would_post"] += 1
                self.notify("PRIVATE, NOT POSTED. The judge would have posted this:\n\n%s\n\n%s, \"%s\". Sonnet: %s. Astra: %s. Score %s."
                            % (rec["would_post"], page["publisher"], page["title"][:120], d["a"]["type"], d["b"]["type"], d["score"]))
                with self.lock:
                    self._save()
        return out
    def heartbeat(self, now=None, every=300.0):
        """Every server, posting or not, repeats its own spending this month to the others every few minutes, so a server
        that takes over knows the month's total even if a report after a page was lost."""
        now = self.clock() if now is None else now
        if now - self.last_beat < every:
            return False
        self.last_beat = now
        mon = self.month(now)
        try:
            self.send_peers({"type": "judged", "from": self.me, "keys": {}, "urls": {}, "month": mon, "spent": self.spent.get(self.me, {}).get(mon, 0.0)})
        except Exception:
            pass
        return True
    def _finish(self, item, rec, now, spent, judged=True):
        with self.lock:
            mon = self.month(now)
            mine = self.spent.setdefault(self.me, {})
            mine[mon] = round(mine.get(mon, 0.0) + spent, 6)
            rec["month_spent"] = round(self.month_spent(now), 4)
            url = item.get("norm") or item.get("url")
            if judged:
                self.done[item["key"]] = now                     # (addresses are kept only from other servers' reports)
                self.counts["judged"] += 1
            self._log(rec); self._save()
            msg = {"type": "judged", "from": self.me, "keys": {item["key"]: now} if judged else {}, "urls": {url: now} if judged and url else {},
                   "month": mon, "spent": mine[mon]}
        try:
            self.send_peers(msg)
        except Exception:
            pass
        return rec
    # -- public alerts: read and cleared by the posting thread only --------------------------------------------------
    def outbox_items(self):
        out = []
        for n in sorted(os.listdir(self.outbox)):
            if n.endswith(".json"):
                try:
                    out.append(dict(json.load(open(os.path.join(self.outbox, n), encoding="utf-8")), _file=n))
                except Exception:                                  # unreadable: set aside and said, never left to block or vanish
                    try:
                        os.replace(os.path.join(self.outbox, n), os.path.join(self.outbox, n + ".unreadable"))
                    except OSError:
                        pass
                    self.notify("[judge, private] A waiting alert could not be read and was set aside (%s); nothing was posted." % n)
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
            self._log({"t": _iso(now), "server": self.me, "key": entry.get("key"), "url": entry.get("url"), "outcome": outcome,
                       "alert": alert_id, "line": entry.get("line")})
            self._save()
    def status(self, now=None):
        return {"keys": self.has_keys, "public": self.public(), "waiting_to_post": len([n for n in os.listdir(self.outbox) if n.endswith(".json")]), "month": self.month(now), "month_spent": round(self.month_spent(now), 2), "cap": self.cap(),
                "shadow_until": self.settings.get("shadow_until"), "shadow_on": self.shadow_on(now), "counts": dict(self.counts)}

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
    errs = [(r, m, a) for r in judged for m, a in r["answers"].items() if a.get("error") or a.get("cut")]
    out.append("errors, timeouts or answers not ending normally: %d" % len(errs))
    for r, m, a in errs[:20]:
        out.append("  %s %s %s: %s" % (r["t"], m, (r.get("title") or "")[:60], a.get("error") or "cut short (%s)" % a.get("stop")))
    spent = st.get("spent") or {}
    out.append("spending (US$), each server's own total as last heard here: %s" % (
        "; ".join("%s %s" % (srv, ", ".join("%s %.2f" % (mo, v) for mo, v in sorted(ms.items()))) for srv, ms in sorted(spent.items())) or "none"))
    yes = [r for r in judged if any((r["answers"].get(m) or {}).get("alert") not in (None, "NONE") for m in ("A", "B"))]
    out.append("")
    out.append("Every page Sonnet or Astra said yes to (%d):" % len(yes))
    for r in yes:
        out.append("- %s | %s | %s | %s" % (r["t"], r.get("publisher"), (r.get("title") or "")[:90], r.get("url")))
        for m, name in (("A", "Sonnet"), ("B", "Astra"), ("O", "Opus, logged only")):
            a = r["answers"].get(m)
            if not a:
                continue
            ans = a.get("answer") or {}
            out.append("    %s: %s%s; sentence: \"%s\"; dates %s -> %s" % (name, ans.get("alert"), "" if a.get("passes_checks") else " (failed checks: %s)" % a.get("why"),
                       (ans.get("sentence") or "")[:max_text], ans.get("old_date") or "-", ans.get("new_date") or "-"))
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
def accept(nc, pages_file, out_file, yes=False, cap=12.0, caller=None, log=print, models=("A", "B", "O")):
    """Acceptance run: the given pages through the same code as the live judge (fill_prompt, the three models, check and
    decide), with no queue, no Telegram and no effect on the month's spending. Writes every answer to out_file."""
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
    total = sum(cost(r, MODELS[k.split("|")[1]]["model"], prices) for k, r in store["answers"].items()) + store.get("meta", {}).get("unknown", 0.0)
    total = max(total, store.get("meta", {}).get("cost", 0.0))   # answers asked again: their earlier cost still counts
    def save():                                               # written whole, then renamed: never half a file
        json.dump(store, open(out_file + ".tmp", "w")); os.replace(out_file + ".tmp", out_file)
    unknown = store.get("meta", {}).get("unknown", 0.0)          # calls that timed out: counted at their worst case
    lock = threading.Lock()
    def one(p, m):
        prompt = fill_prompt(tpl, p, "2026-12-03")
        return p, m, call(m, prompt)
    with ThreadPoolExecutor(8) as pool:
        futs, i = [], 0
        while i < len(todo) or futs:
            while i < len(todo) and len(futs) < 8:
                p, m = todo[i]
                w = worst_case(fill_prompt(tpl, p, "2026-12-03"), [m], prices)
                with lock:
                    reserved = sum(f[1] for f in futs)
                    if total + reserved + w > cap:
                        break
                futs.append((pool.submit(one, p, m), w)); i += 1
            if not futs:
                log("STOPPED at the US$%.2f limit of the acceptance run: %d calls not made." % (cap, len(todo) - i)); break
            f, w = futs.pop(0)
            p, m, r = f.result()
            with lock:
                store["answers"][p["id"] + "|" + m] = r
                total += cost(r, MODELS[m]["model"], prices)
                if r.get("unknown_cost"):
                    total += w; unknown += w
                store["meta"] = {"cost": round(total, 4), "unknown": round(unknown, 4), "models": {k: MODELS[k] for k in MODELS}, "prompt": PROMPT_SHA}
            if len(store["answers"]) % 30 == 0:
                log("  %d answers, US$%.2f" % (len(store["answers"]), total))
                save()
    store["meta"] = {"cost": round(total, 4), "unknown": round(unknown, 4), "models": {m: MODELS[m] for m in MODELS}, "prompt": PROMPT_SHA}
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
        models = next((a.split("=", 1)[1] for a in argv if a.startswith("--models=")), "ABO")
        cap = float(next((a.split("=", 1)[1] for a in argv if a.startswith("--cap=")), "12"))
        accept(nc, argv[3], argv[4], yes="--yes" in argv, cap=min(cap, 12.0), models=tuple(m for m in models if m in MODELS))
        return 0
    if cmd == "report":
        print(report(nc["workdir"], nc["me"]))
        return 0
    print(__doc__); return 64

if __name__ == "__main__":
    sys.exit(main(sys.argv))
