#!/usr/bin/env python3
"""Browser dashboard for charger telemetry. Standard library only.

  ev_telemetry_web.py [--url http://127.0.0.1:8080] [--port 8090]

Open http://127.0.0.1:8090/ . The dashboard can either run a whole charge itself
(start a session, step the simulated clock, stop, check the receipt) or watch a session
someone else is running. It draws battery, power and cost live and runs the same checks
as ev_telemetry.py. Listens on 127.0.0.1 only, with no authentication.
"""
import argparse
import csv
import io
import json
import os
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from ev_client import ApiError, EvChargerClient
from ev_telemetry import FIELDS, check

HERE = os.path.dirname(os.path.abspath(__file__))
WATCH_WAIT_SECONDS = 60


class Run:
    """One telemetry run at a time, executed on a background thread."""

    def __init__(self, client):
        self.client = client
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread = None
        self.state = self._blank("idle")

    @staticmethod
    def _blank(status):
        return {"status": status, "mode": None, "charger": None, "info": None,
                "samples": [], "problems": [], "events": [], "transitions": [],
                "receipt": None, "error": None, "note": None}

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.state))

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, cfg):
        with self.lock:
            if self.running():
                raise ValueError("a run is already in progress")
            self.state = self._blank("running")
            self.state.update(mode=cfg["mode"], charger=cfg["charger"])
            self.stop_event.clear()
            self.thread = threading.Thread(target=self._work, args=(cfg,), daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_event.set()

    def _set(self, **kw):
        with self.lock:
            self.state.update(kw)

    def _work(self, cfg):
        c, name, drive = self.client, cfg["charger"], cfg["mode"] == "drive"
        started = stopped = False
        try:
            info = c.charger(name)
            price, fee = info["price_per_kwh"], info["session_fee"]
            self._set(info=info)
            if drive:
                cur = c.start(name, cfg["budget"], cfg["battery_percent"])
                started = True
            else:
                cur = self._wait_for_session(name)
                if cur is None:
                    self._set(status="error",
                              error=f"no session on {name} after {WATCH_WAIT_SECONDS} s")
                    return
            sim = 0.0 if drive else None
            prev, seen = None, set()
            while True:
                kw = None
                if prev is not None:
                    if drive:
                        cur = c.advance(name, cfg["step"], cfg["kw"])
                        sim += cfg["step"]
                        kw = (cur["energy_delivered_kwh"] - prev["energy_delivered_kwh"]) \
                            / (cfg["step"] / 3600.0)
                    else:
                        cur = c.status(name)
                self._record(cur, prev, sim, kw, seen, price, fee)
                if not cur["session_active"] or not cur["charging"]:
                    break
                prev = cur
                if self.stop_event.wait(cfg["interval"]):
                    self._set(note="stopped by you")
                    break
            if drive:
                out = c.stop(name)
                stopped = True
                self._finish_receipt(out)
            self._set(status="done")
        except ApiError as e:
            if not drive and e.status == 404 and self.state["samples"]:
                self._set(status="done", note="session was closed by whoever ran it")
            else:
                self._set(status="error", error=str(e))
        finally:
            if started and not stopped:  # never leave a session holding the charger
                try:
                    c.stop(name)
                except ApiError:
                    pass

    def _wait_for_session(self, name):
        waited = 0.0
        while waited < WATCH_WAIT_SECONDS and not self.stop_event.is_set():
            try:
                return self.client.status(name)
            except ApiError as e:
                if e.status != 404:
                    raise
            self.stop_event.wait(0.5)
            waited += 0.5
        return None

    def _record(self, cur, prev, sim, kw, seen, price, fee):
        new_events = [e for e in cur.get("events", []) if e not in seen]
        seen.update(new_events)
        found = check(prev, cur, price, fee)
        with self.lock:
            s = self.state
            n = len(s["samples"]) + 1
            if prev is not None and cur["charger_state"] != prev["charger_state"]:
                s["transitions"].append(f"{prev['charger_state']} to {cur['charger_state']}")
            s["events"].extend(new_events)
            s["problems"].extend(f"sample {n}: {m}" for m in found)
            s["samples"].append({
                "n": n, "time": datetime.now(timezone.utc).strftime("%H:%M:%S"),
                "sim_seconds": sim, "state": cur["charger_state"],
                "battery_percent": cur["battery_percent"],
                "energy_kwh": cur["energy_delivered_kwh"], "cost": cur["cost_so_far"],
                "power_kw": kw, "events": ";".join(new_events), "problems": found})

    def _finish_receipt(self, out):
        r = out["receipt"]
        with self.lock:
            s = self.state
            s["receipt"] = r
            for e in out.get("events", []):
                if e not in s["events"]:
                    s["events"].append(e)
            last = s["samples"][-1] if s["samples"] else None
            if not r.get("energy_matches", False):
                s["problems"].append("receipt: energy before/after does not match energy delivered")
            if not r.get("paid", False):
                s["problems"].append("receipt: charge was not marked paid")
            if last and abs(r["amount_charged"] - last["cost"]) > 0.005:
                s["problems"].append(f"receipt: charged ${r['amount_charged']:.2f} but last "
                                     f"telemetry cost was ${last['cost']:.2f}")

    def csv_text(self):
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for s in self.snapshot()["samples"]:
            w.writerow({**s, "energy_kwh": s["energy_kwh"]})
        return buf.getvalue()


def number(body, key, default, lo, hi):
    value = body.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
        raise ValueError(f"{key} must be a number from {lo:g} to {hi:g}")
    return float(value)


def make_handler(run, client):
    page = os.path.join(HERE, "telemetry_dashboard.html")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *a):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % a))

        def _send(self, code, body, ctype="application/json", extra=None):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj))

        def do_GET(self):
            path = urlsplit(self.path).path  # ignore any ?query
            if path in ("/", "/index.html"):
                with open(page, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            elif path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
            elif path == "/api/chargers":
                try:
                    self._json(200, client.chargers())
                except ApiError as e:
                    self._json(502, {"error": str(e)})
            elif path == "/api/run":
                self._json(200, run.snapshot())
            elif path == "/api/run.csv":
                self._send(200, run.csv_text(), "text/csv; charset=utf-8",
                           {"Content-Disposition": 'attachment; filename="telemetry.csv"'})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("body must be a JSON object")
                path = urlsplit(self.path).path
                if path == "/api/stop":
                    run.stop()
                    return self._json(200, {"ok": True})
                if path != "/api/run":
                    return self._json(404, {"error": "not found"})
                mode = body.get("mode", "drive")
                charger = body.get("charger")
                if mode not in ("drive", "watch") or not isinstance(charger, str) or not charger:
                    raise ValueError("mode must be drive or watch, and charger is required")
                cfg = {"mode": mode, "charger": charger,
                       "interval": number(body, "interval", 0.5, 0.05, 10),
                       "budget": number(body, "budget", 20, 0.01, 10000),
                       "battery_percent": number(body, "battery_percent", 20, 0, 100),
                       "step": number(body, "step", 120, 1, 3600),
                       "kw": number(body, "kw", 150, 0.1, 1000)}
                run.start(cfg)
                self._json(202, {"ok": True})
            except (ValueError, json.JSONDecodeError) as e:
                self._json(409 if "in progress" in str(e) else 400, {"error": str(e)})

    return Handler


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--url", default=os.environ.get("EV_CHARGER_URL", "http://127.0.0.1:8080"),
                   help="the ev_charger_server to read from")
    p.add_argument("--port", type=int, default=8090)
    p.add_argument("--bind", default="127.0.0.1")
    args = p.parse_args(argv)
    client = EvChargerClient(args.url)
    run = Run(client)
    srv = ThreadingHTTPServer((args.bind, args.port), make_handler(run, client))
    print(f"Telemetry dashboard on http://{args.bind}:{args.port}/  (charger server {args.url})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        run.stop()
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
