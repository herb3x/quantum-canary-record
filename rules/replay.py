"""Deterministic replay: rebuild every alert from the published evidence alone and compare with the feed.
Usage: python3 -m qc.replay <config.json> <workdir>"""
import json, os, sys, shutil, tempfile, collections
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from .engine import Engine
from .alert import digest

class _Null:
    kill = "/nonexistent"
    def send(self, *a, **k): pass
    def operational(self, *a, **k): pass
    def private(self, *a, **k): pass

def strip(e):
    return {k: v for k, v in e.items() if k not in ("id", "seq", "prev_hash", "signature", "signer", "event")}

def replay(config_path, workdir, rule_digest):
    cfg = json.load(open(config_path))
    ticks = collections.OrderedDict()
    run = 0
    for line in open(os.path.join(workdir, "observations.jsonl")):
        o = json.loads(line)
        key = (o["t"], run)
        if key in ticks and o["vantage"] in ticks[key].get(o["target"], {}):      # a second step within the same second
            run += 1; key = (o["t"], run)
        slot = ticks.setdefault(key, {}).setdefault(o["target"], {})
        if "sha256" in o:
            slot[o["vantage"]] = {"resources": {n: open(os.path.join(workdir, "evidence", h), "rb").read() for n, h in o["sha256"].items()}}
        else:
            slot[o["vantage"]] = {"error": o["outage"]}
    tmp = tempfile.mkdtemp()
    try:
        eng = Engine(cfg, tmp, Ed25519PrivateKey.generate(), _Null(), rule_digest)
        for (t, _), targets in ticks.items():
            eng.step(t, {tid: [v[i] for i in sorted(v)] for tid, v in targets.items()})
        original = [strip(json.loads(l)) for l in open(os.path.join(workdir, "feed.jsonl"))]
        original = [e for e in original if e["type"] not in ("correction", "also_posted_as", "reset", "note") and not e.get("first_posted_as")
                    and e.get("rule") != "J_text_judge"]       # text alerts rest on the judges' answers, kept in the entry itself, not on observations
        rebuilt = [strip(e) for e in eng.feed.entries]
        same = [digest(a) == digest(b) for a, b in zip(original, rebuilt)]
        return len(original), len(rebuilt), sum(same), len(ticks)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def replay_cluster(config_path, workdirs, rule_digest):
    """With several servers taking turns, each server logs what it saw only while it was the one posting. Rebuild every
    alert from those logs, stretch by stretch, each stretch starting from the stored state that server held when it
    began, and compare with the one public record. Returns (alerts in record, alerts rebuilt, matching, stretches)."""
    cfg = json.load(open(config_path)); rebuilt = {}; stretches = 0; key = Ed25519PrivateKey.generate()
    for wd in workdirs:
        p = os.path.join(wd, "observations.jsonl")
        if not os.path.exists(p):
            continue
        ev = lambda h, wd=wd: open(os.path.join(wd, "evidence", h), "rb").read()
        eng, tmp, known, cur, cur_t = None, None, set(), {}, None
        def flush():
            if eng is not None and cur:
                eng.step(cur_t, {tid: [v[i] for i in sorted(v)] for tid, v in cur.items()})
            cur.clear()
        def close():
            flush()
            if eng is not None:
                for e in eng.feed.entries:
                    rebuilt.setdefault(e["dedupe"], set()).add(digest(strip(e)))      # two servers may each have decided the same alert, from different sightings
                shutil.rmtree(tmp, ignore_errors=True)
        for line in open(p):
            o = json.loads(line)
            if "tenure" in o:
                close(); stretches += 1
                tmp = tempfile.mkdtemp()
                with open(os.path.join(tmp, "state.json"), "wb") as f:
                    f.write(ev(o["state_sha256"]))
                known = set(json.loads(ev(o["known_sha256"])))
                eng = Engine(cfg, tmp, key, _Null(), rule_digest)
                eng.feed.has = (lambda d, has=eng.feed.has, known=known: d in known or has(d))
                continue
            if "merged" in o:
                flush(); known.update(o["merged"]); continue
            if eng is None:
                continue
            if cur and (o["t"] != cur_t or o["vantage"] in cur.get(o["target"], {})):
                flush()
            cur_t = o["t"]
            cur.setdefault(o["target"], {})[o["vantage"]] = {"resources": {n: ev(h) for n, h in o["sha256"].items()}} if "sha256" in o else {"error": o["outage"]}
        close()
    record = []
    for wd in workdirs:
        p = os.path.join(wd, "feed.jsonl")
        if os.path.exists(p):
            record = [json.loads(l) for l in open(p)]; break
    extra = ("first_posted_as", "first_signed_by")
    alerts = [e for e in record if e["type"] not in ("correction", "also_posted_as", "reset", "note") and e.get("rule") != "J_text_judge"]
    ok = sum(1 for e in alerts if e["dedupe"] in rebuilt and digest({k: v for k, v in strip(e).items() if k not in extra}) in rebuilt[e["dedupe"]])
    return len(alerts), len(rebuilt), ok, stretches
