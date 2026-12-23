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
from .alert import Feed, MESSAGE_MAX, clip, digest, canonical, sentence, render
from . import alert, words
from . import onepost
from . import quiet
from . import free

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

# Round 4: only the answer fields the judges are asked for go into the public record, each as text of bounded length; any
# other key a reply carries (a page can induce them) is left out.
ANSWER_KEYS = ("alert", "sentence", "scope", "scope_words", "old_date", "new_date", "signatures_named", "signature_words", "signers",
               "timing", "actor", "status", "covered", "date_first", "date_last", "old_first", "old_last", "brings_forward")

def public_answer(a):
    a = a if isinstance(a, dict) else {}
    return {k: (a[k] if isinstance(a[k], str) else "")[:2000] for k in ANSWER_KEYS if k in a}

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
        c = t.get("commitment")
        if code == "M2_classical_removed_no_overlap" and t["evidence_class"] == "target-signed" and not (c and c.get("earliest") and o.get("date", "") >= c["earliest"]):
            # A complete swap was an Emergency before 22 Dec 2026 (rule E2). Its identity stays what that version gives it, so
            # that two versions running side by side during an install never post one swap twice.
            dedupe = digest({"target": t["id"], "code": "E2_classical_removed_no_overlap", "what": what, "detail": detail})
        if self.feed.has(dedupe):
            return None
        d = dict(detail, organisation=t["organisation"], target_label=t["label"], role=t.get("role"))
        if o["kind"] in ("timetable", "feed_post"):
            schedule = None
        elif code == "A2_action_before_window":
            schedule = "ahead of the published date %s" % c["raw"]
        elif c and c.get("earliest") and o.get("date", "") >= c["earliest"]:
            schedule = "matches the published date %s" % c["raw"]
        else:
            schedule = "no published schedule covers this change"
        facts = dict(detail, words=words.for_target(t))
        if code == "E1_compromise_coded_revocation":
            facts["label"] = alert.KEY_LABEL                  # an alert keeps the words it went out with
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
        if self._held(body, now, t["id"], reason=self._part_date(t, o)):
            return None
        a = self.feed.append(body, now[:4])
        self.sink.send(a, render(a, self.cfg["feed_url"], self.cfg["evidence_base"]))
        return a

    @staticmethod
    def _part_date(t, o):
        """Why a plan page's new date waits for the owner, or None. A known date that is not one of the page's own milestones was
        announced for a part of the organisation only (Microsoft: critical products, end of 2027). When the page moves its own
        date into that year, code cannot tell whether the whole organisation moved (Harvey, 22 Dec 2026: held for him)."""
        new = o.get("new") if o.get("kind") == "timetable" else None
        for part, raw in sorted((t.get("known_dates") or {}).items()):
            if new and part not in t["milestones"] and new["latest"][:4] == normalise(raw)[1][:4]:
                return ("%s's plan page now gives a date in %s, the year it already announced for its %s only (%s). Read the page: "
                        "has the date for the whole organisation moved?" % (t["organisation"], new["latest"][:4], part, raw))
        return None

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
        if e.get("hold_only"):                                 # a page held with no alert to post (F-37): listed by `held`
            self.hold_page(e, now)
            return None
        # quiet-v1 (F1, F-27): the wording of a headline never blocks an alert: onepost decides whether it is the same event.
        # Only the same page (the same text, judged by two servers) is one alert; when that stops one, the owner is told.
        dedupe = digest({"judge_line": e["line"], "page_key": e.get("page_key") or e.get("key")})
        twin = [x.get("id") for x in self.feed.entries if x.get("dedupe") == dedupe or (e.get("page_key") and x.get("rule") == "J_text_judge"
                and (x.get("facts") or {}).get("page_key") == e.get("page_key"))]
        if twin:
            unsent = onepost.unsent_ids(self.feed.entries)
            gone = quiet.withdrawn_ids(self.feed.entries) - unsent
            self._private(
                "NOT POSTED: this page, with this text, is already in the record as %s%s. Nothing went to the channel or X.\n%s\nSource: %s"
                % (", ".join(twin), " (withdrawn; a page is never posted twice)" if set(twin) & gone else
                   " (it did not reach the channel, and is never sent later)" if set(twin) & unsent else "", e["line"], e.get("url")))
            return None
        same_line = [x.get("id") for x in self.feed.entries if x.get("rule") == "J_text_judge" and (x.get("facts") or {}).get("line") == e["line"]]
        if same_line:
            getattr(self.sink, "private", self.sink.operational)(
                "NOTE: a text alert has the same headline as %s, from another page (%s). The headline alone no longer blocks it: "
                "the same-event check decides." % (", ".join(same_line), e.get("url")))
        h = self._store(e["text"].encode("utf-8"))
        body = {"type": self.JUDGE_TIERS[e["label"]], "code": "J", "rule": "J_text_judge", "organisation": e["publisher"], "target_id": e.get("target"),
                "role": None, "before": None, "after": None, "schedule": None, "what_changed": e["line"],
                "facts": {"words": {"org": e["publisher"]}, "line": e["line"], "label": e["label"], "headline": e["headline"], "page_key": e.get("page_key"),
                          "page_title": e.get("title"), "page_url": e.get("url"),
                          "judge": {"models": e["models"], "instructions": e["prompt"], "score_table": e["score_table"], "score": e.get("score"),
                                    "A": public_answer(e["a"]), "B": public_answer(e["b"]), "both": e.get("news") or e["a_type"],
                                    **({"kept": public_answer(e["kept"])} if e.get("kept") else {}),
                                    **{k: e[x] for k, x in (("writer", "writer"), ("checks", "checked"), ("check_instructions", "check_prompt"),
                                                            ("rules", "rules")) if e.get(x)}}},
                "evidence": [{"sha256": {"page_text": h}}], "evidence_class": "text-judged", "source_url": e.get("url"),
                "rule_version": self.cfg["rule_version"], "rule_digest": self.rule_digest,
                "confirmed_utc": now, "published_utc": now, "corrects": None, "dedupe": dedupe, "layout": "10f"}
        # S8 (round 4): `held` is an explicit boolean from the judge; anything but False (missing, a string) is a hold, and a
        # reason given is a hold too. A quiet-v1 rule held it (qc.quiet): private, post-held can post it.
        if e.get("held") is not False or e.get("hold"):
            self._held(body, now, e.get("target"), reason=e.get("hold") or "held by a rule (no reason given)", detail=e.get("detail"))
            return None
        if self._held(body, now, e.get("target"), detail=e.get("detail")):
            return None
        a = self.feed.append(body, now[:4])
        self.sink.send(a, render(a, self.cfg["feed_url"], self.cfg["evidence_base"]))
        return a

    # ---- one event posts once (Harvey, 7 Dec 2026; Tests' bar, step-tests.md)
    def _held(self, body, now, target, reason=None, detail=None):
        """True if this alert is the same event as one already posted (qc.onepost): it then goes to no channel, only to
        Harvey privately and to the private log, and waits in held.jsonl in case he posts it after all. The memory is the
        signed record, which every server holds, so a server that takes over decides the same way.
        reason: a quiet-v1 rule's reason (qc.quiet): held the same way, whatever onepost says; the
        message then carries the reason and both judges' answers (detail)."""
        f = onepost.fields_from_entry(body)
        if reason is None and (not f or f.get("path") == "other"):
            return False
        if f and f.get("path") != "other":
            f = dict(f, seen=now)
            body["event"] = {k: v for k, v in f.items() if k != "id"}   # kept in the signed entry, so later decisions read the same fields
        mem = onepost.memory(self.feed.entries, self.cfg) if f and f.get("path") != "other" else []
        dec, label = onepost.decide(f, mem) if mem or (f and f.get("path") != "other") else ("post", None)
        if reason is not None:                                 # F-23: a rule's hold still says when it repeats a posted alert
            return self._hold_for(body, now, target, reason, detail, repeats=label if dec == "hold" else None)
        if dec != "hold":
            return False
        hid = "H-" + digest({"held": body["dedupe"]})[:10]
        self.last_held = hid
        seen_before = any(x.get("held_id") == hid for x in self.held())
        text = render(dict(body, id="(held)", seq=0), self.cfg["feed_url"], self.cfg["evidence_base"])
        item = {"held_id": hid, "t": now, "repeats": label, "body": body, "text": str(text), "link": getattr(text, "link", None)}
        if not seen_before:
            with open(os.path.join(self.dir, "held.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(canonical(item).decode() + "\n")
        self._log("grey.jsonl", {"t": now, "target": target, "code": "held_same_event", "held_id": hid, "repeats": label, "event": body["event"]})
        orig = next((x for x in self.feed.entries if x.get("id") == label), None)
        if not seen_before:
            was = render(orig, self.cfg["feed_url"], self.cfg["evidence_base"]) if orig else label
            getattr(self.sink, "private", self.sink.operational)(self._with_detail(
                              "HELD, NOT POSTED: the same event as %s. Nothing went to the channel or X.\n\nThe held alert:\n%s%s\n\n"
                              "Already posted as %s:\n%s" % (label, text, ("\n" + item["link"]) if item["link"] else "", label, was), detail, hid))
            if orig and onepost.joint(onepost.fields_from_entry(orig), f):
                self._also_by(orig, body, f, hid, now)     # bar line G: one statement from two organisations
        return True

    def _hold_for(self, body, now, target, reason, detail, repeats=None):
        """quiet-v1: hold an alert for a rule's reason (onepost's machinery: held.jsonl, grey.jsonl, a private message,
        post-held). The message names the rule and carries both judges' answers, and says when the alert is also the same
        event as one already posted (F-23)."""
        hid = "H-" + digest({"held": body["dedupe"]})[:10]
        self.last_held = hid
        seen_before = any(x.get("held_id") == hid for x in self.held())
        text = render(dict(body, id="(held)", seq=0), self.cfg["feed_url"], self.cfg["evidence_base"])
        item = {"held_id": hid, "t": now, "repeats": repeats, "reason": reason, "body": body, "text": str(text), "link": getattr(text, "link", None)}
        if repeats:
            reason = "%s; it is ALSO the same event as %s, already posted" % (reason, repeats)
        if not seen_before:
            with open(os.path.join(self.dir, "held.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(canonical(item).decode() + "\n")
        self._log("grey.jsonl", {"t": now, "target": target, "code": "held_by_rule", "held_id": hid, "reason": reason, "event": body.get("event")})
        if not seen_before:
            getattr(self.sink, "private", self.sink.operational)(self._with_detail(
                              "HELD, NOT POSTED: %s. Nothing went to the channel or X.\n\nThe held alert:\n%s%s"
                              % (clip(reason, 2500), text, ("\n" + item["link"]) if item["link"] else ""), detail, hid))
        return True

    @staticmethod
    def _with_detail(head, detail, hid):
        """A HELD message that fits in one Telegram message: what each judge said gives way, never the command at the end."""
        tail = "\n\nTo post the held alert after all: bash ~/Downloads/qc-judge-public.sh post-held %s" % hid
        head = clip(head, 3600)
        return clip(head + ("\n\n" + detail if detail else ""), MESSAGE_MAX - len(tail)) + tail

    def _private(self, text):
        """A private message to the owner (the sink's private channel, else its operational one, if it has either)."""
        f = getattr(self.sink, "private", None) or getattr(self.sink, "operational", None)
        if f:
            f(clip(text))

    def hold_page(self, e, now):
        """F-37: a page held with no alert that could be posted (no headline: a judge failure, a page longer than the read
        limit, two judges on different things, a date the templates cannot print). It is listed by `held` so the owner
        sees it; post-held refuses it. Told once (the judge has already told a failure, at most every six hours)."""
        hid = "H-" + digest({"held_page": e.get("page_key") or e.get("key"), "reason": e.get("hold")})[:10]
        self.last_held = hid
        seen_before = any(x.get("held_id") == hid for x in self.held())
        item = {"held_id": hid, "t": now, "repeats": None, "reason": e.get("hold"), "body": None, "postable": False,
                "text": "NO ALERT TO POST (page held): %s\nSource: %s" % ((e.get("title") or "")[:150], e.get("url")), "link": e.get("url")}
        if not seen_before:
            with open(os.path.join(self.dir, "held.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(canonical(item).decode() + "\n")
        self._log("grey.jsonl", {"t": now, "target": e.get("target"), "code": "held_page_no_alert", "held_id": hid, "reason": e.get("hold"), "url": e.get("url")})
        if not seen_before and e.get("tell", True):
            self._private(
                "HELD, NOT POSTED: %s. Nothing went to the channel or X. There is no alert that could be posted (no headline); the "
                "page is listed as %s by `held`.\n\n%s" % (e.get("hold"), hid, e.get("detail") or ("Page: %s" % e.get("url"))))
        return hid

    def held(self):
        p = os.path.join(self.dir, "held.jsonl")
        out = []
        if os.path.exists(p):
            for line in open(p, encoding="utf-8"):
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
        return out

    def _also_by(self, orig, body, f, hid, now):
        """A record note (never posted) that the posted alert's statement was also published by another organisation, seen
        on that organisation's own page and held as the same statement. The posting server then edits the channel message to
        name both (qc.cluster); X keeps its first wording (Harvey, 11 Dec)."""
        org = onepost.family(body.get("organisation"))
        named = {onepost.family(orig.get("organisation"))} | {onepost.family((n.get("facts") or {}).get("also_by")) for n in self.feed.entries
                                                              if n.get("type") == "note" and n.get("about") == orig["id"] and n.get("rule") == "same_statement_also_by"}
        if org in named:
            return None
        return self.note(orig["id"], "same_statement_also_by", "%s published the same statement on its own page (%s), seen %s; held as the same event, not posted."
                         % (org, (body.get("facts") or {}).get("page_url") or body.get("source_url") or "address not known", now),
                         {"also_by": org, "page_url": (body.get("facts") or {}).get("page_url") or body.get("source_url"), "held_id": hid,
                          "sentence": f.get("sentence")}, now, organisation=org)

    def note(self, about, rule, text, facts, now, organisation=None):
        """A signed note in the record about an alert. Never posted to the channel or X. The same note is never made twice."""
        dedupe = digest({"note": rule, "about": about, "facts": facts.get("also_by") or text})
        if self.feed.has(dedupe):
            return None
        orig = next(x for x in self.feed.entries if x.get("id") == about)
        body = {"type": "note", "code": "N", "rule": rule, "about": about, "organisation": organisation or orig.get("organisation"),
                "target_id": orig.get("target_id"), "role": None, "what_changed": text, "schedule": None, "evidence": [],
                "evidence_class": orig.get("evidence_class"), "source_url": facts.get("page_url") or orig.get("source_url"),
                "rule_version": self.cfg["rule_version"], "rule_digest": self.rule_digest, "confirmed_utc": now, "published_utc": now,
                "corrects": None, "dedupe": dedupe, "facts": dict(facts, words={"org": organisation or orig.get("organisation")})}
        return self.feed.append(body, now[:4])

    def _refusals(self):
        try:
            return json.load(open(os.path.join(self.dir, "held_refused.json"), encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _refuse_once(self, item, now, why):
        """Tell the owner why a held alert was not posted at his first asking. The next request made after this one posts it."""
        p = os.path.join(self.dir, "held_refused.json")
        with open(p + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(dict(self._refusals(), **{item["held_id"]: now}), fh, sort_keys=True)
        os.replace(p + ".tmp", p)
        self._private("NOT POSTED: held alert %s %s Nothing went to the channel or X.\n\nIf you still want it posted, ask once more: it will "
                      "then be posted. bash ~/Downloads/qc-judge-public.sh post-held %s" % (item["held_id"], why, item["held_id"]))

    def publish_held(self, item, now):
        """Harvey's command: post a held alert after all. Into the record and the channel as it would have gone; the
        same alert never twice. What he may not know (a repeat, a newer post) is refused once, with the reason; asked again, it
        posts (12 Dec 2026: "he can post it with a typed yes"). item["asked"]: when the request was made (default: now); one
        made before the refusal, such as the same request found again after a restart, is never the second asking."""
        if os.path.exists(self.sink.kill) or not isinstance(item.get("body"), dict):
            return None                                        # a page held with no alert (F-37): nothing to post
        body = dict(item["body"], confirmed_utc=now, published_utc=now, posted_after_hold=item["held_id"])
        if self.feed.has(body["dedupe"]):
            return None
        facts = body.get("facts") or {}
        bad = free.headline_faults(facts.get("headline") or (facts.get("line") or "").partition(": ")[2]) if body.get("rule") == "J_text_judge" else []
        if bad:                                                # whenever it was held: an unfit line never leaves, not even by hand
            self._private("NOT POSTED: held alert %s cannot be sent: %s. Nothing went to the channel or X.\n%s"
                          % (item["held_id"], "; ".join(bad), body.get("source_url") or ""))
            return None
        f = onepost.fields_from_entry(body)
        told = (item.get("asked") or now) > self._refusals().get(item.get("held_id"), "9999")
        if f and f.get("path") != "other" and not told:        # F-23: never a repeat the owner was not told of when he typed yes
            dec, label = onepost.decide(dict(f, seen=now), onepost.memory(self.feed.entries, self.cfg))
            if dec == "hold" and label != item.get("repeats"):
                return self._refuse_once(item, now, "is the same event as %s, already posted, which its HELD message did not say." % label)
            # Round 21 (9b): a NEWER post of the same event since this was held (onepost.decide stops at the first match, so
            # the newer one is checked on its own): refused, with the reason.
            newer = [(e["id"], g) for e in self.feed.entries if (e.get("published_utc") or "") > (item.get("t") or "")
                     for g in [onepost.fields_from_entry(e)] if g and g.get("path") != "other"]
            gone = quiet.withdrawn_ids(self.feed.entries)
            newer = [(i, g) for i, g in newer if i not in gone]
            dec2, label2 = onepost.decide(dict(f, seen=now), newer) if newer else ("post", None)
            if dec2 == "hold":
                return self._refuse_once(item, now, "is the same event as %s, posted after it was held." % label2)
            # Round 23 (I): ANY post for the same publisher and alert type since the hold (not only one onepost calls the same
            # event, nor only the one the HELD message named): refused, naming that post. The owner can look and decide.
            kin = [i for i, g in newer if g.get("path") == f.get("path") == "judge" and g.get("type") == f.get("type")
                   and onepost.family(g.get("organisation") or "") == onepost.family(f.get("organisation") or "")]
            if kin:
                return self._refuse_once(item, now, "was held, and %s was posted for the same publisher and alert type after it was held (%s). Look at both."
                                         % (kin[0], f.get("organisation")))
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
