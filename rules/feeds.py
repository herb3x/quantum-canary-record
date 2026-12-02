"""Feed watcher: notices NEW posts on an organisation's official feed that match a pattern fixed in advance.
It reports that a post exists and which watch-list terms it contains. It does not interpret the post."""
import re, html, hashlib
from defusedxml import ElementTree as ET
from .parse import BadData

PQ = r"post[- ]?quantum|quantum[- ]safe|quantum[- ]resistant|quantum[- ]secure|\bPQC\b|\bML-DSA\b|\bSLH-DSA\b|Merkle Tree Certificates?"
BREAK = r"\bRSA\b|\bECDSA\b|elliptic[- ]curve|discrete[- ]log(?:arithm)?|integer factori[sz]ation|\bfactoring\b|cryptanaly\w+|Shor's algorithm"
TITLE = re.compile("(?:%s|%s)" % (PQ, BREAK), re.I)
BODY_PQ = re.compile(PQ, re.I)
DATED = re.compile(r"\b(?:by|target(?:ing|ed)?|complet\w+|deadline|timeline|migrat\w+|transition\w*|phase|roadmap)\b[^.]{0,160}?\b(20(?:2[6-9]|3\d|40))\b", re.I)
_NS = {"a": "http://www.w3.org/2005/Atom", "c": "http://purl.org/rss/1.0/modules/content/"}

def _clean(s):
    s = html.unescape(re.sub(r"(?s)<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()

def parse_feed(res, cfg=None, now=None):
    try:
        root = ET.fromstring(res["feed"])
    except Exception as e:
        raise BadData("feed is not well-formed XML: %s" % type(e).__name__)
    entries = {}
    for it in root.iter("item"):                                             # RSS 2.0
        g = lambda t: (it.findtext(t) or "").strip()
        eid = g("guid") or g("link")
        body = g("description") + " " + (it.findtext("c:encoded", namespaces=_NS) or "")
        if eid:
            entries[eid] = (g("title"), g("link"), g("pubDate"), body)
    for it in root.iter("{%s}entry" % _NS["a"]):                             # Atom
        g = lambda t: (it.findtext("a:" + t, namespaces=_NS) or "").strip()
        link = next((l.get("href") for l in it.findall("a:link", _NS) if l.get("rel", "alternate") == "alternate"), "")
        eid = g("id") or link
        if eid:
            entries[eid] = (g("title"), link, g("published") or g("updated"), g("summary") + " " + g("content"))
    if not entries:
        raise BadData("feed has no entries")
    out = {}
    for eid, (title, link, when, body) in entries.items():
        title, body = _clean(title), _clean(body)
        out[hashlib.sha256(eid.encode()).hexdigest()[:24]] = dict(title=title, link=link, published=when, **match(title, body))
    return {"kind": "feed", "entries": out}

def match(title, body):
    """level 'title': a watch-list term is in the title. level 'body': a post-quantum term plus a dated commitment in the text."""
    terms = sorted({m.group(0).lower() for m in TITLE.finditer(title)})
    if terms:
        return {"level": "title", "terms": terms}
    if BODY_PQ.search(body):
        years = sorted({m.group(1) for m in DATED.finditer(body)})
        if years:
            return {"level": "body", "terms": sorted({m.group(0).lower() for m in BODY_PQ.finditer(body)})[:4] + years}
    return {"level": None, "terms": []}
