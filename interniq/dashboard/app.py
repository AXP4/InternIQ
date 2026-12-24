"""The dashboard's server: JSON routes the page calls, plus the page itself.

This is the first part of InternIQ that receives requests instead of sending them. The
page (static/) asks with GET (health, applications, logs, settings) and changes things
with POST (pause, run the check, queue a posting, Retry/Skip a held job, settings).

It listens on 127.0.0.1 only, so nothing outside this PC can reach it. POSTs must carry
the X-InternIQ header and come from this page: a web page in some other tab can't send
that header without the server agreeing, so it can't press these buttons.

Approvals are not here on purpose: Submit stays a Discord tap (hard rule 1).
"""

import json
import re
import subprocess

from flask import Flask, abort, jsonify, request, send_from_directory

from interniq import config, db, health
from interniq.elevate import clean_title

OUTPUT = config.ROOT / "data" / "output"
LOGS = {"errors": health.ERRORS, "daily": config.ROOT / "data" / "daily.log",
        "worker": config.ROOT / "data" / "worker.log"}
HEALTH_TASK = "InternIQ Health Check"
PYTHONW = config.ROOT / ".venv" / "Scripts" / "pythonw.exe"

app = Flask(__name__, static_folder="static", static_url_path="/static")


@app.before_request
def only_this_page():
    if request.method == "POST":
        origin = request.headers.get("Origin", "")
        if request.headers.get("X-InternIQ") != "1" or (origin and origin != request.host_url.rstrip("/")):
            abort(403)


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


# ---- reading -------------------------------------------------------------------------

@app.get("/api/health")
def get_health():
    return jsonify(health.check())


def label(conn, posting_id: int) -> dict:
    row = conn.execute("SELECT org, title, deadline FROM postings WHERE id = ?", (posting_id,)).fetchone()
    if not row:
        return {"id": posting_id, "company": str(posting_id), "role": "", "due": ""}
    return {"id": posting_id, "company": row["org"], "role": clean_title(row["title"]), "due": (row["deadline"] or "")[:10]}


@app.get("/api/now")
def get_now():
    from interniq.applier import drivers, worker

    conn = db.connect()
    job = json.loads(db.get_setting(conn, "worker_job", "") or "{}")
    beat = health.age(db.get_setting(conn, "heartbeat:worker", ""))
    job["alive"] = bool(job.get("id")) and beat is not None and beat.total_seconds() < 180
    if job.get("id"):
        job.update({k: v for k, v in label(conn, job["id"]).items() if k != "id"})
    task = health.scheduled_task(health.DAILY_TASK)
    return jsonify({
        "job": job,
        "queue": [label(conn, p) for p in worker.queue(conn)],
        "held": worker.held(conn),
        "submitted": conn.execute("SELECT COUNT(*) FROM postings WHERE status = 'submitted'").fetchone()[0],
        "drivers_waiting": len(drivers.waiting(conn)),
        "paused": bool(db.get_setting(conn, "paused", "")),
        "next_check": task.get("next", ""),
        "daily_on": task.get("state") == "Enabled",
    })


@app.get("/api/applications")
def get_applications():
    """Every posting with its status: the application's state if there is one, else the posting's."""
    from interniq.applier import worker

    conn = db.connect()
    queued = set(worker.queue(conn))
    rows = conn.execute("""
        SELECT p.id, p.org, p.title, p.location, p.deadline, p.procedure, p.site, p.status, p.first_seen,
               d.agent_decision, d.ali_decision, a.state, a.submitted_at
        FROM postings p
        LEFT JOIN decisions d ON d.posting_id = p.id
        LEFT JOIN applications a ON a.posting_id = p.id
        ORDER BY COALESCE(a.submitted_at, p.first_seen) DESC""").fetchall()
    out = []
    for r in rows:
        status = r["status"]
        if r["id"] in queued:
            status = "queued"
        elif r["state"] and r["state"] != "submitted":
            status = r["state"]
        elif status in ("new", "apply", "ask"):
            status = "waiting"  # screened, no tap yet
        out.append({"id": r["id"], "company": r["org"], "role": clean_title(r["title"] or ""),
                    "location": r["location"] or "", "site": r["site"] or (r["procedure"] or "").replace("Employer ", ""),
                    "status": status, "date": (r["submitted_at"] or r["first_seen"] or "")[:10],
                    "deadline": (r["deadline"] or "")[:10]})
    return jsonify(out)


@app.get("/api/applications/<int:posting_id>")
def get_application(posting_id: int):
    conn = db.connect()
    p = conn.execute("SELECT * FROM postings WHERE id = ?", (posting_id,)).fetchone()
    if not p:
        abort(404)
    d = conn.execute("SELECT * FROM decisions WHERE posting_id = ?", (posting_id,)).fetchone()
    a = db.get_application(conn, posting_id)
    folder = OUTPUT / str(posting_id)
    files = sorted(f.name for f in folder.iterdir() if f.suffix.lower() in (".pdf", ".png", ".txt")) if folder.is_dir() else []
    return jsonify({
        "id": posting_id, "company": p["org"], "role": clean_title(p["title"] or ""), "location": p["location"],
        "deadline": p["deadline"], "procedure": p["procedure"], "link": p["link"], "site": p["site"],
        "status": p["status"], "description": (p["description"] or "")[:4000],
        "decision": dict(d) if d else None,
        "application": {k: a[k] for k in a.keys()} if a else None,
        "files": files,
    })


@app.get("/files/<int:posting_id>/<path:name>")
def get_file(posting_id: int, name: str):
    return send_from_directory(OUTPUT / str(posting_id), name)  # refuses paths outside the folder


@app.get("/api/logs/<source>")
def get_log(source: str):
    path = LOGS.get(source)
    if not path:
        abort(404)
    if not path.exists():
        return jsonify({"lines": []})
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    count = min(int(request.args.get("lines", 400)), 3000)
    return jsonify({"lines": lines[-count:]})


def schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks", *args], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW)


@app.get("/api/settings")
def get_settings():
    from interniq.elevate import crawler

    conn = db.connect()
    task = health.scheduled_task(health.DAILY_TASK)
    start = task.get("time", "")  # "10:00:00 PM"
    m = re.match(r"(\d+):(\d+):\d+\s*([AP]M)?", start)
    hhmm = ""
    if m:
        hour = int(m.group(1)) % 12 + (12 if m.group(3) == "PM" else 0) if m.group(3) else int(m.group(1))
        hhmm = f"{hour:02d}:{m.group(2)}"
    return jsonify({
        "daily_on": task.get("state") == "Enabled",
        "daily_time": hhmm,
        "paused": bool(db.get_setting(conn, "paused", "")),
        "max_new": crawler.max_new(conn),
        "alerts_on": bool(health.scheduled_task(HEALTH_TASK)),
    })


# ---- changing ------------------------------------------------------------------------

def ok(message: str):
    return jsonify({"ok": True, "message": message})


def fail(message: str, code: int = 400):
    return jsonify({"ok": False, "message": message}), code


@app.post("/api/settings")
def post_settings():
    body = request.get_json(force=True) or {}
    conn = db.connect()
    done = []
    if "daily_on" in body:
        r = schtasks("/Change", "/TN", health.DAILY_TASK, "/ENABLE" if body["daily_on"] else "/DISABLE")
        if r.returncode:
            return fail(f"Windows refused: {(r.stderr or r.stdout).strip()[:200]}")
        done.append("daily check " + ("on" if body["daily_on"] else "off"))
    if "daily_time" in body:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", body["daily_time"] or ""):
            return fail("Time must look like 22:00")
        r = schtasks("/Change", "/TN", health.DAILY_TASK, "/ST", body["daily_time"])
        if r.returncode:
            return fail(f"Windows refused: {(r.stderr or r.stdout).strip()[:200]}")
        done.append(f"check time {body['daily_time']}")
    if "max_new" in body:
        n = int(body["max_new"]) if str(body["max_new"]).strip().isdigit() else 0
        if not 1 <= n <= 30:
            return fail("Postings per check must be 1 to 30")
        db.set_setting(conn, "max_new_per_run", str(n))
        done.append(f"{n} postings per check")
    if "alerts_on" in body:
        if body["alerts_on"]:
            script = config.ROOT / "scripts" / "health.pyw"
            r = schtasks("/Create", "/F", "/TN", HEALTH_TASK, "/SC", "MINUTE", "/MO", "30",
                         "/TR", f'"{PYTHONW}" "{script}"')
        else:
            r = schtasks("/Delete", "/F", "/TN", HEALTH_TASK)
        if r.returncode:
            return fail(f"Windows refused: {(r.stderr or r.stdout).strip()[:200]}")
        done.append("problem alerts " + ("on" if body["alerts_on"] else "off"))
    return ok("Saved: " + ", ".join(done) if done else "Nothing changed")


@app.post("/api/pause")
def post_pause():
    db.set_setting(db.connect(), "paused", "1")
    return ok("Paused: the daily check skips until you resume")


@app.post("/api/resume")
def post_resume():
    db.set_setting(db.connect(), "paused", "")
    return ok("Resumed")


@app.post("/api/run-check")
def post_run_check():
    conn = db.connect()
    if db.get_setting(conn, "paused", ""):
        return fail("Paused right now; resume first")
    if db.get_setting(conn, "daily_running", ""):
        return fail("A check is already running")
    script = config.ROOT / "scripts" / "daily.cmd"
    subprocess.Popen(["cmd", "/c", str(script)], cwd=str(config.ROOT), creationflags=subprocess.CREATE_NO_WINDOW)
    return ok("Check started; the summary lands in #log in a few minutes")


@app.post("/api/queue")
def post_queue():
    from interniq.applier import worker

    body = request.get_json(force=True) or {}
    try:
        posting_id = int(str(body.get("id", "")).strip())
    except ValueError:
        return fail("Type a posting ID, like 154700")
    conn = db.connect()
    if not conn.execute("SELECT 1 FROM postings WHERE id = ?", (posting_id,)).fetchone():
        return fail(f"{posting_id} isn't in the database")
    app_row = db.get_application(conn, posting_id)
    if app_row and app_row["state"] == "submitted":
        return fail(f"{posting_id} is already submitted")
    place = worker.enqueue(posting_id)
    worker.spawn()
    return ok(f"Queued {posting_id} (place {place})")


@app.post("/api/hold/<action>")
def post_hold(action: str):
    from interniq.applier import worker

    conn = db.connect()
    held = worker.held(conn)
    if held is None:
        return fail("Nothing is held")
    if action not in ("retry", "skip"):
        abort(404)
    app_row = db.get_application(conn, held)
    if action == "skip" and app_row and app_row["state"] != "submitted":
        db.set_application_state(conn, held, "skipped")
    if action == "retry" and app_row and app_row["state"] in ("fixing", "approved"):
        db.set_application_state(conn, held, "pending")  # a fresh card needs a fresh Submit tap
    worker.release(conn, held, retry=action == "retry")
    return ok(("Retrying " if action == "retry" else "Skipped ") + str(held))
