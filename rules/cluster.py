"""Two servers: one posts, the other watches along and stands by.

Both watch every source and tell each other what they see. The one that has the right to post (qc/right.py: its own file right.json
names it) runs the decision engine and posts. The other never starts by itself: only the owner's command moves the right
(docs/bar-takeover-by-command.md, 22 Dec 2026). This module does no networking itself: `deliver(peer, message)` and
`post(chat, text, ...)` are handed in, so the same code runs under real connections and under tests that cut links and stop servers.

  * The file is read at every tick, at every heartbeat that arrives, and again just before each send. In doubt nothing is posted,
    and the owner is told by each server for itself: after 10 minutes, then every hour.
  * An entry is told to the other server before it is posted, and the command carries the record along, so no alert is lost and
    none is posted twice. The one exception he is warned of: a server switched off before it could tell what it had posted.
  * What the two hold is made equal by comparison, not by each message arriving (docs/bar-two-servers-2.md): every heartbeat
    carries a digest of the record and one of the posted list. Lists that differ are sent and joined; a record that lacks an entry
    of the other's is not taken over until that entry has been handed over and merged. Both repeat until the digests are equal.
  * Lengths of time are counted in seconds of this program's own running (self.up), so a clock that is set changes none of it.
"""
import os, json, shutil, tempfile
from . import right
from .engine import Engine
from .alert import Feed, digest, canonical, clip, render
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

def same_alert(a, b):
    """Two record entries are one alert: the same change, or text alerts made from the same page, whatever their wording."""
    page = lambda e: (e.get("facts") or {}).get("page_key") if e.get("rule") == "J_text_judge" else None
    return any(f(a) is not None and f(a) == f(b) for f in (lambda e: e.get("dedupe"), page))

TEXT_EXPIRE = 24 * 3600                                  # a recorded text alert not in the channel after this is never sent
TELL_AFTER, TELL_EVERY, STEADY = 600.0, 3600.0, 60.0     # seconds: told after, told again every, and a program that runs so long is well
COMMAND = "bash ~/Downloads/qc-judge-public.sh "

class Member:
    def __init__(self, me, order, cfg, workdir, signing_key, rule_digest, deliver, post, channel, owner,
                 takeover_after=10.0, hb_every=1.0, retry_every=5.0, unreadable_after=1800.0, boot=""):
        self.me, self.order, self.peers = me, list(order), [p for p in order if p != me]
        self.cfg, self.dir, self.key, self.rule_digest = cfg, workdir, signing_key, rule_digest
        self.deliver, self.post, self.channel, self.owner = deliver, post, channel, owner
        self.T, self.hb_every, self.retry_every = takeover_after, hb_every, retry_every      # T: silent for so long is not heard
        self.run = os.urandom(8).hex()                       # names this start of the program: only an answer that repeats it is one
        self.machine = boot or self.run                      # the machine's boot number; unknown: a new one at every start
        self.up, self._last = 0.0, None                      # seconds this program has been running
        self.text_public = lambda: True                  # may text alerts be sent? None: not known right now (set by qc.node)
        self.busy = lambda: False                        # is something on its way to X? (set by qc.node)
        self.agreed = False                              # this one posting: the other holds the same record and has let go
        self.synced = False                              # this one not posting: it has taken over the poster's record and posted list
        self.returned = set()                            # peers heard again after a gap, whose readings are not looked at yet
        os.makedirs(workdir, exist_ok=True)
        self.signed = {t["id"]: t["evidence_class"] == "target-signed" for t in cfg["targets"]}
        self.labels = {t["id"]: t["label"] for t in cfg["targets"]}
        self.unreadable_after, self.blind_since, self.blind_alarmed = unreadable_after, {}, set()
        self.pending = set()                                 # alerts handed to the sender whose result has not come back yet
        self.sink = _Sink(self)
        meta = self._load("member.json", {"term": 0, "posted": []})
        self.term, self.posted, self.n = meta["term"], set(meta["posted"]), 0      # term: the number of the right this server last posted under
        self.role, self.poster = "standby", None
        self.on_role = []                                    # round 23b: called with the new role just BEFORE it is set
        self.heard = {p: None for p in self.peers}       # when each peer was last heard (self.up)
        self.info = {}                                   # each peer's latest heartbeat
        self.well, self.told = {}, {}                    # peer -> when all was last well with it; when the owner was last told that it is not
        self.split, self.split_told = {}, {}             # the same for a stop switch that is on at one server only
        self.goes_on = False                             # it had the right already before the program restarted
        self.say_posting = None                          # when to tell the owner "now posting"
        self.table = {}                                  # target -> server -> latest sighting
        self.engine = None
        self.last_hb = self.last_retry = self.boot = None
        self.asked = {}                                  # peer -> when we last asked it to resend
        self.now, self.was_killed, self._state_mark = 0.0, False, None
        self.actions = []                                # things for the surrounding program to do: ("look", target)

    # ---------- small helpers
    def _at(self, now):
        """The clock says now. Set forward or back, it counts as at most 10 seconds and at least none."""
        if self._last is not None:
            self.up += min(max(now - self._last, 0.0), 10.0)
        self.now = self._last = now
    def _due(self, what, every=2.0):
        """True at most once in `every` seconds for each thing asked of another server."""
        if self.up - self.asked.get(what, -1e9) < every:
            return False
        self.asked[what] = self.up
        return True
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
        return self.heard.get(p) is not None and self.up - self.heard[p] <= self.T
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
    def _marks(self):
        return digest(sorted(self.posted))
    def reachable(self, n):
        return n == self.me or self.alive(n)
    def _hb(self):
        self.last_hb = self.up
        r = right.show(self.dir)
        own = self.role == "poster" or self.synced           # a server that came back takes over the record before it passes on what it reads
        self._broadcast({"type": "hb", "right": [r["n"], r["holder"]], "run": self.run, "hears": {p: self.info[p].get("run") for p in self.info if self.alive(p)},
                         "up": self.up, "role": self.role, "poster": self.poster, "kill": os.path.exists(self.sink.kill),
                         "own": {t: self._key(v[self.me]) for t, v in self.table.items() if self.me in v} if own else {}, "rec": self._record_mark(),
                         "marks": self._marks(), "sending": bool(self.pending),
                         "term": 0, "lone_origin": True, "sees": {}})      # these three: only read by the version of 19 Dec 2026, beside this one in an install
    @staticmethod
    def _key(s):
        return s["state"] or "outage"

    # ---------- the clock
    def tick(self, now):
        self._at(now)
        first = self.last_hb is None
        self._look_at_right(first)
        if first or self.up - self.last_hb >= self.hb_every:
            self._hb()
        if self.role == "poster":
            k = self.killed()
            if self.was_killed and not k:
                self._decide(sorted(self.table))                 # stop switch released: act on what changed meanwhile
            self.was_killed = k
            if self.last_retry is None or self.up - self.last_retry >= self.retry_every:
                self.last_retry = self.up
                self._retry_unposted()
                self._watch_for_blindness()
            if self.say_posting is not None and self.up >= self.say_posting:
                self.say_posting = None; self._alarm("now posting")
        self._tell()
        acts, self.actions = self.actions, []
        return acts

    # ---------- the right to post (qc/right.py)
    def may_post(self):
        """Asked again just before every send, also by the sending threads: does this server's own file name it, for this start of the machine?"""
        r = right.show(self.dir)
        return self.role == "poster" and r["holder"] == self.me and r["boot"] == self.machine
    def _look_at_right(self, first=False):
        """Start or stop posting as the file says. The same start of the machine: go on posting, once the other server has been heard
        or has had a few seconds to say something newer. Another one: the right may have been moved while the machine was off, so the
        other server must first answer this very start, with a number that is not higher."""
        r = right.show(self.dir); mine = r["holder"] == self.me
        if first:
            self.goes_on = mine and r["boot"] == self.machine
        if self.role == "poster":
            handed = self._handed()
            if not self.may_post() or handed is False:
                self._step_down(None, r["n"])
            elif handed:
                self._take_in(handed)
        elif mine and self._handed() is not False and not any(self.alive(p) and "right" not in self.info.get(p, {"right": 0}) for p in self.peers):      # not beside a program of the older version
            here = r["boot"] == self.machine
            if all(self._answered(p, r["n"]) or here and p in self.info for p in self.peers) or here and self.up >= self.T / 2:
                self._become_poster()
        if self.role == "standby" and not mine and r["n"] >= 0 and not r["free"] and not self.pending and not self.busy():
            right.write(self.dir, r["n"], r["holder"], free=True)
    def _answered(self, p, n):
        i = self.info.get(p, {})
        return self.alive(p) and (i.get("hears") or {}).get(self.me) == self.run and i["right"][0] <= n
    def _hear_right(self, n, holder):
        """What the other server's file says. It can take the right away from this one, never give it."""
        r = right.show(self.dir)
        if n > r["n"] and holder != self.me:
            right.write(self.dir, n, holder)
        elif n == r["n"] and r["holder"] and holder != r["holder"]:
            right.write(self.dir, n, None)                   # one number, two names: neither may post
        else:
            return
        self._look_at_right()

    # ---------- the owner is told
    def _tell(self):
        for p in self.peers:
            quiet = self.up - self.well.get(p, 0.0)
            if quiet >= TELL_AFTER and self.up - self.told.get(p, -1e9) >= TELL_EVERY:
                self.told[p] = self.up; self._alarm(clip(self._trouble(p, int(quiet // 60)), 4000))
            on = os.path.exists(self.sink.kill)
            if not self.alive(p):
                continue
            if on == bool(self.info.get(p, {}).get("kill")):
                self.split.pop(p, None); self.split_told.pop(p, None)
            elif self.role == "poster" and self.up - self.split.setdefault(p, self.up) >= TELL_AFTER and self.up - self.split_told.get(p, -1e9) >= TELL_EVERY:
                self.split_told[p] = self.up
                self._alarm("the stop switch is ON at %s and off at %s, so nothing is posted. If posting should go on, type on your Mac: %sresume"
                            % (((self.me, p) if on else (p, self.me)) + (COMMAND,)))
    def _trouble(self, p, minutes):
        i = self.info.get(p, {})
        what = "%s has not been heard for %d minutes" % (p, minutes) if not self.alive(p) else \
               "%s has not been running for a whole minute in the last %d minutes" % (p, minutes) if i.get("up", STEADY) < STEADY else \
               "%s is heard, but has not been posting for %d minutes" % (p, minutes)
        if self.role == "poster":
            return "%s. Posting goes on from %s. Until it runs again, changes at unsigned sources cannot be confirmed, so they are not posted." % (what, self.me)
        r = right.show(self.dir)
        to = p if r["holder"] == p and self.alive(p) and i.get("right", [r["n"]])[0] < r["n"] else self.me      # a command that stopped half way: finish it
        why = " The record that came with the last command is damaged at %s: give the command again." % self.me if self._handed() is False \
            else " %s has the right to post, but its machine was started again and %s has not confirmed that the right was not moved meanwhile." % (self.me, p) if r["holder"] == self.me \
            else " The file that says who may post is damaged at %s, or names nobody." % self.me if r["holder"] is None else ""
        try:
            waits = self._waiting()
            waits = "KEY CHANGE WAITING, not posted yet:\n\n%s" % "\n\n".join(waits) if waits else "No key change waits at the moment."
        except Exception as e:
            waits = "Whether a key change waits could not be found out (%s)." % type(e).__name__
        none = "So no server is posting" if self.alive(p) else "If it stopped, no server is posting (if only the link between the two is down, it may be)"
        return "%s. %s. None starts by itself.%s To post from %s, type on your Mac:\n%spost-from %s\n\n%s" % (what, none, why, to, COMMAND, to, waits)
    def _waiting(self):
        """Key alerts that would go out if this server had the right: recorded ones that are not in the channel, and what the engine
        makes of what this server alone reads now, tried in a scratch folder (an unsigned source needs two readings, so it adds none)."""
        new = [e for e in self._feed().entries if e.get("code") != "J" and e.get("type") not in ("correction", "also_posted_as", "reset", "note")
               and not {e["id"], "not:" + e["id"]} & self.posted]
        tmp = tempfile.mkdtemp()
        try:
            for f in ("feed.jsonl", "state.json"):
                if os.path.exists(os.path.join(self.dir, f)):
                    shutil.copy(os.path.join(self.dir, f), tmp)
            class Nowhere:
                kill = os.path.join(tmp, "KILL")
                send = operational = private = staticmethod(lambda *a, **k: None)
            new += Engine(self.cfg, tmp, self.key, Nowhere, self.rule_digest).step(stamp(self.now), {
                t: [row[self.me]["obs"]] for t, row in self.table.items() if self.me in row})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return [str(render(e, self.cfg["feed_url"], self.cfg["evidence_base"])) for e in new]

    def _watch_for_blindness(self):
        """A source too few servers can read is a source whose changes would be missed. Tell the owner once, and once when it
        clears. One message a round, so one slow call at most: it names up to a quarter of the sources, and the others follow in
        the next rounds. Telegram refuses a message over 4,096 characters whole, so only the reasons in it are cut to fit."""
        due = []                                         # (source, blind?, line)
        for t, signed in self.signed.items():
            row = self.table.get(t, {})
            readers = sum(1 for n in self.order if n in row and row[n]["state"] and self.reachable(n))
            if readers >= (1 if signed else 2):
                self.blind_since.pop(t, None)
                if t in self.blind_alarmed:
                    due.append((t, False, "%s (%s) can be read again" % (self.labels[t], t)))
                continue
            since = self.blind_since.setdefault(t, self.now)
            if self.now - since >= self.unreadable_after and t not in self.blind_alarmed:
                why = next((row[n]["obs"].get("error") or row[n]["obs"].get("unreadable") for n in self.order if n in row and not row[n]["state"]), "no report")
                due.append((t, True, "%s (%s) has been readable by %d server(s) for %d minutes; changes there %s. Reason seen: %s" % (
                    self.labels[t], t, readers, (self.now - since) // 60, "would be missed" if signed or readers == 0 else "cannot be confirmed",
                    " ".join(str(why).encode("ascii", "replace").decode().split()))))
        due = due[:-(-len(self.signed) // 4)]
        if due:
            for t, blind, _ in due:
                (self.blind_alarmed.add if blind else self.blind_alarmed.discard)(t)
            room = 4000 // len(due) - 1                  # the reason stands last in a line, so it is what is cut
            self._alarm("\n".join(line[:room] for _, _, line in due))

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
        """The one way a server starts posting. Its file must name it, and then holds the number of this start of the machine; until
        that is written, may_post says no to every send."""
        self._role_change("poster")
        self.role, self.poster, self.agreed = "poster", self.me, False
        self.term, handed = right.show(self.dir)["n"], self._handed()
        if handed is False or not right.write(self.dir, self.term, self.me, self.machine):
            self._step_down(None, self.term); return
        self._save_meta()
        self.engine = Engine(self.cfg, self.dir, self.key, self.sink, self.rule_digest)
        self.engine.feed.signer = self.me
        self._state_mark = None
        # for rebuilding later: what this server knew at the moment it started posting, stored like any other evidence
        known = sorted(e["dedupe"] for e in self.engine.feed.entries if "dedupe" in e)
        self.engine._log("observations.jsonl", {"t": stamp(self.now), "tenure": self.term, "state_sha256": self.engine._store(canonical(self.engine.state)),
                                                "known_sha256": self.engine._store(canonical(known))})
        self._hb()                                           # say so first, so the other accepts what follows
        if handed:                                           # what the other server had recorded and posted, before anything goes out
            self._take_in(handed)
        # A program that only restarted says so once it is well: a crash loop would send this message every few seconds.
        self.say_posting = self.up + (STEADY if self.goes_on else 0.0)
        self.last_retry = self.up
        self._retry_unposted()
        self._decide(sorted(self.table))
    def _step_down(self, poster, n):
        self._role_change("standby")
        self.role, self.poster, self.term, self.engine = "standby", poster, n, None
        self._state_mark = None
        self.synced = self.goes_on = False
        self._save_meta()
    def _handed(self):
        """The record that came with the command and is not merged yet; None: there is none; False: it cannot be read, so nothing is posted."""
        try:
            with open(os.path.join(self.dir, "handed.json"), encoding="utf-8") as f:
                m = json.load(f)
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return False
        return m if right.whole(m) else False
    def _take_in(self, m):
        self._merge(m["entries"], m["posted"])
        os.remove(os.path.join(self.dir, "handed.json"))
    def _hand_over(self, winner, entries):
        """Send this server's own version of the record to the poster to merge. Not while an alert from here is on its way to the
        channel: whether it arrived goes with it. Sent again with every record that still lacks something (_on_record)."""
        if not self.pending:
            self._send(winner, {"type": "fork", "entries": entries, "posted": sorted(self.posted)})
    def _keep_file(self, entries):
        """This server's own version of the record, kept under another name (never deleted) when the poster's replaces it."""
        k = 1
        while os.path.exists(os.path.join(self.dir, "feed.fork-%d.jsonl" % k)):
            k += 1
        with open(os.path.join(self.dir, "feed.fork-%d.jsonl" % k), "w", encoding="utf-8") as fh:
            for e in entries:
                fh.write(canonical(e).decode("utf-8") + "\n")

    # ---------- own watcher reports a sighting
    def sighting(self, s, now):
        self._at(now)
        if self.boot is None:
            self.boot = now
        self.n += 1
        s = dict(s, origin=self.me, n=[self.boot, self.n])       # ordered per server, and a restarted server's reports rank above its old ones
        self.table.setdefault(s["target"], {})[self.me] = s
        if self.role == "poster" or self.synced:
            self._broadcast(dict(s, type="sighting"))
        if self.role == "poster":
            self._decide([s["target"]])

    # ---------- messages from other servers
    def on_message(self, m, now):
        self._at(now)
        p = m["from"]
        if p not in self.heard:
            return []
        if not self.alive(p):
            self.returned.add(p)
        self.heard[p] = self.up
        getattr(self, "_on_" + m["type"], lambda m: None)(m)
        acts, self.actions = self.actions, []
        return acts

    def _on_hb(self, m):
        p = m["from"]
        self.info[p] = m
        if m.get("right"):
            self._hear_right(*m["right"])
        if self.role == "standby" and m["role"] == "poster":
            self.poster = p
        elif self.poster == p:
            self.poster = None
        if m.get("up", STEADY) >= STEADY and "poster" in (self.role, m["role"]):
            self.well[p] = self.up
            if self.told.pop(p, None) is not None:
                self._alarm("%s is back" % p)
        same = m["rec"][:2] == self._record_mark()[:2]
        if same and self.role == "poster" and (m.get("right") or [None])[0] == right.show(self.dir)["n"]:
            self.agreed = True
        if same and p == self.poster and m.get("marks") in (None, self._marks()):
            self.synced = True
        # catch up on anything missed: sightings, then the record
        want = [t for t, k in m["own"].items() if self._key(self.table.get(t, {}).get(p, {"state": "?"})) != k]
        if want and self._due((p, "s")):
            self._send(p, {"type": "want", "targets": want})
        if p in self.returned and m["own"]:                      # heard again after a gap: look once more at what needs both readings
            self.returned.discard(p)                             # (a reading that changed meanwhile was asked for above, and is looked at when it comes)
            self._decide([t for t in m["own"] if t not in want and not self.signed.get(t, True)])
        if m.get("marks") not in (None, self._marks()) and self._due((p, "m")):      # the posted lists differ: each side sends its own, and both join them
            self._send(p, {"type": "posted", "ids": sorted(self.posted)})
        if self.role == "standby" and p == self.poster and m["rec"] != self._record_mark() and self._due((p, "r")):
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

    def _on_want(self, m):
        if self.role != "poster" and not self.synced:            # asked while it still posted: its record goes first
            return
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
        """A standby keeps a copy of the poster's record and stored state, so it can go on from there."""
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
        self.posted |= set(m.get("posted", [])); self._save_meta()
        if len(f.entries) > len(entries) or any(digest(a) != digest(b) for a, b in zip(f.entries, entries)):
            held = {digest(e) for e in entries} | {e.get(k) for e in entries for k in ("first_posted_as", "also_posted_as")}
            if any(digest(e) not in held and e["id"] not in held and e.get("type") != "also_posted_as" for e in f.entries):
                self._hand_over(m["from"], f.entries)            # the poster's record lacks an entry of this one: keep this one until it has it
                return
            self._keep_file(f.entries)
        tmp = f.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            for e in entries:
                fh.write(canonical(e).decode("utf-8") + "\n")
        os.replace(tmp, f.path)
        if m.get("state") is not None:
            state = self._load("state.json", {}); state.update(m["state"]); self._write("state.json", state)
        self._state_mark = None

    def _on_posted(self, m):
        self.posted |= set(m["ids"]); self._save_meta()

    def _on_fork(self, m):
        if self.role == "poster":
            self._merge(m["entries"], m["posted"])
    def _merge(self, entries, posted):
        """What the other server recorded and posted, handed over by it or by the command. Nothing is thrown away: alerts this
        record lacks are added, naming the entry they were first posted as."""
        f = self.engine.feed
        mine = {e["id"]: digest(e) for e in f.entries}
        before = len(f.entries)
        for e in entries:
            if mine.get(e["id"]) == digest(e):
                continue
            if e.get("type") == "also_posted_as" or any(x.get("also_posted_as") == e["id"] or x.get("first_posted_as") == e["id"] for x in f.entries):
                continue
            f.suffix = "-m"                                      # merged entries get their own mark, so no number is ever used for two things
            year = e["id"].split("-")[1]
            twin = next((x for x in f.entries if same_alert(x, e)), None)
            if twin:                                             # the same alert was made by both sides: say so in the public record
                a = f.append({"type": "also_posted_as", "refers_to": twin["id"], "also_posted_as": e["id"], "also_signed_by": e.get("signer"),
                              "dedupe": digest({"twin": twin["id"], "also": e["id"]})}, year)
                self.posted.add(a["id"])
                both = twin["id"] in self.posted
                if e["id"] in posted:                         # in the channel from the other side: never put there again from here
                    self.posted.add(twin["id"])
                self._carry_x(posted, e["id"], twin["id"])        # on X already from the other side: never a second X post
                self.engine._log("grey.jsonl", {"t": stamp(self.now), "code": "posted_twice_while_servers_out_of_contact" if both else
                                                "decided_twice_while_servers_out_of_contact", "ids": [twin["id"], e["id"]]})
                continue
            body = {k: v for k, v in e.items() if k not in ("seq", "id", "prev_hash", "signature", "signer")}
            body.update(first_posted_as=e["id"], first_signed_by=e.get("signer"))
            a = f.append(body, year)
            if e["id"] in posted:
                self.posted.add(a["id"])
            self._carry_x(posted, e["id"], a["id"])
        self.posted |= set(posted)
        if len(f.entries) > before:
            self.engine._log("observations.jsonl", {"t": stamp(self.now), "merged": sorted(e["dedupe"] for e in f.entries[before:])})
        self._save_meta()
        self._replicate(full_state=False)

    # ---------- deciding and posting (poster only)
    def _decide(self, targets):
        if self.role != "poster" or self.killed():
            return
        fetched = {}
        for t in targets:
            row = self.table.get(t, {})
            fetched[t] = [row[n]["obs"] if n in row and self.reachable(n) and n not in self.returned else {"error": "server not heard"} for n in self.order]
        before = digest(self.engine.state)
        self._number_suffix()
        self.engine.step(stamp(self.now), fetched)
        if digest(self.engine.state) != before:
            self._state_mark = None
            self._replicate(changed=targets)

    def _number_suffix(self):
        """Numbers given while the other server may be giving the same ones carry this server's mark: a mark in the posted list
        names a number, so one number must never mean two alerts."""
        self.engine.feed.suffix = "-s%d" % (self._rank(self.me) + 1) if self._lone() or not self.agreed else ""

    def _replicate(self, changed=None, full_state=True, base=None, to=None):
        f = self.engine.feed
        state = {t: self.engine.state[t] for t in (changed or []) if t in self.engine.state} if changed is not None else (self.engine.state if full_state else {})
        base = max(0, len(f.entries) - 5) if base is None else base
        msg = {"type": "record", "term": self.term, "base": base, "base_hash": digest(f.entries[base - 1]) if base else "", "entries": f.entries[base:],
               "head": digest(f.entries[-1]) if f.entries else "", "state": state, "posted": sorted(self.posted)}
        self._send(to, msg) if to else self._broadcast(msg)

    def _publish(self, alert, text, reply_to=None):
        """Tell the others first, then post, then tell them it is posted. If this server stops in between,
        the server that posts next finds an entry not marked as posted and posts it."""
        self._replicate(changed=[])
        self._post_entry(alert, text, reply_to)

    def _post_entry(self, alert, text, reply_to=None):
        try:
            ok = self.may_post() and self.post(self.channel, text, alert_id=alert["id"], reply_to=reply_to)
        except Exception:
            ok = False
        if ok is None:                                       # handed to a background sender; post_done() brings the answer
            self.pending.add(alert["id"])
        elif ok:
            self._mark_posted(alert["id"])
        return ok

    def _carry_x(self, their_posted, their_id, our_id):
        """X marks (qc.xpost) name the alert's number; when a merge renumbers an alert, its X mark follows it. So does the mark
        that it is never to be sent (_not_any_more), and that Telegram gave no answer about it."""
        self.posted |= {k + our_id for k in ("not:", "unsure:") if k + their_id in their_posted}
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
        self._at(now)
        self.pending.discard(alert_id)
        if ok:
            self._mark_posted(alert_id)

    def _retry_unposted(self):
        if self.role != "poster" or self.killed():
            return
        for e in self.engine.feed.entries:
            if e["id"] not in self.posted and e["id"] not in self.pending and e.get("type") not in ("also_posted_as", "reset", "note") \
                    and not self._not_any_more(e):
                if self._post_entry(e, render(e, self.cfg["feed_url"], self.cfg["evidence_base"]), e.get("corrects")) is False:
                    break                                    # Telegram is refusing: try again next round, do not queue up slow calls
        self._note_given_up()
        self._edit_joint()

    def _not_any_more(self, e):
        """A recorded text alert that has not reached the channel is not sent a day after it was recorded, nor while text alerts
        are private. That is final (a mark both servers hold), and the owner is told once. Nor is a correction of an alert that
        did not reach the channel. Key alerts are not affected."""
        orphan = e.get("type") == "correction" and self.given_up(e.get("corrects"))
        if e.get("code") != "J" and not orphan:
            return False
        if "not:" + e["id"] in self.posted:
            return True
        late, public = (e.get("published_utc") or "") < stamp(self.now - TEXT_EXPIRE), self.text_public()
        if not late and public is not False and not orphan:
            return public is None                                # the switch cannot be read right now: wait
        self._mark_posted("not:" + e["id"])
        self._private("NOT POSTED: %s was recorded but %s, and %s. It will not be sent.\n\n%s"
                      % (e["id"], "Telegram gave no answer when it was sent (look whether it is in the channel; it counts as posted)"
                         if "unsure:" + e["id"] in self.posted else "did not reach the channel",
                         "nor did the alert it corrects" if orphan else "that is more than a day ago" if late else "text alerts are private now",
                         render(e, self.cfg["feed_url"], self.cfg["evidence_base"]) + ": %s" % e.get("source_url")))
        return True

    def given_up(self, alert_id):
        """Is it certain that this recorded alert did not reach the channel and never will? Not while Telegram's answer is missing."""
        return "not:%s" % alert_id in self.posted and not {alert_id, "unsure:%s" % alert_id} & self.posted

    def _note_given_up(self):
        """An alert given up without having reached the channel does not count as posted (22 Dec 2026, docs/bar-free-judges-4.md, C). A
        signed note in the record says so: the record is what both servers, their judges and the public page read. Made only
        while every other server is heard, is sending nothing, and holds the same record and the same posted list: so none of
        them can know that it did arrive. Until then it counts as posted: a doubt never posts the news twice."""
        from .onepost import unsent_ids
        f, mark, marks = self.engine.feed, self._record_mark()[:2], self._marks()
        due = [e["id"] for e in f.entries if self.given_up(e["id"]) and e["id"] not in self.pending]
        due = [i for i in due if i not in unsent_ids(f.entries)] if due else []
        same = lambda p, i: self.alive(p) and i.get("marks") == marks and i.get("rec", [])[:2] == mark and i.get("sending") is False
        if not due or not all(same(p, self.info.get(p, {})) for p in self.peers):
            return
        self._number_suffix()
        for i in due:
            self.engine.note(i, "never_sent", "%s did not reach the channel and will not be sent." % i, {"never_sent": True}, stamp(self.now))
        self._replicate(changed=[])

    def _edit_joint(self):
        """Bar line G (Harvey, 11 Dec 2026): when the record notes that another organisation published the same statement
        (seen on its own page and held), the posted channel message is edited to name every such organisation, in the
        wording set in the configuration ("joint_statement_wording", from Alert quality). X is left as it is. Done by the
        posting server, once per name added (a mark in the shared posted list), so a change of server neither skips nor repeats it."""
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
