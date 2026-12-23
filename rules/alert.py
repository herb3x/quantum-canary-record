"""Alert object, signed hash-chained feed, and the Telegram rendering (spec section 6)."""
import json, hashlib, base64, os, re
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

KEY_LABEL = "KEY REVOKED"      # what subscribers see on a compromised authority (Harvey, 22 Dec 2026; EMERGENCY before)
HEADER = {"emergency": "EMERGENCY", "ahead_of_schedule": "AHEAD OF SCHEDULE", "migration_milestone": "MIGRATION MILESTONE",
          "algorithm_change": "ALGORITHM CHANGE", "new_post": "NEW POST", "correction": "CORRECTION", "follow_up": "FOLLOW-UP"}

def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

def digest(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()

def _join(names, word="and"):
    names = sorted(set(names))
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " " + word + " " + names[-1]

def _a(phrase):
    return ("an " if phrase[:1] in "AEIOaeio" or phrase.startswith(("ML-", "RSA", "SLH-", "HSS")) else "a ") + phrase

def sentence(code, d):
    """One sentence saying what changed. Never why, never price."""
    t, role = d.get("target_label"), d.get("role")
    if code == "E1_compromise_coded_revocation":
        return '%s has revoked its certificate authority "%s" with reason code: %s.' % (d["issuer"], d["ca_name"], d["reason"].replace("_", " "))
    if code == "E2_classical_removed_no_overlap":
        return "%s no longer publishes any %s key for %s. Only %s remains. There was no overlap period." % (t, _join(d["removed_groups"], "or"), role, _join(d["after_names"]))
    if code == "A1_date_moved_earlier":
        s = '%s has moved its published date for "%s" from %s to %s.' % (d["organisation"], d["milestone"], d["old_raw"], d["new_raw"])
        return s + (" The surrounding text also changed." if d.get("unclean") else "")
    if code == "A2_action_before_window":
        return "%s now publishes %s key for %s. Its published date for this was %s." % (t, _a(_join(d["added_pq"])), role, d["planned_raw"])
    if code == "M1_pq_added":
        return "%s now publishes %s key for %s, alongside %s." % (t, _a(_join(d["added_pq"])), role, _join(d["classical_groups"]))
    if code in ("M2_classical_removed", "M2_classical_removed_no_overlap"):
        s = "%s no longer publishes %s key for %s. %s remains." % (t, _a(_join(d["removed_groups"], "or")), role, _join(d["after_names"]))
        return s + (" There was no overlap period." if code.endswith("no_overlap") else "")
    if code == "M3_policy_permits_pq":
        return "%s now permits %s for %s." % (t, _join(d["added_pq"]), role)
    if code == "M4_status_deployed":
        return '%s now lists %s with status "%s".' % (t, d["item"], d["status"])
    if code == "M5_first_date_published":
        return '%s has published a date for "%s": %s.' % (d["organisation"], d["milestone"], d["new_raw"])
    if code == "C1_family_retired":
        rest = _join(d["after_groups"])
        return ("%s no longer publishes any %s key for %s. %s remains. Both are breakable by a quantum computer; this is not a post-quantum change."
                % (t, _join(d["removed_groups"], "or"), role, rest[:1].upper() + rest[1:]))
    if code == "N1_post_matches_watch_list":
        return '%s published a post titled "%s". Watch-list terms in it: %s.' % (d["organisation"], d["title"], ", ".join(d["terms"]))
    if code == "M6_pq_programme_issuer_trusted":            # Alert quality's M6 body (reader-tested 3 Dec); found missing by test 5 Dec
        return ('Chrome\'s list of issuers for its post-quantum web certificates (Merkle Tree Certificates) now places "%s"%s in a group '
                "not marked test-only. %s" % (d.get("name"), ", run by %s," % d["operator"] if d.get("operator") else "",
                                              "Until now it was in a test-only group." if d.get("before") else "It was not on the list before."))
    raise KeyError(code)

_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
_YEAR = __import__("re").compile(r"^20\d\d$")
_MARK = __import__("re").compile(r"-s\d+$")
_CN = __import__("re").compile(r"(?:^|,)\s*CN=([^,]+)")

def _pq(name):
    return name + " (post-quantum)"

def _old(group):
    return group + " (not quantum-safe)"

def _list(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]

def _tagged(names):
    """Names left after a change: post-quantum algorithm names or classical groups, each tagged."""
    return _list([_old(n) if n in ("RSA", "elliptic-curve", "DSA") else _pq(n) for n in names])

def _pos(name):
    return name + ("'" if name.endswith("s") else "'s")

def _pl(noun):
    """Plural of a key noun, keeping any 'under ...' at the end: 'certificate authority key under X' -> '... keys under X'."""
    head, sep, tail = noun.partition(" under ")
    return head + "s" + sep + tail

def _first(line, fallback):
    return line if len(line) < 100 else fallback

def _subject(w, f):
    """(subject, has-verb, key noun) for key sets, certificate sets, DNS keys and root stores."""
    if w["kind"] == "certset":
        return ("%s, which %s," % (w["org"], w["who"].split("which ", 1)[1]) if w.get("who") else w["org"], "now has",
                "certificate authority key under %s" % w["root"])
    return (w["subject"], "now include", w.get("noun", "key"))

def _schedule(f):
    if f.get("schedule") == "matches":
        w = f["words"]
        return " This matches %s published date for this step, %s." % (_pos(w.get("plan_owner", w["org"])), f["planned_raw"])
    if f.get("schedule") == "none":
        return " No published date covered this step."
    return ""

def _body(a):
    """First line and body sentences, from the facts stored in the alert. Never why, never price."""
    f, w, code = a["facts"], a["facts"]["words"], a["rule"]
    org = w["org"]
    if code == "E1_compromise_coded_revocation":
        m = _CN.search(f["ca_name"]); ca = m.group(1).strip() if m else f["ca_name"]
        label = {"ca_compromise": "CA compromise", "key_compromise": "key compromise"}.get(f["reason"], f["reason"].replace("_", " "))
        return ('EMERGENCY: %s revoked its certificate authority %s, reason "compromised"' % (org, ca),
                "%s signed revocation list now marks %s, %s, as revoked. The reason it gives is \"%s\": "
                "the authority's secret key may have been exposed." % (_pos(org), ca, "one of the authorities that issues its website certificates" if w.get("web")
                                                                     else "one of its certificate authorities", label))
    if code == "E2_classical_removed_no_overlap":
        subj, has, noun = _subject(w, f)
        return (_first("EMERGENCY: %s %ss are now post-quantum only; %s removed with no overlap" % (_pos(org), noun.split(" under ")[0], _list(f["removed_groups"])),
                       "EMERGENCY: %s removed all keys that are not quantum-safe, with no overlap" % org),
                "%s now include only %s. Its %s keys (not quantum-safe) were removed in the same change. There was no period when both were published."
                % (subj, _list([_pq(n) for n in f["after_names"]]), _list(f["removed_groups"])))
    if code == "A1_date_moved_earlier":
        old, new = f["old_raw"], f["new_raw"]
        what = "post-quantum target" if w.get("one_milestone") else "post-quantum date"
        ms = (w.get("milestones") or {}).get(f.get("date_id")) or '"%s"' % f["milestone"]
        s = "The %s page this channel tracks now gives %s as its date for %s. Until now the same page gave %s." % (org, new, ms, old)
        if _YEAR.match(old or "") and _YEAR.match(new or "") and 0 < int(old) - int(new) <= 10:
            n = int(old) - int(new)
            s += " That is %s year%s earlier." % (_WORDS[n], "" if n == 1 else "s")
        return (_first("AHEAD OF SCHEDULE: %s moved its %s from %s to %s" % (org, what, old, new),
                       "AHEAD OF SCHEDULE: %s moved a post-quantum date earlier" % org), s)
    if code == "A2_action_before_window":
        subj, has, noun = _subject(w, f)
        return (_first("AHEAD OF SCHEDULE: %s added a post-quantum %s before its %s date" % (org, noun.split(" under ")[0], f["planned_raw"]),
                       "AHEAD OF SCHEDULE: %s added a post-quantum key before its published date" % org),
                "%s %s %s (post-quantum) key. %s published date for this step was %s." % (subj, has, _a(_list(f["added_pq"])), _pos(org), f["planned_raw"]))
    if code == "M1_pq_added":
        subj, has, noun = _subject(w, f)
        return (_first("MIGRATION MILESTONE: %s added a post-quantum %s" % (org, noun.split(" under ")[0]), "MIGRATION MILESTONE: %s added a post-quantum key" % org),
                "%s %s %s (post-quantum) %s. %s %s %s (not quantum-safe) remain.%s"
                % (subj, has, _a(_list(f["added_pq"])), noun, "Under the same root, its" if w.get("root") else "Its",
                   _list(f["classical_groups"]), _pl(noun.split(" under ")[0]), _schedule(f)))
    if code in ("M2_classical_removed", "M2_classical_removed_no_overlap"):
        subj, has, noun = _subject(w, f)
        short = noun.split(" under ")[0]
        no = "no longer has" if has == "now has" else "no longer include"
        pq = [n for n in f["after_names"] if n not in ("RSA", "elliptic-curve", "DSA")]
        kinds = lambda names, tag: "%s %s %s" % (_list(names), _pl(short) if len(names) > 1 else short, tag)
        parts = ([kinds(f["after_groups"], "(not quantum-safe)")] if f["after_groups"] else []) + ([kinds(pq, "(post-quantum)")] if pq else [])
        s = "%s %s %s (not quantum-safe) %s." % (subj, no, _a(_list(f["removed_groups"])), noun)
        if parts:
            s += " %s %s %s." % ("Under the same root, its" if w.get("root") else "Its", " and ".join(parts),
                                 "remain" if len(f["after_groups"]) + len(pq) > 1 else "remains")
        if code.endswith("no_overlap"):
            s += " There was no period when both were published."
        return (_first("MIGRATION MILESTONE: %s removed %s %s" % (org, _a(_list(f["removed_groups"])), short), "MIGRATION MILESTONE: %s removed a key that is not quantum-safe" % org),
                s + _schedule(f))
    if code == "M3_policy_permits_pq":
        names = f["added_pq"]
        return ("MIGRATION MILESTONE: %s now allow post-quantum signatures" % w.get("first", org),
                "%s now permit %s (%spost-quantum). Permitted, not required." % (w["subject"], _list(names), "all " if len(names) > 1 else ""))
    if code == "M4_status_deployed":
        return ('MIGRATION MILESTONE: %s now marked "%s"' % (w.get("first", f["item"]), f["status"]),
                '%s now gives %s the status "%s". The status is a label on the proposal\'s page.' % (w["subject"], w.get("item", f["item"]), f["status"]))
    if code == "M5_first_date_published":
        ms = (w.get("milestones") or {}).get(f.get("date_id"))
        return (_first("MIGRATION MILESTONE: %s published a date for %s: %s" % (org, ms, f["new_raw"]) if ms else
                       'MIGRATION MILESTONE: %s published a date for "%s": %s' % (org, f["milestone"], f["new_raw"]),
                       "MIGRATION MILESTONE: %s published a new post-quantum date: %s" % (org, f["new_raw"])),
                'The %s page this channel tracks now gives %s for "%s". The page gave no date for this before.' % (_pos(w.get("long", org)), f["new_raw"], f["milestone"]))
    if code == "C1_family_retired":
        subj, has, noun = _subject(w, f)
        rem, aft = _list(f["removed_groups"]), _list(f["after_groups"])
        return (_first("ALGORITHM CHANGE, NOT POST-QUANTUM: %s dropped %s from its %ss" % (org, rem, noun.split(" under ")[0]),
                       "ALGORITHM CHANGE, NOT POST-QUANTUM: %s dropped %s" % (org, rem)),
                "%s now use only %s keys. %s was removed. Both are breakable by a large enough quantum computer. "
                "This is not a move to post-quantum cryptography." % (subj, aft, rem[:1].upper() + rem[1:]))
    if code == "N1_post_matches_watch_list":
        title = f["title"]
        head = 'NEW POST FROM %s: "%s"' % (org.upper(), title)
        if len(head) >= 100:
            head = 'NEW POST FROM %s: "%s…"' % (org.upper(), title[:max(10, 96 - len(head) + len(title))].rstrip())
        terms = f["terms"]
        s = "%s published this post on its %s. It uses the term%s %s. This alert reports that the post exists; read it at the source." % (
            org, w.get("place", "blog"), "" if len(terms) == 1 else "s", _list(['"%s"' % x for x in terms]))
        r = f.get("reference")
        if r:
            s += ("\nFor comparison: the %s page this channel tracks gave %s for %s when last checked. "
                  "This alert does not check whether the new post changes that date." % (org, r["value"], r["milestone"]))
        return (head, s)
    if code == "correction":
        return ("CORRECTION: alert %s about %s was wrong" % (a["corrects"], org), "%s said %s. That was wrong: %s" % (a["corrects"], f["said"], f["why"]))
    raise KeyError(code)

MESSAGE_MAX = 4096                                              # Telegram's limit for one message, in UTF-16 units

def clip(text, room=MESSAGE_MAX):
    """The text cut to fit one Telegram message; a longer one would be refused whole, and the owner would hear nothing."""
    units = text.encode("utf-16-le", "replace")
    return text if len(units) <= 2 * room else units[:2 * (room - 3)].decode("utf-16-le", "ignore") + "..."

class Msg(str):
    """A message text whose last word, "Source", is a link (Telegram draws it as a link; the text itself stays plain)."""
    link = None

def _first10(line, fallback):
    """The step 10f line is the whole message, so the old 100-character preview limit is not applied: two approved
    lines (a certificate authority key under its root) are longer. A fallback is used only past 220 characters
    (Telegram allows 4,096); every line the live sources can produce is shorter (tests/test_alert_text.py)."""
    return line if len(line) <= 220 else fallback

def first_line(a):
    """The final first lines for key and certificate alerts (Alert quality, step 10f, approved by Harvey 4 Dec 19:16):
    label and headline, each algorithm family tagged, certificate authority keys named with their root."""
    f, w, code = a["facts"], a["facts"]["words"], a["rule"]
    org = w["org"]
    tag = lambda names: _list([_old(n) for n in names])
    if code == "E1_compromise_coded_revocation":
        m = _CN.search(f["ca_name"]); ca = m.group(1).strip() if m else f["ca_name"]
        label = f.get("label") or "EMERGENCY"                # an entry made before 22 Dec 2026 went out under the old word
        return _first10("%s: %s says the secret key of its certificate authority %s may have been exposed" % (label, org, ca),
                      "%s: %s says the secret key of one of its certificate authorities may have been exposed" % (label, org))
    if code == "E2_classical_removed_no_overlap":
        subj, has, noun = _subject(w, f)
        return _first10("EMERGENCY: %s %s are now post-quantum only; %s removed with no overlap" % (_pos(org), _pl(noun), tag(f["removed_groups"])),
                      "EMERGENCY: %s removed all keys that are not quantum-safe, with no overlap" % org)
    if code == "A1_date_moved_earlier":
        what = "post-quantum target" if w.get("one_milestone") else "post-quantum date"
        return _first10("AHEAD OF SCHEDULE: %s moved its %s from %s to %s" % (org, what, f["old_raw"], f["new_raw"]),
                      "AHEAD OF SCHEDULE: %s moved a post-quantum date earlier" % org)
    if code == "A2_action_before_window":
        subj, has, noun = _subject(w, f)
        return _first10("AHEAD OF SCHEDULE: %s added a post-quantum %s before its %s date" % (org, noun, f["planned_raw"]),
                      "AHEAD OF SCHEDULE: %s added a post-quantum key before its published date" % org)
    if code == "M1_pq_added":
        subj, has, noun = _subject(w, f)
        return _first10("MIGRATION MILESTONE: %s added a post-quantum %s" % (org, noun),
                      "MIGRATION MILESTONE: %s added a post-quantum key" % org)
    if code in ("M2_classical_removed", "M2_classical_removed_no_overlap"):
        subj, has, noun = _subject(w, f)
        gone = f["removed_groups"]
        return _first10("MIGRATION MILESTONE: %s no longer has %s" % (org, ("%s %s" % (_a(tag(gone)), noun)) if len(gone) == 1 else "%s %s" % (tag(gone), _pl(noun))),
                      "MIGRATION MILESTONE: %s no longer has a key that is not quantum-safe" % org)
    if code == "M3_policy_permits_pq":
        return "MIGRATION MILESTONE: %s now allow post-quantum signatures" % w.get("first", org)
    if code == "M4_status_deployed":
        return 'MIGRATION MILESTONE: %s now marked "%s"' % (w.get("first", f["item"]), f["status"])
    if code == "M5_first_date_published":
        ms = (w.get("milestones") or {}).get(f.get("date_id"))
        return _first10("NEW DEADLINE: %s published a date for %s: %s" % (org, ms, f["new_raw"]) if ms else
                      'NEW DEADLINE: %s published a date for "%s": %s' % (org, f["milestone"], f["new_raw"]),
                      "NEW DEADLINE: %s published a new post-quantum date: %s" % (org, f["new_raw"]))
    if code == "C1_family_retired":
        subj, has, noun = _subject(w, f)
        return _first10("ALGORITHM CHANGE, NOT POST-QUANTUM: %s dropped %s from its %s" % (org, tag(f["removed_groups"]), _pl(noun)),
                      "ALGORITHM CHANGE, NOT POST-QUANTUM: %s dropped %s" % (org, tag(f["removed_groups"])))
    if code == "M6_pq_programme_issuer_trusted":            # shadow sources only today (New sources); written so a later switch-on cannot fail
        op = f.get("operator") or (f.get("after") or {}).get("operator")
        return _first10("MIGRATION MILESTONE: Chrome moved %s post-quantum certificate issuer out of test-only" % ((_pos(op)) if op else "a"),
                      "MIGRATION MILESTONE: Chrome moved a post-quantum certificate issuer out of test-only")
    if code == "J_text_judge":                               # a text alert: the line the templates made from the judges' checked fields
        return f["line"]
    if code == "correction":
        return "CORRECTION: alert %s about %s was wrong" % (a["corrects"], re.sub(r"^The ", "the ", org))
    raise KeyError(code)

def render(a, feed_url, evidence_base):
    """The Telegram text for a record entry. Entries made with the step 10f layout (layout "10f") are the first line, then
    the word Source linking to the alert's page in the public record. Every earlier entry renders exactly as it was posted."""
    if a.get("type") in ("reset", "note"):                   # said in the record, never posted (a note: 11 Dec 2026)
        return Msg(a["what_changed"])
    if a.get("layout") == "10f":
        m = Msg("%s\nSource" % first_line(a))
        # Key and certificate alerts: Source is the alert's page in the public record. Text alerts: Source is the page itself.
        m.link = a["source_url"] if a.get("rule") == "J_text_judge" and a.get("source_url") else "%s/%s" % (evidence_base, a["id"])
        return m
    if "facts" not in a:
        return _render_v1(a, feed_url, evidence_base)
    w = a["facts"]["words"]
    first, body = _body(a)
    lines = [first, body]
    if a["type"] != "correction":
        lines.append("Signed by %s, so anyone can check it." % w["signer"] if a.get("evidence_class") == "target-signed"
                     else "Not signed by %s: read from its website." % w["signer"])
    if _MARK.search(a["id"]):
        lines.append("Sent by one of the channel's three servers while it was out of contact with the others, so this alert may be posted twice.")
    if a["type"] != "correction" and a.get("source_url"):
        lines.append("Source: %s" % a["source_url"])
    lines.append("Proof: %s/%s" % (evidence_base, a["id"]))
    lines.append("Public record of every alert (%s): %s" % (a["id"], feed_url))
    return "\n".join(lines)

def _render_v1(a, feed_url, evidence_base):
    lines = ["%s · %s" % (HEADER[a["type"]], a["organisation"]), a["what_changed"]]
    if a["type"] == "correction":
        lines = ["CORRECTION to %s · %s" % (a["corrects"], a["organisation"]), a["what_changed"]]
    if a.get("schedule"):
        lines.append("Schedule: %s" % a["schedule"])
    if a.get("evidence_class") == "tls-attested":
        lines.append("Evidence type: published by the organisation's server; not cryptographically signed by it.")
    if a.get("source_url"):
        lines.append("Source: %s" % a["source_url"])
    lines.append("Evidence: %s/%s" % (evidence_base, a["id"]))
    lines.append("%s · verify: %s" % (a["id"], feed_url))
    return "\n".join(lines)

class Feed:
    """Append-only JSON Lines file. Each entry carries seq, prev_hash and an Ed25519 signature over its canonical body."""
    def __init__(self, path, private_key=None):
        self.path, self.key = path, private_key
        self.signer, self.suffix = None, ""      # set by a clustered server: which server signs, and a mark for alerts posted while cut off
        self.entries = [json.loads(l) for l in open(path, encoding="utf-8")] if os.path.exists(path) else []

    def has(self, dedupe):
        return any(e.get("dedupe") == dedupe for e in self.entries)

    def numbers_from(self, body=None):
        """A record reset at launch keeps counting alert numbers where the archived record stopped, so no number is ever
        used for two different alerts. Its first entry says where (numbers_from)."""
        first = self.entries[0] if self.entries else body
        return int(first.get("numbers_from") or 0) if first and first.get("type") == "reset" else 0

    def append(self, body, year):
        body = dict(body)
        body["seq"] = len(self.entries) + 1
        body["id"] = "QC-%s-%04d%s" % (year, body["seq"] + self.numbers_from(body), self.suffix)
        if self.signer:
            body["signer"] = self.signer
        body["prev_hash"] = digest(self.entries[-1]) if self.entries else "0" * 64
        body["signature"] = base64.b64encode(self.key.sign(canonical(body))).decode()
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for e in self.entries + [body]:
                f.write(canonical(e).decode("utf-8") + "\n")
        os.replace(tmp, self.path)
        self.entries.append(body)
        return body

def verify_feed(path, public_keys):
    """Anyone can run this: checks numbering, the hash chain and every signature.
    public_keys: one raw Ed25519 public key, or {server name: key} when several servers may sign."""
    keys = public_keys if isinstance(public_keys, dict) else {None: public_keys}
    keys = {k: Ed25519PublicKey.from_public_bytes(v) for k, v in keys.items()}
    prev = "0" * 64
    n = 0
    for n, line in enumerate(open(path, encoding="utf-8"), 1):
        e = json.loads(line)
        if e["seq"] != n or e["prev_hash"] != prev:
            return (False, "chain broken at entry %d" % n)
        body = {k: v for k, v in e.items() if k != "signature"}
        pk = keys.get(e.get("signer")) if isinstance(public_keys, dict) else keys[None]
        try:
            pk.verify(base64.b64decode(e["signature"]), canonical(body))
        except Exception:
            return (False, "bad signature at entry %d" % n)
        prev = digest(e)
    return (True, "%d entries verified" % n)
