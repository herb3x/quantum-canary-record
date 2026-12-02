#!/usr/bin/env python3
"""Check the public record yourself. Needs Python 3 and one library:  pip install cryptography
Run from the top folder of this repository:  python3 verify.py
It checks that the record is one unbroken chain (nothing removed, reordered or altered), that every entry is
signed by one of the servers' keys in keys/, and that every raw file in evidence/ matches its own fingerprint."""
import base64, hashlib, json, os, sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

def canonical(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

here = os.path.dirname(os.path.abspath(__file__))
keys = {f[:-4]: Ed25519PublicKey.from_public_bytes(bytes.fromhex(open(os.path.join(here, "keys", f)).read().strip()))
        for f in sorted(os.listdir(os.path.join(here, "keys"))) if f.endswith(".pub")}
def signed_by(name, signature, body):
    """A server keeps its name if it is rebuilt but gets a new key, so try every key published under that name."""
    for k, key in keys.items():
        if k == name or k.startswith(str(name) + "-"):
            try:
                key.verify(signature, body); return True
            except Exception:
                pass
    return False
prev, n, bad = "0" * 64, 0, []
path = os.path.join(here, "record", "feed.jsonl")
for n, line in enumerate(open(path, encoding="utf-8") if os.path.exists(path) else [], 1):
    e = json.loads(line)
    if e["seq"] != n or e["prev_hash"] != prev:
        bad.append("entry %d: the chain is broken here" % n); break
    body = {k: v for k, v in e.items() if k != "signature"}
    if not signed_by(e.get("signer"), base64.b64decode(e["signature"]), canonical(body)):
        bad.append("entry %d (%s): signature does not verify" % (n, e.get("id")))
    prev = hashlib.sha256(canonical(e)).hexdigest()
ev = os.path.join(here, "evidence"); files = sorted(os.listdir(ev)) if os.path.isdir(ev) else []
for f in files:
    if hashlib.sha256(open(os.path.join(ev, f), "rb").read()).hexdigest() != f:
        bad.append("evidence file %s does not match its fingerprint" % f)
print("record: %d entries; signing keys: %s; evidence files: %d" % (n, ", ".join(keys) or "none", len(files)))
print("RESULT: " + ("everything checks out" if not bad else "PROBLEMS FOUND"))
for b in bad:
    print("  " + b)
sys.exit(1 if bad else 0)
