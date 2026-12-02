"""Turns each real source's own layout into the plain inputs the parsers expect.
Pure functions of the latest raw bodies: needs(target, bodies) says which addresses must be watched,
assemble(target, bodies) builds the parser inputs or returns {'error': ...} (an outage, never a change)."""
import re, io, json, zipfile, subprocess, base64
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs7

SLOW = "slow"     # files that do not change at a given address (individual certificates)
FAST = "fast"     # small signed lists, key lists, DNS
FEED = "feed"
PAGE = "page"     # large pages

def dns_url(resolver, name, rdtype="DNSKEY"):
    """DNS-over-HTTPS GET address for a query with DNSSEC records requested and resolver-side checking disabled."""
    import dns.message, dns.flags
    q = dns.message.make_query(name, rdtype, want_dnssec=True)
    q.flags |= dns.flags.CD
    q.id = 0
    return resolver + "?dns=" + base64.urlsafe_b64encode(q.to_wire()).rstrip(b"=").decode()

def _index_links(c, body):
    found = sorted(set(m.decode("ascii", "replace") for m in re.findall(c["link_re"].encode(), body)))
    return [c.get("link_base", "") + u for u in found]

def needs(target, bodies):
    """[(address, pace class)] for a target, given what has been fetched so far. Grows when an index names new files."""
    c = target["collect"]
    if c["type"] == "direct":
        return [(u, c.get("pace", FAST)) for u in sorted(c["resources"].values())] + [(u, PAGE) for u in sorted(c.get("extra", {}).values())]
    out = [(u, FAST) for u in c["crl"]]
    if c["type"] == "certs_index":
        out.append((c["index"], c.get("pace", PAGE)))
        if c["index"] in bodies:
            out += [(u, SLOW) for u in _index_links(c, bodies[c["index"]])]
    else:
        out.append((c["url"], c.get("pace", PAGE)))
    return out

def _p7_certs(raw):
    """(certificates, issuer lines of any certificate the library cannot read) from a PKCS#7 file.
    The DoD file is BER-encoded, which the library refuses; OpenSSL reads it. One certificate in it (DoD Root CA 4,
    not watched) is itself unreadable by the library, so unreadable entries are reported, not fatal."""
    try:
        return pkcs7.load_der_pkcs7_certificates(raw), []
    except Exception:
        pass
    r = subprocess.run(["openssl", "pkcs7", "-inform", "DER", "-print_certs"], input=raw, capture_output=True, timeout=30)
    if r.returncode != 0:
        raise ValueError("PKCS#7 file not readable")
    good, bad = [], []
    blocks = re.findall(rb"issuer=(.*?)\n(-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----)", r.stdout, re.S)
    if not blocks or len(blocks) != r.stdout.count(b"-----BEGIN CERTIFICATE-----"):
        raise ValueError("PKCS#7 listing not understood")
    for issuer, pem in blocks:
        try:
            good.append(x509.load_pem_x509_certificate(pem))
        except Exception:
            bad.append(issuer.decode("utf-8", "replace"))
    return good, bad

def _best_crl(root, raws):
    """Among mirror copies, the validly signed list with the highest number. If none verifies, hand back the first
    so the parser reports the failure with the bytes kept as evidence."""
    best = None
    for raw in raws:
        try:
            crl = x509.load_der_x509_crl(raw)
            if crl.issuer == root.subject and crl.is_signature_valid(root.public_key()):
                n = crl.extensions.get_extension_for_class(x509.CRLNumber).value.crl_number
                if best is None or n > best[0]:
                    best = (n, raw)
        except Exception:
            continue
    return best[1] if best else raws[0]

def assemble(target, bodies):
    c = target["collect"]
    try:
        if c["type"] == "direct":
            missing = [u for u in list(c["resources"].values()) + list(c.get("extra", {}).values()) if u not in bodies]
            if missing:
                return {"error": "waiting for files"}
            res = {name: bodies[u] for name, u in c["resources"].items()}
            if "expect_jwks_uri" in c:
                try:
                    uri = json.loads(bodies[c["extra"]["discovery"]].decode("utf-8")).get("jwks_uri")
                except Exception:
                    return {"error": "discovery document not readable"}
                if uri != c["expect_jwks_uri"]:
                    return {"error": "discovery document points to a different key list"}
                res["discovery"] = bodies[c["extra"]["discovery"]]
            return {"resources": res}
        root = x509.load_pem_x509_certificate(target["parser"]["root_pem"].encode())
        crls = [bodies[u] for u in c["crl"] if u in bodies]
        if not crls:
            return {"error": "no revocation list fetched"}
        if c["type"] == "certs_index":
            if c["index"] not in bodies:
                return {"error": "index not fetched"}
            links = _index_links(c, bodies[c["index"]])
            if len(links) < c.get("min_links", 1):
                return {"error": "index lists too few certificates"}
            missing = [u for u in links if u not in bodies]
            if missing:
                return {"error": "waiting for certificate files"}
            certs = []
            for u in links:
                b = bodies[u]
                certs.append(x509.load_pem_x509_certificate(b) if b.lstrip().startswith(b"-----BEGIN") else x509.load_der_x509_certificate(b))
        else:
            if c["url"] not in bodies:
                return {"error": "certificate file not fetched"}
            raw = bodies[c["url"]]
            if c["type"] == "zip_pkcs7":
                z = zipfile.ZipFile(io.BytesIO(raw))
                names = [n for n in z.namelist() if re.search(c["member_re"], n)]
                if len(names) != 1:
                    return {"error": "expected exactly one matching file in the archive, found %d" % len(names)}
                raw = z.read(names[0])
            certs, unreadable = _p7_certs(raw)
            cn = root.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)[0].value
            if any(cn in line for line in unreadable):
                return {"error": "a certificate naming the pinned root as issuer is unreadable"}
        mine = [x for x in certs if x.issuer == root.subject and x.subject != root.subject]
        if not mine:
            return {"error": "no certificate issued by the pinned root"}
        bundle = b"".join(x.public_bytes(serialization.Encoding.PEM) for x in sorted(mine, key=lambda x: x.public_bytes(serialization.Encoding.DER)))
        return {"resources": {"bundle": bundle, "crl": _best_crl(root, crls)}}
    except Exception as e:
        return {"error": "collect failed: %s" % type(e).__name__}
