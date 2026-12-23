"""Repeat readings (21 Dec 2026): did anything change in the ARTICLE, or only in the parts around it?

The page store fetches every page again after 6 and 48 hours. Its plain text (`pagestore.page_text`) runs menus and article
together, so a new language list or a "related articles" card looked like a new sentence and both judges were paid to read
the whole page again: 36 of 46 repeats on 21 Dec 2026. This module compares the stored pages (raw HTML) block by block.

`only_around(new, old, today)` says True only when every changed block is clearly outside the article. Whatever is not clear is
False, and the page is judged exactly as before. It never changes what the judges are shown and never decides an alert.
qc.judge calls it only for a page whose earlier version both judges read and found nothing in."""
import re, datetime
from collections import Counter
from html.parser import HTMLParser
from .pagestore import page_text

BLOCK = frozenset("h1 h2 h3 h4 h5 h6 p li tr td th div section article br ul ol table dt dd dl blockquote pre header footer nav main "
                  "aside figure figcaption form button select option title time hr".split())
VOID = frozenset("br hr img input meta link area base col embed source track wbr".split())
SKIP = frozenset("script style noscript svg".split())             # what page_text leaves out
PROSE = frozenset("p td th dd blockquote pre figcaption h1 h2".split())
DATE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? (\d{1,2}), (\d{4})\b", re.I)
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
YEAR = re.compile(r"(?<!\d)(?:20\d\d|2100)(?!\d)")
READING = re.compile(r"\d{1,3}[ -]min(?:ute)?s?(?: read)?", re.I)          # a reading time alone says nothing
PLAYER = re.compile(r"click to listen(?: \d{1,2}:\d\d){0,2}", re.I)          # an audio player's caption and clock
MAX_BYTES = 8 * 1024 * 1024

class _Blocks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.out, self.buf, self.path, self.skip, self.pdf = [], [], [], None, 0, False
    def flush(self):
        t = re.sub(r"\s+", " ", " ".join(x for x, _ in self.buf)).strip()
        if t:
            self.out.append((t, tuple(self.path or ()), all(a for x, a in self.buf if x.strip())))
        self.buf, self.path = [], None
    def handle_starttag(self, tag, attrs):
        if tag in BLOCK:
            self.flush()
        if tag in VOID:
            return
        if tag in SKIP:
            self.skip += 1
        self.stack.append(tag)
        if tag == "a":
            self.pdf = ".pdf" in (dict(attrs).get("href") or "").lower()
    def handle_startendtag(self, tag, attrs):
        if tag in BLOCK:
            self.flush()
    def handle_endtag(self, tag):
        if tag in BLOCK:
            self.flush()
        if tag in self.stack:
            while True:
                x = self.stack.pop()
                if x in SKIP:
                    self.skip -= 1
                if x == tag:
                    break
    def handle_data(self, data):
        if self.skip or not data.strip():
            return
        if self.path is None:
            self.path = list(self.stack)
        self.buf.append((data, "a" in self.stack and not self.pdf))   # a link to a PDF may be the news itself: read

def blocks(raw):
    """[(text, the tags it sits in, whether all of it is a link)], in page order."""
    p = _Blocks()
    p.feed(raw.decode("utf-8")); p.close(); p.flush()
    return p.out

def _rest(text, today):
    """The text without its reading time and without dates up to today (a card's date). A later date may be a deadline: it stays."""
    def past(m):
        try:
            d = datetime.date(int(m.group(3)), MONTHS.index(m.group(1).lower()) + 1, int(m.group(2)))
        except ValueError:
            return m.group(0)
        return " " if d <= today else m.group(0)
    return READING.sub(" ", DATE.sub(past, text))

def around(block, today):
    """True for a block that is plainly not article text. Unsure is False."""
    text, path, link = block
    tags = set(path)
    if "nav" in tags or "option" in tags or ("footer" in tags and not tags & {"article", "main", "blockquote"}):
        return True                                                # the site's own menus, language list and footer
    if PLAYER.fullmatch(text) or READING.fullmatch(text) or "audio" in tags:   # (text inside <audio> is never shown)
        return True
    rest = _rest(text, today)
    if YEAR.search(rest):
        return False                                               # a year that is not a card's date: always read
    if "button" in tags:
        return True
    if link and not set(path[:path.index("a")]) & PROSE:           # a link standing alone: it names another page
        return True
    card = "aside" in tags or "li" in tags
    if "time" in tags and card and not re.search(r"\w", rest):     # a card's date or reading time
        return True
    if ("aside" in tags or ("header" in tags and "dl" in tags)) and not tags & (PROSE - {"p", "dd"}):
        words = re.findall(r"\w+", rest)                           # "Related articles", "Physical AI", "Oct 15, 2026"
        return len(words) <= 3 and not re.search(r"[.!?:;\d]", rest)
    return False

def _words(t):
    from .quiet import norm
    t = norm(t)
    return Counter(re.findall(r"\w+", t.casefold()))

def only_around(new, old, today):
    """new, old: the raw bytes of two versions of one address; today: the day the new one was fetched. True only if the article's own text is the same."""
    from .quiet import norm
    if not new or not old or max(len(new), len(old)) > MAX_BYTES or b"%PDF-" in (new[:5], old[:5]):
        return False
    try:
        bn, bo = blocks(new), blocks(old)
    except Exception:
        return False
    if not bn or not bo:
        return False
    # The blocks must account for every word the plain text gained or lost, or the page was not understood.
    for x, y, bx, by in ((new, old, bn, bo), (old, new, bo, bn)):
        plain = _words(page_text(x)) - _words(page_text(y))
        seen = _words(" ".join(b[0] for b in bx)) - _words(" ".join(b[0] for b in by))
        if set(plain) - set(seen):
            return False
    article = lambda bs: [norm(b[0]) for b in bs if not around(b, today)]
    an, ao = article(bn), article(bo)
    if not an or not ao:
        return False                                               # no article found: not understood
    if set(an) - set(ao):
        return False                                               # new article text
    gone = set(ao) - set(an)
    # Text that left the article can change what stays ("Draft", "Preview only"): read unless it is still on the page.
    everywhere = {norm(b[0]) for b in bn}
    return not (gone - everywhere)
