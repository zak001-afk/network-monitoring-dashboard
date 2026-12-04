# Network Monitoring Dashboard

A self-built network monitoring system (BTS Réseaux Informatiques project). It checks
devices and services on a network, shows their state on a live web dashboard, keeps a
history of incidents, and sends an alert when something goes down or comes back.

**Status: phase 2** (availability and performance monitoring with graphs, secure login,
email alerts). See [docs/roadmap.md](docs/roadmap.md) for what comes next (SNMP,
discovery, anomaly detection, HTTPS reverse proxy, ...).

## How it works

```
 devices / servers                +-------------+       +-----------+
 (ping, TCP port)  <------------- |  collector  | ----> |  SQLite   |
                                  +-------------+       |  database |
                                         |              +-----------+
                                   email alerts               ^
                                                              |
 browser  <--- HTTP (JSON + static page) ---  API (FastAPI) --+
```

- **collector** (`nmd/collector.py`): every few seconds, checks each device and stores the
  result. A ping check sends a burst of 4 packets and records latency, **packet loss** and
  **jitter**. A device is marked DOWN only after several failed checks in a row, which avoids
  false alarms from a single lost packet. A device that answers but is slow or lossy is
  marked **DEGRADED** (yellow). Alerts are sent only when the state changes.
- **API** (`nmd/api.py`): login, device management, status, history and incidents.
- **dashboard** (`dashboard/`): plain HTML/CSS/JS page served by the API. Click a device to see
  latency, jitter, packet loss and uptime graphs (1 hour, 24 hours, 7 days). The charts are
  drawn by a small SVG library in `dashboard/charts.js`, with no outside dependencies.
- **database**: SQLite file (standard library, no extra server needed in phase 1).

More detail in [docs/architecture.md](docs/architecture.md).

## Security built in from the start

- Passwords hashed with scrypt and a random salt per user; minimum 10 characters.
- Login tokens are signed and expire; the user is re-checked on every request, so
  deleting a user or changing a role takes effect immediately.
- Two roles: `admin` (manage devices) and `viewer` (read only).
- Login lockout: 5 failed attempts per client and username, then 5 minutes locked.
- No default account: the first admin is created from the command line.
- Host names are validated and `ping` runs without a shell, so input cannot inject commands.
- All database queries are parameterised; the dashboard never uses `innerHTML`.
- Security headers on every response, including a strict Content-Security-Policy.
- The signing key must be set (32+ characters) or the API refuses to start.

HTTPS, firewall rules and a reverse proxy come in a later phase. Until then, only use it
on a trusted lab network (the Docker setup only listens on `127.0.0.1`).

## Run with Docker

Requires Docker with Compose.

```bash
cp .env.example .env
# put a long random value in NMD_SECRET_KEY:
python -c "import secrets; print(secrets.token_urlsafe(48))"

docker compose up -d --build

# create the first admin (asks for a password)
docker compose run --rm api python -m nmd.create_user admin --role admin
```

Open <http://127.0.0.1:8000>, sign in, and add devices.

## Run without Docker

Requires Python 3.10+ (on Windows, tick **Add python.exe to PATH** in the installer) and
the `ping` command. The app reads settings from the `.env` file in the project folder.

On Windows, after the one-time setup below, you can double-click **`start-dashboard.cmd`**
instead of starting the two programs by hand. It opens the collector and the API in two
windows and opens <http://127.0.0.1:8000>. Close those two windows to stop them.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows (cmd)   |   Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

copy .env.example .env           # Windows         |   Linux/macOS: cp .env.example .env
# edit .env and set NMD_SECRET_KEY (generate one with the command below)
python -c "import secrets; print(secrets.token_urlsafe(48))"

python -m nmd.create_user admin --role admin
```

Then start the two programs, each in its own terminal (activate the virtual environment
in both):

```bash
python -m nmd.collector
uvicorn nmd.api:create_app --factory --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>.

## Performance monitoring (degraded status)

A device is **degraded** when it still answers but, for `NMD_DEGRADED_THRESHOLD` checks in a
row, its average latency is above the latency limit or its packet loss is above the loss
limit. It returns to normal on the first good check. Alert emails are sent for `DEGRADED` and
`NORMAL` as well as `DOWN` and `RECOVERED`.

- Defaults: 100 ms latency, 20 % loss (each check sends 4 pings, so one lost packet is 25 %).
  Change them in `.env` (`NMD_LATENCY_WARN_MS`, `NMD_LOSS_WARN_PCT`, `NMD_DEGRADED_THRESHOLD`).
- Admins can set different limits per device in the device's graph view (a satellite link
  can be allowed 800 ms, for example). An empty box means "use the default".
- On Windows, `ping` reports whole milliseconds only, so jitter looks coarse there. On Linux
  it is accurate.

## Updating from an earlier version

```bash
git pull
pip install -r requirements.txt     # inside your virtual environment
```

Then stop and restart the collector and the web server. The database is upgraded
automatically on start; your devices, users and history are kept.

## Email alerts

Fill in the `NMD_SMTP_*` and `NMD_ALERT_*` variables in `.env`. With Gmail, use
`smtp.gmail.com`, port `587`, and an **app password** (not your normal password).
If `NMD_SMTP_HOST` is empty, alerts are only written to the collector log.

## Tests

```bash
python -m pytest
```

The tests cover password hashing, tokens, login lockout, host validation, ping output
parsing (including loss and jitter), the DOWN/RECOVERED and DEGRADED/NORMAL logic (including
false-alarm protection), the graph data queries, the upgrade of an older database, and the
HTTP API (login, roles, device management, metrics and security headers).

## Demo idea

1. Add your router, a server and a web service (TCP port 80).
2. Shut one down. After `NMD_FAIL_THRESHOLD` checks the dashboard turns red and the alert email arrives.
3. Start it again. The dashboard turns green and a recovery email reports how long it was down.
4. Degrade a link on purpose (for example, on a Linux VM: `sudo tc qdisc add dev eth0 root netem delay 200ms loss 30%`,
   removed with `sudo tc qdisc del dev eth0 root`). The device turns yellow and the graphs show
   the latency and loss rising.

## Project layout

```
nmd/         Python code (collector, API, database, security, alerts)
dashboard/   web page (HTML, CSS, JavaScript)
tests/       automated tests
docs/        architecture and roadmap (add your network diagram and report here)
```

## Known limits of phase 1

- SQLite shared between two containers is fine for a lab; phase 6 moves to PostgreSQL.
- Ping uses the system `ping` command; TCP checks are plain connects (loss is 0 % or 100 %).
- No HTTPS yet (see the roadmap).
