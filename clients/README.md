# REST server and client

`ev_charger_server` serves the charger library over HTTP (JSON). `clients/ev_client.py`
is a command-line client for it (Python 3, standard library only).

## Run

```bash
scripts/run_tests.sh              # builds everything (build-cli/) and runs the tests
build-cli/ev_charger_server       # [database-file] [port] [bind-address], default chargers.db and 8080
clients/ev_client.py chargers
clients/ev_client.py demo ABB --budget 20
```

The server listens on 127.0.0.1 only and has no authentication. Set `EV_CHARGER_URL`
or pass `--url` to point the client elsewhere.

## Web page

Open the server's address in a browser (for example http://127.0.0.1:8080/) for a
point-and-click version of everything below: charger cards, a live battery and
cost chart, a simulated-clock control with Auto-run, and the receipt. The page is
`web/index.html`, built into the server.

## Telemetry collector

`clients/ev_telemetry.py` watches one charger and records a sample per poll: state,
battery %, energy (kWh), cost and any new notification events. It prints a live table,
can write CSV and JSON Lines files, and ends with a summary.

```bash
clients/ev_telemetry.py ABB                              # watch a session someone else runs
clients/ev_telemetry.py ABB --advance 120 --kw 150       # step the simulated clock itself
clients/ev_telemetry.py BTC --csv btc.csv --jsonl btc.jsonl
```

The server reports no power and its clock is simulated, so power (kW) appears only with
`--advance`, worked out from the energy added per step (the ABB taper shows as 150 kW
dropping to 75 kW above 80%). Each sample is checked: battery and energy never fall,
battery stays within 0-100%, and cost equals `session_fee + kWh x price_per_kwh`.
Exit code 0 means every check passed, 2 means a check failed, 1 means no server or no session.

### Browser dashboard

`clients/ev_telemetry_web.py` is the same collector with a web page on top.

```bash
build-cli/ev_charger_server &            # the charger server, port 8080
clients/ev_telemetry_web.py              # dashboard on http://127.0.0.1:8090/
```

Open http://127.0.0.1:8090/ and pick a charger. **Run a charge** starts a session, steps the
simulated clock and stops it, then checks the receipt. **Watch a session** only reads a session
someone else is running (a curl script, the web page, a test). The page shows the latest
reading, live battery, power and cost charts (hover or use the arrow keys to read any sample),
the check results, events, the receipt, a table of every sample and a CSV download. Options:
`--url` for the charger server, `--port` (8090), `--bind` (127.0.0.1, no authentication).

### Stand-in charger for fault testing

`clients/fake_charger.py --port 8199 --fault drop-battery` is a small fake of the charger server
(one charger, ABB) that lies on purpose, so the telemetry checks can be shown to catch it. Faults:
`none`, `drop-battery`, `drop-energy`, `bad-cost`, `over-100`, `receipt-mismatch`, `xss`. Point either
telemetry program at it with `--url http://127.0.0.1:8199`. The test cases are in
[docs/EV-Charger-QA-Telemetry-System.docx](../docs/EV-Charger-QA-Telemetry-System.docx).

## Endpoints

| Method | Path | Does |
|---|---|---|
| GET | `/health` | `{"status":"ok"}` |
| GET | `/chargers` | List charger models and whether each is in use |
| GET | `/chargers/{name}` | One charger model |
| POST | `/chargers/{name}/session` | Start a paid charge. Body: `budget` (required), `card_balance` (100), `battery_percent` (20), `battery_capacity_kwh` (60) |
| GET | `/chargers/{name}/session` | What the app screen shows, plus notification events |
| POST | `/chargers/{name}/session/advance` | Move the simulated clock. Body: `seconds` (required), `requested_kw` (150) |
| DELETE | `/chargers/{name}/session` | Stop, settle payment, return the receipt |

Names with spaces must be URL-encoded (`Generic%2011%20kW`). One session per charger at a time.

| Status | Meaning |
|---|---|
| 201 | Session started |
| 400 | Missing or invalid field, or bad JSON |
| 402 | Card declined |
| 404 | No such charger, or no session on it |
| 409 | Charger already has a session, or is unavailable |

## curl example

```bash
curl -X POST localhost:8080/chargers/ABB/session -d '{"budget": 20}'
curl -X POST localhost:8080/chargers/ABB/session/advance -d '{"seconds": 120}'
curl -X DELETE localhost:8080/chargers/ABB/session
```

Sessions live in the server's memory and are lost on restart. The REST tests are the `rest` group (22 tests).
