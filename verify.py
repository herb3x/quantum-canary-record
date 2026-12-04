#!/usr/bin/env python3
"""Check the public record yourself. Needs Python 3 and one library:  pip install cryptography
Run from the top folder of this repository:  python3 verify.py
It checks that the record is one unbroken chain (nothing removed, reordered or altered), that every entry is
signed by one of the servers' keys in keys/, and that every raw file in evidence/ matches its own fingerprint.
If the record was reset at launch, it also checks the archived record in archive/ the same way, and that the
current record's first entry names that archive's exact last entry and size, so nothing else was dropped."""
import base64, hashlib, json, os, sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

def canonical(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

here = os.path.dirname(os.path.abspath(__file__))
keys = {f[:-4]: Ed25519PublicKey.from_public_bytes(bytes.fromhex(open(os.path.join(here, "keys", f)).read().strip()))
        for f in sorted(os.listdir(os.path.join(here, "keys"))) if f.endswith(".pub")} if os.path.isdir(os.path.join(here, "keys")) else {}
def signed_by(name, signature, body):
    """A server keeps its name if it is rebuilt but gets a new key, so try every key published under that name."""
    for k, key in keys.items():
        if k == name or k.startswith(str(name) + "-"):
            try:
                key.verify(signature, body); return True
            except Exception:
                pass
    return False

def chain(path, what, bad):
    """Returns (entries, last fingerprint)."""
    prev, entries = "0" * 64, []
    for n, line in enumerate(open(path, encoding="utf-8") if os.path.exists(path) else [], 1):
        e = json.loads(line)
        if e["seq"] != n or e["prev_hash"] != prev:
            bad.append("%s, entry %d: the chain is broken here" % (what, n)); break
        body = {k: v for k, v in e.items() if k != "signature"}
        if not signed_by(e.get("signer"), base64.b64decode(e["signature"]), canonical(body)):
            bad.append("%s, entry %d (%s): signature does not verify" % (what, n, e.get("id")))
        prev = hashlib.sha256(canonical(e)).hexdigest()
        entries.append(e)
    return entries, prev

bad = []
entries, _ = chain(os.path.join(here, "record", "feed.jsonl"), "record", bad)
archived = []
if entries and entries[0].get("type") == "reset":
    first = entries[0]
    apath = os.path.join(here, *first["archive"].split("/"))
    if not os.path.exists(apath):
        bad.append("record entry 1 names an archive that is not here: %s" % first["archive"])
    else:
        archived, last = chain(apath, first["archive"], bad)
        if last != first["archived_last_hash"] or len(archived) != first["archived_entries"]:
            bad.append("record entry 1 does not match the archive it names (last entry or size differ)")
        if [e["id"] for e in archived] != first.get("archived_ids", [e["id"] for e in archived]):
            bad.append("record entry 1 lists different alert numbers from the archive")
        num = lambda i: int(i.split("-")[2][:4])
        top = max([num(e["id"]) for e in archived] or [0])
        if first.get("numbers_from") != top:
            bad.append("record entry 1 does not carry the alert numbers on from the archive")
        if any(num(e["id"]) <= top for e in entries):
            bad.append("the new record reuses an alert number from the archive")
ev = os.path.join(here, "evidence"); files = sorted(os.listdir(ev)) if os.path.isdir(ev) else []
for f in files:
    if hashlib.sha256(open(os.path.join(ev, f), "rb").read()).hexdigest() != f:
        bad.append("evidence file %s does not match its fingerprint" % f)
print("record: %d entries; signing keys: %s; evidence files: %d" % (len(entries), ", ".join(keys) or "none", len(files)))
if entries and entries[0].get("type") == "reset":
    print("reset at launch (%s): archived record of %d entries checked and linked" % (entries[0]["reset_label"], len(archived)))
print("RESULT: " + ("everything checks out" if not bad else "PROBLEMS FOUND"))
for b in bad:
    print("  " + b)
sys.exit(1 if bad else 0)
