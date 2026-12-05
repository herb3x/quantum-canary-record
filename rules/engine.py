"""Pipeline core: per-vantage raw data -> validated state -> confirmation -> diff -> classify -> signed alert.
Deterministic: output depends only on (configuration, stored state, inputs, the 'now' passed in)."""
import json, os, hashlib, collections
from .parse import PARSERS, BadData
from .feeds import parse_feed
from .newsrc import PARSERS as NEW_PARSERS
PARSERS["feed"] = parse_feed
PARSERS.update(NEW_PARSERS)
from .rules import classify, PUBLIC, PRIORITY
from .dates import normalise
from .alert import Feed, digest, canonical, sentence, render
from . import words

# Confirmation settings (rule table v1.2). Overridable in the configuration under "confirm".
DEFAULT_CONFIRM = {"vantages": 3, "signed_quorum": 1, "unsigned_quorum": 2}

def _freshness(state):
    """Orders two validly signed states of the same target. A signed object is only accepted if it is not older
    than the one already held: this is what makes posting on a single sighting safe against replays."""
    if state["kind"] == "certset":
        return state["crl_number"]
    if state["kind"] == "dnskey":
        return state.get("sig_inception", 0)
    return 0

def _would_say(t, code, detail):
    """The sentence an alert would have carried, for the private log. Never raises."""
    try:
        return sentence(code, dict(detail, organisation=t["organisation"], target_label=t["label"], role=t.get("role")))
    except Exception:
        return None

class Engine:
    def __init__(self, cfg, workdir, signing_key, sink, rule_digest):
        self.cfg, self.dir, self.sink, self.rule_digest = cfg, workdir, sink, rule_digest
        os.makedirs(os.path.join(workdir, "evidence"), exist_ok=True)
        self.state_path = os.path.join(workdir, "state.json")
        self.state = json.load(open(self.state_path)) if os.path.exists(self.state_path) else {}
        self.feed = Feed(os.path.join(workdir, "feed.jsonl"), signing_key)
        self.read_ok = {}        # target id -> did the latest round give at least one readable copy (not saved; used for the NEW POST reference line)

    def _log(self, name, rec):
        with open(os.path.join(self.dir, name), "a", encoding="utf-8") as f:
            f.write(canonical(rec).decode() + "\n")

    def _save(self):
        tmp = self.state_path + ".tmp"
        json.dump(self.state, open(tmp, "w"), sort_keys=True)
        os.replace(tmp, self.state_path)

    def _store(self, raw):
        h = hashlib.sha256(raw).hexdigest()
        p = os.path.join(self.dir, "evidence", h)
        if not os.path.exists(p):
            with open(p + ".tmp", "wb") as f:                # written whole or not at all: a half-written file must never be published
                f.write(raw)
            os.replace(p + ".tmp", p)
        return h

    def step(self, now, fetched):
        """now: 'YYYY-MM-DDTHH:MM:SSZ'. fetched: {target_id: [ {'resources': {name: bytes}} | {'error': str}, ... ]}"""
        if os.path.exists(self.sink.kill):
            return []          # kill switch: observe nothing, change nothing, publish nothing
        out = []
        for t in self.cfg["targets"]:
            if t["id"] in fetched:
                out += self._target(t, now, fetched[t["id"]])
        self._save()
        return out

    def _target(self, t, now, obs):
        states, ev = [], []
        for i, o in enumerate(obs):
            if "error" in o:
                states.append(None); self._log("observations.jsonl", {"t": now, "target": t["id"], "vantage": i, "outage": o["error"]}); continue
            hashes = {n: self._store(b) for n, b in sorted(o["resources"].items())}
            try:
                if any(len(b) == 0 for b in o["resources"].values()):
                    raise BadData("empty body")
                s = PARSERS[t["kind"]](o["resources"], t.get("parser", {}), now)
                states.append(s); ev.append({"vantage": i, "sha256": hashes})
                self._log("observations.jsonl", {"t": now, "target": t["id"], "vantage": i, "sha256": hashes, "state": digest(s)})
            except Exception as e:                           # any failure to read is an outage, never a change and never a crash
                states.append(None)
                self._log("observations.jsonl", {"t": now, "target": t["id"], "vantage": i, "sha256": hashes, "outage": str(e) or type(e).__name__})
        self.read_ok[t["id"]] = any(x is not None for x in states)
        st = self.state.setdefault(t["id"], {"confirmed": None})
        if t.get("baseline_tag") != st.get("tag"):          # the target now reads a new address: its next reading is a first reading
            if st["confirmed"] is not None and (t.get("baseline_tag") is not None or "tag" in st):
                st["confirmed"] = None
                self._log("grey.jsonl", {"t": now, "target": t["id"], "code": "baseline_reset_new_address", "tag": t.get("baseline_tag")})
            st["tag"] = t.get("baseline_tag")
        agreed = self._confirm(t, st, states)
        if agreed is None:
            return []
        if st["confirmed"] is None:
            st["confirmed"] = agreed
            self._log("grey.jsonl", {"t": now, "target": t["id"], "code": "baseline_recorded"})
            return []
        if t["evidence_class"] == "target-signed" and _freshness(agreed) < _freshness(st["confirmed"]):
            self._log("grey.jsonl", {"t": now, "target": t["id"], "code": "stale_or_replayed_signed_object_ignored"})
            return []
        old, new = st["confirmed"], agreed
        if t["kind"] == "certset":
            merged = dict(old["cas"]); merged.update(new["cas"]); new = dict(new, cas=merged)
        if t["kind"] in ("feed", "linklist"):        # posts that scroll off the feed stay known
            merged = dict(new["entries"]); merged.update(old["entries"]); new = dict(new, entries=merged)
        if digest(old) == digest(new):
            return []
        found = self._diff(t, old, new, now)
        st["confirmed"] = new
        emitted, public = [], []
        # Tracked dates: the earliest value each has ever shown (5 Dec 2026, outside review). A date that vanishes when a
        # sentence is reworded and comes back unchanged is not new; one that goes later and comes back is not "earlier".
        best = st.setdefault("dates_best", {}) if t["kind"] == "document" else {}
        if t["kind"] == "document":
            for did, v in (old.get("dates") or {}).items():
                if v and (did not in best or v["latest"] < best[did]["latest"]):
                    best[did] = {"earliest": v["earliest"], "latest": v["latest"]}
        for o, detail in found:
            tier, code = classify(o)
            did = detail.get("date_id") if o.get("kind") == "timetable" else None
            if did and o.get("new"):
                b = best.get(did)
                if b and o.get("old") is None and o["new"]["latest"] >= b["latest"]:
                    tier, code = "grey", "date_reappeared_not_earlier"
                elif b and tier == "ahead_of_schedule" and o["new"]["latest"] >= b["latest"]:
                    tier, code = "grey", "date_back_to_an_earlier_value"
                if not b or o["new"]["latest"] < b["latest"]:
                    best[did] = dict(o["new"])
                k = (t.get("known_dates") or {}).get(did)
                kp = normalise(k) if isinstance(k, str) else None
                reached = st.setdefault("known_reached", {})
                if kp and not reached.get(did) and tier in PUBLIC and o["new"]["latest"] >= kp[0]:
                    # Announced elsewhere but never posted (Harvey, 5 Dec 04:00): the page catching up is logged, not posted.
                    # A date that ends before the announced one starts still posts. Once the page has caught up, later
                    # moves are judged as usual against what the page has shown (outside review, 5 Dec).
                    tier, code = "grey", "date_already_announced_not_posted"
                    reached[did] = True
            private_date = o.get("kind") == "timetable" and detail.get("date_id") in t.get("private_milestones", ())
            if tier in PUBLIC and (t.get("shadow") or private_date):
                # Private-log target, or a tracked date Harvey's rulings exclude (5 Dec 2026): log, never post.
                # Private-log target: record what the rules would have posted, and post nothing. (New sources, 2 Dec 2026)
                self._log("grey.jsonl", {"t": now, "target": t["id"], "shadow": True, "private_date": private_date or None, "tier": tier, "code": code,
                                         "would_say": _would_say(t, code, detail), "detail": detail})
                continue
            (public if tier in PUBLIC else emitted).append((tier, code, o, detail))
        public.sort(key=lambda x: PRIORITY[x[0]])
        for i, (tier, code, o, detail) in enumerate(public):
            if i > 0 and t["kind"] not in ("feed", "linklist", "signerset"):      # each issuer in a signer list is its own alert
                self._log("grey.jsonl", {"t": now, "target": t["id"], "code": code, "suppressed_by": public[0][1]}); continue
            out = self._publish(t, tier, code, o, detail, now, ev, old, new)
            if out:
                emitted.append(out)
        for x in emitted:
            if isinstance(x, tuple):
                rec = {"t": now, "target": t["id"], "tier": x[0], "code": x[1]}
                if t.get("shadow"):
                    rec["detail"] = x[3]                     # new sources keep what changed in the private log
                self._log("grey.jsonl", rec)
                if x[1] == "recogniser_gap":
                    self.sink.operational("%s: unrecognised algorithm identifier at %s; recogniser needs a new version" % (now, t["id"]))
        return [x for x in emitted if isinstance(x, dict)]

    def _confirm(self, t, st, states):
        """Signed data: one valid sighting is enough, provided it is not older than what is held.
        Unsigned data: the same new state must be seen by `unsigned_quorum` vantages in the same round
        (the coordinator triggers that round the instant any one vantage reports a change)."""
        c = dict(DEFAULT_CONFIRM, **self.cfg.get("confirm", {}))
        valid = [s for s in states if s is not None]
        if not valid:
            return None
        counts = collections.Counter(digest(s) for s in valid)
        by = {digest(s): s for s in valid}
        cur = digest(st["confirmed"]) if st["confirmed"] is not None else None
        signed = t["evidence_class"] == "target-signed"
        need = c["signed_quorum"] if signed else c["unsigned_quorum"]
        fresh = [h for h, n in counts.items() if n >= need and h != cur]
        if signed and st["confirmed"] is not None:
            fresh = [h for h in fresh if _freshness(by[h]) >= _freshness(st["confirmed"])]
        if fresh:
            return by[max(fresh, key=lambda h: (_freshness(by[h]), counts[h], h))]
        return by[cur] if cur in counts and counts[cur] >= need else None

    # ---- diff: stored state vs newly confirmed state -> observations for the classifier
    def _active(self, s, now):
        return {k: v for k, v in s["cas"].items() if v["serial"] not in s["revoked"] and v["not_after"] >= now[:10]}

    def _diff(self, t, old, new, now):
        base = {"self_operated": t["self_operated"], "evidence_class": t["evidence_class"], "date": now[:10], "commitment": t.get("commitment")}
        res = []
        if t["kind"] in ("certset", "jwks", "dnskey", "rootstore", "keyfile"):
            a = self._active(old, now) if t["kind"] == "certset" else old["keys"]
            b = self._active(new, now) if t["kind"] == "certset" else new["keys"]
            if t["kind"] == "certset":
                known = {v["serial"]: v for v in new["cas"].values()}
                for serial, reason in sorted(new["revoked"].items()):
                    if serial in old["revoked"]:
                        continue
                    ca = known.get(serial)
                    res.append(({"kind": "revocation", "signature_valid": True, "subject_is_watched_ca": ca is not None, "reason": reason},
                                {"issuer": t["issuer_label"], "ca_name": (ca or {}).get("subject", serial), "reason": reason or "none given"}))
            if set(a) != set(b):
                fam = lambda s: sorted({v["family"] for v in s.values()})
                grp = lambda s: sorted({v["group"] for v in s.values() if v["family"] == "classical"})
                pqn = lambda s: sorted({v["name"] for v in s.values() if v["family"] in ("pq", "hybrid")})
                o = dict(base, kind="posture", before=fam(a), after=fam(b), groups_before=grp(a), groups_after=grp(b))
                d = {"added_pq": sorted(set(pqn(b)) - set(pqn(a))) or pqn(b), "classical_groups": grp(b) or grp(a),
                     "removed_groups": sorted(set(grp(a)) - set(grp(b))), "after_names": pqn(b) or grp(b), "after_groups": grp(b),
                     "planned_raw": (t.get("commitment") or {}).get("raw")}
                res.append((o, d))
        elif t["kind"] == "document":
            clean = old["skeleton"] == new["skeleton"]
            changed = False
            for did in sorted(set(old["dates"]) | set(new["dates"])):
                a, b = old["dates"].get(did), new["dates"].get(did)
                if a == b:
                    continue
                changed = True
                iv = lambda x: None if x is None else {"earliest": x["earliest"], "latest": x["latest"]}
                res.append(({"kind": "timetable", "old": iv(a), "new": iv(b), "clean": clean, "text_changed": not clean},
                            {"milestone": t["milestones"][did], "old_raw": (a or {}).get("raw"), "new_raw": (b or {}).get("raw"), "unclean": not clean, "date_id": did}))
            if not changed:
                res.append(({"kind": "timetable", "old": {"earliest": "0", "latest": "0"}, "new": {"earliest": "0", "latest": "0"}, "text_changed": True}, {}))
        elif t["kind"] == "policy":
            fam = lambda s: sorted({v["family"] for v in s["permitted"].values()})
            pq = lambda s: {v["name"] for v in s["permitted"].values() if v["family"] in ("pq", "hybrid")}
            res.append((dict(base, kind="policy", before=fam(old), after=fam(new)), {"added_pq": sorted(pq(new) - pq(old))}))
        elif t["kind"] == "ccadb":
            for store in t["parser"].get("stores", ["Apple", "Google Chrome", "Microsoft", "Mozilla"]):
                inc = lambda s: {h: v for h, v in s["roots"].items() if v["stores"].get(store) == "Included"}
                a, b = inc(old), inc(new)
                if set(a) != set(b):
                    fam = lambda s: sorted({v["family"] for v in s.values()})
                    grp = lambda s: sorted({v["group"] for v in s.values() if v["family"] == "classical"})
                    pqn = lambda s: sorted({v["name"] for v in s.values() if v["family"] in ("pq", "hybrid")})
                    o = dict(base, kind="posture", before=fam(a), after=fam(b), groups_before=grp(a), groups_after=grp(b), evidence_class="tls-attested")
                    res.append((o, {"store": store, "added_pq": sorted(set(pqn(b)) - set(pqn(a))) or pqn(b), "classical_groups": grp(b) or grp(a),
                                    "removed_groups": sorted(set(grp(a)) - set(grp(b))), "after_names": pqn(b) or grp(b), "after_groups": grp(b),
                                    "added": sorted(set(b) - set(a))[:20], "removed": sorted(set(a) - set(b))[:20], "planned_raw": None}))
            seen = lambda s: {h for h, v in s["roots"].items() if v["family"] != "classical"}
            for h in sorted(seen(new) - seen(old)):                  # a non-classical root listed anywhere, whatever its status
                v = new["roots"][h]
                res.append(({"kind": "registry_change", "what": "non_classical_root_listed"}, {"sha256": h, "owner": v["owner"], "name": v["name"], "stores": v["stores"]}))
        elif t["kind"] == "signerset":
            for bid in sorted(set(old["signers"]) | set(new["signers"])):
                a, b = old["signers"].get(bid), new["signers"].get(bid)
                if a == b:
                    continue
                res.append(({"kind": "trust_program", "before": a, "after": b},
                             {"base_id": bid, "name": (b or a)["name"], "operator": (b or a)["operator"], "before": a, "after": b}))
            if old.get("version") != new.get("version"):
                res.append(({"kind": "registry_change", "what": "version"}, {"before": old.get("version"), "after": new.get("version")}))
        elif t["kind"] == "crsproto":
            for what in ("version", "top_level"):
                if old[what] != new[what]:
                    res.append(({"kind": "registry_change", "what": what}, {"before": old[what], "after": new[what]}))
            mtc = lambda s: {h: v for h, v in s["anchors"].items() if v["list"] == "mtc_anchors"}
            for h in sorted(set(mtc(new)) - set(mtc(old))):
                res.append(({"kind": "registry_change", "what": "mtc_anchor_added"}, {"log": h, "tls_trust_anchor": new["anchors"][h].get("tls_trust_anchor")}))
            if old["anchors"] != new["anchors"]:
                res.append(({"kind": "registry_change", "what": "anchors"},
                            {"added": sorted(set(new["anchors"]) - set(old["anchors"])), "removed": sorted(set(old["anchors"]) - set(new["anchors"])),
                             "changed": sorted(h for h in set(old["anchors"]) & set(new["anchors"]) if old["anchors"][h] != new["anchors"][h])}))
        elif t["kind"] == "bipindex":
            for n in sorted(set(old["bips"]) | set(new["bips"]), key=int):
                a, b = old["bips"].get(n), new["bips"].get(n)
                if a == b:
                    continue
                if a is None:
                    res.append(({"kind": "new_document"}, {"item": "BIP-" + n, "title": b["title"], "status": b["status"]}))
                elif b is None:
                    res.append(({"kind": "registry_change", "what": "bip_removed"}, {"item": "BIP-" + n, "title": a["title"]}))
                elif a["status"] != b["status"]:
                    res.append(({"kind": "status", "before": a["status"], "after": b["status"]}, {"item": "BIP-" + n, "status": b["status"], "title": b["title"]}))
                else:
                    res.append(({"kind": "registry_change", "what": "bip_entry"}, {"item": "BIP-" + n, "before": a, "after": b}))
        elif t["kind"] in ("feed", "linklist"):
            for eid in sorted(set(new["entries"]) - set(old["entries"])):
                x = new["entries"][eid]
                res.append(({"kind": "feed_post", "level": x["level"], "publish": t.get("publish", False)},
                            {"title": x["title"], "terms": x["terms"], "link": x["link"], "date_id": eid}))
        elif t["kind"] == "status":
            res.append(({"kind": "status", "before": old["status"], "after": new["status"]}, {"item": t["item"], "status": new["status"]}))
        return res

    def _publish(self, t, tier, code, o, detail, now, ev, old, new):
        assert not t.get("shadow"), "a shadow target must never reach the publisher"
        # An alert is identified by what changed, not by the exact before/after states: a source whose servers disagree
        # (seen live: Microsoft's key list flips between copies mid-rotation) must not post the same change twice.
        what = {k: v for k, v in o.items() if k not in ("date", "commitment")}
        dedupe = digest({"target": t["id"], "code": code, "what": what, "detail": detail})
        if code == "M6_pq_programme_issuer_trusted":        # Chrome's two copies of one signer list: one alert per issuer and realm
            dedupe = digest({"code": code, "issuer": detail.get("base_id"), "realm": (detail.get("after") or {}).get("realm")})
        if self.feed.has(dedupe):
            return None
        d = dict(detail, organisation=t["organisation"], target_label=t["label"], role=t.get("role"))
        c = t.get("commitment")
        if o["kind"] in ("timetable", "feed_post"):
            schedule = None
        elif code == "A2_action_before_window":
            schedule = "ahead of the published date %s" % c["raw"]
        elif c and c.get("earliest") and o.get("date", "") >= c["earliest"]:
            schedule = "matches the published date %s" % c["raw"]
        else:
            schedule = "no published schedule covers this change"
        facts = dict(detail, words=words.for_target(t))
        if code == "A2_action_before_window":
            facts["schedule"] = "ahead"
        elif schedule and schedule.startswith("matches"):
            facts["schedule"], facts["planned_raw"] = "matches", c["raw"]
        elif schedule:
            facts["schedule"] = "none"
        if code == "N1_post_matches_watch_list":
            facts["reference"] = self._reference(t["organisation"])
        body = {"type": tier, "code": code.split("_")[0], "rule": code, "organisation": t["organisation"], "target_id": t["id"], "role": t.get("role"),
                "before": digest(old), "after": digest(new), "schedule": schedule, "what_changed": sentence(code, d), "facts": facts,
                "evidence": ev, "evidence_class": t["evidence_class"], "source_url": detail.get("link") or t["source_url"],
                "rule_version": self.cfg["rule_version"], "rule_digest": self.rule_digest,
                "confirmed_utc": now, "published_utc": now, "corrects": None, "dedupe": dedupe}
        if code != "N1_post_matches_watch_list":           # retired (step 10f); kept only so an old entry still renders as posted
            body["layout"] = "10f"
        a = self.feed.append(body, now[:4])
        self.sink.send(a, render(a, self.cfg["feed_url"], self.cfg["evidence_base"]))
        return a

    def _reference(self, org):
        """NEW POST reference line: the value last read from the organisation's tracked plan page, or None
        (organisation not one of the three, last read of the page failed, or no value read)."""
        if org not in words.REFERENCE:
            return None
        tid, did, wording = words.REFERENCE[org]
        st = (self.state.get(tid) or {}).get("confirmed") or {}
        v = (st.get("dates") or {}).get(did)
        if not v or not v.get("raw") or not self.read_ok.get(tid, True):
            return None
        return {"value": v["raw"], "milestone": wording, "date_id": did}

    JUDGE_TIERS = {"AHEAD OF SCHEDULE": "ahead_of_schedule", "NEW DEADLINE": "new_deadline", "MIGRATION MILESTONE": "migration_milestone",
                   "CALL TO MOVE TO POST-QUANTUM NOW": "call_to_migrate_now"}

    def publish_judge(self, e, now):
        """A text alert the model judge decided (both judges agree, every check passed, the templates gave a line). It goes
        into the signed record like any other alert, with the page text it rests on as evidence, and to the channel.
        Called only by the posting thread, only when public posting is on and the stop switch is off."""
        if os.path.exists(self.sink.kill):
            return None
        dedupe = digest({"judge_line": e["line"]})
        if self.feed.has(dedupe) or any((x.get("facts") or {}).get("page_key") == e.get("page_key") for x in self.feed.entries
                                        if x.get("rule") == "J_text_judge" and e.get("page_key")):
            return None                                        # the same line, or the same page (two servers, worded differently)
        h = self._store(e["text"].encode("utf-8"))
        body = {"type": self.JUDGE_TIERS[e["label"]], "code": "J", "rule": "J_text_judge", "organisation": e["publisher"], "target_id": e.get("target"),
                "role": None, "before": None, "after": None, "schedule": None, "what_changed": e["line"],
                "facts": {"words": {"org": e["publisher"]}, "line": e["line"], "label": e["label"], "headline": e["headline"], "page_key": e.get("page_key"),
                          "page_title": e.get("title"), "page_url": e.get("url"),
                          "judge": {"models": e["models"], "instructions": e["prompt"], "score_table": e["score_table"], "score": e.get("score"),
                                    "A": e["a"], "B": e["b"], "both": e["a_type"]}},
                "evidence": [{"sha256": {"page_text": h}}], "evidence_class": "text-judged", "source_url": e.get("url"),
                "rule_version": self.cfg["rule_version"], "rule_digest": self.rule_digest,
                "confirmed_utc": now, "published_utc": now, "corrects": None, "dedupe": dedupe, "layout": "10f"}
        a = self.feed.append(body, now[:4])
        self.sink.send(a, render(a, self.cfg["feed_url"], self.cfg["evidence_base"]))
        return a

    def correct(self, alert_id, what_was_wrong, now, said=None):
        """said: what the wrong alert said, as one clause ('Microsoft published a post titled "..."'); defaults to its first line.
        The same correction is never made twice (servers that take over later find it in the record)."""
        if self.feed.has(digest({"corrects": alert_id, "why": what_was_wrong})):
            return None
        orig = next(e for e in self.feed.entries if e["id"] == alert_id)
        if said is None and orig.get("rule") == "N1_post_matches_watch_list":
            said = '%s published a post titled "%s"' % (orig["organisation"], (orig.get("facts") or {}).get("title", ""))
        elif said is None:
            said = render(orig, "", "").split("\n", 1)[0].split(": ", 1)[-1]
        body = {"type": "correction", "code": "X", "rule": "correction", "organisation": orig["organisation"], "target_id": orig["target_id"], "role": orig.get("role"),
                "what_changed": '%s stated: "%s" That was wrong: %s' % (alert_id, orig["what_changed"], what_was_wrong),
                "schedule": None, "evidence": [], "evidence_class": orig["evidence_class"], "source_url": orig["source_url"],
                "rule_version": self.cfg["rule_version"], "rule_digest": self.rule_digest, "confirmed_utc": now, "published_utc": now,
                "corrects": alert_id, "dedupe": digest({"corrects": alert_id, "why": what_was_wrong}),
                "facts": {"said": said, "why": what_was_wrong, "words": (orig.get("facts") or {}).get("words") or {"org": orig["organisation"]}}, "layout": "10f"}
        a = self.feed.append(body, now[:4])
        self.sink.send(a, render(a, self.cfg["feed_url"], self.cfg["evidence_base"]), reply_to=alert_id)
        return a
