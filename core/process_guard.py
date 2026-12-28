"""Independent local supervisor. Never writes business state or calls ingress/vendor."""
import argparse
import datetime as dt
import http.client
import json
import os
from pathlib import Path
import socket
import sqlite3
import ssl
import subprocess
import time
from contextlib import closing

PORTS = {"ingress": 28081, "sandbox": 28082, "admin-https": 28443,
         "review": 28083, "screen-status": None}
STATE = Path("/run/parkbeam-guard/state.json")
HEART = Path("/var/lib/parkbeam-publication/publisher-health.json")
POLL = Path("/var/lib/parkbeam-screen-status/status.sqlite")
GRACE, WINDOW, GAP, COOLDOWN = 100, 80, 65, 600


def unit(name):
    if name not in PORTS:
        raise ValueError("unknown service")
    return "parkbeam-" + name + ".service"


def running(name):
    fields = "MainPID,InvocationID,ActiveState,SubState,ActiveEnterTimestampMonotonic,Job"
    output = subprocess.check_output(["systemctl", "show", "-p", fields, unit(name)],
                                     timeout=3, text=True)
    s = dict(x.split("=", 1) for x in output.splitlines())
    if (s["ActiveState"] != "active" or s["SubState"] != "running" or
            s.get("Job") or not s["InvocationID"] or int(s["MainPID"]) < 2):
        return None
    return (s["InvocationID"], int(s["MainPID"]), int(s["ActiveEnterTimestampMonotonic"])/1e6)


def switches(pid):
    # Main thread only. Uvicorn ticks every ~100 ms, poller sleeps in 1 s steps.
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("voluntary_ctxt_switches:"):
            return int(line.split()[1])
    raise ValueError("missing scheduler counter")


def listeners():
    return {int(s[1].split(":")[1], 16) for line in Path("/proc/net/tcp").read_text().splitlines()[1:]
            if (s := line.split())[3] == "0A"}


def web(name):
    # Fixed loopback destination. No cookies, redirects, login, business API or POST.
    if name not in ("sandbox","admin-https"):
        raise ValueError("not a management endpoint")
    tls = name == "admin-https"
    host = "console.example.invalid" if tls else "127.0.0.1"
    port = PORTS[name]
    request = f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n"
    if tls:
        ctx = ssl.create_default_context(cafile="/etc/parkbeam-admin/https/server.crt")
    try:
        with socket.create_connection(("127.0.0.1",port),timeout=3) as sock:
            with (ctx.wrap_socket(sock,server_hostname=host) if tls else sock) as stream:
                stream.sendall(request.encode("ascii"))
                with http.client.HTTPResponse(stream) as response:
                    response.begin()
                    return response.status
    except ssl.SSLError:
        raise
    except (TimeoutError, ConnectionError):
        return 0


def publisher():
    with os.fdopen(os.open(HEART, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        h = json.loads(f.read(4096))
    if h["halted"] or not h["ready"]:
        return "protected"
    if h["stopped"]:
        return "stopped"
    return h["beat"] or "starting"


def poll_limit():
    with closing(sqlite3.connect(POLL.as_uri()+"?mode=ro", uri=True, timeout=.3)) as db:
        row = db.execute("SELECT info FROM poll_health WHERE id=1").fetchone()
    if row:
        h = json.loads(row[0])
        if h["limited"]:
            return dt.datetime.fromisoformat(h["next"]).timestamp()
    return 0


def sample(name, ident):
    s = {"ticks": switches(ident[1]), "listening": True, "http": None,
         "beat": None, "limited": False}
    if PORTS[name]:
        s["listening"] = PORTS[name] in listeners()
    if name in ("sandbox", "admin-https"):
        try:
            s["http"] = web(name)
        except (ssl.SSLError, OSError, http.client.HTTPException) as error:
            print(name, "web check unavailable", type(error).__name__)
    if name == "admin-https":
        try:
            s["beat"] = publisher()
        except (ValueError, OSError, KeyError, TypeError) as error:
            print(name, "heartbeat unavailable", type(error).__name__)
    if name == "screen-status":
        try:
            s["limited"] = poll_limit() > time.time()
        except (ValueError, sqlite3.Error, KeyError, TypeError):
            print(name, "unknown vendor cooldown")
            s["limited"] = True
    return s


def evaluate(prev, ident, s, now):
    last = [t for t in prev.get("actions", []) if 0 <= now-t < 3600]
    same = (prev.get("invocation") == ident[0] and prev.get("pid") == ident[1]
            and 0 < now-prev["at"] <= GAP)
    old = prev if same else {}
    faults = []
    if not s["listening"]:
        faults.append("no-listener")
    if s["http"] == 0:
        faults.append("management-timeout")
    if old.get("ticks") == s["ticks"]:
        faults.append("main-stalled")
    if s["beat"] not in (None, "protected") and s["beat"] == old.get("beat"):
        faults.append("publisher-stalled")
    if s["limited"] or now-ident[2] < GRACE:
        faults.clear()
    since = {k: old.get("since", {}).get(k, now) for k in faults}
    state = dict(s, invocation=ident[0], pid=ident[1], at=now, actions=last, since=since)
    due = [k for k in faults if now-since[k] >= WINDOW]
    if due and (len(last)>=2 or (last and now-last[-1] < COOLDOWN)):
        state["suppressed"] = True
        return state, []
    return state, due


def save(data):
    temp = STATE.with_suffix(".new")
    temp.write_text(json.dumps(data, sort_keys=True))
    os.replace(temp, STATE)


def recover(name, ident, data):
    # Revalidate the same invocation; never start an inactive/manual-stop unit.
    if running(name) != ident:
        return
    s = data[name]
    if name == "screen-status" and poll_limit() > time.time():
        return
    if "publisher-stalled" in s["due"] and publisher() != s["beat"]:
        return
    if "main-stalled" in s["due"] and len(s["due"]) == 1 and switches(ident[1]) != s["ticks"]:
        return
    if running(name) != ident:
        return
    s["actions"].append(time.monotonic())
    s["since"] = {}
    save(data)
    print("recover", unit(name), s["due"], flush=True)
    subprocess.run(["systemctl", "--no-block", "--job-mode=fail", "try-restart", unit(name)],
                   check=True, timeout=5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--observe", action="store_true")
    parser.parse_args()
    observe = True  # repository build is read-only
    data = {} if observe or not STATE.exists() else json.loads(STATE.read_text())
    errors = 0
    for name in PORTS:
        try:
            ident = running(name)
            if not ident:
                print(name, "inactive or changing")
                continue
            s = sample(name, ident)
            state, due = evaluate(data.get(name, {}), ident, s, time.monotonic())
            state["due"] = due
            data[name] = state
            if observe or state["since"]:
                print(name, s, list(state["since"]), "limited" if state.get("suppressed") else "")
            if due and not observe:
                recover(name, ident, data)
        except Exception as error:
            errors += 1
            print(name, "guard check unavailable", type(error).__name__)
    if not observe:
        save(data)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
