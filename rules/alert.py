"""Alert object, signed hash-chained feed, and the Telegram rendering (spec section 6)."""
import json, hashlib, base64, os
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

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
    raise KeyError(code)

def render(a, feed_url, evidence_base):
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

    def append(self, body, year):
        body = dict(body)
        body["seq"] = len(self.entries) + 1
        body["id"] = "QC-%s-%04d%s" % (year, body["seq"], self.suffix)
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
