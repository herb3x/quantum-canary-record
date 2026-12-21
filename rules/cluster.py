"""Three servers, one posting at a time, any one able to take over.

Every server watches every source and tells the others what it sees. One server (the poster) runs the
decision engine and posts. If the poster goes silent, the next server in the fixed order takes over.
This module holds all of that logic and does no networking itself: `deliver(peer, message)` and
`post(chat, text, ...)` are handed in, so the same code runs under real connections and under tests
that cut links and stop servers.

Guarantees aimed for (and tested in tests/test_cluster.py):
  * no alert is lost when any one server stops, at any moment;
  * an alert is posted twice only (a) if the poster stops in the instant between posting and telling the
    others, or (b) while servers cannot hear each other but can each still post;
  * the public record on every server ends up identical and verifies.
"""
import os, json
from .engine import Engine
from .alert import Feed, digest, canonical, render
from .watch import stamp

class _Sink:
    """What the engine sees as its publisher. Hands everything to the member."""
    def __init__(self, member):
        self.m, self.kill = member, os.path.join(member.dir, "KILL")
    def send(self, alert, text, reply_to=None):
        self.m._publish(alert, text, reply_to)
    def operational(self, text):
        self.m._alarm(text)
    def private(self, text):
        self.m._private(text)

def joint_text(orig, others, wording, cfg):
    """The edited channel text that names every organisation, or None if the wording does not name them all (then nothing
    is edited). wording: a template with {label}, {headline}, {line}, {first}, {others}, {all}."""
    from .onepost import family
    first_line = render(orig, cfg.get("feed_url", ""), cfg.get("evidence_base", "")).split("\n", 1)
    line = first_line[0]
    label, _, headline = line.partition(": ")
    names = [family(orig.get("organisation"))] + [o for o in others if o]
    join = lambda xs: xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]
    try:
        new = wording.format(label=label, headline=headline, line=line, first=names[0], others=join(names[1:]), all=join(names))
    except (KeyError, IndexError, ValueError):
        return None
    if not new.strip() or any(n not in new for n in names) or len(new) > 3500:
        return None
    m = render(orig, cfg.get("feed_url", ""), cfg.get("evidence_base", ""))
    out = type(m)(new + ("\n" + first_line[1] if len(first_line) > 1 else ""))
    if getattr(m, "link", None):
        out.link = m.link
    return out

class Member:
    def __init__(self, me, order, cfg, workdir, signing_key, rule_digest, deliver, post, channel, owner,
                 takeover_after=10.0, hb_every=1.0, retry_every=5.0, unreadable_after=1800.0, clock=None):
        self.me, self.order, self.peers = me, list(order), [p for p in order if p != me]
        self.cfg, self.dir, self.key, self.rule_digest = cfg, workdir, signing_key, rule_digest
        self.deliver, self.post, self.channel, self.owner = deliver, post, channel, owner
        self.T, self.hb_every, self.retry_every = takeover_after, hb_every, retry_every
        os.makedirs(workdir, exist_ok=True)
        self.signed = {t["id"]: t["evidence_class"] == "target-signed" for t in cfg["targets"]}
        self.labels = {t["id"]: t["label"] for t in cfg["targets"]}
        self.unreadable_after, self.blind_since, self.blind_alarmed = unreadable_after, {}, set()
        self.clock = clock                                   # real time, so a slow Telegram call does not make the next retry come at once
        self.pending = set()                                 # alerts handed to the sender whose result has not come back yet
        self.sink = _Sink(self)
        meta = self._load("member.json", {"term": 0, "posted": []})
        self.term, self.posted, self.n = meta["term"], set(meta["posted"]), 0
        self.role, self.poster, self.lone_origin = "standby", None, False
        self.on_role = []                                    # round 23b: called with the new role just BEFORE it is set
        self.heard = {p: None for p in self.peers}       # when each peer was last heard directly
        self.info = {}                                   # each peer's latest heartbeat
        self.poster_seen = None                          # when the poster was last known alive (directly or relayed)
        self.down = set()                                # peers the poster has already raised an alarm about
        self.table = {}                                  # target -> server -> latest sighting
        self.engine = None
        self.started = self.last_hb = self.last_retry = self.boot = None
        self.asked = {}                                  # peer -> when we last asked it to resend
        self.now, self.was_killed, self._state_mark = 0.0, False, None
        self.actions = []                                # things for the surrounding program to do: ("look", target)

    # ---------- small helpers
    def _load(self, name, default):
        p = os.path.join(self.dir, name)
        return json.load(open(p)) if os.path.exists(p) else default
    def _write(self, name, obj):
        p = os.path.join(self.dir, name); tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, sort_keys=True)
        os.replace(tmp, p)
    def _save_meta(self):
        self._write("member.json", {"term": self.term, "posted": sorted(self.posted)})
    def _rank(self, node):
        return self.order.index(node)
    def alive(self, p):
        return self.heard.get(p) is not None and self.now - self.heard[p] <= self.T
    def _lone(self):
        return not any(self.alive(p) for p in self.peers)
    def _send(self, peer, msg):
        try:
            self.deliver(peer, dict(msg, **{"from": self.me}))
        except Exception:
            pass                                         # an unreachable peer is normal; heartbeats will show it
    def _broadcast(self, msg):
        for p in self.peers:
            self._send(p, msg)
    def _private(self, text):
        """A message to Harvey only (a hold; never the channel or X)."""
        try:
            self.post(self.owner, text)
        except Exception:
            pass
    def _alarm(self, text):
        try:
            self.post(self.owner, "[operational] %s: %s" % (self.me, text))
        except Exception:
            pass
    def killed(self):
        return os.path.exists(self.sink.kill) or any(self.alive(p) and self.info.get(p, {}).get("kill") for p in self.peers)
    def _feed(self):
        return self.engine.feed if self.engine else Feed(os.path.join(self.dir, "feed.jsonl"))
    def _record_mark(self):
        f = self._feed()
        if self._state_mark is None:
            self._state_mark = digest(self.engine.state if self.engine else self._load("state.json", {}))
        return [len(f.entries), digest(f.entries[-1]) if f.entries else "", self._state_mark]
    def reachable(self, n):
        """Heard directly, or heard by a server we can hear (one link down must not hide a working server)."""
        if n == self.me or self.alive(n):
            return True
        return any(self.alive(p) and n in self.info.get(p, {}).get("sees", {}) and self.info[p]["sees"][n] + (self.now - self.heard[p]) <= self.T for p in self.peers)
    def _hb(self):
        self.last_hb = self.now
        self._broadcast({"type": "hb", "term": self.term, "role": self.role, "poster": self.poster, "lone_origin": self.lone_origin,
                         "sees": {p: self.now - self.heard[p] for p in self.peers if self.alive(p)}, "kill": os.path.exists(self.sink.kill),
                         "own": {t: self._key(v[self.me]) for t, v in self.table.items() if self.me in v}, "rec": self._record_mark()})
    @staticmethod
    def _key(s):
        return s["state"] or "outage"

    # ---------- the clock
    def tick(self, now):
        self.now = now
        if self.started is None:
            self.started = now
        if self.last_hb is None or now - self.last_hb >= self.hb_every:
            self._hb()
        if self.role == "poster":
            for p in self.peers:
                if self.heard[p] is not None and not self.alive(p) and now - self.heard[p] > 3 * self.T and p not in self.down:
                    self.down.add(p); self._alarm("%s has not been heard for %d seconds" % (p, now - self.heard[p]))
            k = self.killed()
            if self.was_killed and not k:
                self._decide(sorted(self.table))                 # stop switch released: act on what changed meanwhile
            self.was_killed = k
            if self.last_retry is None or now - self.last_retry >= self.retry_every:
                self._retry_unposted()
                self._watch_for_blindness()
                self.last_retry = self.clock() if self.clock else now
        else:
            if self.poster is not None and self.poster != self.me and self.heard.get(self.poster) is not None:
                self.poster_seen = max(self.poster_seen or 0, self.heard[self.poster])
            quiet_since = max(self.started, self.poster_seen or self.started)
            ahead = sum(1 for p in self.peers if self.alive(p) and self._rank(p) < self._rank(self.me))
            if now - quiet_since >= self.T * (1 + ahead):
                self._become_poster()
        acts, self.actions = self.actions, []
        return acts

    def _watch_for_blindness(self):
        """A source too few servers can read is a source whose changes would be missed. Tell the owner once, and once when it clears."""
        lines = []
        for t, signed in self.signed.items():
            row = self.table.get(t, {})
            readers = sum(1 for n in self.order if n in row and row[n]["state"] and self.reachable(n))
            if readers >= (1 if signed else 2):
                self.blind_since.pop(t, None)
                if t in self.blind_alarmed:
                    self.blind_alarmed.discard(t); lines.append("%s (%s) can be read again" % (self.labels[t], t))
                continue
            since = self.blind_since.setdefault(t, self.now)
            if self.now - since >= self.unreadable_after and t not in self.blind_alarmed:
                self.blind_alarmed.add(t)
                why = next((row[n]["obs"].get("error") or row[n]["obs"].get("unreadable") for n in self.order if n in row and not row[n]["state"]), "no report")
                lines.append("%s (%s) has been readable by %d server(s) for %d minutes; changes there %s. Reason seen: %s" % (
                    self.labels[t], t, readers, (self.now - since) // 60, "would be missed" if signed or readers == 0 else "cannot be confirmed", why))
        if lines:
            self._alarm("\n".join(lines))                    # one message however many sources, so one slow call at most

    # ---------- taking over and stepping down
    def _role_change(self, role):
        """Round 23b: what must change before the role does (the X listen period), so no reader ever sees the new role
        without it. A fault in one never stops the change."""
        for f in list(self.on_role):
            try:
                f(role)
            except Exception:
                pass
    def _become_poster(self):
        previous = self.poster
        self.term += 1
        self._role_change("poster")
        self.role, self.poster, self.lone_origin = "poster", self.me, self._lone()
        self.pending = set()
        self._save_meta()
        self.engine = Engine(self.cfg, self.dir, self.key, self.sink, self.rule_digest)
        self.engine.feed.signer = self.me
        self._state_mark = None
        # for rebuilding later: what this server knew at the moment it started posting, stored like any other evidence
        known = sorted(e["dedupe"] for e in self.engine.feed.entries if "dedupe" in e)
        self.engine._log("observations.jsonl", {"t": stamp(self.now), "tenure": self.term, "state_sha256": self.engine._store(canonical(self.engine.state)),
                                                "known_sha256": self.engine._store(canonical(known))})
        self._hb()                                           # say so first, so the others accept what follows
        self._alarm("now posting" + (" (took over from %s, not heard for %d seconds)" % (previous, self.T) if previous and previous != self.me else ""))
        self.last_retry = self.now
        self._retry_unposted()
        self._decide(sorted(self.table))
    def _step_down(self, winner, term):
        fork = list(self.engine.feed.entries) if self.engine else []
        self._role_change("standby")
        self.role, self.poster, self.term, self.engine, self.lone_origin = "standby", winner, max(self.term, term), None, False
        self._state_mark = None
        self.poster_seen = self.now
        self._save_meta()
        if fork:
            self._hand_over(winner, fork)
        self._send(winner, {"type": "want_record", "have": 0})
    def _hand_over(self, winner, entries):
        """Keep this server's own version of the record under another name (never deleted) and send it to the poster to merge."""
        k = 1
        while os.path.exists(os.path.join(self.dir, "feed.fork-%d.jsonl" % k)):
            k += 1
        with open(os.path.join(self.dir, "feed.fork-%d.jsonl" % k), "w", encoding="utf-8") as fh:
            for e in entries:
                fh.write(canonical(e).decode("utf-8") + "\n")
        self._send(winner, {"type": "fork", "entries": entries, "posted": sorted(self.posted)})

    # ---------- own watcher reports a sighting
    def sighting(self, s, now):
        self.now = now
        if self.boot is None:
            self.boot = now
        self.n += 1
        s = dict(s, origin=self.me, n=[self.boot, self.n])       # ordered per server, and a restarted server's reports rank above its old ones
        self.table.setdefault(s["target"], {})[self.me] = s
        self._broadcast(dict(s, type="sighting"))
        if self.role == "poster":
            self._decide([s["target"]])

    # ---------- messages from other servers
    def on_message(self, m, now):
        self.now = now
        p = m["from"]
        if p not in self.heard:
            return []
        self.heard[p] = now
        getattr(self, "_on_" + m["type"], lambda m: None)(m)
        acts, self.actions = self.actions, []
        return acts

    def _on_hb(self, m):
        p = m["from"]
        back = p in self.down
        self.info[p] = m
        if back:
            self.down.discard(p); self._alarm("%s is back" % p)
        if m["role"] == "poster":
            if self.role == "poster":
                mine = (not self.lone_origin, self.term, -self._rank(self.me))
                theirs = (not m["lone_origin"], m["term"], -self._rank(p))
                if theirs > mine:
                    self._step_down(p, m["term"])
            else:
                cur = self.poster
                adopt = cur in (None, p) or not self.alive(cur)
                if not adopt:                                    # two live servers both claim to be posting: follow the stronger claim
                    c = self.info.get(cur, {})
                    adopt = (not m["lone_origin"], m["term"], -self._rank(p)) > (not c.get("lone_origin", False), c.get("term", -1), -self._rank(cur))
                if adopt:
                    self.poster, self.term, self.poster_seen = p, max(self.term, m["term"]), self.now
        elif self.role == "standby":
            self.term = max(self.term, m["term"])
            named = m.get("poster")
            if named and named != self.me and named in m["sees"] and m["sees"][named] <= self.T:
                if self.poster is None or (self.poster != named and not self.reachable(self.poster)):
                    self.poster = named                          # a server just restarted learns who is posting from any server that hears it
            if self.poster is not None and m.get("poster") == self.poster and self.poster in m["sees"]:
                self.poster_seen = max(self.poster_seen or 0, self.now - m["sees"][self.poster])      # the poster is alive, heard through a third server
        # catch up on anything missed: sightings, then the record
        want = [t for t, k in m["own"].items() if self._key(self.table.get(t, {}).get(p, {"state": "?"})) != k]
        if want and self.now - self.asked.get((p, "s"), -1e9) >= 2.0:
            self.asked[(p, "s")] = self.now
            self._send(p, {"type": "want", "targets": want})
        if self.role == "standby" and p == self.poster and m["rec"] != self._record_mark() and self.now - self.asked.get((p, "r"), -1e9) >= 2.0:
            self.asked[(p, "r")] = self.now
            self._send(p, {"type": "want_record", "have": self._record_mark()[0]})

    def _on_sighting(self, m):
        s = {k: v for k, v in m.items() if k not in ("type", "from")}
        cur = self.table.setdefault(s["target"], {}).get(s["origin"])
        if s["origin"] == self.me or (cur is not None and cur["n"] >= s["n"]):
            return
        self.table[s["target"]][s["origin"]] = s
        mine = self.table[s["target"]].get(self.me)
        if not self.signed.get(s["target"], True) and s["state"] and (mine is None or mine["state"] != s["state"]):
            self.actions.append(("look", s["target"]))        # unsigned data needs a second server: look now, don't wait for the next check
        if self.role == "poster":
            self._decide([s["target"]])
        elif m["from"] == s["origin"] and self.poster not in (None, self.me, s["origin"]) and self.alive(self.poster) \
                and self.poster not in self.info.get(s["origin"], {}).get("sees", {}):
            self._send(self.poster, dict(s, type="sighting"))  # the sender cannot reach the poster directly: pass it on

    def _on_want(self, m):
        for t in m["targets"]:
            s = self.table.get(t, {}).get(self.me)
            if s is not None:
                self._send(m["from"], dict(s, type="sighting"))

    def _on_want_record(self, m):
        if self.role != "poster":
            return
        have = m["have"] if m["have"] <= len(self.engine.feed.entries) else 0
        self._replicate(base=have, to=m["from"])

    def _on_record(self, m):
        """A standby keeps a copy of the poster's record and stored state, so it can take over mid-stream."""
        if self.role != "standby" or m["from"] != self.poster:
            return
        f = Feed(os.path.join(self.dir, "feed.jsonl"))
        if m["base"] > len(f.entries) or (m["base"] and digest(f.entries[m["base"] - 1]) != m["base_hash"]):
            self._send(m["from"], {"type": "want_record", "have": 0}); return
        entries = f.entries[:m["base"]] + m["entries"]
        prev = "0" * 64
        for i, e in enumerate(entries, 1):                       # refuse anything that is not one unbroken chain
            if e["seq"] != i or e["prev_hash"] != prev:
                self._send(m["from"], {"type": "want_record", "have": 0}); return
            prev = digest(e)
        if len(f.entries) > len(entries) or any(digest(a) != digest(b) for a, b in zip(f.entries, entries)):
            self._hand_over(m["from"], f.entries)                # this copy holds entries the poster's record lacks: hand them over, keep the file
        tmp = f.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            for e in entries:
                fh.write(canonical(e).decode("utf-8") + "\n")
        os.replace(tmp, f.path)
        if m.get("state") is not None:
            state = self._load("state.json", {}); state.update(m["state"]); self._write("state.json", state)
        self.posted |= set(m.get("posted", [])); self._save_meta()
        self._state_mark = None

    def _on_posted(self, m):
        self.posted |= set(m["ids"]); self._save_meta()

    def _on_fork(self, m):
        """A server that posted on its own while cut off hands over what it posted. Nothing is thrown away:
        alerts this record lacks are added, naming the entry they were first posted as."""
        if self.role != "poster":
            return
        f = self.engine.feed
        mine = {e["id"]: digest(e) for e in f.entries}
        before = len(f.entries)
        for e in m["entries"]:
            if mine.get(e["id"]) == digest(e):
                continue
            if e.get("type") == "also_posted_as" or any(x.get("also_posted_as") == e["id"] or x.get("first_posted_as") == e["id"] for x in f.entries):
                continue
            f.suffix = "-m"                                      # merged entries get their own mark, so no number is ever used for two things
            year = e["id"].split("-")[1]
            if f.has(e["dedupe"]):                               # the same alert was posted by both sides: say so in the public record
                twin = next(x for x in f.entries if x.get("dedupe") == e["dedupe"])
                a = f.append({"type": "also_posted_as", "refers_to": twin["id"], "also_posted_as": e["id"], "also_signed_by": e.get("signer"),
                              "dedupe": digest({"twin": twin["id"], "also": e["id"]})}, year)
                self.posted.add(a["id"])
                self._carry_x(m["posted"], e["id"], twin["id"])        # on X already from the other side: never a second X post
                self.engine._log("grey.jsonl", {"t": stamp(self.now), "code": "posted_twice_while_servers_out_of_contact", "ids": [twin["id"], e["id"]]})
                continue
            body = {k: v for k, v in e.items() if k not in ("seq", "id", "prev_hash", "signature", "signer")}
            body.update(first_posted_as=e["id"], first_signed_by=e.get("signer"))
            a = f.append(body, year)
            if e["id"] in m["posted"]:
                self.posted.add(a["id"])
            self._carry_x(m["posted"], e["id"], a["id"])
        self.posted |= set(m["posted"])
        if len(f.entries) > before:
            self.engine._log("observations.jsonl", {"t": stamp(self.now), "merged": sorted(e["dedupe"] for e in f.entries[before:])})
        self.term = max(self.term, self.info.get(m["from"], {}).get("term", 0)) + 1
        self._save_meta()
        self._replicate(full_state=False)

    # ---------- deciding and posting (poster only)
    def _decide(self, targets):
        if self.role != "poster" or self.killed():
            return
        fetched = {}
        for t in targets:
            row = self.table.get(t, {})
            fetched[t] = [row[n]["obs"] if n in row and self.reachable(n) else {"error": "server not heard"} for n in self.order]
        before = digest(self.engine.state)
        self.engine.feed.suffix = "-s%d" % (self._rank(self.me) + 1) if self._lone() else ""
        self.engine.step(stamp(self.now), fetched)
        if digest(self.engine.state) != before:
            self._state_mark = None
            self._replicate(changed=targets)

    def _replicate(self, changed=None, full_state=True, base=None, to=None):
        f = self.engine.feed
        state = {t: self.engine.state[t] for t in (changed or []) if t in self.engine.state} if changed is not None else (self.engine.state if full_state else {})
        base = max(0, len(f.entries) - 5) if base is None else base
        msg = {"type": "record", "term": self.term, "base": base, "base_hash": digest(f.entries[base - 1]) if base else "", "entries": f.entries[base:],
               "head": digest(f.entries[-1]) if f.entries else "", "state": state, "posted": sorted(self.posted)}
        self._send(to, msg) if to else self._broadcast(msg)

    def _publish(self, alert, text, reply_to=None):
        """Tell the others first, then post, then tell them it is posted. If this server stops in between,
        the next poster finds an entry not marked as posted and posts it."""
        self._replicate(changed=[])
        self._post_entry(alert, text, reply_to)

    def _post_entry(self, alert, text, reply_to=None):
        try:
            ok = self.post(self.channel, text, alert_id=alert["id"], reply_to=reply_to)
        except Exception:
            ok = False
        if ok is None:                                       # handed to a background sender; post_done() brings the answer
            self.pending.add(alert["id"])
        elif ok:
            self._mark_posted(alert["id"])
        return ok

    def _carry_x(self, their_posted, their_id, our_id):
        """X marks (qc.xpost) name the alert's number; when a merge renumbers an alert, its X mark follows it."""
        if any(p.startswith("x:%s:" % our_id) for p in self.posted):
            return
        for p in their_posted:
            if p.startswith("x:%s:" % their_id):
                self.posted.add("x:%s:%s" % (our_id, p.split(":", 2)[2])); return

    def _mark_posted(self, alert_id):
        self.posted.add(alert_id)
        try:
            self._save_meta()
        except OSError:
            pass                                             # posted is posted, even if the disk refuses the note
        self._broadcast({"type": "posted", "ids": [alert_id]})

    def post_done(self, alert_id, ok, now):
        """The background sender reports back. A failure just leaves the entry for the next retry round."""
        self.now = now
        self.pending.discard(alert_id)
        if ok:
            self._mark_posted(alert_id)

    def _retry_unposted(self):
        if self.role != "poster" or self.killed():
            return
        for e in self.engine.feed.entries:
            if e["id"] not in self.posted and e["id"] not in self.pending and e.get("type") not in ("also_posted_as", "reset", "note"):
                if self._post_entry(e, render(e, self.cfg["feed_url"], self.cfg["evidence_base"]), e.get("corrects")) is False:
                    break                                    # Telegram is refusing: try again next round, do not queue up slow calls
        self._edit_joint()

    def _edit_joint(self):
        """Bar line G (Harvey, 11 Dec 2026): when the record notes that another organisation published the same statement
        (seen on its own page and held), the posted channel message is edited to name every such organisation, in the
        wording set in the configuration ("joint_statement_wording", from Alert quality). X is left as it is. Done by the
        posting server, once per name added (a mark in the shared posted list), so a takeover neither skips nor repeats it."""
        wording, edit = self.cfg.get("joint_statement_wording"), getattr(self, "edit", None)
        if not wording or edit is None:
            return
        notes = {}
        for n in self.engine.feed.entries:
            if n.get("type") == "note" and n.get("rule") == "same_statement_also_by":
                notes.setdefault(n["about"], []).append((n.get("facts") or {}).get("also_by"))
        for about, others in notes.items():
            mark = "tgedit:%s:%d" % (about, len(others))
            if mark in self.posted or mark in self.pending or about not in self.posted:
                continue
            orig = next((e for e in self.engine.feed.entries if e.get("id") == about), None)
            text = joint_text(orig, others, wording, self.cfg) if orig else None
            mid = next((p.split(":", 2)[2] for p in self.posted if p.startswith("tg:%s:" % about)), None)
            if text is None:
                continue
            self.pending.add(mark)
            try:
                ok = edit(about, mid, text, mark)
            except Exception:
                ok = False
            if ok is not None:
                self.pending.discard(mark)
                if ok:
                    self._mark_posted(mark)
