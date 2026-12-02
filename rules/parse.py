"""Primary parsers: raw bytes -> normalised state. Any doubt raises BadData (an outage, never a change)."""
import json, base64, hashlib, re, html
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from .recog import lookup
from .dates import normalise, strip_dates, token

class BadData(Exception):
    pass

REASON = {"key_compromise": "key_compromise", "ca_compromise": "ca_compromise", "aa_compromise": "aa_compromise"}

def _b64u(s):
    if not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", s):
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

def _cert_entry(c):
    """Identify a certificate's key algorithm by its object identifier, without needing to understand the key itself."""
    oid = c.public_key_algorithm_oid.dotted_string
    name, fam, grp = lookup("x509_oid", oid)
    cid = hashlib.sha256(c.public_bytes(serialization.Encoding.DER)).hexdigest()
    return cid, {"oid": oid, "name": name, "family": fam, "group": grp}

def parse_certset(res, cfg, now):
    """res: {'bundle': PEM bytes, 'crl': DER bytes}. Every certificate and the CRL must verify under the pinned root."""
    try:
        root = x509.load_pem_x509_certificate(cfg["root_pem"].encode())
        certs = x509.load_pem_x509_certificates(res["bundle"])
        crl = x509.load_der_x509_crl(res["crl"])
    except Exception as e:
        raise BadData("unparseable certificate set or CRL: %s" % type(e).__name__)
    if not certs:
        raise BadData("empty certificate bundle")
    if crl.issuer != root.subject or not crl.is_signature_valid(root.public_key()):
        raise BadData("CRL signature does not verify under the pinned root")
    cas = {}
    for c in certs:
        try:
            c.verify_directly_issued_by(root)
        except Exception:
            raise BadData("certificate in bundle is not signed by the pinned root")
        cid, e = _cert_entry(c)
        e.update(subject=c.subject.rfc4514_string(), serial=format(c.serial_number, "x"), not_after=c.not_valid_after_utc.strftime("%Y-%m-%d"))
        cas[cid] = e
    revoked = {}
    for r in crl:
        try:
            reason = r.extensions.get_extension_for_class(x509.CRLReason).value.reason.name
        except x509.ExtensionNotFound:
            reason = None
        revoked[format(r.serial_number, "x")] = reason
    num = crl.extensions.get_extension_for_class(x509.CRLNumber).value.crl_number
    return {"kind": "certset", "cas": cas, "crl_number": num, "revoked": revoked}

def jwk_thumbprint(k):
    kty = k.get("kty")
    fields = {"RSA": ("e", "kty", "n"), "EC": ("crv", "kty", "x", "y"), "OKP": ("crv", "kty", "x"), "AKP": ("alg", "kty", "pub")}.get(kty)
    if fields is None or any(f not in k for f in fields):
        fields = sorted(x for x in k if x not in ("kid", "use", "x5c", "x5t", "x5t#S256", "key_ops", "nbf", "exp", "iat"))
    canon = json.dumps({f: k[f] for f in fields}, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(hashlib.sha256(canon.encode()).digest()).rstrip(b"=").decode()

def parse_jwks(res, cfg=None, now=None):
    try:
        d = json.loads(res["jwks"].decode("utf-8"))
    except Exception:
        raise BadData("key set is not valid JSON")
    keys = d.get("keys") if isinstance(d, dict) else d
    if not isinstance(keys, list) or not keys:
        raise BadData("empty key set")
    out = {}
    for k in keys:
        if not isinstance(k, dict) or "kty" not in k:
            raise BadData("malformed key entry")
        if k.get("alg"):
            name, fam, grp = lookup("jose_alg", k["alg"])
        else:
            name, fam, grp = lookup("jose_kty", k["kty"])
        if k["kty"] == "RSA":
            try:
                bits = int.from_bytes(_b64u(k["n"]), "big").bit_length()
            except Exception:
                raise BadData("RSA key without a readable modulus")
            if bits < 512:
                raise BadData("RSA modulus implausibly small")
        else:
            bits = None
        out[jwk_thumbprint(k)] = {"kty": k["kty"], "alg": k.get("alg"), "crv": k.get("crv"), "bits": bits, "name": name, "family": fam, "group": grp}
    return {"kind": "jwks", "keys": out}

def parse_dnskey(res, cfg, now=None):
    import dns.message, dns.name, dns.rdatatype, dns.dnssec, dns.rdata, dns.rdataclass
    try:
        m = dns.message.from_wire(res["dnskey"])
    except Exception:
        raise BadData("DNS answer is not parseable")
    zone = dns.name.from_text(cfg["zone"])
    ks = sg = None
    for s in m.answer:
        if s.rdtype == dns.rdatatype.DNSKEY:
            ks = s
        if s.rdtype == dns.rdatatype.RRSIG and s.covers == dns.rdatatype.DNSKEY:
            sg = s
    if ks is None or sg is None:
        raise BadData("no DNSKEY set or no signature over it")
    anchors = [k for k in ks for ds in cfg["ds"] if _ds_matches(zone, k, ds)]
    if not anchors:
        raise BadData("no published key matches the pinned DS")
    import dns.rrset
    anchor_set = dns.rrset.from_rdata_list(zone, ks.ttl, anchors)
    try:
        dns.dnssec.validate(ks, sg, {zone: anchor_set}, now=cfg.get("validate_at", now_epoch(now)))
    except Exception as e:
        raise BadData("DNSKEY signature does not validate under the pinned DS: %s" % type(e).__name__)
    out = {}
    inception = max(int(s.inception) for s in sg)
    for k in ks:
        name, fam, grp = lookup("dnssec_alg", int(k.algorithm))
        out[hashlib.sha256(bytes([int(k.algorithm)]) + k.key).hexdigest()] = {"alg": int(k.algorithm), "flags": int(k.flags), "name": name, "family": fam, "group": grp}
    return {"kind": "dnskey", "keys": out, "sig_inception": inception}

def now_epoch(now):
    import calendar, datetime
    if now is None:
        return None
    return calendar.timegm(datetime.datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").timetuple())

def _ds_matches(zone, key, ds):
    import dns.dnssec
    try:
        made = dns.dnssec.make_ds(zone, key, ds["digest_type"])
        return made.digest.hex() == ds["digest"].lower() and made.key_tag == ds["key_tag"]
    except Exception:
        return False

def parse_rootstore(res, cfg=None, now=None):
    try:
        certs = x509.load_pem_x509_certificates(res["certs"])
    except Exception:
        raise BadData("root store is not parseable")
    if not certs:
        raise BadData("empty root store")
    out = {}
    for c in certs:
        cid, e = _cert_entry(c)
        out[cid] = e
    return {"kind": "rootstore", "keys": out}

def _text(b, alt_text=False):
    try:
        t = b.decode("utf-8")
    except Exception:
        raise BadData("document is not UTF-8 text")
    if alt_text:                                           # some pages state their dates only in a picture's description
        t = re.sub(r'''(?is)<img\b[^>]*?\balt="([^"]*)"[^>]*>''', lambda m: " " + m.group(1) + " ", t)
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", t)
    t = html.unescape(re.sub(r"(?s)<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t).strip()

def parse_document(res, cfg, now=None):
    t = _text(res["doc"], cfg.get("alt_text", False))
    if len(t) < cfg.get("min_chars", 40):
        raise BadData("document body too short")
    dates, skeleton = {}, []
    for did, pat in sorted(cfg["anchors"].items()):
        m = re.search(pat, t)
        if not m:
            dates[did] = None
            continue
        iv = normalise(m.group("d"))
        dates[did] = None if iv is None else {"raw": token(m.group("d")), "earliest": iv[0], "latest": iv[1]}
        skeleton.append(did + "|" + strip_dates(m.group(0)))
    if cfg.get("must_contain") and cfg["must_contain"] not in t:
        raise BadData("document no longer contains its identifying phrase")
    return {"kind": "document", "dates": dates, "skeleton": hashlib.sha256("\n".join(skeleton).encode()).hexdigest()}

def parse_policy(res, cfg, now=None):
    t = res["doc"].decode("utf-8", "replace")
    m = re.search(cfg["section_start"] + r"(.*?)" + cfg["section_end"], t, re.S)
    if not m:
        raise BadData("policy section not found")
    body = m.group(1)
    permitted = {}
    for token, (registry, ident) in sorted(cfg["tokens"].items()):
        if re.search(r"(?<![A-Za-z0-9-])" + re.escape(token) + r"(?![A-Za-z0-9])", body):
            name, fam, grp = lookup(registry, ident)
            permitted[token] = {"name": name, "family": fam, "group": grp}
    if not permitted:
        raise BadData("policy section lists no recognised algorithm")
    return {"kind": "policy", "permitted": permitted}

def parse_status(res, cfg, now=None):
    m = re.search(cfg["pattern"], res["doc"].decode("utf-8", "replace"), re.M)
    if not m:
        raise BadData("status field not found")
    return {"kind": "status", "status": m.group("s").strip()}

PARSERS = {"certset": parse_certset, "jwks": parse_jwks, "dnskey": parse_dnskey, "rootstore": parse_rootstore,
           "document": parse_document, "policy": parse_policy, "status": parse_status}
