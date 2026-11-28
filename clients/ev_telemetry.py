#!/usr/bin/env python3
"""Telemetry collector for one charger on the ev_charger_server. Standard library only.

  ev_telemetry.py ABB                          # watch a session someone else is running
  ev_telemetry.py ABB --advance 60 --kw 150    # also move the simulated clock 60 s per sample
  ev_telemetry.py ABB --csv abb.csv --jsonl abb.jsonl

The server has no power reading and its clock is simulated, so a plain watch records
battery %, energy, cost and state per sample. With --advance the collector steps the
clock itself, which lets it work out power (kW) from the energy added per step.

Each sample is checked: battery and energy must never go down, battery must stay in
0-100, and cost must equal session_fee + energy * price_per_kwh. A summary and the
list of any problems print when the session ends. Exit code 0 means no problems,
2 means at least one check failed, 1 means the server could not be reached.

The server address comes from --url or EV_CHARGER_URL (default http://127.0.0.1:8080).
"""
import argparse
import csv
import json
import os
import sys
import time
from datetime import datetime, timezone

from ev_client import ApiError, EvChargerClient

FIELDS = ["time", "sim_seconds", "state", "battery_percent", "energy_kwh",
          "cost", "power_kw", "events"]
EPS = 1e-6


def wait_for_session(client, name, wait):
    """Return the first status once a session exists, or None if --wait runs out."""
    deadline = time.monotonic() + wait
    while True:
        try:
            return client.status(name)
        except ApiError as e:
            if e.status != 404:
                raise
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.5)


def check(prev, cur, price, fee):
    """Return a list of problems found in this sample (prev may be None)."""
    bad = []
    if not 0.0 <= cur["battery_percent"] <= 100.0 + EPS:
        bad.append(f"battery {cur['battery_percent']:.2f}% is outside 0-100")
    expected = fee + cur["energy_delivered_kwh"] * price
    if abs(cur["cost_so_far"] - expected) > 0.005:
        bad.append(f"cost ${cur['cost_so_far']:.4f} but fee + kWh x price = ${expected:.4f}")
    if prev:
        if cur["battery_percent"] < prev["battery_percent"] - EPS:
            bad.append(f"battery fell {prev['battery_percent']:.2f}% -> {cur['battery_percent']:.2f}%")
        if cur["energy_delivered_kwh"] < prev["energy_delivered_kwh"] - EPS:
            bad.append(f"energy fell {prev['energy_delivered_kwh']:.3f} -> "
                       f"{cur['energy_delivered_kwh']:.3f} kWh")
        if cur["cost_so_far"] < prev["cost_so_far"] - EPS:
            bad.append(f"cost fell ${prev['cost_so_far']:.2f} -> ${cur['cost_so_far']:.2f}")
    return bad


def summarise(rows, problems, transitions, events, ended):
    print("\nSummary")
    if not rows:
        print("  no samples")
        return
    first, last = rows[0], rows[-1]
    kws = [r["power_kw"] for r in rows if r["power_kw"] is not None]
    print(f"  samples        {len(rows)}   ({'session ended' if ended else 'stopped early'})")
    if last["sim_seconds"] is not None:
        print(f"  simulated time {last['sim_seconds']:g} s")
    print(f"  battery        {first['battery_percent']:.1f}% -> {last['battery_percent']:.1f}%")
    print(f"  energy         {last['energy_kwh']:.3f} kWh")
    print(f"  cost           ${last['cost']:.2f}")
    if kws:
        print(f"  power          average {sum(kws) / len(kws):.1f} kW, peak {max(kws):.1f} kW")
    print(f"  state changes  {' | '.join(transitions) if transitions else 'none'}")
    print(f"  events         {', '.join(events) if events else 'none'}")
    if problems:
        print(f"  CHECKS FAILED  {len(problems)}")
        for p in problems:
            print(f"    - {p}")
    else:
        print("  checks         all passed")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("name", help="charger model, for example ABB")
    p.add_argument("--url", default=os.environ.get("EV_CHARGER_URL", "http://127.0.0.1:8080"))
    p.add_argument("--interval", type=float, default=1.0, help="real seconds between samples")
    p.add_argument("--advance", type=float, metavar="SECONDS",
                   help="step the simulated clock this many seconds per sample")
    p.add_argument("--kw", type=float, help="requested kW for each --advance step")
    p.add_argument("--max-samples", type=int, default=0, help="stop after this many (0 = no limit)")
    p.add_argument("--wait", type=float, default=30.0,
                   help="seconds to wait for a session to exist (default 30)")
    p.add_argument("--csv", help="write samples to this CSV file")
    p.add_argument("--jsonl", help="write one JSON object per sample to this file")
    args = p.parse_args(argv)

    client = EvChargerClient(args.url)
    csv_file = jsonl_file = writer = None
    rows, problems, transitions, events = [], [], [], []
    ended = False
    try:
        info = client.charger(args.name)
        price, fee = info["price_per_kwh"], info["session_fee"]
        print(f"{args.name}: up to {info['max_power_kw']:g} kW, ${price:.2f}/kWh, "
              f"session fee ${fee:.2f}")

        cur = wait_for_session(client, args.name, args.wait)
        if cur is None:
            print(f"error: no session on {args.name} after {args.wait:g} s", file=sys.stderr)
            return 1

        if args.csv:
            csv_file = open(args.csv, "w", newline="")
            writer = csv.DictWriter(csv_file, fieldnames=FIELDS)
            writer.writeheader()
        if args.jsonl:
            jsonl_file = open(args.jsonl, "w")

        print(f"{'time':<10}{'sim s':>8}  {'state':<10}{'battery':>9}{'kWh':>9}{'cost':>8}{'kW':>8}  events")
        prev, sim, seen = None, 0.0 if args.advance else None, set()
        while True:
            kw = None
            if prev is not None and args.advance:
                cur = client.advance(args.name, args.advance, args.kw)
                sim += args.advance
                kw = (cur["energy_delivered_kwh"] - prev["energy_delivered_kwh"]) / (args.advance / 3600.0)
            elif prev is not None:
                cur = client.status(args.name)

            new_events = [e for e in cur.get("events", []) if e not in seen]
            seen.update(new_events)
            events.extend(new_events)
            if prev is not None and cur["charger_state"] != prev["charger_state"]:
                transitions.append(f"{prev['charger_state']}->{cur['charger_state']}")
            found = check(prev, cur, price, fee)
            problems.extend(f"sample {len(rows) + 1}: {msg}" for msg in found)

            row = {"time": datetime.now(timezone.utc).strftime("%H:%M:%S"),
                   "sim_seconds": sim, "state": cur["charger_state"],
                   "battery_percent": cur["battery_percent"],
                   "energy_kwh": cur["energy_delivered_kwh"], "cost": cur["cost_so_far"],
                   "power_kw": kw, "events": ";".join(new_events)}
            rows.append(row)
            print(f"{row['time']:<10}{'-' if sim is None else format(sim, 'g'):>8}  "
                  f"{row['state']:<10}{row['battery_percent']:>8.1f}%{row['energy_kwh']:>9.3f}"
                  f"{row['cost']:>8.2f}{'-' if kw is None else format(kw, '.1f'):>8}  "
                  f"{', '.join(new_events)}")
            if writer:
                writer.writerow(row)
                csv_file.flush()
            if jsonl_file:
                jsonl_file.write(json.dumps({**row, "problems": found}) + "\n")
                jsonl_file.flush()

            if not cur["session_active"] or not cur["charging"]:
                ended = True
                break
            prev = cur
            if args.max_samples and len(rows) >= args.max_samples:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\ninterrupted")
    except ApiError as e:
        if e.status == 404 and rows:
            ended = True  # the session was stopped and removed while we watched
            transitions.append("session closed")
        else:
            print(f"error: {e}", file=sys.stderr)
            return 1
    finally:
        for f in (csv_file, jsonl_file):
            if f:
                f.close()

    summarise(rows, problems, transitions, events, ended)
    return 2 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
