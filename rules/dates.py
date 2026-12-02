"""Normalise date phrases found in plan documents to [earliest, latest] (spec section 2.5)."""
import re, calendar
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
TOKEN = re.compile(
    r"(?P<dmy>\b(\d{1,2})\s+(%(m)s)\.?,?\s+(20\d\d)\b)|(?P<mdy>\b(%(m)s)\.?\s+(\d{1,2}),?\s+(20\d\d)\b)|"
    r"(?P<q>\bQ([1-4])\s+(20\d\d)\b)|(?P<part>\b(early|mid|late|end of)[\s-]+(20\d\d)\b)|"
    r"(?P<range>\b(?P<r1>20\d\d)\s*/\s*(?P<r2>20\d\d)\b)|(?P<y>\b(?P<yy>20\d\d)\b)"
    % {"m": "|".join(sorted(MONTHS, key=len, reverse=True))}, re.I)

def _iso(y, m, d):
    return "%04d-%02d-%02d" % (y, m, d)

def normalise(phrase):
    """'Q1 2027' -> ('2027-01-01','2027-03-31'). Returns None if no date token is present."""
    m = TOKEN.search(phrase)
    if not m:
        return None
    if m.group("dmy"):
        d, mo, y = int(m.group(2)), MONTHS[m.group(3).lower()], int(m.group(4))
        return (_iso(y, mo, d), _iso(y, mo, d))
    if m.group("mdy"):
        mo, d, y = MONTHS[m.group(6).lower()], int(m.group(7)), int(m.group(8))
        return (_iso(y, mo, d), _iso(y, mo, d))
    if m.group("q"):
        q, y = int(m.group(10)), int(m.group(11))
        end = q * 3
        return (_iso(y, end - 2, 1), _iso(y, end, calendar.monthrange(y, end)[1]))
    if m.group("part"):
        part, y = m.group(13).lower(), int(m.group(14))
        a, b = {"early": (1, 4), "mid": (5, 8), "late": (10, 12), "end of": (10, 12)}[part]
        return (_iso(y, a, 1), _iso(y, b, calendar.monthrange(y, b)[1]))
    if m.group("range"):                                   # '2027/2028': any time in either year
        y1, y2 = sorted((int(m.group("r1")), int(m.group("r2"))))
        return (_iso(y1, 1, 1), _iso(y2, 12, 31))
    y = int(m.group("yy"))
    return (_iso(y, 1, 1), _iso(y, 12, 31))

def token(phrase):
    """The date wording itself, without any words captured around it."""
    m = TOKEN.search(phrase)
    return m.group(0) if m else None

def strip_dates(text):
    """Text with every date token replaced, used to decide whether an edit was 'clean'."""
    return TOKEN.sub("<DATE>", text)
