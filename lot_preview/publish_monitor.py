"""Read-only publication health. Only the owner writes the disposable heartbeat."""
from datetime import datetime, timedelta, timezone, UTC
import json
import time
import threading
import sqlite3

from .publish_data import readonly
from .publish_lock import owner_status
from .registry import stamp

BEIJING = timezone(timedelta(hours=8))


class Health:
    def __init__(self, publisher):
        self.pub = publisher
        self.path = publisher.lab.path.with_name("publisher-health.json")
        self.runner = None
        self.beat = self.scan = self.query = self.poll = None
        self.stopped = False
        self.next_write = 0
        self.mutex = threading.Lock()
        self.poll_failed = False
        self.expiry_failed = False

    def snapshot(self):
        return dict(expiryFailed=self.expiry_failed,pollFailed=self.poll_failed,beat=self.beat, scan=self.scan, query=self.query, poll=self.poll,
                    stopped=self.stopped, ready=bool(self.pub.vendor), halted=self.pub.halted)

    def flush(self, force=False):
        if not self.pub.owner:
            return
        with self.mutex:
            self._write(force)

    def _write(self, force):
        if not force and time.monotonic() < self.next_write:
            return
        self.next_write = time.monotonic()+5
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.snapshot()), encoding="ascii")
            tmp.replace(self.path)
        except OSError:
            # A missing or expired heartbeat is reported by the observer.
            pass

    def pulse(self):
        self.beat = stamp()
        self.flush()

    def status(self):
        p = self.pub
        if p.observer:
            present, live = owner_status(self.path.with_name("publisher.lock"))
            if not present:
                return dict(state="stopped", live=False)
            try:
                s = json.loads(self.path.read_text("ascii"))
                if not isinstance(s,dict) or set(s)!=set(self.snapshot()):
                    raise ValueError()
                for key in ("beat","scan","poll","query"):
                    if s[key] is not None:
                        if datetime.fromisoformat(s[key]).tzinfo is None:
                            raise ValueError()
            except (ValueError, OSError, TypeError, OverflowError):
                return dict(state="unknown", live=live)
        else:
            s, live = self.snapshot(), p.live
            if self.runner and not self.runner.is_alive():
                s["stopped"] = True
        if s["stopped"]:
            state = "stopped"
        elif not s["ready"]:
            state = "disabled"
        elif not s["beat"]:
            state = "starting"
        elif not 0 <= (datetime.now(UTC)-datetime.fromisoformat(s["beat"])).total_seconds() <= 60:
            state = "stale"
        elif s["halted"] and not live:
            state = "halted"
        else:
            state = "running"
        return dict(state=state, live=live, **s)

    def report(self):
        s = self.status()
        try:
            return self.counts(s)
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            return dict(**s, at=stamp(), countsUnavailable=True)

    def counts(self, s):
        now = datetime.now(BEIJING)
        start = now.replace(hour=0,minute=0,second=0,microsecond=0)
        bounds = tuple(t.astimezone(UTC).isoformat(timespec="microseconds")
                       for t in (start,start+timedelta(days=1)))
        with readonly(self.pub.lab.path.resolve()) as db:
            db.execute("BEGIN")
            success, errors, timeout = db.execute("""
                SELECT count(*) FILTER (WHERE result='success'),
                       count(*) FILTER (WHERE result!='success'),
                       count(*) FILTER (WHERE result='timeout')
                FROM tasks WHERE finished>=? AND finished<?""", bounds).fetchone()
            pending, waiting, oldest = db.execute("""
                SELECT count(*),count(*) FILTER (WHERE result='waiting'),
                       min(at) FROM tasks WHERE finished IS NULL""").fetchone()
            recovered,debug=db.execute("""SELECT
                count(*) FILTER(WHERE origin='auto' AND coalesce(json_extract(config,'$.recovery'),'')!=''),
                count(*) FILTER(WHERE origin='test' AND json_type(config,'$.response')='object')
                FROM tasks WHERE at>=? AND at<?""",bounds).fetchone()
            profiles = dict(db.execute("SELECT screen,data FROM profiles"))
        targets, lots = self.pub.lab.sources()
        from .display import virtual_id, blank
        for k,t in targets.items():
            raw = profiles.get(virtual_id(k))
            t["profile"] = json.loads(raw) if raw else blank()
        self.pub.decorate(dict(targets=targets,lots=lots))
        return dict(**s, at=stamp(), success=success, errors=errors, timeout=timeout,
                    recoveryCount=recovered,debugCount=debug,
                    waiting=waiting, pending=pending, overdue=bool(oldest and
                    (now-datetime.fromisoformat(oldest)).total_seconds()>=600),
                    enabled=sum(t["sendEnabled"] for t in targets.values()),
                    due=sum(t["due"] for t in targets.values()),
                    cooling=sum(t["cooling"] for t in targets.values()))
