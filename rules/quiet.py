"""quiet-v1 (13 Dec 2026): "nothing old, nothing unsupported, nothing twice, nothing lost silently", for text alerts.
Tester's definition (build-kit/definition-tester.md, rules R1 to R8) as amended by the owner (build-kit/AMENDMENTS.md).

Round 3 (owner's decision of 13 Dec, build-kit/JUDGE-V4-DESIGN.md): the judges READ, code checks FACTS and AGREEMENT.
Every reading question (is it new now or a recap, whose change it is, is it in use or planned or a test, is the date a
commitment, is it already held) is a fixed field both judges answer under instructions 4.0 (`reading` below). Code decides
only what it can settle from facts: the quoted sentence and the dates are on the page, the new date is earlier, the address
was judged before, the sentence is new, the page's age, the dates the channel holds, whether both judges gave the same
answers. No word list decides what kind of change a page reports; the post-quantum word list is only a check on the words a
headline may print. Fact checks can only move an outcome down (POST to HOLD or SILENT), never up.

Every rule here can only HOLD or SILENCE what BOTH judges proposed, or add a private message to the owner. No rule here
creates an alert, changes an alert's type, or posts something the two judges did not both propose. The headline is built
only from what both answers support (R7).

Pure functions only: no network, no clock, no files. `decide(page, rec_a, rec_b, ctx)` is called by the live judge
(qc/judge.py) and, with saved answers in place of model calls, by tests/test_quiet_cases.py.

Outcomes: "post" (public, if public posting is on; onepost still runs in the engine), "hold" (a private
message to the owner with the page address, both answers and the reason; post-held can post it), "silent" (log line; plus
a private message where a rule says so)."""
import re, json, calendar, datetime
from . import fill
from .onepost import date_range, days, family, event, given, same_event, named_in

CUT = 60000                                    # the judges read at most this many characters of a page (judge.CUT)

# ------------------------------------------------------------------------------------------------- text helpers
_Q = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "“": '"', "”": '"', "„": '"',
                    "‟": '"', "″": '"', "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-",
                    "−": "-", " ": " ", "​": None, "‌": None, "‍": None, "﻿": None, "­": None})
_PUNCT = ".,;:!?)"
# Round 10 (A10): hyphen look-alikes read as "-" wherever a word list is matched ("ML‑DSA", "post‑quantum").
_HY = str.maketrans({"‐": "-", "‑": "-", "‒": "-", "–": "-", "−": "-"})

def hy(s):
    return (s or "").translate(_HY)

def norm(s):
    """Spaces and quotes normalised, lower case; a space left before punctuation by text extraction is dropped."""
    s = re.sub(r"\s+", " ", (s or "").translate(_Q)).strip().lower()
    return re.sub(r" (?=[.,;:!?)])", "", s)

def norm_map(s):
    """(norm(s), where): where[i] is the index in s of the character that gave character i of norm(s), so a place found in
    the normalised text is found in the original (the [NEW] marker, R1). Linear in the length of s."""
    out, idx, space = [], [], None
    for i, ch in enumerate(s or ""):
        for c in ch.translate(_Q):
            if c.isspace():
                if out and space is None:
                    space = i
                continue
            if space is not None:
                if c not in _PUNCT:
                    out.append(" "); idx.append(space)
                space = None
            for lc in c.lower():
                out.append(lc); idx.append(i)
    return "".join(out), idx

def sentences(text):
    """The page split into sentences (and lines), each normalised. Used to tell what an edit added."""
    out = []
    for block in re.split(r"\n+", text or ""):
        for s in re.split(r"(?<=[.!?])\s+(?=[\"'“‘(\[A-Z0-9])", block.strip()):
            n = norm(s)
            if n:
                out.append(n)
    return out

def new_sentences(current, earlier_texts):
    """R1: sentences of the current text that are in no earlier stored version of the address. Moved text is not new;
    removed text is never judged. A sentence seen whole before is found in a set; only the others are searched for inside
    the earlier texts. The judge runs this in a separate process with a time limit (qc.judge.new_isolated)."""
    olds = [norm(t) for t in earlier_texts or []]
    known = set()
    for t in earlier_texts or []:
        known.update(sentences(t))
    return [s for s in sentences(current) if s not in known and (not any(s in o for o in olds) or _unqualified(s, earlier_texts))]

def is_new(sentence, earlier_texts):
    n = norm(sentence)
    return bool(n) and (not any(n in norm(t) for t in earlier_texts or []) or _unqualified(n, earlier_texts))

# Round 21 (10a): an edit that removes a qualifier ("Preview:", "Draft:", "In our staging test, ...") from a sentence makes it
# a NEW sentence: it was earlier found only inside a longer sentence whose extra words carry a qualifier.
QUALIFIER = re.compile(r"\b(?:preview|draft|proposed|proposal|pilot|beta|trial|test|testing|staging|experiment(?:al)?|prototype|"
                       r"limited|optional|planned|consultation)\b", re.I)

def _unqualified(n, earlier_texts):
    """True when the sentence n (normalised) is in the earlier texts only inside longer sentences that add a qualifier."""
    hits = [o for t in earlier_texts or [] for o in sentences(t) if n in o]
    return bool(hits) and n not in hits and all(QUALIFIER.search(o.replace(n, " ")) for o in hits)

def paragraphs(text):
    return [p for p in re.split(r"\n\s*\n", text or "") if p.strip()]

def flattened(text):
    """A page whose paragraph breaks were lost when its text was extracted (one long block)."""
    ps = paragraphs(text)
    return len(ps) <= 1 and len(text or "") > 1500

def block_of(sentence, text):
    """The paragraph (the block between blank lines) that holds the quoted sentence, or None."""
    n = norm(sentence)
    return next((p for p in paragraphs(text) if n and n in norm(p)), None)

def paragraph_of(sentence, text):
    """The paragraph that holds the quoted sentence. In a very long block it is the sentence with the sentence before and
    the sentence after it, found by the place the quoted sentence starts (not by a short sentence it happens to contain).
    None if the sentence is not found."""
    n = norm(sentence)
    p = block_of(sentence, text)
    if p is None:
        return None
    if len(p) <= 2000:
        return p
    np_ = norm(p)
    k = np_.find(n)
    ss, spans, pos = sentences(p), [], 0
    for x in ss:
        j = np_.find(x, pos)
        j = pos if j < 0 else j
        spans.append((j, j + len(x))); pos = j + len(x)
    hit = [i for i, (a, b) in enumerate(spans) if a < k + len(n) and b > k]
    if not hit:
        return sentence
    return " ".join(ss[max(0, hit[0] - 1):hit[-1] + 2])

def full_sentence(quote, text):
    """Round 10 (A7): the whole page sentence a quote is part of (from the previous sentence end to the next), so a quote
    that leaves out an opening clause ("Back in March 2025, ...") is date-checked as the page says it. The quote itself
    when it cannot be placed."""
    n = norm(quote)
    nb, where = norm_map(text or "")
    k = nb.find(n) if n else -1
    if k < 0:
        return quote or ""
    start, end = where[k], where[k + len(n) - 1] + 1
    # Round 12: a list item or a clause is a sentence of its own here. The extension stops at a sentence end, a
    # semicolon, a line break, or an enumerator ("(i)", "(ii)", "(a)", "1.") or a bullet starting the next item, so
    # it only recovers a dropped opening or closing clause of the SAME item.
    ends = [m.end() for m in _ITEM_END.finditer(text[:start])] + [m.start() for m in _ITEM_START.finditer(text[:start])]
    a = max(ends) if ends else 0
    stops = [m.start() for m in _ITEM_START.finditer(text, end)]
    m = _ITEM_END.search(text, max(end - 1, 0))
    if m:
        stops.append(m.end())
    b = min(stops) if stops else len(text)
    return text[a:max(b, end)].strip()

_ITEM_END = re.compile(r"[.!?][\"'’”)\]]?(?=\s|$)|;|\n")
_ITEM_START = re.compile(r"(?:(?:(?<=\s)|^)(?:\((?:[ivxlcdm]{1,6}|[a-z]|\d{1,3})\)|\d{1,3}\.(?=\s)|[•▪◦►](?=\s)))"
                         r"|(?:^[ \t]*[*–-](?=\s))", re.I | re.M)      # a dash or star is a bullet only at a line start

def occurrences(sentence, text):
    return norm(text).count(norm(sentence)) if norm(sentence) else 0

# ------------------------------------------------------------------------------------------------- word lists
PQ = re.compile(r"post-quantum|quantum|\bPQC\b|ML-DSA|SLH-DSA|FN-DSA|\bLMS\b|\bXMSS\b|Merkle Tree"
                r"|\bFIPS[ -]?(?:20[3-6](?:\s*(?:/|&|,\s*and|,|and)\s*|\s+))*20[456]\b", re.I)   # T7: the existing list plus FIPS 204/205/206
# Round 3: the reading lists (present-change, customer-option, not-in-use, recap words and titles, draft, qualifier and
# classical-only words) are removed; the judges answer those questions (`reading`). PQ is only a check on headline words.
# Round 4: in the page's own text beside the sentence (its paragraph, the title), bare "quantum" does not count ("Microsoft
# Quantum", "quantum computing research"): only these name post-quantum cryptography.
PQ_STRONG = re.compile(r"(?<!non-)(?<!non )(?<!not )post-quantum|(?<!non-)(?<!non )(?<!not )quantum[- ](?:safe|resistant|secure)(?![\w-])|\bPQC\b|ML-DSA|SLH-DSA|FN-DSA|\bLMS\b|\bXMSS\b|Merkle Tree"
                       r"|\bFIPS[ -]?(?:20[3-6](?:\s*(?:/|&|,\s*and|,|and)\s*|\s+))*20[456]\b", re.I)
# B5 (round 4): the page itself names the migration it speaks of as the move to post-quantum cryptography.
PQ_MIGRATION = re.compile(r"\b(?:migrat\w*|mov(?:e|es|ed|ing)|transition\w*|switch\w*)\s+(?:\S+\s+){0,3}?to\s+post-quantum\b"
                          r"|\bpost-quantum (?:migration|transition)\b", re.I)
MIGRATION_WORD = re.compile(r"\b(?:migrat\w*|mov(?:e|es|ed|ing)|transition\w*)\b", re.I)
EARLIER_WORDS = re.compile(r"\b(bring(?:ing|s)? forward|brought forward|accelerat\w*|earlier than (?:planned|expected|previously)|"
                           r"ahead of schedule|mov(?:e|es|ed|ing) up)\b", re.I)
NAMED_RELEASE = re.compile(r"\b(?:Chrome|Android|Windows|iOS|macOS)\s+\d{1,4}\b", re.I)
MONTH_NAMES = [m.lower() for m in calendar.month_name if m]
MONTH_RX = "|".join(MONTH_NAMES + [m.lower() for m in calendar.month_abbr if m])
# R7 (D2): the nouns a headline may print, each only when both quoted sentences say it ("significant" is not "sign").
SIGN_WORD = re.compile(r"\bsign(?:s|ed|ing|ature|atures|er|ers)?\b", re.I)
CERT_WORD = re.compile(r"\bcertificates?\b", re.I)
KEY_WORD = re.compile(r"\bkeys?\b", re.I)

# Legal and full names count for joint signers (F8), as well as the short names (qc.judge.ALIASES). A legal ending
# ("Inc", "LLC", "Corp", "PBC", with or without its punctuation) is dropped before the name is looked up.
SIGNER_ALIASES = {"google llc": "Google", "google inc.": "Google", "microsoft corporation": "Microsoft", "microsoft corp.": "Microsoft",
                  "internet security research group": "Let's Encrypt", "cloudflare, inc.": "Cloudflare", "cloudflare inc.": "Cloudflare",
                  "openai, inc.": "OpenAI", "anthropic pbc": "Anthropic"}
LEGAL_ENDING = re.compile(r"(?:,?\s+(?:inc|llc|l\.l\.c|ltd|limited|corp|corporation|co|company|pbc|plc|gmbh)\.?)+$", re.I)

# D3: the owner of a page's own address. A page whose stored publisher differs from the owner of its address is held; a
# page on a host that is not known to belong to one of the watched organisations is held too (it can never be attributed).
DOMAINS = [("blog.google", "Google"), ("google.com", "Google"), ("googleblog.com", "Google"), ("android.com", "Google"),
           ("chromium.org", "Google"), ("withgoogle.com", "Google"), ("googlesource.com", "Google"), ("safety.google", "Google"),
           ("microsoft.com", "Microsoft"), ("azure.com", "Microsoft"), ("cloudflare.com", "Cloudflare"),
           ("openai.com", "OpenAI"), ("anthropic.com", "Anthropic"), ("letsencrypt.org", "Let's Encrypt"),
           ("abetterinternet.org", "Let's Encrypt"), ("cabforum.org", "CA/Browser Forum"), ("ccadb.org", "CCADB"),
           ("nsa.gov", "NSA"), ("nist.gov", "NIST"), ("war.gov", "Department of War"), ("defense.gov", "Department of War"),
           ("cyber.mil", "Department of War"), ("gsa.gov", "GSA"), ("login.gov", "GSA"), ("idmanagement.gov", "GSA"),
           ("whitehouse.gov", "White House"), ("ncsc.gov.uk", "UK NCSC"),
           ("bitcoincore.org", "Bitcoin"), ("bitcoin.org", "Bitcoin"), ("cisa.gov", "CISA")]

def _cited_on(page):
    """S3 (round 4): the page store marks a cited document on a host the configuration lists for this publisher
    (page_store.cite_publishers). It counts only for the host of the page's own address."""
    import urllib.parse
    h = (urllib.parse.urlsplit(page.get("url") or "").hostname or "").lower()
    return bool(h) and page.get("cited_on") == h

def owner_of(url):
    """The watched organisation that owns the address's host, or None (an unknown host, or one shared by many, such as
    github.com)."""
    import urllib.parse
    u = (url or "").strip()
    try:
        h = (urllib.parse.urlsplit(u if "://" in u else "https://" + u).hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    for d, org in DOMAINS:
        if h == d or h.endswith("." + d):
            return org
    return None

# ------------------------------------------------------------------------------------------------- dates
# One date reader for every rule (F-07, F-10): full and short month names (with or without a dot), ISO days, ordinal days,
# quarters, months without a year (read in the page's year), and bare years. A four-digit number is a year only between
# YEAR_MIN and YEAR_MAX and when it is not part of a name or a size ("RSA-2048", "2048-bit", "2000 servers").
YEAR_MIN, YEAR_MAX = 2010, 2060
_MON = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
        r"nov(?:ember)?|dec(?:ember)?)\.?")
_YEAR = r"(?<![\w])(?<![A-Z]-)(?<!RSA )(?<!rsa )(?<!RSA\u2011)(20\d\d)(?![\w])(?!-bit)(?!\s?bits?\b)"   # round 10: "RSA 2048" is no year
_PATS = [
    ("iso", re.compile(r"(?<!\d)(20\d\d)-([01]\d)-([0-3]\d)(?!\d)")),
    ("dmy", re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MON + r",?\s+(20\d\d)(?!\d)", re.I)),
    ("mdy", re.compile(r"\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)(?!\d)", re.I)),
    ("my", re.compile(r"\b" + _MON + r",?\s+(?:of\s+)?(20\d\d)(?!\d)", re.I)),
    ("q", re.compile(r"\bQ([1-4])\s*(?:of\s+)?(20\d\d)(?!\d)", re.I)),
    ("md", re.compile(r"\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b(?!,?\s*\d)", re.I)),
    ("dm", re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MON + r"(?![\w])(?!,?\s*\d)", re.I)),
    ("m", re.compile(r"\b(?:in|since|during|from|as of|last|this past)\s+" + _MON + r"(?![\w])(?!\s*\d)", re.I)),
    ("fy", re.compile(r"\b(?:FY\s?|CY\s?|fiscal year\s+|calendar year\s+)(20\d\d)(?!\d)", re.I)),   # round 16: CY2029
    ("y", re.compile(_YEAR)),
]
EXACT = ("iso", "dmy", "mdy", "my", "q")              # kinds that say the year and at least the quarter

def _mon(name):
    return [m[:3] for m in MONTH_NAMES].index(name.lower().rstrip(".")[:3]) + 1

def _month_end(y, mo):
    return datetime.date(y, mo, calendar.monthrange(y, mo)[1])

def _year_ok(y):
    return YEAR_MIN <= y <= YEAR_MAX

def _date_of(kind, m, page_date):
    """(first day, last day) a matched phrase means, or None (not a date, an impossible day, or no year to place it)."""
    g = m.groups()
    try:
        if kind == "iso":
            d = datetime.date(int(g[0]), int(g[1]), int(g[2]))
            return (d, d) if _year_ok(d.year) else None
        if kind in ("dmy", "mdy"):
            day, mon, y = (g[0], g[1], g[2]) if kind == "dmy" else (g[1], g[0], g[2])
            d = datetime.date(int(y), _mon(mon), int(day))
            return (d, d) if _year_ok(d.year) else None
        if kind == "my":
            y, mo = int(g[1]), _mon(g[0])
            return (datetime.date(y, mo, 1), _month_end(y, mo)) if _year_ok(y) else None
        if kind == "q":
            y, q = int(g[1]), int(g[0])
            return (datetime.date(y, 3 * q - 2, 1), _month_end(y, 3 * q)) if _year_ok(y) else None
        if kind in ("fy", "y"):
            y = int(g[0])
            return (datetime.date(y, 1, 1), datetime.date(y, 12, 31)) if _year_ok(y) else None
        if page_date is None:
            return None
        py = page_date.year
        mon_word = g[1] if kind == "dm" else g[0]
        if not mon_word[:1].isupper():
            return None                                   # a month without a year is written with a capital ("may" is a verb)
        if kind in ("md", "dm"):
            day, mon = (g[1], g[0]) if kind == "md" else (g[0], g[1])
            for y in (py, py - 1):
                try:
                    d = datetime.date(y, _mon(mon), int(day))
                except ValueError:
                    continue
                if d <= page_date:
                    return d, d
            return None
        if kind == "m":
            mo = _mon(g[0])
            y = py if datetime.date(py, mo, 1) <= page_date else py - 1
            return datetime.date(y, mo, 1), _month_end(y, mo)
    except ValueError:
        return None
    return None

def scan_dates(text, page_date=None):
    """Every date phrase in a text, in order: [(kind, first day, last day, (start, end))]. Phrases without a year are read
    only when the page date is known (in its year, or the year before if that would be after the page date)."""
    s = text or ""
    out, taken = [], bytearray(len(s) + 1)            # S11: a mark per character taken, so each overlap test is local
    for kind, rx in _PATS:
        for m in rx.finditer(s):
            a, b = m.span()
            if b > a and any(taken[a:b]):
                continue
            r = _date_of(kind, m, page_date)
            if r is None:
                continue
            out.append((kind, r[0], r[1], (a, b))); taken[a:b] = b"\x01" * (b - a)
    return sorted(out, key=lambda x: x[3][0])

def _day(s):
    try:
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        return None

def page_day(raw):
    """The page's own publication day as a date, or None (undated, unreadable, or impossible). Never the fetch day (A3),
    and never a date marked as an update or edit (F-21)."""
    v = (raw or "").strip()
    if not v or re.search(r"\b(updated|modified|revised|edited|last changed)\b", v, re.I):
        return None
    d = None
    m = re.search(r"(20\d\d)-(\d\d)-(\d\d)", v)
    if m:
        d = _day(m.group(0))
    else:
        try:
            import email.utils
            d = email.utils.parsedate_to_datetime(v).date()
        except Exception:
            d = next((a for k, a, b, _ in scan_dates(v) if k in ("dmy", "mdy")), None)
    return d if d and 1990 <= d.year <= 2100 else None              # round 10 (A10): an absurd year is no date

def years(v):
    return {y for k, a, b, _ in scan_dates(str(v or "")) if k in ("iso", "dmy", "mdy", "my", "q", "fy", "y")
            for y in range(a.year, b.year + 1)}

def months(v):
    return {a.month for k, a, b, _ in scan_dates(str(v or "")) if k in ("iso", "dmy", "mdy", "my")}

# Round 16 (items 3, 4): a copied date must be ONE date or ONE year, read completely. Words allowed around the date phrase:
_DATE_WORDS = {"by", "the", "in", "of", "on", "at", "end", "start", "beginning", "early", "mid", "late", "first", "second",
               "half", "quarter", "year", "fiscal", "calendar", "fy", "cy", "no", "later", "than", "before", "around", "year-end",
               "h1", "h2", "1h", "2h", "q1", "q2", "q3", "q4", "st", "nd", "rd", "th"} | {m.lower() for m in MONTH_NAMES} \
              | {m[:3].lower() for m in MONTH_NAMES} | {"sept"}

# Round 18 (A): an ALLOW-LIST of plain date forms. A copied date is usable only if the whole string, after the leading
# words below (and a hyphen after them), is: a year; Month YYYY; Month D, YYYY or D Month YYYY. Every other form (a range,
# a quarter or half, a fiscal or calendar year, "before/after", a decade, a numeric date, a relative form) is HELD.
_PLAIN_LEAD = re.compile(r"^(?:(?:by|in|the\s+end\s+of|end\s+of|late|mid|early)(?:\s*-\s*|\s+))+", re.I)
_PLAIN_MON = r"(?:January|February|March|April|May|June|July|August|September|October|November|December|" \
             r"Jan\.?|Feb\.?|Mar\.?|Apr\.?|Jun\.?|Jul\.?|Aug\.?|Sept?\.?|Oct\.?|Nov\.?|Dec\.?)"
_PLAIN_FORMS = re.compile(r"(?:20\d\d|the\s+(?:first|second)\s+half\s+of\s+20\d\d|%s\s+20\d\d|%s\s+\d{1,2}(?:st|nd|rd|th)?,?\s+20\d\d|\d{1,2}(?:st|nd|rd|th)?\s+%s,?\s+20\d\d)"
                          % (_PLAIN_MON, _PLAIN_MON, _PLAIN_MON), re.I)

def plain_date(raw):
    """Round 18 (A): True only for a copied date in one of the plain forms (see _PLAIN_FORMS), read whole."""
    s = re.sub(r"\s+", " ", hy(str(raw or ""))).strip().rstrip(".").strip()
    if not s:
        return False
    core = _PLAIN_LEAD.sub("", s).strip()
    if not _PLAIN_FORMS.fullmatch(core):
        return False
    return len(years(s)) == 1 and rng(s) is not None

single_date = plain_date          # round 16's name, kept for its callers: now the allow-list

# Round 18 (A): anything in a sentence that LOOKS like a date, whether or not the reader can parse it: a 4-digit 19xx/20xx
# number in any attachment ("LATE-2032", "FY-2032", "2030s"), a quarter or half, a fiscal or calendar-year form, a
# month name. Algorithm sizes ("RSA-2048", "RSA 4096", "2048-bit") are not dates (the existing rule).
_DATE_LIKE = re.compile(
    r"(?<!\d)(?<!RSA)(?<!RSA-)(?<!RSA )(?<!rsa-)(?<!DSA-)(?<!DH-)(?<!SHA-)(?<!AES-)(?:19|20)\d\d\s*[-\u2013\u2014/]\s*\d{1,4}(?!\d)(?!\s?-?bits?\b)|"   # round 21
    r"(?<!\d)(?<!RSA)(?<!RSA-)(?<!RSA )(?<!RSA\u2011)(?<!rsa-)(?<!rsa )(?<!DSA-)(?<!DH-)(?<!SHA-)(?<!AES-)(?:19|20)\d\d(?!\d)(?!\s?-?bits?\b)"
    r"|\b(?:Q[1-4]|H[12]|[1-4]Q|[12]H)\b|\b(?:FY|CY)\s?-?\d{2,4}\b|\b(?:fiscal|calendar)\s+year\b"
    r"|\b(?:January|February|March|April|June|July|August|September|October|November|December)\b"
    r"|\bMay(?=\s*\d)|(?<=\d\s)May\b|\b(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\b\.?(?=\s*\d)")

_FRAG_BEFORE = re.compile(r"(?:\b(?:Q[1-4]|H[12]|[1-4]Q|[12]H|FY|CY)|\bfiscal\s+year|\bcalendar\s+year)(?:\s*[/-]\s*(?:Q[1-4]|H[12]|FY|CY))*[\s/-]*$", re.I)

def date_fragment(raw, sx):
    """Round 21 (6): True when the copied date stands in the sentence only as a fragment of a longer date-like token
    ("2028" of "Q4/FY 2028", "FY 2028" or "2028-32")."""
    r = re.sub(r"\s+", " ", (raw or "").strip())
    occ = [m for m in re.finditer(r"(?<![\w-])" + re.escape(r) + r"(?![\w])", sx or "", re.I)] if r else []
    if not occ:
        return False
    frag = lambda m: bool(_FRAG_BEFORE.search(sx[:m.start()])) or bool(re.match(r"\s*[-\u2013\u2014/]\s*\d", sx[m.end():]))
    return all(frag(m) for m in occ)

def _copied_spans(raw, sx, pday=None):
    """Where a copied date stands in the sentence: its literal occurrences (case and spacing aside), else the parsed
    date phrases with exactly its range."""
    out = []
    t = re.sub(r"\s+", " ", (raw or "").strip())
    if t:
        rx = re.compile(r"\s+".join(re.escape(w) for w in t.split(" ")), re.I)
        out = [m.span() for m in rx.finditer(sx)]
    if not out and t:
        r = rng(t)
        out = [sp for k, d0, d1, sp in scan_dates(sx, pday) if r and (d0, d1) == r]
    # the whole date phrase a copy stands in ("2027" copied from "December 2027"): its other words are the same date
    phrases = [sp for _, _, _, sp in scan_dates(sx, pday)]
    return out + [(p, q) for p, q in phrases if any(p <= a < q or p < b <= q for a, b in out)]

def date_like(sx, keep=(), pday=None):
    """Round 18 (A): the date-like tokens of a text outside the spans in `keep` and outside the page's own dateline."""
    own = [sp for k, d0, d1, sp in scan_dates(sx, pday) if pday and d0 == d1 == pday]
    spans = list(keep) + own
    return [m.group(0) for m in _DATE_LIKE.finditer(sx) if not any(a <= m.start() and m.end() <= b for a, b in spans)]

def first_year(v):
    ys = years(v)
    return min(ys) if ys else None

def rng(raw):
    """(earliest, latest) as dates: a day is that day, a month that month, a quarter that quarter; "early", "late", "first
    half" and the like as onepost reads them; a year alone the whole year. None when no date can be read."""
    s = raw or ""
    exact = [x for x in scan_dates(s) if x[0] in EXACT]
    if exact:
        return exact[0][1], exact[0][2]
    r = date_range(s)
    if r and _day(r[0]) and _day(r[1]):
        return _day(r[0]), _day(r[1])
    ys = [x for x in scan_dates(s) if x[0] in ("fy", "y")]
    return (ys[0][1], ys[0][2]) if ys else None

def sentence_dates(sentence, page_date):
    """Explicit past or present dates a sentence carries, each as the first day it can mean (T1: a month-only date counts
    from the 1st, a quarter from its first day, a year from 1 January). A day or month without a year is in the page's
    year, or the year before if that would be after the page date. Relative 'last year'/'last month' count too."""
    out = [a for k, a, b, _ in scan_dates(sentence, page_date)]
    if page_date and re.search(r"\blast (year|month)\b", sentence or "", re.I):
        out.append(page_date - datetime.timedelta(days=60))
    return out

REL_OLD = re.compile(r"^(?:by\s+|in\s+)?(\d{1,2}|a|one|two|three|four|five|a couple of|a few|few|several|many)\s+years?\s+"
                     r"(?:out|away|from now|ahead)$", re.I)
_REL_N = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "a couple of": 2, "a few": 2, "few": 2, "several": 2, "many": 2}

def rel_range(raw, pday):
    """B5 (round 4): an earlier date the page gives only as a distance from its own date ("several years out"), as the
    earliest range it can mean: at least N years after the page's date (a count word at its smallest: "several" = 2).
    None for anything else."""
    m = REL_OLD.match(norm(raw))
    if not m or not pday:
        return None
    n = int(m.group(1)) if m.group(1).isdigit() else _REL_N[m.group(1).lower()]
    try:
        try:
            first = pday.replace(year=pday.year + n)
        except ValueError:
            first = pday.replace(year=pday.year + n, day=28)
    except (ValueError, OverflowError):
        return None                                       # round 10 (A10): a year out of range
    return first, first

def date_on(raw, where):
    """Is the judge's date written on the page in `where` (the quoted sentence or its paragraph)? Literal, after
    normalising; a leading 'by'/'the' and the case do not matter."""
    r = norm(raw)
    if not r:
        return False
    w = norm(where)
    return any(x and x in w for x in {r, re.sub(r"^(by|the|by the|in)\s+", "", r)})

def _find_date(raw, s):
    """(start, end) of the judge's date in the normalised sentence s, or None."""
    r = norm(raw)
    for x in sorted({r, re.sub(r"^(by|the|by the|in)\s+", "", r)}, key=len, reverse=True):
        if x:
            k = s.find(x)
            if k >= 0:
                return k, k + len(x)
    return None

def old_form(old, new, sentence):
    """Round 8 (M3): does the quoted sentence state `old` as the publisher's own earlier date for the same thing, by its
    form? Accepted: "from OLD to NEW"; "NEW, not OLD"; "NEW instead of / rather than OLD"; "previously / originally /
    formerly / earlier OLD"; a word of moving (EARLIER_WORDS) with both dates. Never when OLD is introduced by another
    body's name or possessive, by "ahead of", "between", "before" (as in "not before"), or when the two dates are given
    for two things ("OLD for X and NEW for Y")."""
    s = norm(sentence)
    po, pn = _find_date(old, s), _find_date(new, s)
    if not po or not pn or po == pn:
        return False
    pre = s[max(0, po[0] - 40):po[0]]
    k = norm_map(sentence)[1][po[0]] if po[0] < len(norm_map(sentence)[1]) else 0
    words = [w for w in re.findall(r"[^\s]+", sentence[:k]) if w.lower() not in ("the", "a", "an")]
    if words[-2:] and any(re.search(r"['’]s$|s['’]$", w) for w in words[-2:]):
        return False                                    # a possessive just before the earlier date: "NIST's 2030 deadline"
    w = words[-1] if words else ""
    if len(words) > 1 and w[:1].isupper() and w.lower().strip(",") not in MONTH_NAMES + [m.lower() for m in calendar.month_abbr if m] \
            and not re.match(r"^(?:Q[1-4]|H[12])$", w):
        return False                                    # another body named just before the earlier date: "the NSA 2030 deadline"
    if re.search(r"\b(?:ahead of|between|before|after|until|and)\b[^.;]*$", pre) and not re.search(
            r"\b(?:from|not|instead of|rather than|previously|originally|formerly|earlier)\b\W*(?:\w+\W+){0,3}$", pre):
        return False
    a, b = sorted([po, pn])
    mid = s[a[1]:b[0]]
    if re.search(r"\b(?:and|while|whereas|but)\b|;", mid) and not re.search(r"\b(?:not|instead of|rather than)\b", mid):
        two = True
    else:
        two = False
    o, n = s[po[0]:po[1]], s[pn[0]:pn[1]]
    lead = r"(?:in\s+|by\s+)?(?:the\s+)?(?:(?:end|start|beginning|middle|close|first half|second half) of\s+)?"
    if po[0] < pn[0] and re.search(r"\bfrom\s+" + lead + "$", s[:po[0]]) and re.match(r"\s*(?:\S+\s+){0,3}?to\s+" + lead + "$", mid):
        return True                                     # from OLD to NEW
    if pn[0] < po[0] and re.match(r"\s*,?\s*(?:and\s+)?(?:not|instead of|rather than)\s+" + lead + "$", mid):
        return True                                     # NEW, not OLD / NEW instead of OLD
    if re.search(r"\b(?:previously|originally|formerly|earlier)\b\W*(?:\w+\W+){0,3}$", s[:po[0]]) and not two:
        return True                                     # previously (planned for) OLD
    if EARLIER_WORDS.search(sentence) and not two and not re.search(r"\bnot\b[^.;]*\bbefore\b", s):
        return True                                     # a word of moving with both dates
    return False

def same_date(a, b):
    """(same, why). The same day, month, quarter or year as read by rng (T5); one finer date against a year only is not
    the same (HOLD); two different days in one month are not the same."""
    if norm(a) == norm(b):
        return True, ""
    ya, yb = years(a), years(b)
    if not ya and not yb:                                 # round 10 (A1c): named releases and other dates with no year
        bare = lambda x: re.sub(r"^(by|the|by the|in|starting in|from)\s+", "", norm(x))
        return (True, "") if bare(a) == bare(b) else (False, "dates differ (%s, %s)" % (a, b))
    if ya != yb:
        return False, "dates differ"
    ra, rb = rng(a), rng(b)
    if (ra is None) != (rb is None):
        return False, "dates differ"
    if ra and rb and ra != rb:
        wa, wb = (ra[1] - ra[0]).days, (rb[1] - rb[0]).days
        if (wa >= 364) != (wb >= 364):
            return False, "one judge gives a month, the other only a year"
        return False, "dates differ"
    return True, ""

def common_date(a, b):
    """C2: the part of two judges' dates both support, as printed: the date itself when both mean the same, else the year
    when both name the same single year, else None."""
    if norm(a) == norm(b):
        return a.strip()
    if same_date(a, b)[0]:
        return a.strip() if len(a.strip()) <= len(b.strip()) else b.strip()
    ya, yb = years(a), years(b)
    if len(ya) == 1 and ya == yb:
        return str(min(ya))
    return None

def agreed_date(a, b):
    """Round 9: the date two judges' answers agree on, as printed. When both quote the same sentence and both copies are in
    it, a difference only in how much of the date they copied (a year against "the end of 2027", a month or a day) is no
    disagreement: the more specific copy is used when its period lies inside the other's (same year). Otherwise
    common_date. None when there is nothing in common."""
    x, y = (a.get("new_date") or "").strip(), (b.get("new_date") or "").strip()
    n = nested_in_sentence(a, b)
    return n if n else common_date(x, y)

def nested_in_sentence(a, b):
    """Round 9: the more specific of the two copied dates, when both judges quote the same sentence, both copies are in it,
    they name the same single year and one period lies inside the other; else None (inconsistent copies are held)."""
    x, y = (a.get("new_date") or "").strip(), (b.get("new_date") or "").strip()
    s = a.get("sentence") or ""
    if not x or not y or norm(s) != norm(b.get("sentence") or "") or not date_on(x, s) or not date_on(y, s):
        return None
    if len(years(x)) != 1 or years(x) != years(y):
        return None
    # Round 10 (A3): only when the sentence holds exactly one date expression (two dates, and the judges may have copied
    # different ones: held) and the result never depends on which judge is A (the same period written two ways: held).
    # Round 13: the agreed earlier date (both judges copy it and old_form accepts it as the publisher's own earlier date)
    # is not a second date.
    oa, ob = (a.get("old_date") or "").strip(), (b.get("old_date") or "").strip()
    oy = years(oa) if oa and norm(oa) == norm(ob) and date_on(oa, s) and old_form(oa, x, s) and old_form(ob, y, s) \
        and a.get("_old_held") and b.get("_old_held") else set()             # round 14 (3c): a date the channel holds
    ds = [d for d in scan_dates(s) if not (oy and {z for z in range(d[1].year, d[2].year + 1)} <= oy)]
    if len(ds) + len(NAMED_RELEASE.findall(s)) != 1 or len(set(re.findall(r"(?<!\d)20\d\d(?!\d)", s)) - {str(z) for z in oy}) != 1:
        return None
    rx, ry = rng(x), rng(y)
    if not rx or not ry or rx == ry:
        return None
    if rx[0] <= ry[0] and ry[1] <= rx[1]:
        return y
    if ry[0] <= rx[0] and rx[1] <= ry[1]:
        return x
    return None

# ------------------------------------------------------------------------------------------------- C3: the reply
def unfence(t):
    """The text inside a code fence (```json ... ```), or the text itself. Linear: no pattern that can backtrack (F-34)."""
    if len(t) >= 6 and t.startswith("```") and t.endswith("```"):
        inner, k = t[3:-3], 0
        while k < len(inner) and inner[k] in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ":
            k += 1
        return inner[k:].strip()
    return t

class _Repeated(ValueError):
    pass

def _no_repeats(pairs):
    if len({k for k, _ in pairs}) != len(pairs):
        raise _Repeated()
    return dict(pairs)

def strict_parse(text):
    """Amendment 1: the reply must be exactly one JSON answer line (a code fence around it is allowed). More than one
    answer object, one object with a field given twice (F-42), or any other text around it, counts as that judge failing.
    (answer, why)"""
    t = (text or "").strip()
    alone = unfence(t)
    try:
        a = json.loads(alone, object_pairs_hook=_no_repeats)
    except _Repeated:
        return None, "an answer with a field given twice (counts as more than one answer)"
    except Exception:
        n = len(re.findall(r'[{,]\s*"alert"\s*:', t))
        return None, "more than one answer object" if n > 1 else ("text around the answer line" if n == 1 else "no answer line")
    if not isinstance(a, dict) or "alert" not in a:
        return None, "no answer line"
    def val(v):                                           # round 10 (B15): a list (e.g. signers) is read as a list
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            return "; ".join(v)
        return v if isinstance(v, str) else "" if v is None else str(v)
    return {k: val(v) for k, v in a.items()}, ""

def failure(rec):
    """Why a judge's record is a failure (R8), or None."""
    if rec is None:
        return "no answer"
    if rec.get("err"):
        e = str(rec["err"]).lower()
        if "quota" in e or "credit" in e or "billing" in e:
            return "out of credit (%s)" % rec["err"]
        if "not started" in e or "no key" in e:
            return "judge not started (%s)" % rec["err"]
        if "timeout" in e or "timed out" in e:
            return "timed out (%s)" % rec["err"]
        if "401" in e or "403" in e:
            return "key refused (%s)" % rec["err"]
        return "error (%s)" % rec["err"]
    if rec.get("cut"):
        return "answer cut short (%s)" % rec.get("stop")
    a, why = strict_parse(rec.get("text"))
    if a is None:
        return why
    return None

# ------------------------------------------------------------------------------------------------- one answer
def _org(page):
    return family(page.get("publisher"))

def _hay(page):
    return norm((page.get("title") or "") + "\n" + (page.get("text") or ""))

def algs(sentence):
    """The post-quantum algorithms a sentence names, in order (for the headline only; never to decide what the change is)."""
    out = []
    for m in fill.ALG.findall(hy(sentence)):
        if m not in out:
            out.append(m)
    return out

# Where a listed post-quantum word must be for a headline to say "post-quantum" (F-19). "copied": in the quoted sentence or
# the judges' copied words, as the design says (JUDGE-V4-DESIGN). With the saved answers this HOLDS three real 2026 alerts
# whose sentence does not repeat the word (Cloudflare 2027, NIST 2024 call, the joint statement): reported to the owner.
# "paragraph": also in the quoted sentence's own paragraph or the page title (facts on the page). One line either way.
PQ_HEADLINE_WHERE = "paragraph"           # round 4 (coordinator, 13 Dec): "copied" held real, correct alerts

def _real_sentence(seg):
    """Round 10 (A5): a neighbouring sentence counts only if it reads as one: no pipes or bullets, at least 8 words, ends in
    sentence punctuation, not mostly capitalised words, no label in its first words ("Tags:", "Related reading:"), and not
    a list of short comma-separated items (navigation, tag lists, footers, teasers)."""
    seg = seg.strip()
    if re.search(r"[|•·›»▪◦►]", seg) or not re.search(r"[.!?][\"'’”)\]]?$", seg):
        return False
    words = re.findall(r"[A-Za-z][\w'’-]*", seg)               # words only: separators do not count
    if len(words) < 8 or sum(1 for w in words if w[:1].isupper()) / len(words) >= 0.4:
        return False
    if re.match(r"^\S+(?:\s+\S+){0,2}?\s*:", seg):
        return False
    parts = [x for x in re.split(r"[,;]", seg) if x.strip()]
    if len(parts) >= 4 and sum(len(x.split()) for x in parts) / len(parts) <= 2.5:
        return False
    return True

def _heading_start(seg):
    """Round 10 (A5): a fragment that starts with three capitalised words in a row reads as a heading or a menu run into
    the next sentence (the page store flattens line breaks), so it is not a neighbouring sentence."""
    w = seg.split()[:3]
    return len(w) == 3 and all(x[:1].isupper() for x in w)

def sentence_window(sentence, text):
    """Round 10 (A5): the quoted sentence with the one sentence before and the one after it in the page body, each only if
    it reads as a sentence (_real_sentence) and nothing stands between it and the quote: any text with no sentence
    punctuation between the previous sentence and the quote (a heading, a list item) shuts the window on that side, and a
    following fragment that starts like a heading does not count. A neighbour longer than 600 characters is cut to the 300
    characters next to the quote. The title is never part of it. "" if the sentence is not on the page."""
    n = norm(sentence)
    nb, where = norm_map(text or "")
    k = nb.find(n) if n else -1
    if k < 0:
        return ""
    start, end = where[k], where[k + len(n) - 1] + 1
    before, after = text[:start], text[end:]
    ends = [m.end() for m in re.finditer(r"[.!?][\"'’”)\]]?(?=\s)", before)]
    prev = ""
    if ends and not before[ends[-1]:].strip():
        prev = before[(ends[-2] if len(ends) > 1 else 0):ends[-1]].strip()
    m = re.search(r"[.!?][\"'’”)\]]?(?=\s|$)", after)
    nxt = after[:m.end()].strip() if m else ""
    if nxt and _heading_start(nxt):
        nxt = ""
    prev = prev[-300:] if len(prev) > 600 else prev
    nxt = nxt[:300] if len(nxt) > 600 else nxt
    return " ".join([sentence] + [x for x in (prev, nxt) if x and _real_sentence(x)])

def pq_words(a, page=None):
    """The headline may say "post-quantum" only when page text says it (F-19), never bare "quantum" (S4):
    - a milestone: the quoted sentence or the copied signature words (a post-quantum algorithm, post-quantum, quantum-safe
      or quantum-resistant), since that headline says post-quantum is in use;
    - a date or a call: the quoted sentence, the copied scope or signature words, or one real neighbouring sentence of the
      page body (sentence_window; never the title). Round 10: the page-wide "named move" rule (B5) is removed."""
    t = a.get("alert")
    if t == "MIGRATION_MILESTONE":
        return bool(PQ_STRONG.search(hy((a.get("sentence") or "") + " " + (a.get("signature_words") or ""))))
    hay = " ".join(a.get(k) or "" for k in ("sentence", "scope_words", "signature_words"))
    if PQ_STRONG.search(hy(hay)):
        return True
    if page is None or PQ_HEADLINE_WHERE != "paragraph":
        return False
    return bool(PQ_STRONG.search(hy(sentence_window(a.get("sentence") or "", page.get("text") or ""))))

def signers_on_page(a, page):
    """Watched families of the signers that are named on the page (F8: legal names count)."""
    from .judge import SIGNER_NAMES as ALIASES, name_on    # round 10 (B15): full official names; whole words only
    hay = norm(page.get("text") or "")                      # M1: the page body, not the title
    out = []
    for n in [x.strip() for x in str(a.get("signers") or "").split(";") if x.strip()]:
        base = norm(re.sub(r"\s*\([^)]*\)", "", n))
        if not (name_on(n, hay) or name_on(base, hay)):
            continue
        short = LEGAL_ENDING.sub("", base).strip(" ,")
        fam = SIGNER_ALIASES.get(base) or ALIASES.get(base) or ALIASES.get(short) or family(re.sub(r"\s*\([^)]*\)", "", n))
        out.append((n, fam, fam in set(ALIASES.values())))
    return out

def check_answer(a, page, ctx, which):
    """One judge's answer, checked alone against FACTS only (R1, R2, R3, R4, R7, R8): is what it copied on the page, are
    its dates on the page and placed in time, is the date earlier than what the page or the channel holds. No reading
    question is decided here. Returns a dict: status 'none' | 'pass' | 'hold' | 'silence'; reasons; what the headline needs."""
    r = {"judge": which, "answer": a, "type": a.get("alert"), "status": "pass", "silence": [], "hold": [], "product_note": None,
         "old_ok": False, "date_off_page": False}
    t = a.get("alert")
    if t == "NONE" or t not in ("AHEAD_OF_SCHEDULE", "MIGRATION_MILESTONE", "CALL_TO_MIGRATE_NOW"):
        r["status"] = "none"; return r
    text = page.get("text") or ""
    hay = _hay(page)
    s = a.get("sentence") or ""
    S = lambda why: r["silence"].append(why)
    H = lambda why: r["hold"].append(why)
    whole = lambda x: norm(x).rstrip(".!?")
    if not s.strip() or norm(s) not in hay or (len(s.strip()) < 25 and whole(s) not in
                                                {whole(x) for x in sentences((page.get("title") or "") + "\n" + text)}):
        S("the quoted sentence is not on the page"); r["status"] = "silence"; return r
    body = norm(text)
    # M1 (round 4): every copied string that can reach a headline or decide a check is on the page body, character for
    # character (S9: the title does not count). Off the page: the answer fails like a sentence not on the page.
    for k in ("scope_words", "signature_words"):
        v = a.get(k) or ""
        if not isinstance(v, str) or (v.strip() and norm(v) not in body):
            S("M1: the copied %s are not on the page" % k.replace("_", " ")); r["status"] = "silence"; return r
    if t == "AHEAD_OF_SCHEDULE" and (a.get("old_date") or "").strip() and not date_on(a.get("old_date"), text):
        S("M1: the earlier date %r is not on the page" % a.get("old_date")); r["status"] = "silence"; return r
    if len(text) > CUT and norm(s) not in norm(text[:CUT]):
        H("R8: the quoted sentence is beyond the part of the page the judges read (%d characters)" % CUT)
    # R1: an edit is judged only on what changed
    if page.get("earlier_texts") and not is_new(s, page["earlier_texts"]):
        S("R1: the quoted sentence was already on this address before (not new)")
    para = paragraph_of(s, text) or s
    gov = page.get("gov") == "yes"
    pday = page_day(page.get("date"))
    org = _org(page)
    if t == "AHEAD_OF_SCHEDULE":
        scope = a.get("scope")
        sw = a.get("scope_words") or ""
        ok_scope = scope in ("WHOLE_ORGANISATION", "SIGNATURES_OR_CERTIFICATES") or (scope == "GOVERNMENT_DEADLINE" and gov)
        if not ok_scope or len(sw.strip()) < 3:                 # on the page body: checked for every type above (M1)
            S("scope check")
        new, old = a.get("new_date") or "", a.get("old_date") or ""
        # Round 16 (items 3, 4): every copied date is one date or one year read completely; a range, a list or a form the
        # reader cannot read whole is HELD, and no comparison (already past, a delay) is made with it.
        one_new = single_date(new)
        if not one_new:
            H("R3: date not in a plain form (%r): only a year, Month YYYY or a day are read (round 18)" % new)
        if old.strip() and not single_date(old):
            H("R3: earlier date not in a plain form (%r)" % old)
        if date_fragment(new, s) or (old.strip() and date_fragment(old, s)):
            H("R3 (round 21): the copied date is part of a longer date in the sentence (%r)" % new)
        if not date_on(new, para):
            S("R3 (B4): the date %r is not in the quoted sentence or its paragraph" % new); r["date_off_page"] = True
        # Round 5: an earlier date counts only when the quoted sentence itself gives it beside the new date, with a word
        # of moving: an earlier date elsewhere on the page may be for other systems (then NEW DEADLINE, never AHEAD).
        # Round 8 (M3): the earlier date counts only when the quoted sentence gives it, by its form, as the publisher's
        # own earlier date for the same thing (old_form); otherwise the alert is a NEW DEADLINE with the new date only.
        r["old_ok"] = bool(old) and date_on(old, s) and old_form(old, new, s)
        if old.strip() and not r["old_ok"]:
            # Round 14 (3a, 3b): an earlier date the judge gives but the sentence's form does not support is never ignored.
            # Wholly before the new date: a date moved later, SILENT (a delay never alerts; told once, ruling 1). Else HELD.
            orr, nr0 = (rng(old), rng(new)) if one_new and single_date(old) else (None, None)
            if orr and nr0 and orr[1] < nr0[0]:
                S("R3 (B3): the judge's earlier date (%s) is before the new date: a delay never alerts" % old)
            else:
                r["old_unplaced"] = True                  # held at the end unless the channel holds that date (3a)
        sx = full_sentence(s, text)                           # round 10 (A7): the whole page sentence
        # Round 14 (replaces round 13's past-year rule): only the page's OWN publication date, pulled in with the sentence
        # (a dateline: the same day as the page's date), is not a competing date. Every other year counts, past ones too.
        spans = [(d0.year, d0, d1) for k, d0, d1, _ in scan_dates(sx, pday)] if pday else []
        past = {z for z in years(sx) if any(y0 == z for y0, _, _ in spans) and all(d0 == d1 == pday for y0, d0, d1 in spans if y0 == z)
                and len(re.findall(r"(?<!\d)%d(?!\d)" % z, sx)) == sum(1 for y0, _, _ in spans if y0 == z)}
        extra = (years(sx) - years(new) - past - (years(old) if r["old_ok"] else set())) | ({x.lower() for x in NAMED_RELEASE.findall(sx)} -
                                                       {x.lower() for x in NAMED_RELEASE.findall(new + " " + old)})
        if occurrences(s, text) > 1:
            H("the quoted sentence appears more than once on the page: which thing its date covers cannot be placed")
        # Round 16 (A5c): within the new date's own year, another date phrase that does not overlap it ("by March 2027 ...
        # by December 2027") is a second date too; the page's own dateline is not.
        nr1 = rng(new) if one_new else None
        if nr1:
            for k_, d0, d1, sp in scan_dates(sx, pday):
                if d0.year in years(new) and not (d0 <= nr1[1] and d1 >= nr1[0]) and not (d0 == d1 == pday):
                    extra.add(sx[sp[0]:sp[1]])
        # Round 18 (A): every other date-LIKE token in the sentence competes, parsed or not (LATE-2032, FY-2032, H1, a month).
        keep = _copied_spans(new, sx, pday) + (_copied_spans(old, sx, pday) if r["old_ok"] else [])
        extra |= set(date_like(sx, keep, pday))
        if extra:
            H("the quoted sentence gives more than one date (%s): which thing the date covers cannot be placed" % ", ".join(sorted(map(str, extra))))
        nr = rng(new) if one_new else None
        arr = _day(page.get("arrived") or "")
        if nr and arr and nr[1] < arr:
            S("R3 (A7): the date is already past on the day the page arrived")
        moved = False
        if r["old_ok"]:
            orng = rng(old) if single_date(old) else None       # round 16: a range is never compared
            rel = rel_range(old, pday) if not orng and nr and EARLIER_WORDS.search(s) else None
            if rel:                                       # B5: "several years out" read from the page's own date
                if nr[1] < rel[0]:
                    moved = True
                else:
                    H("R3: the page's earlier date cannot be compared with the new one")
            elif orng and nr:
                if not nr[1] < orng[1]:
                    S("R3 (B3): the new date is not earlier than the page's own earlier date (a delay never alerts)")
                else:
                    moved = True                            # the page itself moves its date earlier (facts: both dates read)
            else:
                H("R3: the page's earlier date cannot be compared with the new one")
        if gov:
            # R3 (F-11): the dates this body already published, by year and the day each was published. A year the body
            # already published is not proof of the same systems (a reading question, `covered`); a later date than one it
            # published is not proof of a delay either. Either is HELD for the owner, never posted and never silenced by code.
            held = {int(k): v for k, v in ((ctx.get("gov_held") or {}).get(org) or {}).items()}
            ys = years(new)
            # Round 11: what counts as already published for this page (gov_published: another address; a hand-list entry
            # only when strictly earlier). Round 8 (M1), whatever the judges answer (a "moved" date too):
            # (a) the body's OWN published deadlines: the same year or a later one is HELD;
            # (b) another government body OF THE SAME COUNTRY (configuration): the exact same year is HELD (a body restating
            #     another's deadline). A body of another country never counts; a later year than another body's is not held.
            gp = gov_published(ctx, page)
            own = set((gp.get(org) or {}))
            before = own
            country = (ctx.get("gov_country") or {}).get(org)
            same = {}
            for body, yd in gp.items():
                if body != org and country and (ctx.get("gov_country") or {}).get(body) == country:
                    for y in yd:
                        same.setdefault(y, []).append(body)
            if ys:
                if all(y in own for y in ys):
                    H("R3 (F-11): the year %s is a deadline %s already published; code cannot tell whether it covers the "
                      "same systems" % (", ".join(map(str, sorted(ys))), org))
                elif any(y < min(ys) for y in own):
                    H("R3 (F-11): a later date than a deadline %s already published (%s); code cannot tell whether it covers "
                      "the same systems (a delay never alerts)" % (org, ", ".join(str(y) for y in sorted(own) if y < min(ys))))
                elif (page.get("earlier_texts") or page.get("first_seen") is False) and gov_own_address(ctx, page) \
                        and max(ys) >= min(gov_own_address(ctx, page)):
                    # Round 14 (S2) / round 16 (item 5): an edit of the address that itself published a year for this body,
                    # giving the same year (any precision) or a later one, is HELD; only an earlier year may post.
                    H("R3 (F-11): an edit of the address that itself published %s's %s deadline gives %s, the same year or "
                      "a later one" % (org, ", ".join(map(str, sorted(gov_own_address(ctx, page)))), ", ".join(map(str, sorted(ys)))))
                elif all(y in same for y in ys):
                    H("R3 (F-11): the year %s is a deadline already published by %s (the same country); code cannot tell "
                      "whether this page restates it" % (", ".join(map(str, sorted(ys))), ", ".join(sorted({b for y in ys for b in same[y]}))))
            r["old_is_held"] = bool(old.strip()) and bool(years(old)) and years(old) <= before
            if r["old_ok"] and r["old_is_held"]:
                r["old_held"] = True                        # round 10 (A2): the earlier date is one this body published
            later = [y for y in before if ys and y > max(ys)]
            if later:
                r["gov_later"] = min(later)                 # R3 (b): a held deadline of the same body that is later
        else:
            held = (ctx.get("company") or {}).get(org)
            if old.strip():                                 # round 10 (A2): the earlier date is one the channel holds
                if a.get("scope") == "WHOLE_ORGANISATION":
                    r["old_is_held"] = bool(held) and same_date(old, held["raw"])[0]
                else:
                    r["old_is_held"] = any(same_date(old, x.get("raw") or "")[0] for x in (ctx.get("hand_other") or {}).get(org) or [])
                r["old_held"] = bool(r["old_ok"] and r["old_is_held"])
            if a.get("scope") == "WHOLE_ORGANISATION":
                if held:
                    hy, ny = held["year"], first_year(new)
                    if ny is None:
                        H("T4: a date with no year cannot be compared with the held company-wide year %s" % held["raw"])
                    elif ny > hy:
                        S("R3: a company-wide date later than the held one (%s): a delay never alerts" % held["raw"])
                    elif ny == hy and nr and rng(held["raw"]) and nr[0] > rng(held["raw"])[1]:
                        S("R3 (amendment 4): a company-wide date later than the held one (%s): a delay never alerts" % held["raw"])
                    elif ny == hy and nr and rng(held["raw"]) and (nr[1] - nr[0]).days < 364 \
                            and (rng(held["raw"])[1] - rng(held["raw"])[0]).days < 364 and nr[1] < rng(held["raw"])[0]:
                        r["tracked"] = held                 # round 10 (B12): earlier within the held year, at month precision
                    elif ny == hy and moved:
                        H("R3 (S4): the page moves its date to the year the channel already holds (%s): a new move cannot be "
                          "told from a recap of an earlier one" % held["raw"])
                    elif ny == hy:
                        if held.get("by_hand_or_posted"):
                            H("R3 (amendment 2): repeats the company-wide date the channel holds (%s)" % held["raw"])
                        else:
                            S("R3: repeats the company-wide date on the plan page (%s)" % held["raw"])
                    else:
                        r["tracked"] = held
                elif org in (ctx.get("plan_unreadable") or set()):
                    H("R3 (B6): the held company-wide date cannot be read right now")
            else:
                if held:
                    ny = first_year(new)
                    if ny is None:
                        H("T4: a named release with no year cannot be compared with the held company-wide year (%s)" % held["raw"])
                    elif ny >= held["year"]:
                        S("R4 (ruling 1): a product date not earlier than the company-wide year (%s)" % held["raw"])
                        r["product_note"] = "%s: %s for %s (held company-wide date: %s)" % (org, new, sw, held["raw"])
                elif org in (ctx.get("plan_unreadable") or set()):
                    H("R3 (B6): the held company-wide date cannot be read right now")
                r["product"] = True
    elif t == "MIGRATION_MILESTONE":
        if not pday:
            H("R2: the page has no date, so the change cannot be placed in time")
        else:
            # T1 (F-26): a date in the sentence placed more than 14 days before the page. A day, a month or a quarter places
            # the change: SILENT. A bare year may be a year mentioned in passing ("a root created in 2025"), so it only holds:
            # whether the change is new is the judges' question (`timing`).
            # Round 10 (B11): the whole sentence as the page writes it (A7); a period counts as old only when it ENDED more
            # than 14 days before the page (the current month or quarter and future dates never count); a day or month
            # without a year is not placed at all. Code cannot tell whether the date is the change's own date or one in
            # another clause ("standardised by NIST in August 2024"), so it HOLDS with the reason; whether the change is
            # new is the judges' `timing` (both RECAP: silent; one RECAP: held as a disagreement).
            sx = full_sentence(s, text)
            ds = [(k, b0) for k, a0, b0, _ in scan_dates(sx, pday) if k not in ("md", "dm")]
            if re.search(r"\blast (year|month)\b", sx, re.I):
                ds.append(("rel", pday - datetime.timedelta(days=60)))
            old = [(k, d) for k, d in ds if (pday - d).days > 14]
            if old:
                H("R2 (T1, F-26): the sentence names a date that ended more than 14 days before the page (%s); code cannot tell "
                  "whether it dates the change" % ", ".join(sorted({d.isoformat() for k, d in old})))
    elif t == "CALL_TO_MIGRATE_NOW":
        if not gov:
            watched = [x for x in signers_on_page(a, page) if x[2]]
            if len({x[1] for x in watched}) < 2:
                S("signers check")
    if t == "AHEAD_OF_SCHEDULE" and not gov and (a.get("scope") or "") not in ("", "WHOLE_ORGANISATION") \
            and years(a.get("new_date") or "") and part_year_held(ctx, org, a.get("new_date") or ""):
        # Round 16 (item 7): a part's date in a year the channel already holds for a part of this publisher (by hand or
        # posted) is HELD whatever the judges answer about `covered`: code cannot tell whether it is the same product.
        H("R4: the channel already holds a date in %s for a part of %s (by hand or posted); code cannot tell whether this "
          "is the same product" % (", ".join(map(str, sorted(years(a.get("new_date") or "")))), org))
    if r.get("old_unplaced") and not r.get("old_is_held"):
        # Round 14 (3a): the judge gives an earlier date that the sentence does not give as the publisher's own earlier date,
        # and the channel does not hold it for this publisher or body (a held date is compared by R3/R4 as before): HELD.
        H("R3: the judge gives an earlier date (%s) that the quoted sentence does not give as the publisher's own earlier "
          "date, and the channel does not hold it for %s" % (a.get("old_date"), org))
    if t == "AHEAD_OF_SCHEDULE" and r["old_ok"] and not r.get("old_held"):
        # Round 14 (3c): the page's earlier date counts as "the earlier date" (not a second date, and a "moves its date"
        # headline) only when the channel holds it for this publisher or this body published it; otherwise it is a
        # competing date in the sentence ("by 2027, not 2030 as NIST requires"): HELD.
        H("the quoted sentence gives more than one date (%s): the earlier date is not one the channel holds for %s"
          % (a.get("old_date"), org))
    if r["silence"]:
        r["status"] = "silence"
    elif r["hold"]:
        r["status"] = "hold"
    return r

# ------------------------------------------------------------------------------------------------- both answers
def _words(s):
    from .onepost import _words as w
    stop = {"will", "has", "have", "had", "now", "today", "every", "all", "new", "since", "carries", "replaced", "replaces"}
    return {x for x in w(s) if x not in stop and not x.isdigit()}

# F-15: words that name no particular thing (the kind of change, the algorithms, the date words), so two sentences sharing
# only these are not "the same thing". The publisher's and the watched organisations' names are taken out too.
GENERIC = {"sign", "signs", "signed", "signing", "signature", "signatures", "key", "keys", "certificate", "certificates", "cert",
           "certs", "post-quantum", "quantum", "pqc", "pq", "cryptography", "crypto", "migration", "migrate", "migrating", "move",
           "moves", "moving", "complete", "completes", "completing", "use", "uses", "using", "used", "also", "with", "by", "for",
           "our", "its", "their", "the", "a", "an", "in", "on", "to", "of", "and", "or", "from", "this", "that", "these", "year",
           "years", "date", "deadline", "plan", "plans", "target", "products", "product", "services", "service", "systems",
           "system", "company", "organisation", "organization", "change", "changes", "migrated", "transition", "deploy",
           "deployed", "deploys", "rollout", "roll", "out"}

def _thing_words(s, page):
    from .judge import ALIASES
    names = set()
    for n in list(ALIASES) + [page.get("publisher") or ""]:
        names |= set(norm(n).replace("'", " ").split())
    algs_ = {x.lower() for x in fill.ALG.findall(s or "")} | {x.lower().split("-")[0] for x in fill.ALG.findall(s or "")}
    return {x for x in _words(s) if x not in GENERIC and x not in names and x.lower() not in algs_
            and not MONTH_RX_FULL.fullmatch(x) and not re.fullmatch(r"\d+", x)}

MONTH_RX_FULL = re.compile("(?:%s)" % MONTH_RX, re.I)

PART_WORDS = re.compile(r"\b(?:divisions?|units?|teams?|product(?!s)(?!\s+suite)|platforms?|service lines?|regions?|"
                        r"subsidiar(?:y|ies)|resolver|our\s+(?:\S+\s+){1,2}?business)\b", re.I)
_WHOLE_WORDS = {"entire", "whole", "all", "every", "our", "its", "the", "company", "organisation", "organization", "we", "us",
                "it", "they", "today", "now", "by", "in", "from", "this", "next", "year"}
_SUBJECT_END = re.compile(r"\b(?:will|is|are|has|have|plans?|aims?|expects?|intends?|must|shall|can|to)\b", re.I)

def names_part(sw, page, sentence=None):
    """Round 8/10 (S6, A6): copied scope words (or the quoted sentence's subject: the words before its first verb) that
    name a part of the organisation: a named release; a capitalised name that is a thing word (_thing_words), not a word
    such as "Entire"; a lower-case name written with inner capitals or digits ("iCloud", "1.1.1.1"); or a part word
    (division, unit, team, product, platform, service line, region, subsidiary, "our X business"). Only ever holds more."""
    subj = ""
    if sentence:
        m = _SUBJECT_END.search(sentence)
        subj = sentence[:m.start()] if m else ""
    for hay in (sw or "", subj):
        if NAMED_RELEASE.search(hay) or PART_WORDS.search(hay):
            return True
        things = _thing_words(hay, page)
        for w in re.findall(r"[^\s,;:()]+", hay):
            k = norm(w).strip(".,;:()")
            if k in _WHOLE_WORDS or re.sub(r"'(?:re|s|ve|ll|d|m)$", "", k) in _WHOLE_WORDS | {"i", "you"}:
                continue                                      # round 13: "We're", "It's" are pronouns, not names
            stem = lambda t: t[:-1] if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else t   # onepost._words' stem
            forms = {k, stem(k), re.sub(r"['’]s?$", "", k), stem(re.sub(r"['’]s?$", "", k))}
            if w[:1].isupper() and forms & things:          # round 16 (item 8): "Workers", "Pages", "Workspace's" as named
                return True
            if re.search(r"[a-z][A-Z]", w) or re.fullmatch(r"\d+(?:\.\d+)+", w.strip(".,;:()")):
                return True
    return False

def same_thing(ra, rb, page):
    """T5: the same sentence, or sentences in the same paragraph sharing the thing's name words; and for dates the same
    year and month. (same, why)"""
    a, b = ra["answer"], rb["answer"]
    if a.get("alert") == b.get("alert") == "AHEAD_OF_SCHEDULE" and a.get("scope") != b.get("scope") \
            and norm(a.get("sentence")) == norm(b.get("sentence")):
        return False, "the judges give different scopes for the same sentence (A %s, B %s)" % (a.get("scope"), b.get("scope"))
    if norm(a.get("sentence")) != norm(b.get("sentence")):
        # Round 5: the live page store flattens HTML text (no paragraph breaks), so the paragraph is not required. Two
        # different sentences are the same thing when the type, the scope and the date agree and they share the thing's
        # name words; the same paragraph alone is never enough.
        if a.get("alert") != b.get("alert"):
            return False, "the judges quote different sentences for different alerts"
        if a.get("alert") == "AHEAD_OF_SCHEDULE" and a.get("scope") != b.get("scope"):
            return False, "the judges quote different sentences with different scopes (A %s, B %s)" % (a.get("scope"), b.get("scope"))
        # Round 6: an organisation has one company-wide date. Both judges giving a whole-organisation date (the date is checked
        # below) point at the same thing, whatever words they quote; the word tests separate two products, two government
        # deadlines or two milestones.
        # Round 8 (S6): not when either judge's copied scope words name a part (a product, a release).
        whole = a.get("alert") == "AHEAD_OF_SCHEDULE" and a.get("scope") == b.get("scope") == "WHOLE_ORGANISATION" \
            and not names_part(a.get("scope_words"), page, a.get("sentence")) \
            and not names_part(b.get("scope_words"), page, b.get("sentence"))
        if not whole and len(_thing_words(a["sentence"], page) & _thing_words(b["sentence"], page)) < 2:
            return False, "the judges' sentences do not name the same thing"
        if not whole and a.get("alert") == "AHEAD_OF_SCHEDULE" and not _common_words(a.get("scope_words") or "", b.get("scope_words") or ""):
            return False, "the judges' copied words for what the date covers are different things (F-15)"
    if a.get("alert") == "AHEAD_OF_SCHEDULE":
        ok, why = same_date(a.get("new_date") or "", b.get("new_date") or "")
        if not ok and not nested_in_sentence(a, b):          # round 9: the same sentence, copied with more or less detail
            return False, why
    return True, ""

def _common_words(x, y):
    """The part of two copied phrases both support: the shorter if one holds the other, else nothing."""
    nx, ny = norm(x), norm(y)
    if not nx or not ny:
        return ""
    if nx in ny:
        return x.strip()
    if ny in nx:
        return y.strip()
    return ""

_PQ_QUAL = r"(?:post-quantum|quantum[- ](?:safe|resistant|secure)|\bPQC\b|ML-DSA|SLH-DSA|FN-DSA|\bLMS\b|\bXMSS\b|Merkle Tree)"
_NOUN_RX = {"certificates": r"certificates?", "signatures": r"sign(?:s|ed|ing|ature|atures|er|ers)?", "keys": r"keys?"}

_MODIFIER = r"(?:[A-Z][A-Z0-9.]+|[\w.]*\d[\w.-]*|\(\s*[A-Z][A-Za-z-]{1,8}\s*\)|[a-z-]+(?:al|ic|ive|ed|ing|ous|able|ible))"

def _pq_noun(noun, s):
    """Round 13/14: the sentence calls the noun post-quantum: the post-quantum word or algorithm modifies the noun
    DIRECTLY: at most two words between, each an adjective by its form (-al, -ic, -ive, -ed, -ing, -ous, -able, -ible),
    an acronym, a word with a digit or a bracketed abbreviation, never another noun or a function word ("post-quantum
    digital signatures", "ML-DSA signing keys"; not "post-quantum readiness reviews of all certificates"); or the noun
    is moved directly "to/with/using" a post-quantum word ("digital signatures to post-quantum cryptography")."""
    s, nx = hy(s or ""), _NOUN_RX[noun]
    return bool(re.search(_PQ_QUAL.replace("(?:", "(?i:", 1) + r"(?:\s+" + _MODIFIER + r"){0,2}?\s+(?i:" + nx + r")\b", s)
                or re.search(r"\b" + nx + r"\s+(?:to|with|using)\s+" + _PQ_QUAL, s, re.I))

# Round 17: a headline never BROADENS. Words the judges copied from the sentence may be printed; a noun the code supplies
# (certificates, signatures, keys) only when both quoted sentences support it; otherwise neutral wording chosen by scope.
# Round 18 (B): a deadline headline prints only copied words or one fixed safe wording ("moving to post-quantum
# cryptography", for a whole-organisation date or a government deadline whose sentences both speak of a general move);
# otherwise the alert is HELD. The owner may reverse this default for a part scope: set PART_SCOPE_WITHOUT_WORDS to the
# old neutral wording ("a post-quantum change to part of its systems") instead of None.
PART_SCOPE_WITHOUT_WORDS = None
CANNOT_NAME = "R7 (round 18): the headline cannot name what the date is for"
GENERAL_WORDING = "moving to post-quantum cryptography"
# "quantum-vulnerable", "non-quantum-safe" and the like are never post-quantum words.
PQ_WORD = re.compile(r"(?<!non-)(?<!non )(?<!not )(?:post-quantum|quantum[- ](?:safe|resistant|secure)(?![\w-]))|\bPQC\b|ML-DSA|"
                     r"SLH-DSA|FN-DSA|ML-KEM|\bLMS\b|\bXMSS\b", re.I)
_PQ_GENERAL = r"(?:post-quantum|quantum[- ](?:safe|resistant))(?:\s+(?:cryptography|algorithms|security))?(?:\s*\(PQC\))?|PQC"
GENERAL_MOVE = re.compile(r"\b(?:(?:migrat(?:e|es|ed|ing|ion)|transition(?:s|ed|ing)?|mov(?:e|es|ed|ing))\s+(?:to|towards|onto)\s+(?:the\s+)?"
                          r"(?:" + _PQ_GENERAL + r")|adopt(?:s|ed|ing|ion of)?\s+(?:" + _PQ_GENERAL + r")|(?:" + _PQ_GENERAL +
                          r")\s+(?:migration|transition))(?!\s+(?:for|of|in|across|on|to\s+(?!20\d\d))\b)", re.I)
# Words that may stand in a general move's clause without narrowing it (the subject, and what follows the move).
_SUBJECT_OK = {"we", "it", "this", "they", "the", "our", "its", "their", "agencies", "federal", "all", "organisations",
               "organizations", "government", "department", "company", "today", "now", "also", "us", "u.s.", "uk",
               # generic plan words ("our post-quantum target", "the migration timeline"): name no part of the organisation
               "post", "quantum", "pqc", "cryptography", "plan", "target", "timeline", "goal", "migration", "transition",
               "roadmap", "program", "programme", "deadline", "date", "work", "by", "in",
               "entire", "whole", "every", "products", "services", "systems", "product", "suite", "network", "networks"}
_AUX = re.compile(r"^(?:will|would|shall|should|must|may|can|could|is|are|was|were|be|has|have|had|'s|'re|'ve)$", re.I)
_TRAIL_OK = {"by", "in", "before", "from", "to", "no", "later", "than", "the", "end", "of", "year", "years", "one", "two",
             "earlier", "previously", "planned", "originally", "as", "soon", "possible", "and", "its", "our", "timeline",
             "forward", "target", "date", "deadline", "goal", "a", "at", "latest"}
_BEFORE_NOUN_OK = {"our", "its", "their", "the", "a", "with", "for", "of", "to", "and", "full", "complete", "entire", "whole"}

def _org_words(page):
    from .judge import ALIASES
    w = set()
    for n in [page.get("publisher") or "", _org(page)] + [k for k, v in ALIASES.items() if family(v) == _org(page)]:
        w |= set(norm(n).replace("'", " ").split())
    return w

_MOVE_OBJ = re.compile(r"\b(?:migrat\w*|transition\w*|mov(?:e|es|ed|ing)|switch\w*|upgrad\w*|convert\w*)\s+((?:[^\s.;,]+\s+){1,8}?)"
                       r"(?:to|onto|towards)\s+(?:the\s+)?(?:" + _PQ_GENERAL + r")", re.I)
_WHOLE_OBJ = {"all", "every", "entire", "whole", "its", "our", "their", "the", "of", "and", "products", "services", "systems",
              "infrastructure", "estate", "operations", "organisation", "organization", "company", "business", "networks",
              "network", "work", "product", "suite", "portfolio"}

def _subject(pre, ow):
    subj = []
    for k, w in enumerate(pre):
        if _AUX.match(w) or (k > 0 and re.search(r"(?:s|ing|ed)$", w) and w not in _SUBJECT_OK and w not in ow):
            break
        subj.append(w)
    return subj

_FOR_LEAD = re.compile(r"^\s*For\s+([^.;:,]{1,120}?)\s*[:,]", re.I)

def for_lead(s, page):
    """Round 21 (2): a leading "For <something>:" / "For <something>," clause that names something narrower than the body."""
    m = _FOR_LEAD.match(hy(s or ""))
    return bool(m) and not general_phrase(m.group(1), page)

_GENERAL_EXTRA = {"fully", "internal", "complete", "full", "quantum-safe", "quantum-resistant", "post-quantum", "pqc",
                  "cryptography", "secure", "ready", "migration", "transition", "migrate", "move", "moving", "to", "of", "and",
                  "the", "its", "their", "our", "your", "pq", "all", "entire", "whole", "quantum", "safe", "resistant", "cryptographic"}

def general_phrase(x, page):
    """Round 21 (2): copied scope words that name nothing narrower than the body: only whole-organisation words, the
    body's own names, subject words ("agencies") and post-quantum words."""
    ow = _org_words(page)
    w = re.findall(r"[a-z0-9][a-z0-9-]*", re.sub(r"'s\b", "", hy(x or "").lower().replace("\u2019", "'")))
    return all(t in _WHOLE_OBJ or t in _SUBJECT_OK or t in ow or t in _GENERAL_EXTRA for t in w)

def narrowed(s, page):
    """Round 18 (B1): True when a whole-organisation sentence visibly narrows what the date is for: a narrowed subject
    (anything but the body, "we", "agencies"...), a move phrase whose clause is narrowed (general_move fails on it), or a
    move of an object that is not the whole organisation ("move its Android signing to ...")."""
    s2 = hy(s or "").replace("\u2019", "'")
    ow = _org_words(page)
    ok = lambda w: w in _SUBJECT_OK or w in ow or re.fullmatch(r"\d{1,4}(?:st|nd|rd|th)?", w) or w in MONTH_NAMES
    first = re.split(r"[.;:]", s2, 1)[0]
    words = re.findall(r"[a-z0-9.]+|'[a-z]+", first.lower())
    if any(not ok(w) for w in _subject(words, ow)):
        return True
    if for_lead(s, page):                                          # round 21 (2)
        return True
    if GENERAL_MOVE.search(s2) and not general_move(s, page):
        return True
    for m in _MOVE_OBJ.finditer(s2):
        if any(w not in _WHOLE_OBJ and w not in ow for w in re.findall(r"[a-z0-9]+", m.group(1).lower())):
            return True
    return False

def general_move(s, page):
    """Round 18 (B): True when the sentence speaks of moving to post-quantum cryptography in GENERAL: a GENERAL_MOVE
    phrase whose clause has no narrowed subject (only the body, "we", "agencies"...) and nothing narrowing after it
    (only dates and date words), and, for the noun form, no other word directly before it."""
    if for_lead(s, page):                                          # round 21 (2): "For federal badge issuance: agencies must ..."
        return False
    s = hy(s or "").replace("’", "'")
    ow = _org_words(page)
    for m in GENERAL_MOVE.finditer(s):
        start = max(s.rfind(c, 0, m.start()) for c in ".;:") + 1
        ends = [k for k in (s.find(c, m.end()) for c in ";") if k >= 0]
        stop = min(ends) if ends else len(s)
        pre = re.findall(r"[a-z0-9.]+|'[a-z]+", s[start:m.start()].lower())
        subj = _subject(pre, ow)
        dates_ok = lambda w: re.fullmatch(r"\d{1,4}(?:st|nd|rd|th)?|20\d\d", w) or w in MONTH_NAMES
        if any(not (w in _SUBJECT_OK or w in ow or dates_ok(w)) for w in subj):
            continue
        if not re.match(r"(?i)(?:migrat|transition|mov|adopt)", m.group(0)):      # the noun form: no narrowing word before it
            prev = pre[-1] if pre else ""
            if prev and not (prev in _BEFORE_NOUN_OK or prev in ow or dates_ok(prev)):
                continue
        tail = s[m.end():stop]
        for _, _, _, (p, q) in sorted(scan_dates(tail), key=lambda x: -x[3][0]):
            tail = tail[:p] + " " + tail[q:]
        if any(w not in _TRAIL_OK for w in re.findall(r"[a-z0-9]+", tail.lower())):
            continue
        return True
    return False

_MS_NOUN = re.compile(r"\s+(?:(?!(?:and|or|with|for|to|of|in|on|by|the|a|an|its|their|our|is|are|was|were|be|from|that|"
                      r"which|as|at|certificates?|signatures?|keys?)\b)[A-Za-z][\w-]*\s+){0,2}?(certificates?|signatures?|keys?)\b", re.I)
_PLURAL = {"certificate": "certificates", "signature": "signatures", "key": "keys"}
# Round 21 (1): what may never stand between the algorithm and its noun, and a classical name directly before the noun.
_MS_JOIN = re.compile(r"\b(?:alongside|versus|vs\.?|and|or|with|plus|beside|besides|over|instead\s+of|rather\s+than|unlike|than|against|not)\b", re.I)
CLASSICAL = r"(?:RSA|ECDSA|ECDH|ECC|EC|Ed25519|Ed448|DSA|P-256|P-384|P-521|secp256r1|X25519)(?:[-\s]?\d{3,5})?"
_CLASSICAL_RX = re.compile(r"(?<![\w-])" + CLASSICAL + r"(?![\w-])", re.I)

def milestone_noun(s, agreed_algs):
    """Round 18 (B2): the noun a milestone sentence gives to the agreed algorithm: the algorithm directly before the noun
    (at most two describing words between: "ML-DSA-65 signing keys", "an ML-DSA-87 Authenticode signature"); else the
    round-14 form; else a signing verb with the algorithm as its instrument ("signed with ML-DSA-65") gives signatures."""
    s = hy(s or "")
    for alg in agreed_algs:
        for m in re.finditer(re.escape(alg) + r"(?![\w-])", s):
            n = _MS_NOUN.match(s, m.end())
            if n:
                between = s[m.end():n.start(1)]
                if _MS_JOIN.search(between) or _CLASSICAL_RX.search(between) or algs(between) or _CLAUSE_BREAK.search(between):
                    continue                                       # round 21 (1), round 23 (B): not the algorithm's own noun
                x = n.group(1).lower()
                # round 22 (2): the noun stands directly after the algorithm with no classical name, join word or other
                # algorithm between (checked above), so a classical name before ANOTHER use of the noun elsewhere in the
                # sentence ("... in addition to its RSA signature") does not take it away
                return _PLURAL.get(x, x)
    others = set(algs(s)) - set(agreed_algs or [])                  # round 21 (1): another algorithm in the sentence: no fallback noun
    for n in ("certificates", "signatures", "keys"):
        if _pq_noun(n, s) and not _classical_before(n, s) and not (agreed_algs and others) and same_clause(s, agreed_algs, n):
            return n
    for alg in agreed_algs:
        if re.search(r"\bsign(?:s|ed|ing)?\b(?:\s+[^\s.;]+){0,10}?\s+with\s+(?:an?\s+|the\s+)?" + re.escape(alg) + r"(?![\w-])", s, re.I):
            m = re.search(r"\bsign(?:s|ed|ing)?\b(?:\s+[^\s.;]+){0,10}?\s+with\s+(?:an?\s+|the\s+)?" + re.escape(alg) + r"(?![\w-])", s, re.I)
            if _CLAUSE_BREAK.search(m.group(0)):
                return None                                        # round 23 (B): the verb is in another clause
            return None if _classical_before("signatures", s) else "signatures"
    return None

# Round 23 (B): a noun is the algorithm's only when both stand in the same clause: no clause word (while, whereas,
# although, though, but) and no comma, semicolon, colon or dash between them, in either order. Otherwise no noun.
_CLAUSE_BREAK = re.compile(r"\b(?:while|whilst|whereas|although|though|but)\b|[,;:\u2013\u2014]|\s-\s", re.I)

def same_clause(s, agreed_algs, noun):
    """Round 23 (B): some use of the noun and some agreed algorithm with nothing from _CLAUSE_BREAK between them (True when
    no algorithm is agreed: the noun's own post-quantum word then stands directly before it, see _pq_noun)."""
    if not agreed_algs:
        return True
    stem = noun.rstrip("s")
    nouns = [m.span() for m in re.finditer(r"\b%ss?\b" % stem, s, re.I)]
    for alg in agreed_algs:
        for m in re.finditer(re.escape(alg) + r"(?![\w-])", s):
            for n0, n1 in nouns:
                between = s[m.end():n0] if n0 >= m.end() else s[n1:m.start()]
                if not _CLAUSE_BREAK.search(between):
                    return True
    return False

def _classical_before(noun, s):
    """Round 21 (1): a classical algorithm name directly before the noun ("RSA-2048 certificates") anywhere in the sentence."""
    stem = noun.rstrip("s")
    return bool(re.search(r"(?<![\w-])" + CLASSICAL + r"\s+" + stem + r"s?\b", s or "", re.I))

def _in_both(words, a, b):
    w = norm(words or "")
    return bool(w) and w in norm(a.get("sentence") or "") and w in norm(b.get("sentence") or "")

# Round 22 (1): a copied scope phrase whose words refer back to something ("every certificate it issues", "the keys the
# service uses") means what the pronoun or the description refers to. Printed after the organisation's name it claims the
# whole organisation, so it is printed only when the quoted sentence's subject IS the organisation ("Google will ...", directly
# followed by a lower-case word; "We" never: "it" or "they" is not "we"); a description of a part ("the service") never.
_REFER = re.compile(r"(?<![\w-])(?:it|its|they|them|their|theirs|itself|themselves)(?![\w-])", re.I)
_PART_REF = re.compile(r"(?<![\w-])(?:the|this|that|these|those)\s+(?:[\w-]+\s+){0,3}?(?:service|services|product|products|platform|platforms|offering|"
                       r"offerings|solution|solutions|tool|tools|feature|features|system|systems|api|apis|app|apps|application|"
                       r"applications|unit|units|division|divisions|team|teams|business|businesses)(?![\w-])", re.I)

def _org_subject(s, org):
    """Round 22 (1): the quoted sentence's subject is the organisation itself: after an opening clause ending in a comma, it
    starts with the organisation's name (an opening "The" allowed), directly followed by a lower-case word (not "Google
    Cloud ...", not "Google's ...")."""
    subj = r"(?:[Tt]he\s+)?%s\s+[a-z]" % (re.escape(org) if org else "(?!)")
    s = re.sub(r"\s+", " ", (s or "").strip())
    return bool(re.match(subj, s) or re.match(subj, re.sub(r"^[^,]{0,60},\s*", "", s)))

# Round 23 (A): copied words are printed after the organisation's name only in the plainest shape: the quoted sentence
# STARTS with the organisation's name (an opening "The" allowed), followed at once by one verb of this closed list, and no
# second modal or reporting clause stands before the copied words ("Google has confirmed that Cloud KMS will ..."). No
# lead clause, no product word after the name, no reported speech: anything else is HELD. Not a list of product words.
SUBJECT_VERBS = ("will", "plans", "has", "have", "is", "sets", "commits", "aims", "intends", "expects", "must", "shall",
                 "requires", "moves", "brings", "targets")
_SECOND_CLAUSE = re.compile(r"\b(?:will|shall|must|would|should|can|could|may|might|that)\b", re.I)

def plain_subject(s, org, words=""):
    """Round 23 (A): the plainest shape (see above); words: the copied words, which must come after the subject's verb with
    no second modal, "that" or reporting clause before them."""
    s = re.sub(r"\s+", " ", (s or "").strip())
    m = re.match(r"(?:The\s+)?%s\s+(%s)\b" % (re.escape(org) if org else "(?!)", "|".join(SUBJECT_VERBS)), s)
    if not m:
        return False
    rest = s[m.end():]
    w = norm(words or "")
    i = norm(rest).find(w) if w else -1
    head = norm(rest)[:i] if i >= 0 else norm(rest)
    return not _SECOND_CLAUSE.search(head)

def refers_narrower(x, y, org):
    """Round 22 (1), round 23 (A): the copied words x cannot be printed after the organisation's name: a description of a
    part ("this managed service") anywhere in them, or the quoted sentence is not in the plainest shape (plain_subject)."""
    x = x or ""
    if _PART_REF.search(x):
        return True
    return not plain_subject((y or {}).get("sentence"), org, x)

def copied_wording(sw, sig, named, a=None, b=None):
    """Round 18 (B1): the copied scope phrase printed whole, or None (then the general wording or HOLD; never a template
    noun, never a shortened phrase). Copied signature words: as the sentence joins them: "including <words>" when both
    sentences say "including <words>"; as the object ("moving <words> in <phrase> to ...") when both say "for <words>";
    otherwise joined by "for" ("moving <phrase> to post-quantum cryptography for <words>"); never dropped (that broadens)."""
    x = re.sub(r"\b[Oo]ur\b", "its", fill._lower_first(fill.LEAD.sub("", sw.strip())))
    if len(x) > 60 or re.search(r"\b(will|is|are|be|has|have)\b", x):
        return None
    pq = bool(PQ_WORD.search(x))
    out = x if pq else "moving %s to post-quantum cryptography" % x
    if named == "YES" and sig and sig.lower() not in out.lower():
        how = {sig_attached(sig, sw, y) for y in (a, b)}
        if how == {"including"}:
            out += ", including %s" % sig
        elif how == {"for"} and not pq:
            out = "moving %s in %s to post-quantum cryptography" % (sig, x)
        elif len(how) == 1 and next(iter(how)) and next(iter(how)).startswith("direct:") and not pq:
            out = "moving %s to %s" % (x, next(iter(how))[7:])     # round 20: "post-quantum digital signatures", as written
        # round 19 (1a): otherwise the signature words are not printed; round 20: the headline then HOLDs (see headline)
    return out

BRACKET_REASON = "R7 (round 21): a qualifier in brackets stands beside the copied words, so the headline cannot show it"
_BRACKET_Q = re.compile(r"\(([^()]*)\)")

def bracket_qualifier(sw, y):
    """Round 21 (7): a bracket with a qualifier (pilot, phase, preview, beta, trial, draft, proposed, optional, test, limited,
    subject to) inside the copied words, or directly before or after them in the quoted sentence."""
    q = re.compile(r"\b(?:pilot|phase|preview|beta|trial|draft|proposed|optional|test|testing|limited|subject\s+to)\b", re.I)
    if any(q.search(m.group(1)) for m in _BRACKET_Q.finditer(sw or "")):
        return True
    s, p = norm((y or {}).get("sentence") or ""), norm(re.sub(r"\s*\([^()]*\)\s*", " ", sw or "").strip())
    if not p:
        return False
    for m in re.finditer(re.escape(p), s):
        after = re.match(r"\s*\(([^()]*)\)", s[m.end():])
        before = re.search(r"\(([^()]*)\)\s*$", s[:m.start()])
        if (after and q.search(after.group(1))) or (before and q.search(before.group(1))):
            return True
    return False

_ATTACH = r"(?:including|for|of|in)"
_NOT_ADJ = {"the", "a", "an", "and", "or", "but", "those", "these", "that", "this", "which", "its", "their", "our", "his", "her",
            "use", "used", "using", "may", "might", "can", "keep", "kept", "remain", "remains", "is", "are", "be", "been", "was",
            "were", "except", "excluding", "all", "every", "any", "some", "other", "than", "with", "for", "of", "in", "to", "by",
            "on", "at", "as", "not", "no", "only", "rsa", "ecdsa", "ecc", "classical", "existing", "legacy", "current"}

def sig_attached(sig, sw, y):
    """Round 19 (1a): how the sentence attaches the copied signature words to the copied scope phrase or to the post-quantum
    phrase: "including", "for", "of" or "in", with nothing but describing words (at most two) between ("PQC for digital
    signatures"); None when it does not ("..., but may keep RSA for signatures")."""
    s = norm((y or {}).get("sentence") or "")
    anchors = [re.escape(norm(sw))] if sw else []
    anchors.append(r"(?:" + _PQ_GENERAL + r")(?:\s*\([a-z]{2,4}\))?(?:\s+(?:secure|safe|ready|resistant))?")
    rx = re.compile(r"(?:%s)(,?)\s+(%s)\s+((?:[a-z][\w-]*\s+){0,2}?)%s(?![\w-])" % ("|".join(anchors), _ATTACH, re.escape(norm(sig))), re.I)
    for m in rx.finditer(s):
        if m.group(1) and m.group(2).lower() != "including":       # a comma only before "including" (", including X")
            continue
        between = m.group(3).split()
        if any(w in _NOT_ADJ or w.endswith("ed") for w in between):
            continue
        return "including" if m.group(2).lower() == "including" else "for"
    # Round 20: the direct form "post-quantum <describing words> <signature words>" ("to post-quantum digital signatures"):
    # printed exactly as the sentence writes it, when both sentences write it the same.
    m = re.search(r"(?<![\w-])(post-quantum\s+((?:[a-z][\w-]*\s+){0,2}?)%s)(?![\w-])" % re.escape(norm(sig)), s)
    if m and not any(w in _NOT_ADJ or w.endswith("ed") for w in m.group(2).split()):
        return "direct:" + m.group(1)
    if norm(sig).startswith("post-quantum ") and re.search(r"\bto\s+" + re.escape(norm(sig)) + r"(?![\w-])", s):
        return "direct:" + norm(sig)                               # round 21: the words already say post-quantum ("to post-quantum signatures")
    return None

# Round 19 (1b): an exception or a reservation in a deadline sentence: the headline cannot show it, so HOLD.
EXCEPTION = re.compile(r"\b(?:but|except|excluding|other\s+than|apart\s+from|unless|with\s+the\s+exception\s+of|may\s+keep|"
                       r"may\s+continue|may\s+retain|not\s+including|save\s+for|"
                       r"remains?\s+(?:approved|allowed|permitted|acceptable)|still\s+(?:permitted|allowed)|continues?\s+to\s+use|"
                       r"exempt|exempted|exemption|waiver|"                     # round 20: the second line
                       r"while|whilst|whereas|although|though|where\s+feasible|where\s+possible|if|provided|subject\s+to|"
                       r"only\s+for|for\s+customers\s+who|opt(?:s|ed)?[\s-]in|pilot|pilots|preview|beta|trial|trials|"
                       r"phase|phases|phased)\b", re.I)          # round 23 (C): one closed list, the whole aligned sentence
EXCEPTION_REASON = "R7 (round 19): the sentence carries an exception the headline cannot show"
# Round 23 (C): a second finite clause after a comma, semicolon or dash that names a classical algorithm ("..., and RSA
# keys remain supported") is a reservation the headline cannot show.
_FINITE = re.compile(r"\b(?:is|are|was|were|be|been|will|shall|must|may|can|remain|remains|stay|stays|continue|continues|"
                     r"keep|keeps|kept|stays|has|have|had|would|should|does|do)\b", re.I)

def classical_clause(s):
    """Round 23 (C): see above."""
    for part in re.split(r"[,;\u2013\u2014]|\s-\s", s or "")[1:]:
        if _CLASSICAL_RX.search(part) and _FINITE.search(part):
            return True
    return False
SIG_ONLY_REASON = "R7 (round 20): the headline cannot show that the date is for signatures only"
SIG_ONLY_HOLD = True               # round 21 (3): on, only for signature words in both quoted sentences (QV-026's are not)

def longer_phrase(a, b):
    """Round 19 (2): two copied scope phrases of different length where one contains the other: the LONGER one (more
    specific, so it cannot broaden) when it is in both quoted sentences and reads as a noun phrase; else, for a verb clause
    "<verb> <object> with/using <post-quantum word or algorithm>", the object when it is a noun phrase in both sentences;
    else "" (never the shorter one)."""
    x, y = (re.sub(r"\s+", " ", (z.get("scope_words") or "")).strip() for z in (a, b))
    if not x or not y or norm(x) == norm(y):
        return ""
    short, long_ = sorted((x, y), key=len)
    if not re.search(r"(?<![\w-])" + re.escape(norm(short)) + r"(?![\w-])", norm(long_)):
        return ""
    if noun_phrase(long_) and _in_both(long_, a, b) and _bounded(long_, a) and _bounded(long_, b):
        return long_
    m = re.fullmatch(r"([A-Za-z]+)\s+(.+?)\s+(?:with|using)\s+(.+)", long_)
    if m and (PQ_WORD.search(m.group(3)) or algs(m.group(3))):
        obj = m.group(2)
        if noun_phrase(obj) and _in_both(obj, a, b) and _bounded(obj, a) and _bounded(obj, b):
            return obj
    return ""

_BEFORE = {"and", "or", "to", "of", "for", "in", "with", "by", "on", "at", "from", "as", "into", "will", "must", "shall", "should",
           "may", "can", "move", "moves", "moving", "migrate", "migrates", "migrating", "transition", "transitions", "transitioning",
           "sign", "signs", "signing", "protect", "protects", "replace", "replaces", "upgrade", "upgrades", "convert", "converts",
           "switch", "switches", "secure", "secures", "complete", "completes"}
_AFTER = {"to", "will", "must", "shall", "should", "may", "can", "with", "using", "by", "from", "are", "is", "be", "have", "has",
          "would", "could", "in", "on", "before", "within", "under"}

def _bounded(x, y):
    """Round 19 (2): the copied phrase stands whole in the quoted sentence: it starts at the start, after punctuation, a
    number or a joining/moving word, and ends at the end, at punctuation or before a joining word (a phrase cut out of a
    longer noun phrase, "Chrome release and Android system" of "... system update", is not printed)."""
    s, p = norm((y or {}).get("sentence") or ""), norm(x)
    for m in re.finditer(r"(?<![\w-])" + re.escape(p) + r"(?![\w-])", s):
        before = re.findall(r"[\w-]+|[^\w\s]", s[:m.start()])
        after = re.findall(r"[\w-]+|[^\w\s]", s[m.end():])
        ok_b = not before or not re.match(r"[\w-]", before[-1]) or before[-1].isdigit() or before[-1] in _BEFORE
        ok_a = not after or not re.match(r"[\w-]", after[0]) or after[0] in _AFTER
        if ok_b and ok_a:
            return True
    return False

_VERBISH = re.compile(r"\b(?:must|may|shall|should|will|can|could|would|might|is|are|be|been|has|have|had|was|were|do|does)\b", re.I)

_EDGE_FIRST = {"and", "or", "but", "to", "of", "for", "in", "with", "by", "on", "at", "from", "as", "into", "than", "that", "which"}
_EDGE_LAST = _EDGE_FIRST | {"the", "a", "an", "its", "their", "our", "his", "her", "all", "every", "each", "it", "they", "we"}

def noun_phrase(x):
    """Round 19 (2): the noun-phrase form test (carryable), no modal or auxiliary verb ("agencies must" is no noun phrase),
    no post-quantum word (the copy must name WHAT moves), and no cut edge (not starting or ending in a joining word)."""
    w = re.findall(r"[\w-]+", (x or "").lower())
    return bool(w) and carryable(x) and not _VERBISH.search(x or "") and not PQ_WORD.search(x or "") and not algs(x or "") \
        and w[0] not in _EDGE_FIRST and w[-1] not in _EDGE_LAST

def _noun(sa, sb, fallback=None):
    """R7 (D2): the noun both quoted sentences say, or the fallback (None: none is supported)."""
    for rx, noun in ((CERT_WORD, "certificates"), (SIGN_WORD, "signatures"), (KEY_WORD, "keys")):
        if rx.search(sa) and rx.search(sb):
            return noun
    return fallback

_DET = r"(?:all|every|each|any|the|its|our|their|a|an|some|most|new|existing)"

def _same_words(x, y):
    """Round 7: the same copied words, case, spaces and bracketed abbreviations aside."""
    k = lambda v: re.sub(r"\s+", " ", re.sub(r"\([^()]{0,20}\)", " ", v if isinstance(v, str) else "")).strip().lower()
    return bool(k(x)) and k(x) == k(y)

def carryable(sw):
    """Round 5: can the template carry these copied words after "for" as a noun phrase? Decided by form: at most 10 words,
    and not a verb with its object (a first word followed directly by a determiner, as in "sign all outgoing mail"), and
    not an infinitive. Words that fail fall back to the generic wording."""
    x = fill.LEAD.sub("", (sw or "").strip())
    words = x.split()
    if not words or len(words) > 10:
        return False
    if re.search(r"(?:post-quantum|quantum[- ](?:safe|resistant|secure|ready))$", re.sub(r"\s+", " ", re.sub(r"\([^()]{0,20}\)", " ", x)).strip(), re.I):
        return False                                    # round 7: ends in an adjective ("fully post-quantum secure")
    if re.match(r"(?i)to\s", (sw or "").strip()):
        return False
    if len(words) > 1 and not words[0][0].isupper() and re.fullmatch(_DET, words[1], re.I) and not re.fullmatch(_DET, words[0], re.I) \
            and words[0].lower() not in ("of", "for", "in", "on", "across", "with"):
        return False
    return True

def headline(page, ra, rb):
    """R7: (label, headline) from what both answers support; or a string, the reason no headline can be printed (the
    alert is then HELD, never silenced without a word: F-24)."""
    a, b = ra["answer"], rb["answer"]
    org = page.get("publisher")
    t = a["alert"]
    # Every headline says "post-quantum": only when both judges' copied words name it (F-19; the list decides nothing else)
    if not (pq_words(a, page) and pq_words(b, page)):
        return "R7 (F-19): the words the judges copied do not say post-quantum, so the headline cannot say it"
    if t == "MIGRATION_MILESTONE":
        both = [x for x in algs(a["sentence"]) if x in algs(b["sentence"])]
        both = [x for x in both if not any(y != x and y.startswith(x) for y in both)]
        if _noun(a["sentence"], b["sentence"]) is None:
            return "R7 (D2): neither a key, a signature nor a certificate is named in both quoted sentences"
        na, nb = milestone_noun(a["sentence"], both), milestone_noun(b["sentence"], both)   # round 18 (B2)
        noun = na if na == nb else None
        asked, chosen = asked_noun(a, b)                          # round 24: the judges name it; the code only checks it
        if asked:
            noun = chosen
        if noun is None:                                                                 # no noun: the algorithm only
            if both:                                                                     # round 22 (2): reads without a noun
                return "MIGRATION MILESTONE", ("%s reports %s, a post-quantum algorithm, now in use" % (org, both[0]) if len(both) == 1 else
                                               "%s reports %s, post-quantum algorithms, now in use" % (org, " and ".join(both)))
            return "MIGRATION MILESTONE", "%s reports post-quantum cryptography now in use" % org
        if both:
            return "MIGRATION MILESTONE", "%s reports %s (post-quantum) %s now in use" % (org, " and ".join(both), noun)
        return "MIGRATION MILESTONE", "%s reports post-quantum %s now in use" % (org, noun)
    if t == "CALL_TO_MIGRATE_NOW":
        fb = {f for _, f, _ in signers_on_page(b, page)}
        shared = [(n, f, w) for n, f, w in signers_on_page(a, page) if f in fb]
        names = [n for n, f, w in shared]
        if page.get("gov") != "yes" and len({f for n, f, w in shared if w}) < 2:
            return "R5 (D4): the judges do not name the same two watched signers"
        if len(names) < 2:
            names = []                                    # one name is the publisher's own call
        m = fill.URGENT.search(a["sentence"]) if norm(a["sentence"]) == norm(b["sentence"]) else (
            fill.URGENT.search(a["sentence"]) and fill.URGENT.search(b["sentence"]))
        return fill.call(org, {"signers": "; ".join(names), "sentence": a["sentence"] if m else ""}, "")
    # AHEAD_OF_SCHEDULE
    if EXCEPTION.search(a.get("sentence") or "") or EXCEPTION.search(b.get("sentence") or "") \
            or classical_clause(a.get("sentence")) or classical_clause(b.get("sentence")):
        return EXCEPTION_REASON                                    # round 19 (1b), round 23 (C)
    new = agreed_date(a, b)
    if not new:
        return "C2: the judges' dates have no part in common that could be printed"
    if not fill.plain_date(new):
        return "the templates cannot print the date %r" % new
    # Round 7: the headline never depends on which judge is A. Copied words are carried only when both judges copied the
    # same words (case, spaces and bracketed abbreviations aside) and they pass the noun-phrase form test; otherwise the
    # fixed wording for the scope. The same for the signature words of the ", including ..." tail.
    same = lambda k: _same_words(a.get(k), b.get(k))
    pick = lambda k: min(re.sub(r"\s+", " ", x.get(k)).strip() for x in (a, b))     # the same in either order
    sw = pick("scope_words") if same("scope_words") and carryable(a.get("scope_words")) and _in_both(a.get("scope_words"), a, b) else ""
    if not sw and not same("scope_words"):
        sw = longer_phrase(a, b)                                   # round 19 (2): the longer copy, never the shorter
    sig = pick("signature_words") if same("signature_words") and _in_both(a.get("signature_words"), a, b) else ""
    named = "YES" if (a.get("signatures_named") or "").upper() == "YES" and (b.get("signatures_named") or "").upper() == "YES" else "NO"
    scope = a.get("scope") if a.get("scope") == b.get("scope") else "SIGNATURES_OR_CERTIFICATES"
    # Round 18 (B1): the copied phrase whole; else, for a whole-organisation date or a government deadline whose two
    # sentences both speak of a general move, the general wording; else HELD (no template noun on a deadline).
    if sw and any(refers_narrower(sw, x, org) and (_PART_REF.search(sw) or not speaks_for_itself(sw, x, a, b, page)) for x in (a, b)):
        # Round 24: words that name nothing narrower than the organisation give the fixed general wording, only when both
        # judges answer WHOLE for a whole-organisation date; a narrowed sentence is held below (whole_clear). ("Google's introducing a 2029
        # timeline ... with post-quantum cryptography migration").
        if not (part_of(a) == part_of(b) == "WHOLE" and a.get("scope") == b.get("scope") == "WHOLE_ORGANISATION"
                and all(general_phrase(x.get("scope_words"), page) and not _REFER.search(x.get("scope_words") or "")
                        and not _OTHER_MOVES.search(x["sentence"]) for x in (a, b))):
            return CANNOT_NAME                                     # round 22 (1): "every certificate it issues" of a service
        sw = ""
    w = copied_wording(sw, sig, named, a, b) if sw else None
    if w is None:
        general = general_move(a["sentence"], page) and general_move(b["sentence"], page)
        whole_clear = not narrowed(a["sentence"], page) and not narrowed(b["sentence"], page)
        # Round 21 (2): either judge's copied scope words that name something narrower than the body: never the general wording
        narrow_copy = any((x.get("scope_words") or "").strip() and not general_phrase(x.get("scope_words"), page) for x in (a, b))
        # round 22 (1): a copy that refers back is not general (general_phrase) or its sentence is narrowed: held above/below
        if narrow_copy and a.get("scope") == b.get("scope") and a.get("scope") in ("GOVERNMENT_DEADLINE", "WHOLE_ORGANISATION"):
            return CANNOT_NAME
        if (a.get("scope") == b.get("scope") == "GOVERNMENT_DEADLINE" and general) or \
                (a.get("scope") == b.get("scope") == "WHOLE_ORGANISATION" and whole_clear):
            w = GENERAL_WORDING
        elif a.get("scope") == b.get("scope") == "WHOLE_ORGANISATION" or PART_SCOPE_WITHOUT_WORDS is None \
                or a.get("scope") == b.get("scope") == "GOVERNMENT_DEADLINE":
            return CANNOT_NAME
        else:
            w = PART_SCOPE_WITHOUT_WORDS
    part = part_of(a)
    if part and part != "WHOLE" and norm(part) not in norm(w):    # round 24: "Google plans for Android to move ..."
        return PART_NOT_SHOWN % part[:60]
    # Round 20: both judges copied signature words (and say signatures are named) but the headline does not show them:
    # printing the move without them would broaden it. HELD, unless the words are already inside the printed phrase.
    sa, sb = (a.get("signature_words") or "").strip(), (b.get("signature_words") or "").strip()
    # (round 21: signature words that are only algorithm names ("ML-DSA") say how, not what: they never hold)
    # Round 23 (D): EITHER judge's copied signature words, when they are in that judge's quoted sentence and not printed
    in_own = lambda x, y: norm(x) in norm(y.get("sentence") or "") \
        and re.sub(r"[\s,/]+|\band\b", "", re.sub("|".join(map(re.escape, sorted(algs(x), key=len, reverse=True))) or "(?!)", "", x)).strip()
    if SIG_ONLY_HOLD and any(sx and in_own(sx, y) and norm(sx) not in norm(w) for sx, y in ((sa, a), (sb, b))):
        return SIG_ONLY_REASON
    if sw and (bracket_qualifier(sw, a) or bracket_qualifier(sw, b) or any(bracket_qualifier(x.get("scope_words") or "", x) for x in (a, b))):
        return BRACKET_REASON                                      # round 21 (7)
    old = ""
    if ra["old_ok"] and rb["old_ok"] and same_date(a["old_date"], b["old_date"])[0]:   # round 6: both judges agree on it
        old = common_date(a["old_date"], b["old_date"]) or ""
    if old and ra.get("old_held") and rb.get("old_held"):     # round 10 (A2): only an earlier date the channel holds
        return "AHEAD OF SCHEDULE", "%s moves its date from %s to %s for %s" % (org, old, new, w)
    if old:                                              # round 14 (3c): never reached (held in check_answer); kept as a hold
        return "R3: the page's earlier date (%s) is not one the channel holds for %s" % (old, org)
    # R3/R4: AHEAD OF SCHEDULE without the page's own earlier date only against a held date that is later, and never for a
    # product (or a scope the judges disagree on) against the company-wide date.
    product = ra.get("product") or rb.get("product") or a.get("scope") != b.get("scope")
    tr = ra.get("tracked") if ra.get("tracked") and rb.get("tracked") else None
    if page.get("gov") == "yes" and ra.get("gov_later") and rb.get("gov_later") and EARLIER_WORDS.search(a["sentence"]) \
            and EARLIER_WORDS.search(b["sentence"]):
        return "AHEAD OF SCHEDULE", "%s brings its date forward to %s for %s" % (org, new, w)
    if tr and not product:
        if EARLIER_WORDS.search(a["sentence"]) and EARLIER_WORDS.search(b["sentence"]):
            return "AHEAD OF SCHEDULE", "%s brings its date forward to %s for %s" % (org, new, w)
        return "AHEAD OF SCHEDULE", "%s gives %s for %s; this channel had %s" % (org, new, w, tr["raw"])
    return "NEW DEADLINE", "%s gives %s for %s" % (org, new, w)

# Round 25 (21 Dec 2026): when no headline can be built safely from copied fragments, the publisher's own sentence is
# printed whole, in quotation marks. It names its own subject and scope, so it stays true if a judge misread either.
QUOTE_FALLBACK = True
QUOTE_MAX = 200                                                    # with the label, name and link inside X's 280
_QUOTE_OPEN = re.compile(r"(?:it|its|they|their|this|these|that|those|he|she|both|such|as\s+(?:a\s+)?(?:result|part)|the\s+(?:same|latter|former))\b", re.I)
_QUOTE_UNSAFE = re.compile(r"https?:|www\.|\w\.(?:com|org|net|io|gov|xyz|app|dev)\b|[@#$\u20ac\u00a3<>{}\[\]\"\u201c\u201d|\\]|\b(?:prices?|priced|invest\w*|wallets?|seed\s+phrases?|"
                           r"click|visit|download|because|due\s+to|in\s+response\s+to|owing\s+to|test|testing|draft|proposed|proposal|could|might|may|would|"
                           r"hope|hopes|not|never|no\s+longer|until|only|some|most|select|selected|early\s+access|"
                           r"options?|optional|optionally|opt|offers?|offered|available|availability|supports?|supported|"          # a choice is not a move
                           r"review|reviews|inventor(?:y|ies)|assessments?|plans?\s+(?:for|to)\s+(?:be|plan)|roadmaps?|strateg(?:y|ies)|readiness|reports?)\b", re.I)
# "by the end of 2027, not 2028": the old date, contrasted; the only "not" a quotation may carry
_NOT_DATE = re.compile(r",?\s+not\s+(?:in\s+|by\s+)?(?:(?:the\s+)?end\s+of\s+)?(?:[A-Z][a-z]+\s+)?20\d\d\b")

def _other_body(s, page):
    """The sentence names a watched organisation that is not the publisher: its date may be someone else's."""
    from .judge import SIGNER_NAMES, name_on
    own = {family(page.get("publisher")), family(_org(page))}
    return any(fam not in own and name_on(n, norm(s)) for n, fam in SIGNER_NAMES.items())

def quoted(page, ra, rb):
    """The sentence to print in quotation marks, or None. Both judges quoted the same whole sentence; it is on the page as
    printed; it gives the agreed date and says post-quantum (or names such an algorithm); nothing in it points outside
    itself ("this service"), limits it, gives a reason, a price or a link; and every part a judge named is in it."""
    a, b = ra["answer"], rb["answer"]
    if not QUOTE_FALLBACK or ra["type"] != "AHEAD_OF_SCHEDULE" or rb["type"] != "AHEAD_OF_SCHEDULE":
        return None
    trim = lambda v: re.sub(r"(?:[\s;,]|;\s*(?:and|or))+$", "", _LINE_MARK.sub("", re.sub(r"[ \t]+", " ", (v or "").strip()), count=1).strip())
    s, t = trim(a.get("sentence")), trim(b.get("sentence"))
    if not s or norm(s).rstrip(".") != norm(t).rstrip(".") or "\n" in s or len(s) > QUOTE_MAX:
        return None
    body = re.sub(r"\s+", " ", page.get("text") or "")
    ends = [(m.start(), m.end()) for m in re.finditer(re.escape(s), body)]
    # whole: nothing of the page's sentence is left out before or after the copy
    if not ends or not all((i == 0 or re.search(r"(?:[.!?:;]|\)|[\u2022*\u2013-])\s*$", body[:i]) or _at_line_start(s, page)) and
                           (s[-1] in ".!?" or re.match(r"\s*(?:[.;!?]|$)", body[j:])) for i, j in ends):
        return None
    if s[0].islower() and page.get("gov") != "yes":                # a fragment ("all products moved ..."); an order's list item may be
        return None
    new = agreed_date(a, b)
    if not new or not fill.plain_date(new) or not date_on(new, s):
        return None
    if not (PQ_STRONG.search(hy(s)) or algs(s)):
        return None
    if _QUOTE_OPEN.match(s) or _PART_REF.search(s) or _QUOTE_UNSAFE.search(_NOT_DATE.sub("", s)) \
            or EXCEPTION.search(s) or classical_clause(s) or _other_body(s, page):
        return None
    for x in (a, b):
        p = part_of(x)
        if not p or (p != "WHOLE" and norm(p) not in norm(s)):
            return None
    return s

def _at_line_start(s, page):
    """The copy starts a line of the page (a paragraph, or a list item after its marker)."""
    return any(norm(_LINE_MARK.sub("", l.strip(), count=1)).startswith(norm(s)) or norm(l.strip()).startswith(norm(s))
               for l in (page.get("text") or "").split("\n"))

def quoted_headline(page, ra, rb):
    """(label, headline) with the publisher's own sentence, or None. The label by the same rules as headline()."""
    s = quoted(page, ra, rb)
    if not s:
        return None
    a, b = ra["answer"], rb["answer"]
    label = "NEW DEADLINE"
    if ra["old_ok"] and rb["old_ok"] and same_date(a["old_date"], b["old_date"])[0]:
        if not (ra.get("old_held") and rb.get("old_held")):
            return None
        label = "AHEAD OF SCHEDULE"
    elif EARLIER_WORDS.search(s) and not (ra.get("product") or rb.get("product") or a.get("scope") != b.get("scope")) and (
            (ra.get("tracked") and rb.get("tracked")) or (page.get("gov") == "yes" and ra.get("gov_later") and rb.get("gov_later"))):
        label = "AHEAD OF SCHEDULE"
    return label, "%s: \u201c%s\u201d" % (page.get("publisher"), s)

def quotable(h):
    """The headline reasons a quotation answers: the fragments could not say whose date it is or what it covers."""
    return isinstance(h, str) and (h in (CANNOT_NAME, SIG_ONLY_REASON) or h.startswith((PART_NOT_SHOWN.split("%s")[0], "R7 (F-19)")))

def same_address_event(prior, cand):
    """R1: is an answer from a later version of an address the event already decided from it? onepost's comparison, or,
    because both come from the same address: the same type and, for a milestone, the same post-quantum algorithms named
    (or none on both sides); for a date, the same scope and the same date (T5); for a call, any call."""
    if prior.get("type") != cand.get("type"):
        return False
    if prior.get("outcome") == "silent":                     # round 10 (B13): a silenced event decides nothing later
        return False
    # Round 23 (G): a later version that ADDS or REMOVES an exception or condition in the decided sentence is never silent
    # and never posted on its own: HOLD ("like"), with its alert, so the owner can post it (post-held) or leave it
    ps, cs = prior.get("sentence") or "", cand.get("sentence") or ""
    cond = lambda x: bool(EXCEPTION.search(x) or classical_clause(x))
    if norm(ps) and norm(cs) and norm(ps) != norm(cs) and cond(ps) != cond(cs):
        return "like"
    if prior.get("outcome") == "hold" and ((prior.get("status") or "").upper() != (cand.get("status") or "").upper()
                                           or not same_date(prior.get("new_date") or "", cand.get("new_date") or "")[0]):
        return False                                         # a held event whose later version differs is judged again
    # Round 18 (E): onepost counts a later date as the same event; from one address a different date is never "the same"
    # (a later or same year added at a government address must reach its HOLD, never a SILENT).
    dated = (prior.get("new_date") or "").strip() or (cand.get("new_date") or "").strip()
    rp, rc = rng(prior.get("new_date") or ""), rng(cand.get("new_date") or "")
    nested = rp and rc and ((rp[0] <= rc[0] and rc[1] <= rp[1]) or (rc[0] <= rp[0] and rp[1] <= rc[1]))   # one date, more or less exact
    if dated and norm(prior.get("new_date")) != norm(cand.get("new_date")) and not nested:
        if same_date(prior.get("new_date") or "", cand.get("new_date") or "")[0] and prior.get("scope") == cand.get("scope"):
            return "like"
        later = years(cand.get("new_date") or "") and years(prior.get("new_date") or "") and \
            min(years(cand.get("new_date") or "")) >= min(years(prior.get("new_date") or ""))
        return "like" if cand.get("type") == "AHEAD_OF_SCHEDULE" and prior.get("scope") == cand.get("scope") and later else False
    if same_event(event(prior), event(cand))[0]:
        return "same"
    if norm(prior.get("sentence")) and norm(prior.get("sentence")) == norm(cand.get("sentence")) \
            and norm(prior.get("new_date")) == norm(cand.get("new_date")):
        return "same"                                        # round 16: the same sentence and date from this address
    # Round 16 (A8): the looser likenesses below are no longer "the same event": they mean HOLD ("like")
    t = cand.get("type")
    algs = lambda f: {x.upper() for x in fill.ALG.findall((f.get("sentence") or "") + " " + (f.get("signature_words") or ""))}
    if t == "MIGRATION_MILESTONE":
        return "like" if algs(prior) == algs(cand) else False
    if t == "AHEAD_OF_SCHEDULE":
        return "like" if prior.get("scope") == cand.get("scope") and same_date(prior.get("new_date") or "", cand.get("new_date") or "")[0] else False
    return "like" if t == "CALL_TO_MIGRATE_NOW" else False

def _cand(page, a):
    return dict(_fields(page, a), seen=(page.get("arrived") or "")[:10])

# ------------------------------------------------------------------------------------------------- round 3: the reading answers
# Instructions 4.0: four fixed questions each judge answers for any alert; UNSURE is always allowed. A missing value, or a
# value that is not one of the choices for the alert type, counts as UNSURE.
READ_FIELDS = ("timing", "actor", "status", "covered")
CHOICES = {"timing": {"NEW", "RECAP"},
           "actor": {"OWN", "CUSTOMER_OPTION", "OTHER_BODY"},
           "status": {"MIGRATION_MILESTONE": {"IN_USE", "PLANNED", "TEST", "CLASSICAL"},
                      "AHEAD_OF_SCHEDULE": {"COMMITTED", "SOFT", "DRAFT", "START_ONLY"},
                      "CALL_TO_MIGRATE_NOW": {"FINAL", "DRAFT"}},             # round 10 (A1a): a draft call is held
           "covered": {"NEW_TO_CHANNEL", "ALREADY_HELD", "PART_OF_HELD_PLAN"}}
NEEDED = {"MIGRATION_MILESTONE": ("timing", "actor", "status"),               # the questions each alert type asks
          "AHEAD_OF_SCHEDULE": ("timing", "actor", "status", "covered"),
          "CALL_TO_MIGRATE_NOW": ("timing", "actor", "status")}
POSTS = {"timing": "NEW", "actor": "OWN", "status": {"MIGRATION_MILESTONE": "IN_USE", "AHEAD_OF_SCHEDULE": "COMMITTED",
                                                    "CALL_TO_MIGRATE_NOW": "FINAL"},
         "covered": "NEW_TO_CHANNEL"}
SILENCES = {"RECAP", "CUSTOMER_OPTION", "OTHER_BODY", "PLANNED", "TEST", "CLASSICAL", "START_ONLY"}
# B2 (round 4, owner ruling): a low-confidence date (SOFT from both judges) is HELD for the owner, like a draft.
HOLDS = {"DRAFT": "amendment 9: a draft, a proposal or out for comment", "SOFT": "B2: a date the page does not state as firm"}

def read_answers(a, t):
    """{field: value} for the questions alert type t asks; anything missing or not a listed choice is UNSURE."""
    out = {}
    for f in NEEDED.get(t, ()):
        v = re.sub(r"[\s-]+", "_", str(a.get(f) or "").strip()).upper()
        ok = CHOICES[f][t] if f == "status" else CHOICES[f]
        out[f] = v if v in ok else "UNSURE"
    return out

# Round 24 (21 Dec 2026, instructions 4.4): what a one-line headline cannot say for itself is asked, not guessed.
PART_REASON = "R7 (round 24): the judges do not both say whose date this is"
PART_NOT_SHOWN = "R7 (round 24): the date belongs to a part (%s) that the headline does not name"
CONDITIONS_REASON = "R7 (round 24): the headline cannot show the conditions on this date or change"

def part_of(a):
    """The `part` answer: "WHOLE", a name copied from the page, or None (UNSURE, missing or empty)."""
    v = re.sub(r"\s+", " ", str(a.get("part") or "")).strip()
    return None if not v or v.upper() == "UNSURE" else "WHOLE" if v.upper() == "WHOLE" else v

def limits(page, ra, rb):
    """Round 24: the reasons the judges' part and conditions answers hold this alert. Both must say NONE for conditions, and
    both must say whose date it is; one part named by both must stand on the page and not contradict a whole-organisation
    scope. A missing answer holds. (Whether the headline names the part is checked where the headline is made.)"""
    a, b, t, out = ra["answer"], rb["answer"], ra["type"], []
    if t in ("AHEAD_OF_SCHEDULE", "MIGRATION_MILESTONE"):
        ca, cb = [re.sub(r"[\s-]+", "_", str(x.get("conditions") or "").strip()).upper() for x in (a, b)]
        if not ca == cb == "NONE":
            out.append("%s (A %s, B %s)" % (CONDITIONS_REASON, ca or "no answer", cb or "no answer"))
    if t == "AHEAD_OF_SCHEDULE":
        pa, pb = part_of(a), part_of(b)
        if not pa or not pb or norm(pa) != norm(pb):
            out.append("%s (A %s, B %s)" % (PART_REASON, pa or "UNSURE", pb or "UNSURE"))
        elif pa != "WHOLE" and (norm(pa) not in norm(page.get("text") or "") or "WHOLE_ORGANISATION" in (a.get("scope"), b.get("scope"))):
            out.append("%s (%s: not on the page, or the scope says the whole organisation)" % (PART_REASON, pa[:60]))
    return out

NOUN_CHOICES = {"KEYS": "signing keys", "CERTIFICATES": "certificates", "SIGNATURES": "signatures"}

def asked_noun(a, b):
    """Round 24: (True, noun or None) when both judges answered `noun`: the noun both chose, if both quoted sentences carry
    a word of that kind; otherwise no noun (the neutral wording, true either way). (False, None) when it was not asked."""
    x, y = [str(z.get("noun") or "").strip().upper() for z in (a, b)]
    if not x and not y:
        return False, None
    word = {"KEYS": r"\bkeys?\b", "CERTIFICATES": r"\bcertificates?\b", "SIGNATURES": r"\bsign(?:s|ed|ing|ature|atures)?\b"}.get(x)
    if x != y or not word or not all(re.search(word, z.get("sentence") or "", re.I) for z in (a, b)):
        return True, None
    return True, NOUN_CHOICES[x]

_WE = re.compile(r"(?<![\w-])we(?![\w-])", re.I)
_OTHER_MOVES = re.compile(r"\bfor\s+(?:[\w.'-]+\s+){1,5}?to\s+[a-z]", re.I)

def speaks_for_itself(sw, y, a, b, page):
    """Round 24: the quoted sentence is not in the plainest shape, but whose date it is is clear twice over: both judges
    answer WHOLE, and the sentence is either the publisher speaking ("we" before the copied words, no other subject given
    the move, no "it" or "they" in the copy) or one marked item of a government's own deadline list."""
    if not part_of(a) == part_of(b) == "WHOLE" or _REFER.search(sw):
        return False
    s = y.get("sentence") or ""
    if page.get("gov") == "yes" and a.get("scope") == b.get("scope") == "GOVERNMENT_DEADLINE":
        # the marker may be left out of the copy: then every line of the page with these words is one marked item starting with them
        lines = [l for l in (page.get("text") or "").split("\n") if norm(s) and norm(s) in norm(l)]
        return "\n" not in s.strip() and (bool(_LINE_MARK.match(s)) or bool(lines) and all(
            _LINE_MARK.match(l) and norm(_LINE_MARK.sub("", l, count=1)).startswith(norm(s)) for l in lines))
    i = norm(s).find(norm(sw))
    return i > 0 and bool(_WE.search(norm(s)[:i])) and not _OTHER_MOVES.search(norm(s))

def reading(page, ra, rb, ctx):
    """JUDGE-V4-DESIGN, "How code turns the answers into an outcome", for two answers of the same type on the same thing.
    -> (kind, reason, note): kind 'post' (both answer every question with the posting choice; the fact checks still run),
    'silent' (both give the same disqualifying answer), 'hold' (any UNSURE, any disagreement, DRAFT, or a held date the
    facts do not bear out). note: a ruling-1 private message, or None."""
    t = ra["type"]
    fa, fb = read_answers(ra["answer"], t), read_answers(rb["answer"], t)
    # Round 9: for a government deadline (scope GOVERNMENT_DEADLINE from both judges) repeats and delays are decided from
    # facts (F-11 in check_answer), so `covered` is not a reading question: UNSURE, NEW_TO_CHANNEL and PART_OF_HELD_PLAN in
    # any mix count as NEW_TO_CHANNEL. ALREADY_HELD from both keeps its handling; from one only, it is a disagreement.
    if t == "AHEAD_OF_SCHEDULE" and ra["answer"].get("scope") == rb["answer"].get("scope") == "GOVERNMENT_DEADLINE" \
            and "ALREADY_HELD" not in (fa.get("covered"), fb.get("covered")):
        fa, fb = dict(fa, covered="NEW_TO_CHANNEL"), dict(fb, covered="NEW_TO_CHANNEL")
    # Round 12: for a part's date (both scopes neither WHOLE_ORGANISATION nor GOVERNMENT_DEADLINE) when the channel holds a
    # company-wide date for the publisher, `covered` is a fact question (ruling 1, decided in check_answer: an earlier year
    # may post as a product date; otherwise silent with the one message): any mix of NEW_TO_CHANNEL, PART_OF_HELD_PLAN and
    # UNSURE is no hold. ALREADY_HELD keeps its handling; with no company-wide date held, UNSURE still holds (S9).
    part = lambda x: (x.get("scope") or "") not in ("", "WHOLE_ORGANISATION", "GOVERNMENT_DEADLINE")
    cv = {fa.get("covered"), fb.get("covered")}
    if t == "AHEAD_OF_SCHEDULE" and part(ra["answer"]) and part(rb["answer"]) and (ctx.get("company") or {}).get(_org(page)) \
            and cv <= {"NEW_TO_CHANNEL", "PART_OF_HELD_PLAN", "UNSURE"} and "UNSURE" in cv \
            and cv & {"NEW_TO_CHANNEL", "PART_OF_HELD_PLAN"} \
            and not part_year_held(ctx, _org(page), agreed_date(ra["answer"], rb["answer"]) or ""):   # round 14 (review S1)
        fa, fb = dict(fa, covered="NEW_TO_CHANNEL"), dict(fb, covered="NEW_TO_CHANNEL")
    both = lambda f: "%s=%s" % (f, fa[f])
    same_no = [f for f in NEEDED[t] if fa[f] == fb[f] and fa[f] in SILENCES]
    if same_no:
        return "silent", "reading: both judges answer %s" % ", ".join(both(f) for f in same_no), None
    unsure = ["judge %s %s" % (m, f) for m, x in (("A", fa), ("B", fb)) for f in NEEDED[t] if x[f] == "UNSURE"]
    if unsure:
        return "hold", "reading: UNSURE (%s)" % ", ".join(unsure), None
    # Round 5: NEW_TO_CHANNEL against PART_OF_HELD_PLAN is not held as a disagreement: whether a part's date is under a
    # held company-wide date is decided from facts (ruling 1 in check_answer: an earlier year may post as a product date,
    # never AHEAD of the company date; a year not earlier is silent with one message). A whole-organisation scope stays
    # held (S6).
    mixed = {fa.get("covered"), fb.get("covered")} == {"NEW_TO_CHANNEL", "PART_OF_HELD_PLAN"}
    differ = [f for f in NEEDED[t] if fa[f] != fb[f] and not (f == "covered" and mixed)]
    if differ:
        return "hold", "reading: the judges disagree on %s" % ", ".join("%s (A %s, B %s)" % (f, fa[f], fb[f]) for f in differ), None
    if fa.get("status") in HOLDS:
        return "hold", "reading: both judges answer status=%s (%s)" % (fa["status"], HOLDS[fa["status"]]), None
    org = _org(page)
    new = agreed_date(ra["answer"], rb["answer"]) or ""
    scopes = {ra["answer"].get("scope"), rb["answer"].get("scope")}
    if fa.get("covered") == "ALREADY_HELD":
        held = (ctx.get("company") or {}).get(org)
        # S5 (round 4): the facts contradict "already held": a date earlier than the company-wide date held, or a
        # government year this body has not published. HELD, never silent.
        ny = first_year(new)
        if page.get("gov") == "yes":
            pub = {int(y) for y in ((ctx.get("gov_held") or {}).get(org) or {})}
            if years(new) and not (years(new) & pub):
                return "hold", "reading (S5): both judges answer covered=ALREADY_HELD, but %s has published no %s deadline" % (
                    org, "/".join(map(str, sorted(years(new))))), None
        elif held and ny is not None and ny < held["year"] and "WHOLE_ORGANISATION" in scopes:
            return "hold", "reading (S5): both judges answer covered=ALREADY_HELD, but the date (%s) is earlier than the " \
                           "company-wide date held (%s)" % (new, held["raw"]), None
        if page.get("gov") != "yes" and ((held and held.get("by_hand_or_posted")) or standing_for(ctx, org)):
            return "hold", "reading (amendment 2): both judges answer covered=ALREADY_HELD, and the channel holds this " \
                           "publisher's dates by hand or in posted alerts", None
        return "silent", "reading: both judges answer covered=ALREADY_HELD", None
    if mixed:
        if "WHOLE_ORGANISATION" in scopes:
            return "hold", "reading (S6): covered=PART_OF_HELD_PLAN (judge %s) contradicts scope=WHOLE_ORGANISATION" % (
                "A" if fa.get("covered") == "PART_OF_HELD_PLAN" else "B"), None
        if not (ctx.get("company") or {}).get(org):          # round 8 (S9): no company-wide date held: a disagreement
            return "hold", "reading (S9): covered NEW_TO_CHANNEL against PART_OF_HELD_PLAN, and the channel holds no " \
                           "company-wide date for %s" % org, None
        return "post", "", None                              # a part's scope: check_answer marks it a product date
    if fa.get("covered") == "PART_OF_HELD_PLAN":
        held = (ctx.get("company") or {}).get(org)
        if "WHOLE_ORGANISATION" in scopes:                   # S6: a part of the plan cannot cover the whole organisation
            return "hold", "reading (S6): covered=PART_OF_HELD_PLAN contradicts scope=WHOLE_ORGANISATION", None
        if not held:
            return "hold", "reading: both judges answer covered=PART_OF_HELD_PLAN, but the channel holds no company-wide date " \
                           "for %s" % org, None
        ny = first_year(new)
        if ny is None:
            return "hold", "reading (T4): PART_OF_HELD_PLAN with a date that has no year (held company-wide date %s)" % held["raw"], None
        if ny >= held["year"]:
            return "silent", "reading (ruling 1): PART_OF_HELD_PLAN, not earlier than the company-wide year (%s)" % held["raw"], \
                "%s: %s for %s (held company-wide date: %s)" % (org, new, ra["answer"].get("scope_words") or "", held["raw"])
        ra["product"] = rb["product"] = True                 # an earlier product date: may post, never AHEAD of the company date
    return "post", "", None

def part_year_held(ctx, org, new):
    """Round 14: the channel already holds a date in the same year for a part of this publisher: held by hand (hand_other)
    or posted (a standing alert that is not whole-organisation). Code cannot tell whether it is the same product."""
    ys = years(new or "")
    if not ys:
        return True
    hand = [x.get("raw") or "" for x in (ctx.get("hand_other") or {}).get(family(org)) or (ctx.get("hand_other") or {}).get(org) or []]
    posted = [x.get("new_date") or "" for x in standing_for(ctx, org) if (x.get("scope") or "") != "WHOLE_ORGANISATION"]
    if any(x.get("unknown") for x in standing_for(ctx, org)):
        return True                                          # round 18 (D): a posted date the record does not say: unknown
    return any(years(x) & ys for x in hand + posted)

def standing_for(ctx, org):
    return [x for x in ctx.get("standing") or [] if family(x.get("organisation")) == family(org)]

# Round 15: an item exists only by an EXPLICIT marker at the start of a line: an enumerator ("(i)", "(a)", "(12)", "1.",
# "a.") or a bullet. A bare line break never makes an item, and an enumerator inside a line never splits it.
_LINE_MARK = re.compile(r"[ \t]*(?:\((?:[ivxlcdm]{1,6}|[a-z]|\d{1,3})\)|\d{1,3}\.|[a-z]\.|[•▪◦►*–-])(?=\s)", re.I)

def _spans(x):
    return sorted((d0, d1) for _, d0, d1, _ in scan_dates(x or ""))

def marked_list(q):
    """Round 15: (stem, items) when the quote is a marked list: every line starts with a marker, except at most one stem
    line before the first item that ends with ":" and holds no year and no date. None otherwise (a line without a
    marker, a stem without a colon, a stem with a date)."""
    lines = [l for l in (q or "").split("\n") if l.strip()]
    stem = ""
    if lines and not _LINE_MARK.match(lines[0]):
        stem = lines.pop(0)
        if not stem.rstrip().endswith(":") or years(stem) or scan_dates(stem) or re.search(r"(?<!\d)20\d\d(?!\d)", stem):
            return None
    if not lines or not all(_LINE_MARK.match(l) for l in lines):
        return None
    return stem, [l.strip() for l in lines]

def align_quotes(a, b, text):
    """Round 13/14/15: one judge quoted exactly one whole marked item, the other a marked list containing that item (see
    marked_list): both use the item, only when both give the same alert type and the same new_date at the same precision,
    the item is on the page once, and no other item of the list gives a year later than the kept new_date's year (it
    could extend it). Otherwise the quotes stay as the judges gave them; a quote is never cut on its own."""
    if not (isinstance(a, dict) and isinstance(b, dict)):
        return a, b
    qa, qb = norm(a.get("sentence")), norm(b.get("sentence"))
    if not qa or not qb or qa == qb or a.get("alert") != b.get("alert"):
        return a, b
    da, db = _spans(a.get("new_date")), _spans(b.get("new_date"))
    if not da or da != db:
        return a, b
    ny = max(d1.year for _, d1 in da)
    key = lambda x: re.sub(r"(?:[\s.;,]|;\s*(?:and|or))+$", "", norm(x))
    for small, big, swap in ((a, b, "b"), (b, a, "a")):
        ml = marked_list(big.get("sentence") or "")
        if not ml:
            continue
        hit = [x for x in ml[1] if key(x) == key(small["sentence"]) or key(_LINE_MARK.sub("", x, count=1)) == key(small["sentence"])]
        if len(hit) != 1 or occurrences(small["sentence"], text) != 1:
            continue
        if not occurrences(big["sentence"], text):          # round 16 (A5b): the list as quoted is on the page
            continue
        rest = [x for x in ml[1] if x is not hit[0]]
        if any(y > ny for x in rest for y in years(x)):
            continue
        # Round 16 (item 2, A5a, A5c): the list-quoting judge's own date is in the kept item and in no other line of the
        # list; no other item gives a later date (a month too); and that judge's copied words are inside the kept item.
        nd = big.get("new_date") or ""
        if not date_on(nd, hit[0]) or any(date_on(nd, x) for x in rest + ([ml[0]] if ml[0] else [])):
            continue
        end = max(d1 for _, d1 in da)
        if any(d1 > end for x in rest for _, _, d1, _ in scan_dates(x)):
            continue
        # Round 18 (A): every date-like token of a dropped item must be plainly EARLIER than the kept date (inside a read
        # date phrase that ends before the kept date starts); "H1 2027", "FY-2032" or a bare month blocks the alignment.
        start = min(d0 for d0, _ in da)
        if any(not any(p <= m.start() and m.end() <= q and d1 < start for _, _, d1, (p, q) in scan_dates(x))
               for x in rest for m in _DATE_LIKE.finditer(x)):
            continue
        if any((big.get(f) or "").strip() and norm(big.get(f)) not in norm(hit[0]) for f in ("scope_words", "signature_words")):
            continue
        return (a, dict(b, sentence=a["sentence"])) if swap == "b" else (dict(a, sentence=b["sentence"]), b)
    return a, b

_NEW_LIKE = re.compile(r"[\[［【〔(（]\s*new\s*[\]］】〕)）]", re.I)       # the same forms judge.NEW_LIKE neutralises

def private_seen(page, d, day):
    """Round 18 (C): what a page that WOULD have posted while the judge was private leaves in the "seen privately" list:
    publisher (family), alert type, the agreed date, scope, address and day. Used only to HOLD a later would-post."""
    cs = [c for c in (d.get("checks") or {}).values() if c and c.get("answer")]
    if d.get("outcome") != "post" or not cs:
        return []
    return [seen_entry(_org(page), cs[0]["answer"], cs[-1]["answer"], page.get("url"), day, d.get("type"), d.get("answer"))]

def seen_entry(org, a, b, url, day, t=None, kept=None):
    """Round 18/19 (C): one "seen privately" entry from both judges' answers. kept: what went with the headline, for its days."""
    k = kept or a
    return {"org": family(org), "type": t or a.get("alert"), "new_date": agreed_date(a, b) or a.get("new_date") or "",
            "date_first": k.get("date_first") or "", "date_last": k.get("date_last") or "",
            "scope": a.get("scope") or "", "algs": sorted(set(algs(a.get("sentence") or "")) & set(algs(b.get("sentence") or ""))),
            "url": url, "day": day, "signers": sorted(set(_signer_families(a)) | set(_signer_families(b)))}

# Round 23 (H): how long a privately seen would-post holds later posts. The owner has NOT ruled on 30 days; this is the
# builder's placeholder (Opus review Q3: without a limit, every publisher seen in the private week needed a yes for ever).
SEEN_PRIVATE_DAYS = 30

def _signer_families(a):
    """Round 23 (F): the families of the organisations a call's answer names as signers (copied names, split on ; , and)."""
    out = set()
    for n in re.split(r"\s*(?:;|,|\band\b)\s*", (a or {}).get("signers") or ""):
        if n.strip():
            out.add(family(n.strip()))
    return sorted(out)

def seen_privately(ctx, page, d):
    """Round 18 (C): the privately-seen entry a would-post repeats, matched the way a held date would be: the same
    publisher and type, and dates that touch, the same algorithms (a milestone) or any call. Never used for "this
    channel had", for ahead-of-schedule comparisons, or in anything printed."""
    cs = [c for c in (d.get("checks") or {}).values() if c and c.get("answer")]
    if not cs:
        return None
    a, b = cs[0]["answer"], cs[-1]["answer"]
    t = d.get("type") or a.get("alert")
    own = [r for r in (days(x, rng) for x in (a, b)) if r]
    al = set(algs(a.get("sentence") or "")) & set(algs(b.get("sentence") or ""))
    me = family(_org(page))
    mine = {me} | (set(_signer_families(a)) | set(_signer_families(b)) if t == "CALL_TO_MIGRATE_NOW" else set())
    today = _day(page.get("arrived") or "") or page_day(page.get("date"))
    for x in ctx.get("seen_private") or []:
        if x.get("type") != t:
            continue
        theirs = {x.get("org")} | (set(x.get("signers") or []) if t == "CALL_TO_MIGRATE_NOW" else set())
        if x.get("org") != me and not (t == "CALL_TO_MIGRATE_NOW" and mine & theirs):
            continue                                           # round 23 (F): a joint call matches any co-signer
        seen = _day(x.get("day") or "")
        if today and seen and (today - seen).days > SEEN_PRIVATE_DAYS:
            continue                                           # round 23 (H): only for SEEN_PRIVATE_DAYS
        was = days(x, rng)
        # round 23 (H): dates that touch, or no date on either side. A deadline that ends before the one seen does is new, whatever
        # first day either was given (22 Dec 2026)
        if (was or own) and not (was and any(r[0] <= was[1] and (was[1] if t == "AHEAD_OF_SCHEDULE" else was[0]) <= r[1] for r in own)):
            continue
        # round 23 (F): a milestone matches the same algorithms, or when either side names none
        if t == "MIGRATION_MILESTONE" and x.get("algs") and al and set(x.get("algs") or []) != al:
            continue
        return x
    return None

def ys_of(d):
    cs = [c for c in (d.get("checks") or {}).values() if c and c.get("answer")]
    return years(agreed_date(cs[0]["answer"], cs[-1]["answer"]) or cs[0]["answer"].get("new_date") or "") if cs else set()

def decide(page, rec_a, rec_b, ctx=None):
    """`_decide`, then round 16's silent-loss rules, which only turn a SILENT into a HOLD or add the one private message:
    - a page whose own text carries a "[New]"-like label (the edit marker cannot be trusted on it), or whose facts block
      was cut (page["facts_cut"], set by judge.fill_prompt), is HELD when either judge gave an alert;
    - a silence because both judges answer covered=ALREADY_HELD tells the owner once, unless this channel has POSTED a date
      of the same year for the publisher (a true repeat of a post)."""
    ctx = ctx or {}
    out = _decide(page, rec_a, rec_b, ctx)
    alert = any((c or {}).get("type") in ("AHEAD_OF_SCHEDULE", "MIGRATION_MILESTONE", "CALL_TO_MIGRATE_NOW")
                for c in (out.get("checks") or {}).values())
    why = []
    if _NEW_LIKE.search((page.get("text") or "") + " " + (page.get("title") or "")):
        why.append("R1: the page's own text carries a [New]-like label, so the edit marker cannot be trusted on this page")
    if page.get("facts_cut"):
        why.append("R8: the facts block was too long to carry everything the judges needed (the [NEW] line or held dates)")
    if why and alert and out["outcome"] != "hold" and not out.get("failure"):
        out["outcome"] = "hold"
        out["reasons"] = why + out["reasons"]
        out["announce"] = []
    if out["outcome"] == "post":                                   # round 21 (9a): an alert for this publisher waits to be posted
        wait = [x for x in ctx.get("pending") or [] if family(x.get("publisher") or "") == family(_org(page))]
        if wait:
            out["outcome"], out["announce"] = "hold", []
            out["reasons"] = ["R21 (9a): an alert for %s is waiting to be posted (%s)" % (_org(page), (wait[0].get("line") or "")[:120])] + out["reasons"]
    from .pagestore import norm_url as _nu
    if alert and out["outcome"] != "hold" and not out.get("failure") and _nu(page.get("url") or "") in (ctx.get("withdrawn_urls") or []):
        out["outcome"], out["announce"] = "hold", []                # round 21 (10c): an alert from this address was withdrawn
        out["reasons"] = ["R21 (10c): an alert posted from this address was withdrawn, so a change here is held for you"] + out["reasons"]
    if out["outcome"] == "post":
        seen = seen_privately(ctx, page, out)
        if seen:
            out["outcome"] = "hold"
            same = not (years(seen.get("new_date") or "") and ys_of(out)) or bool(years(seen.get("new_date") or "") & ys_of(out))
            out["reasons"] = ["C (round 18): it %s something seen privately on %s (%s)" % ("repeats" if same else "follows", seen.get("day"),
                                                                                       seen.get("url"))] + out["reasons"]
            out["announce"] = []
    if out["outcome"] == "silent" and any("covered=ALREADY_HELD" in r for r in out["reasons"]) and not out["messages"]:
        a = next((c.get("answer") for c in (out.get("checks") or {}).values() if c and c.get("answer")), {}) or {}
        ys = years(a.get("new_date") or "")
        posted = any(years(x.get("new_date") or "") & ys for x in standing_for(ctx, _org(page))) if ys else False
        if not posted:
            out["messages"].append("SILENCED as already held (both judges), page %s: the channel has not posted a date of that "
                                   "year for %s; it may be held by hand only:\n- %s" % (page.get("url"), _org(page), "\n- ".join(out["reasons"])))
    return out

def _decide(page, rec_a, rec_b, ctx=None):
    """The whole decision for one page. page: publisher, gov, title, text, date, url, arrived (ISO: this version's fetch),
    first_arrived (ISO: when the channel first stored this address), earlier_texts (earlier stored versions of this
    address), earlier_missing (an earlier version could not be read), r1_unknown (what is new could not be worked out),
    queued_hours, kind. ctx: company (family -> {raw, year, by_hand_or_posted}), plan_unreadable, gov_held,
    address_events (events already decided from this address: posted, held or silenced). Returns a dict (outcome,
    reasons, label, headline, messages, checks, announce)."""
    ctx = ctx or {}
    out = {"outcome": "silent", "reasons": [], "label": None, "headline": None, "messages": [], "checks": {}, "announce": [], "type": None}
    # 1. R8: failure states
    fails = {m: failure(r) for m, r in (("A", rec_a), ("B", rec_b))}
    answers = {}
    for m, r in (("A", rec_a), ("B", rec_b)):
        if not fails[m]:
            answers[m] = strict_parse(r.get("text"))[0]
    if any(fails.values()):
        out["outcome"] = "hold"
        out["reasons"] = ["R8: judge %s failed: %s" % (m, w) for m, w in fails.items() if w]
        out["failure"] = True
        # Round 10 (B17): the kind is the exact failure reason (long numbers and ids masked, so one outage is one kind), so a
        # new reason (a 404 after a 500) is told at once and not gathered for a day under an earlier one.
        exact = lambda w: re.sub(r"[0-9a-fA-F-]{8,}|\d{5,}", "#", w)[:160]
        out["failure_kind"] = "; ".join("judge %s: %s" % (m, exact(w)) for m, w in sorted(fails.items()) if w)
        for m, a in answers.items():
            out["checks"][m] = check_answer(a, page, ctx, m)
        return out
    text = page.get("text") or ""
    answers["A"], answers["B"] = align_quotes(answers["A"], answers["B"], text)
    ra, rb = check_answer(answers["A"], page, ctx, "A"), check_answer(answers["B"], page, ctx, "B")
    for m, r in (("A", ra), ("B", rb)):                  # round 14 (3c): nested_in_sentence reads whether the old date is held
        if isinstance(answers[m], dict):
            answers[m] = r["answer"] = dict(answers[m], _old_held=bool(r.get("old_held")))
    out["checks"] = {"A": ra, "B": rb}
    out["type"] = ra["type"] if ra["type"] == rb["type"] else None
    # 2. R1 page level: placing the page in time. T2 is measured from the address's first arrival, for every version (F-01).
    page_hold, page_silent = [], []
    pday, arr = page_day(page.get("date")), _day(page.get("arrived") or "")
    first = _day(page.get("first_arrived") or "") or arr
    if not pday:
        page_hold.append("T3: the page has no publication date")
    elif first:
        age = (first - pday).days
        if age > 30:
            page_silent.append("T2: the page is %d days older than the address's first arrival (old news)" % age)
        elif age > 3:
            page_hold.append("T2: the page is %d days older than the address's first arrival" % age)
        elif age < -1:
            page_hold.append("T2: the page's date (%s) is after the day it arrived" % pday.isoformat())
    if page.get("earlier_missing"):
        page_hold.append("R8: an earlier version of this address could not be read, so what is new cannot be told")
    if page.get("r1_unknown"):
        page_hold.append("R8: what is new on this page could not be worked out in time")
    if page.get("old_format"):
        page_hold.append("M2: the page was queued by an older version of the judge, before this install")
    if (page.get("queued_hours") or 0) > 24:
        page_hold.append("R8 (T8): the page waited %.0f hours in the queue" % page["queued_hours"])
    if page.get("cite_unclear"):
        page_hold.append("R7 (S5): who published this document cannot be told: %s" % page["cite_unclear"])
    owner = owner_of(page.get("url"))
    if owner is None:
        page_hold.append("R7 (D3): the page's address (%s) is not on a host known to belong to %s" % (page.get("url"), page.get("publisher")))
    elif family(owner) != family(page.get("publisher")) and not _cited_on(page):
        page_hold.append("R7 (D3): the page's address belongs to %s, not %s" % (owner, page.get("publisher")))
    # R8 (F4): a page longer than the read limit may post only if an alert's sentence is in the part read; else HELD
    long_hold = None
    if len(text) > CUT:
        read = norm(text[:CUT])
        if not any(r["status"] != "none" and norm(r["answer"].get("sentence")) and norm(r["answer"].get("sentence")) in read for r in (ra, rb)):
            long_hold = ("R8 (F4): this page is longer than the %d characters the judges read, and no alert sentence is in the "
                         "part read: the rest was not judged" % CUT)
        else:
            out["messages"].append("R8: this page is longer than the %d characters the judges read; only that part was judged: %s"
                                   % (CUT, page.get("url")))
    notes = [x["product_note"] for x in (ra, rb) if x.get("product_note")]
    def tell_notes():                                    # ruling 1: one message for the page; not for an old page (T2: log only)
        if notes and not page_silent:
            out["messages"].append("SILENCED product date (ruling 1), page %s:\n- %s" % (page.get("url"), "\n- ".join(sorted(set(notes)))))
    # 3/4. R5: both answers
    sa, sb = ra["status"], rb["status"]
    # Round 5 (one rule): both judges giving the same disqualifying reading answer is SILENT, and no fact hold (T3, R2, R5,
    # R7, T4, a duplicate sentence, the read limit) turns that silence into a hold. SOFT is not disqualifying (it holds).
    if "none" not in (sa, sb) and ra["type"] == rb["type"] and ra["type"] in NEEDED:
        fa, fb = read_answers(ra["answer"], ra["type"]), read_answers(rb["answer"], rb["type"])
        same_no = [f for f in NEEDED[ra["type"]] if fa[f] == fb[f] and fa[f] in SILENCES]
        if same_no:
            tell_notes()
            out["reasons"] = ["reading: both judges answer %s" % ", ".join("%s=%s" % (f, fa[f]) for f in same_no)]
            return out
    if long_hold:
        tell_notes()
        out["outcome"], out["reasons"] = "hold", [long_hold] + ["A %s, B %s" % (ra["type"], rb["type"])]
        return out
    if "none" in (sa, sb):
        tell_notes()
        out["reasons"] = ["A %s, B %s" % (ra["type"], rb["type"])]
        return out
    if ra["type"] != rb["type"]:
        tell_notes()
        out["reasons"] = ["disagree: A %s, B %s" % (ra["type"], rb["type"])]
        return out
    reasons = ["A: " + x for x in ra["silence"] + ra["hold"]] + ["B: " + x for x in rb["silence"] + rb["hold"]]
    # the address already decided this event (R1: posted, held or silenced): silent, never re-posted or re-held
    # Round 16 (A8): silent only when BOTH judges' answers are the same event as one prior (same date AND same thing, onepost's
    # comparison); a looser likeness (same algorithms, same scope and date, any call), or only one judge matching, is HELD.
    verdicts = {"A": None, "B": None}
    for prior in (ctx.get("address_events") or []) if not sa == sb == "silence" else []:   # both silenced: told below (ruling 1)
        for m, r in (("A", ra), ("B", rb)):
            try:
                v = same_address_event(prior, _cand(page, r["answer"]))
            except Exception:
                v = False
            if v == "same" and verdicts[m] != "same":
                verdicts[m], verdicts[m + "_was"] = "same", prior.get("outcome") or "posted"
                verdicts[m + "_private"] = bool(prior.get("private")) and (prior.get("outcome") == "post")
                verdicts[m + "_seen"] = prior.get("seen") or ""
            elif v == "like" and not verdicts[m]:
                verdicts[m] = "like"
    own_edit = any("R3 (F-11): an edit of the address" in x for x in reasons + page_hold)   # round 18 (E): never swallowed
    private_only = verdicts.get("A_private") or verdicts.get("B_private")      # round 21 (10b): seen only while private
    if verdicts["A"] == verdicts["B"] == "same" and not own_edit and not private_only:
        out["reasons"] = reasons + ["R1: the same event as the one already decided from this address (%s)" % verdicts.get("A_was")]
        return out
    if verdicts["A"] == verdicts["B"] == "same" and private_only:
        page_hold.append("C (round 21): it repeats something seen privately on %s at this address" % (verdicts.get("A_seen") or verdicts.get("B_seen")))
    if verdicts["A"] or verdicts["B"]:                        # held with its headline, so a typed yes can still post it
        page_hold.append("R1: like an event already decided from this address, but not the same date and thing for both judges")
    if page_silent:
        out["reasons"] = page_silent + reasons
        return out
    tell_notes()
    if sa == "silence" and sb == "silence":
        if ra["date_off_page"] and rb["date_off_page"] and same_date(ra["answer"].get("new_date"), rb["answer"].get("new_date"))[0] \
                and all(x.startswith("R3 (B4)") for x in ra["silence"] + rb["silence"]):
            out["outcome"], out["reasons"] = "hold", reasons + ["both judges read the same date, which the program cannot place on the page"]
            return out
        out["reasons"] = reasons
        if any("a delay never alerts" in x for x in reasons) and not out["messages"]:   # round 14 (3b): told once a page
            out["messages"].append("SILENCED a later date (a delay never alerts), page %s:\n- %s" % (page.get("url"), "\n- ".join(reasons)))
        return out
    if "silence" in (sa, sb):
        out["outcome"], out["reasons"] = "hold", reasons + ["T6: one judge's answer silenced by a rule, the other's survives"]
        return out
    same, why = same_thing(ra, rb, page)
    holds = page_hold + reasons + ([] if same else ["R5 (ruling 2): " + why])
    # Round 3: the judges' reading answers. Only when both point at the same thing; facts can only move this down.
    if same:
        kind, rwhy, note = reading(page, ra, rb, ctx)
        if note and not page_silent:
            out["messages"].append("SILENCED product date (ruling 1), page %s:\n- %s" % (page.get("url"), note))
        if kind == "silent":
            out["reasons"] = reasons + [rwhy]
            return out
        if kind == "post":
            holds += limits(page, ra, rb)                     # round 24
        if kind == "hold":
            holds.insert(0, rwhy)                             # S7: a reading reason leads the HELD message
    h = headline(page, ra, rb)
    if quotable(h) or any(x.startswith(PART_REASON) for x in holds):              # round 25: print the sentence itself
        q = quoted_headline(page, ra, rb)
        if q:
            h, holds = q, [x for x in holds if not x.startswith(PART_REASON)]
    if isinstance(h, str):
        out["outcome"], out["reasons"] = "hold", holds + [h]
        return out
    out["label"], out["headline"] = h
    if holds:
        out["outcome"], out["reasons"] = "hold", holds
        return out
    out["outcome"], out["reasons"] = "post", ["both agree and every check passed"]
    # R4: a whole-organisation date seen announced, kept only from answers that passed every check, on the organisation's own
    # address (F-25); it counts even if the engine then holds the alert (the same event, the stop switch).
    # Round 8 (S6): only when both judges quoted the same sentence; two different sentences may post but do not change the
    # held company-wide date.
    if ra["type"] == "AHEAD_OF_SCHEDULE" and ra["answer"].get("scope") == rb["answer"].get("scope") == "WHOLE_ORGANISATION" \
            and page.get("gov") != "yes" and norm(ra["answer"].get("sentence")) == norm(rb["answer"].get("sentence")):
        out["announce"].append({"org": _org(page), "raw": agreed_date(ra["answer"], rb["answer"]),
                                "day": (page.get("arrived") or "")[:10], "url": page.get("url")})
    return out

def _fields(page, a):
    return {"path": "judge", "organisation": page.get("publisher"), "type": a.get("alert"), "new_date": a.get("new_date") or "",
            "old_date": a.get("old_date") or "", "scope": a.get("scope") or "", "scope_words": a.get("scope_words") or "",
            "sentence": a.get("sentence") or "", "signature_words": a.get("signature_words") or "", "signers": a.get("signers") or "",
            "status": a.get("status") or "", "date_first": a.get("date_first") or "", "date_last": a.get("date_last") or ""}

def address_events(entries, url):
    """R1: the standing alerts already posted from this address (the record keeps each text alert's page address), as
    onepost fields. Every server holds the record, so every server finds the same."""
    from .onepost import fields_from_entry
    from .pagestore import norm_url
    gone = withdrawn_ids(entries)
    u = norm_url(url or "")
    out = []
    for e in entries or []:
        if e.get("id") in gone:
            continue
        f = fields_from_entry(e)
        if f and f.get("path") == "judge" and u and norm_url(f.get("page_url") or "") == u:
            out.append(f)
    return out

def address_decided(page, d):
    """R1 (F-02): the events this page's decision leaves behind for its address, from every answer that proposed an alert
    (both judges' answers, not judge A's alone), when the page was decided on them: posted, held, or silenced with both
    judges proposing the same type. A judge's lone answer (the other NONE or another type) decides nothing."""
    out = []
    cs = [c for c in (d.get("checks") or {}).values() if c and c.get("answer") and c["answer"].get("alert") not in (None, "NONE")
          and c.get("status") != "none"]
    if not cs:
        return out
    if d["outcome"] not in ("post", "hold"):                  # round 10 (B13): a silenced event is not remembered
        return out
    if d.get("failure") or len(cs) < 2:                       # round 18 (A0c): a judge failed, or answered alone: nothing
        return out
    for c in cs:
        out.append(dict(_fields(page, c["answer"]), seen=(page.get("arrived") or "")[:10], outcome=d["outcome"],
                        page_url=page.get("url")))
    return out

# ------------------------------------------------------------------------------------------------- R4: held company-wide date
def company_dates(entries, plan_values, known_whole, announced):
    """The held company-wide date of each organisation (family): the EARLIEST of the plan page as last read, the dates
    held by hand, the whole-organisation date of every standing posted alert, and the whole-organisation dates seen
    announced and logged. Recomputed on every decision. entries: the signed record; plan_values: {family: raw};
    known_whole: {family: raw} (known_dates of whole-organisation milestones); announced: [{org, raw, day}].
    -> {family: {raw, year, by_hand_or_posted, sources, day}}; day: when the held date was posted or seen announced, the
    earliest such day ("" when it is held only by hand or from the plan page, whose day is not recorded)."""
    from .onepost import fields_from_entry, WHOLE
    withdrawn = withdrawn_ids(entries)
    cands = {}
    def add(org, x, src, strong, day=""):
        x = x if isinstance(x, dict) else {"raw": x}
        r = days(x, rng)
        if r:
            cands.setdefault(family(org), []).append((r[1], x.get("new_date") or x.get("raw") or r[1], src, strong, day or "", r[0]))
    many = lambda v: v if isinstance(v, (list, tuple)) else [v]
    for org, raw in (plan_values or {}).items():
        for x in many(raw):
            add(org, x, "plan page", False)
    for org, raw in (known_whole or {}).items():
        for x in many(raw):
            add(org, x, "held by hand", True)
    for e in entries or []:
        if e.get("id") in withdrawn:
            continue
        f = fields_from_entry(e)
        if not f:
            continue
        if f.get("path") == "judge" and f.get("scope") == "WHOLE_ORGANISATION" and f.get("type") in ("AHEAD_OF_SCHEDULE", "AHEAD OF SCHEDULE"):
            add(e.get("organisation"), f, "posted %s" % e.get("id"), True, (e.get("published_utc") or "")[:10])
        elif f.get("path") == "plan_date" and (f.get("whole_organisation_milestone") or f.get("milestone_id") in WHOLE):
            add(e.get("organisation"), f, "posted %s" % e.get("id"), True, (e.get("published_utc") or "")[:10])
    from .pagestore import norm_url
    gone_urls = {norm_url((fields_from_entry(e) or {}).get("page_url") or "") for e in entries or [] if e.get("id") in withdrawn} - {""}
    for x in announced or []:
        if norm_url(x.get("url") or "") in gone_urls:
            continue                                   # announced on the page of a withdrawn alert: does not count either
        add(x.get("org"), x.get("raw"), "seen announced %s" % (x.get("day") or ""), True, x.get("day") or "")
    out = {}
    for org, cs in cands.items():
        cs.sort(key=lambda c: c[0])
        end, raw, src, strong, day, start = cs[0]
        seen = sorted(c[4] for c in cs if c[0] == end and c[4])
        out[org] = {"raw": raw, "year": min(years(raw) or {int(end[:4])}), "date_first": start, "date_last": end, "by_hand_or_posted": any(c[3] for c in cs if c[0] == end), "sources": [c[2] for c in cs],
                    "day": seen[0] if seen else ""}
    return out

def withdrawn_ids(entries):
    """Alerts that do not count as posted: withdrawn by a correction or by a signed note that says so (QC-2026-0005 to 0007,
    13 Dec 2026), or never sent (22 Dec 2026)."""
    out = {e.get("corrects") for e in entries or [] if e.get("type") == "correction"}
    out |= {e.get("about") for e in entries or [] if e.get("type") == "note" and (e.get("facts") or {}).get("withdrawn")}
    from .onepost import unsent_ids
    return out | unsent_ids(entries)

ANSWER_ORDER = ("alert", "sentence", "scope", "scope_words", "old_date", "new_date", "signatures_named", "signature_words", "signers",
                "timing", "actor", "status", "covered", "part", "conditions", "noun")

def describe(d, page):
    """The private message text for a hold: page address, BOTH judges' full answers (every field), and the reason."""
    lines = ["Page: %s" % page.get("url"), "Publisher: %s; title: %s" % (page.get("publisher"), (page.get("title") or "")[:160])]
    for m in ("A", "B"):
        c = (d.get("checks") or {}).get(m)
        if c is None:
            lines.append("Judge %s: no answer (failed)" % m)
            continue
        a = c.get("answer") or {}
        keys = [k for k in ANSWER_ORDER if k in a] + sorted(k for k in a if k not in ANSWER_ORDER)
        cap = lambda k, v: v[:400] + "..." if k == "sentence" and len(v) > 400 else (v[:200] + "..." if len(v) > 200 else v)
        lines.append("Judge %s: %s" % (m, "; ".join('%s="%s"' % (k, cap(k, str(a.get(k) or ""))) for k in keys)))
        if c.get("silence") or c.get("hold"):
            lines.append("  checks on judge %s's answer: %s" % (m, "; ".join(c["silence"] + c["hold"])))
    lines.append("Rule: " + "; ".join(d.get("reasons") or []))
    return "\n".join(lines)

# ------------------------------------------------------------------------------------------------- the state the rules read
def standing_alerts(entries, publisher, n=10, others=False):
    """The channel's posted alerts for this publisher (its family) that still stand, most recent first, at most n:
    [{day, label, headline, organisation}]. Notes, corrections, the reset and withdrawn alerts are left out. others: those of
    every other publisher instead."""
    gone = withdrawn_ids(entries)
    out = []
    for e in reversed(entries or []):
        if e.get("id") in gone or e.get("type") in ("note", "correction", "reset", "also_posted_as"):
            continue
        if (family(e.get("organisation")) != family(publisher)) != others:
            continue
        line = (e.get("facts") or {}).get("line") or e.get("line") or e.get("headline") or e.get("title") or _posted_line(e)
        label, _, head = line.partition(": ")
        if not head:
            label, head = (e.get("type") or "").replace("_", " ").upper(), line
        from .onepost import fields_from_entry
        f = fields_from_entry(e) or {}
        dated = label.strip() in ("NEW DEADLINE", "AHEAD OF SCHEDULE") or f.get("type") == "AHEAD_OF_SCHEDULE"
        scope = f.get("scope") or ("WHOLE_ORGANISATION" if f.get("whole_organisation_milestone") else "")
        # Round 18 (D): the date, scope and part words of each post, so part_year_held and the repeat checks match posted
        # dates; an entry written by older code without them is "unknown" (a part date for that publisher then HOLDS).
        out.append({"day": (e.get("published_utc") or "")[:10], "label": label.strip(), "headline": head.split("\n")[0].strip(),
                    "organisation": e.get("organisation"), "id": e.get("id"), "type": f.get("type") or "",
                    "new_date": f.get("new_date") or "", "scope": scope, "scope_words": f.get("scope_words") or f.get("milestone") or "",
                    "date_first": f.get("date_first") or "", "date_last": f.get("date_last") or "",
                    "unknown": bool(dated and not (days(f, rng) and scope))})
        if n and len(out) >= n:                                    # round 21 (8): n=None for the holds: never capped
            break
    return out

def _posted_line(e):
    """The first line the channel really posted for an alert from a key list or a plan page, its label included."""
    from .alert import render
    try:
        return render(e, "", "").split("\n")[0] if e.get("facts") else e.get("what_changed") or ""
    except Exception:                                              # an entry this version cannot render: what it says of itself
        return e.get("what_changed") or ""

def withdrawn_urls(entries):
    """Round 21 (10c): the page addresses of text alerts withdrawn by a correction or a note. Not of one that was never sent."""
    from .onepost import fields_from_entry, unsent_ids
    from .pagestore import norm_url
    gone = withdrawn_ids(entries) - unsent_ids(entries)
    out = set()
    for e in entries or []:
        if e.get("id") in gone and e.get("rule") == "J_text_judge":
            f = fields_from_entry(e) or {}
            u = f.get("page_url") or (e.get("facts") or {}).get("page_url") or e.get("source_url") or ""
            if u:
                out.add(norm_url(u))
    return sorted(out)

def gov_countries(cfg_bodies):
    """Round 11: {family: country} of the government bodies, from the configuration ("government_bodies")."""
    return {family(k): v for k, v in (cfg_bodies or {}).items() if isinstance(v, str) and v}

def config_countries(path=None):
    """Round 11: the countries from the program's configuration file (config/live.json), for callers with no node."""
    import os
    p = path or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "live.json")
    try:
        return gov_countries(json.load(open(p)).get("government_bodies"))
    except (OSError, ValueError, AttributeError):
        return {}

def gov_own_address(ctx, page):
    """Round 14: the years this body published from THIS address (ctx["gov_pub"] rows with a known source address)."""
    from .pagestore import norm_url
    me = norm_url(page.get("url") or "") if page.get("url") else ""
    org = family(_org(page))
    return {int(y) for b, y, d, src in ctx.get("gov_pub") or [] if me and src and family(b) == org and norm_url(src) == me}

def _next_day(day):
    try:
        return (datetime.date.fromisoformat(day[:10]) + datetime.timedelta(days=1)).isoformat()
    except ValueError:
        return day

def gov_published(ctx, page):
    """Round 11 (A1b): the government deadlines that count as already published for this page, as {body: {year: day}}.
    One counts only if it comes from a DIFFERENT address than the page (the page that publishes a year is never held by
    its own entry): with a known source address, published on or before the page's day; with no known source (the hand
    list), strictly before the page's day. ctx["gov_pub"]: [[body, year, day, address]]; without it, every gov_held entry
    has no known source."""
    from .pagestore import norm_url
    pday = page_day(page.get("date"))
    day = pday.isoformat() if pday else "9999-12-31"
    rows = ctx.get("gov_pub")
    if rows is None:
        rows = [[b, y, d, ""] for b, yd in (ctx.get("gov_held") or {}).items() for y, d in (yd or {}).items()]
    me = norm_url(page.get("url") or "") if page.get("url") else ""
    out = {}
    for b, y, d, src in rows:
        d = str(d or "")
        if src:
            # Round 23 (E): the record's day is a UTC posting day and the page's is its own dateline: one day apart cannot
            # order them, so an entry up to one day after the page's day still counts (it can only HOLD)
            if norm_url(src) == me or (d[:10] > day and d[:10] > _next_day(day)):
                continue
        elif not d < day:
            continue
        k = out.setdefault(family(b), {})
        k[int(y)] = min(k.get(int(y), "9999"), d)
    return out

def context(entries, plan, unreadable, hand, announced, gov_published, url, publisher, gov_covers=None, hand_other=None,
            gov_country=None):
    """quiet-v1: what the rules read for one page, from what every server holds (so a server that takes over computes the
    same): the signed record (entries), the plan pages as last read (plan: {family: [raw]}; unreadable: families whose plan
    page cannot be read), the dates held by hand (hand: {family: [raw]}), the whole-organisation dates seen announced, and
    the government dates published (gov_published: {body: {year: day}}). The government dates of posted government
    deadlines, judge alerts and plan-date alerts alike (F-11), are added from the record. Used by qc.node and by the tests'
    case harness and tools/judge_v4_dry.py, so both build the same state.
    Round 4: gov_covers {body: {year: [what the deadline covers]}} (B4) and hand_other {family: [{raw, covers}]}, the dates
    held by hand that are not company-wide (B7); both are shown to the judges in the facts block."""
    from .onepost import fields_from_entry, unsent_ids
    from .judge import GOV
    company = company_dates(entries, plan, hand, announced)
    gov = {k: dict(v) for k, v in (gov_published or {}).items()}
    # Round 11: every published government deadline with its source address ("" when not known: the hand list).
    pub = [[k, int(y), d, ""] for k, v in (gov_published or {}).items() for y, d in v.items()]
    covers = {k: {int(y): list(c if isinstance(c, list) else [c]) for y, c in v.items()} for k, v in (gov_covers or {}).items()}
    gone = withdrawn_ids(entries)
    unsent = unsent_ids(entries)
    for e in entries or []:
        f = fields_from_entry(e) if e.get("id") not in gone else None
        if not f:
            continue
        org = family(e.get("organisation"))
        govt = f.get("scope") == "GOVERNMENT_DEADLINE" or (f.get("path") == "plan_date" and org in GOV) or \
            (org in GOV and f.get("path") == "judge" and f.get("type") == "AHEAD_OF_SCHEDULE")     # round 21 (5): any scope
        if govt:
            for y in {int(f["date_last"][:4])} if given(f) else years(f.get("new_date")):
                gov.setdefault(org, {})[y] = min(gov.get(org, {}).get(y, "9999"), (e.get("published_utc") or "")[:10])
                pub.append([org, y, (e.get("published_utc") or "")[:10], f.get("page_url") or e.get("source_url") or ""])
                c = f.get("scope_words") or f.get("milestone") or ""
                if c and c not in covers.setdefault(org, {}).setdefault(y, []):
                    covers[org][y].append(c)
    return {"company": company, "gov_held": gov, "gov_pub": pub, "gov_country": gov_countries(gov_country), "gov_covers": covers, "plan_unreadable": sorted(set(unreadable or ()) - set(company)),
            "address_events": address_events(entries, url), "standing": standing_alerts(entries, publisher, n=None),   # round 21 (8)
            "others": standing_alerts(entries, publisher, n=None, others=True),       # 22 Dec 2026: one event, two publishers
            "withdrawn_urls": withdrawn_urls(entries),
            "unsent_pages": [(e.get("facts") or {}).get("page_key") for e in entries or [] if e.get("id") in unsent],
            "hand_other": {family(k): list(v) for k, v in (hand_other or {}).items()}}
