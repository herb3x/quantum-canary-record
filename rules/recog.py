"""Algorithm recogniser and posture model (spec section 2)."""
import json, os
_T = json.load(open(os.path.join(os.path.dirname(__file__), "recogniser.json")))
_GROUP = {"RSA": "RSA", "RSA-PSS": "RSA", "ECDSA": "elliptic-curve", "EdDSA": "elliptic-curve", "Ed25519": "elliptic-curve",
          "Ed448": "elliptic-curve", "DSA": "DSA", "GOST": "elliptic-curve", "SM2": "elliptic-curve"}

def lookup(registry, identifier):
    """Return (name, family, group). Unknown identifiers are never guessed."""
    e = _T.get(registry, {}).get(str(identifier))
    if e is None:
        return (str(identifier), "unknown", "unknown")
    fam = e["family"]
    grp = _GROUP.get(e["name"], e["name"]) if fam == "classical" else ("post-quantum" if fam == "pq" else fam)
    return (e["name"], fam, grp)

def family(registry, identifier):
    return lookup(registry, identifier)[1]

def posture(families):
    f = set(families) - {"not_public_key"}
    if not f:
        return "EMPTY"
    if "unknown" in f:
        return "U"
    c = "classical" in f
    q = bool(f & {"pq", "hybrid"})
    if c and q:
        return "C+PQ"
    return "PQ" if q else "C"
