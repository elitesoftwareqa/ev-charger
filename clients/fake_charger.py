#!/usr/bin/env python3
"""A stand-in charger server for testing the telemetry tools. Standard library only.

  fake_charger.py --port 8199 --fault drop-battery

It speaks just enough of the ev_charger_server REST API (one charger called ABB,
$0.45/kWh, 150 kW, 60 kWh battery) for ev_telemetry.py and ev_telemetry_web.py, and
can lie on purpose so the telemetry checks can be shown to catch it.

Faults (each one starts on the third advance step):
  none              behaves correctly
  drop-battery      battery percent goes down
  drop-energy       energy delivered goes down
  bad-cost          cost is $1.00 too high
  over-100          battery reads above 100 percent
  receipt-mismatch  the final receipt charges a different amount
  xss               a notification event name contains HTML
"""
import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

PRICE, MAX_KW, CAPACITY = 0.45, 150.0, 60.0
FAULTS = ("none", "drop-battery", "drop-energy", "bad-cost", "over-100",
          "receipt-mismatch", "xss")


class State:
    def __init__(self, fault):
        self.fault, self.session = fault, None

    def view(self):
        s = self.session
        pct = s["start_pct"] + 100.0 * s["kwh"] / CAPACITY
        cost, kwh = s["kwh"] * PRICE, s["kwh"]
        if s["steps"] >= 3:
            if self.fault == "drop-battery":
                pct -= 20
            elif self.fault == "drop-energy":
                kwh -= 8
            elif self.fault == "bad-cost":
                cost += 1.0
            elif self.fault == "over-100":
                pct = 101.5
        full = pct >= 100.0 and self.fault not in ("over-100", "drop-battery")
        events = ["ChargingStarted"] + (["BatteryFull"] if full else [])
        if self.fault == "xss" and s["steps"] >= 3:
            events.append("<img src=x onerror=alert(1)>")
        return {"battery_percent": min(pct, 100.0) if full else pct,
                "charger_state": "finished" if full else "charging",
                "charging": not full, "connected": True, "cost_so_far": round(cost, 6),
                "energy_delivered_kwh": kwh, "events": events, "session_active": True}


def make_handler(state):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _route(self):
            parts = [unquote(p) for p in urlsplit(self.path).path.strip("/").split("/")]
            body = {}
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                body = json.loads(self.rfile.read(n))
            return parts, body

        def _info(self):
            return {"in_use": state.session is not None, "max_power_kw": MAX_KW, "name": "ABB",
                    "price_per_kwh": PRICE, "session_fee": 0.0, "taper_above_percent": 100.0,
                    "taper_factor": 1.0, "type": "abb"}

        def do_GET(self):
            parts, _ = self._route()
            if parts == ["health"]:
                return self._send(200, {"status": "ok"})
            if parts == ["chargers"]:
                return self._send(200, [self._info()])
            if parts == ["chargers", "ABB"]:
                return self._send(200, self._info())
            if parts == ["chargers", "ABB", "session"] and state.session:
                return self._send(200, state.view())
            self._send(404, {"error": "no session on charger: ABB" if parts[:1] == ["chargers"] else "not found"})

        def do_POST(self):
            parts, body = self._route()
            if parts == ["chargers", "ABB", "session"]:
                if state.session:
                    return self._send(409, {"error": "charger already has a session"})
                state.session = {"start_pct": float(body.get("battery_percent", 20)), "kwh": 0.0,
                                 "steps": 0, "start_kwh": CAPACITY * body.get("battery_percent", 20) / 100}
                return self._send(201, state.view())
            if parts == ["chargers", "ABB", "session", "advance"] and state.session:
                s = state.session
                room = CAPACITY * (100 - s["start_pct"]) / 100 - s["kwh"]
                s["kwh"] += max(0.0, min(room, MAX_KW * float(body["seconds"]) / 3600))
                s["steps"] += 1
                return self._send(200, state.view())
            self._send(404, {"error": "not found"})

        def do_DELETE(self):
            parts, _ = self._route()
            if parts == ["chargers", "ABB", "session"] and state.session:
                s, v = state.session, state.view()
                state.session = None
                charged = s["kwh"] * PRICE + (2.0 if state.fault == "receipt-mismatch" else 0.0)
                return self._send(200, {"events": v["events"] + ["ChargingStopped"], "receipt": {
                    "amount_charged": charged, "amount_released": 100 - charged,
                    "energy_after_kwh": s["start_kwh"] + s["kwh"], "energy_before_kwh": s["start_kwh"],
                    "energy_delivered_kwh": s["kwh"], "energy_matches": True, "paid": True}})
            self._send(404, {"error": "no session on charger: ABB"})
    return H


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--port", type=int, default=8199)
    p.add_argument("--fault", choices=FAULTS, default="none")
    a = p.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(State(a.fault)))
    print(f"fake charger on http://127.0.0.1:{a.port}/  fault={a.fault}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
