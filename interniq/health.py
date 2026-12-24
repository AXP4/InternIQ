"""Health: is every part of the agent alive, and did anything fail?

Each long-running part writes a heartbeat (a timestamp in settings) while it runs: the
Discord bot every minute, the worker every minute while it applies, and the daily check
when it finishes. `check()` turns those, plus the database, the scheduled task, the queue
and the Claude key, into a list of green / orange / red items. Every failure also goes to
data/errors.log with its full traceback, so nothing fails silently.

`python -m interniq health` prints the list; `health alert` (run every 30 minutes by a
scheduled task) posts to #log only when a new problem shows up or an old one clears.
"""

import csv
import io
import json
import subprocess
import threading
import traceback
from datetime import datetime, timedelta

from interniq import config, db

ERRORS = config.ROOT / "data" / "errors.log"
DAILY_TASK = "InternIQ Daily Check"
BOT_TASK = "InternIQ Discord Bot"
GREEN, ORANGE, RED = "ok", "warn", "bad"


# ---- writing -------------------------------------------------------------------------

def beat(name: str) -> None:
    """Record that a part (bot, worker) is alive right now."""
    db.set_setting(db.connect(), f"heartbeat:{name}", db.now())


def keep_beating(name: str, seconds: int = 60) -> threading.Event:
    """Beat every minute in a background thread until the returned event is set."""
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            try:
                beat(name)
            except Exception:
                pass  # a locked database for a moment is not worth crashing over
            stop.wait(seconds)

    threading.Thread(target=loop, daemon=True).start()
    return stop


def set_job(posting_id: int | None, label: str = "", step: str = "") -> None:
    """What the worker is doing now (none = idle); the dashboard's "Working on now"."""
    conn = db.connect()
    if posting_id is None:
        db.set_setting(conn, "worker_job", "")
        return
    job = json.loads(db.get_setting(conn, "worker_job", "") or "{}")
    if job.get("id") != posting_id:
        job = {"id": posting_id, "label": label, "started": db.now(), "steps": []}
    if step:
        job["steps"].append({"at": db.now(), "text": step})
    db.set_setting(conn, "worker_job", json.dumps(job))


def step(text: str) -> None:
    """Add a step to the current job, if there is one."""
    job = json.loads(db.get_setting(db.connect(), "worker_job", "") or "{}")
    if job.get("id"):
        set_job(job["id"], step=text)


def log_error(source: str, error: BaseException | str) -> None:
    """Append a failure, with its traceback, to data/errors.log."""
    ERRORS.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(error, BaseException):
        detail = "".join(traceback.format_exception(error)).rstrip()
        first = f"{type(error).__name__}: {error}"
    else:
        detail, first = "", str(error)
    with open(ERRORS, "a", encoding="utf-8") as f:
        f.write(f"{db.now()} [{source}] {first.splitlines()[0] if first else ''}\n")
        if detail:
            f.write("    " + detail.replace("\n", "\n    ") + "\n")


def recent_errors(hours: int = 24) -> list[dict]:
    """Errors from the last few hours: [{at, source, message}], newest last."""
    if not ERRORS.exists():
        return []
    cutoff = datetime.now() - timedelta(hours=hours)
    found = []
    for line in ERRORS.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(" ") or " [" not in line:
            continue
        stamp, rest = line.split(" [", 1)
        try:
            at = datetime.fromisoformat(stamp)
        except ValueError:
            continue
        if at >= cutoff:
            source, _, message = rest.partition("] ")
            found.append({"at": stamp, "source": source, "message": message})
    return found


# ---- reading -------------------------------------------------------------------------

def age(stamp: str) -> timedelta | None:
    try:
        return datetime.now() - datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None


def ago(delta: timedelta | None) -> str:
    if delta is None:
        return "never"
    seconds = int(delta.total_seconds())
    if seconds < 90:
        return f"{seconds} s ago"
    if seconds < 5400:
        return f"{seconds // 60} min ago"
    if seconds < 172800:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} days ago"


def scheduled_task(name: str) -> dict:
    """The Windows scheduled task's state, next run, last run and result (empty if missing)."""
    try:
        out = subprocess.run(["schtasks", "/Query", "/TN", name, "/FO", "CSV", "/V"], capture_output=True,
                             text=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW).stdout
        rows = list(csv.DictReader(io.StringIO(out)))
    except Exception:
        return {}
    if not rows:
        return {}
    r = rows[0]
    return {"state": r.get("Scheduled Task State", ""), "status": r.get("Status", ""),
            "next": r.get("Next Run Time", ""), "last": r.get("Last Run Time", ""),
            "result": r.get("Last Result", ""), "time": r.get("Start Time", "")}


def item(name: str, state: str, level: str, detail: str = "") -> dict:
    return {"name": name, "state": state, "level": level, "detail": detail}


def check_api_key() -> dict:
    """A free call (list models) to see that the key works. Cached for 30 minutes."""
    conn = db.connect()
    cached = json.loads(db.get_setting(conn, "health_api", "") or "{}")
    if cached and (age(cached.get("at")) or timedelta(days=1)) < timedelta(minutes=30):
        return cached
    import anthropic

    try:
        anthropic.Anthropic(api_key=config.require("ANTHROPIC_API_KEY")).models.list(limit=1)
        result = {"ok": True, "note": "Key valid"}
    except anthropic.AuthenticationError:
        result = {"ok": False, "note": "Key rejected (401): replace it in .env"}
    except Exception as e:
        result = {"ok": False, "note": f"Could not reach the API: {type(e).__name__}"}
    result["at"] = db.now()
    db.set_setting(conn, "health_api", json.dumps(result))
    return result


def check(api: bool = True) -> list[dict]:
    """Every part of the agent, as green (ok), orange (warn) or red (bad) items."""
    from interniq.applier import drivers, worker

    items = []

    # Database: it opens and SQLite's own check passes.
    try:
        conn = db.connect()
        verdict = conn.execute("PRAGMA quick_check").fetchone()[0]
        size = db.DB_PATH.stat().st_size / 1_048_576
        items.append(item("Database", "OK" if verdict == "ok" else "Damaged",
                          GREEN if verdict == "ok" else RED, f"interniq.db · {size:.1f} MB"))
    except Exception as e:
        return [item("Database", "Can't open", RED, str(e)[:120])]

    # Discord bot: a heartbeat every minute.
    seen = age(db.get_setting(conn, "heartbeat:bot", ""))
    if seen is not None and seen < timedelta(minutes=3):
        items.append(item("Discord bot", "Running", GREEN, f"Heartbeat {ago(seen)}"))
    else:
        task = scheduled_task(BOT_TASK)
        if seen is None and task.get("status") == "Running":  # started before heartbeats existed
            items.append(item("Discord bot", "No heartbeat yet", ORANGE, "Task running; restart it to see heartbeats"))
        else:
            items.append(item("Discord bot", "Down", RED,
                              f"Last heartbeat {ago(seen)}" + (f" · task {task.get('status', '').lower()}" if task else "")))

    # Worker: working (fresh heartbeat), died mid-job (stale), held, or idle.
    job = json.loads(db.get_setting(conn, "worker_job", "") or "{}")
    beat_age = age(db.get_setting(conn, "heartbeat:worker", ""))
    alive = beat_age is not None and beat_age < timedelta(minutes=3)
    waiting = worker.queue(conn)
    hold = worker.held(conn)
    if job.get("id") and alive:
        last = (job.get("steps") or [{}])[-1].get("text", "starting")
        items.append(item("Worker", "Working", GREEN, f"{job.get('label', job['id'])}: {last}"))
    elif job.get("id"):
        items.append(item("Worker", "Stopped mid-job", RED, f"{job.get('label', job['id'])} · last heartbeat {ago(beat_age)}"))
    elif hold:
        items.append(item("Worker", "Queue held", ORANGE, f"Waiting on {hold}: Retry or Skip"))
    elif waiting:
        items.append(item("Worker", "Not running", ORANGE, f"{len(waiting)} in the queue but no worker"))
    else:
        items.append(item("Worker", "Idle", GREEN, "Queue empty"))

    # Daily check: the scheduled task, and when it last finished.
    task = scheduled_task(DAILY_TASK)
    last = json.loads(db.get_setting(conn, "daily_last", "") or "{}")
    finished = age(last.get("at"))
    paused = bool(db.get_setting(conn, "paused", ""))
    if not task:
        items.append(item("Daily check", "Task missing", RED, f"No task named {DAILY_TASK}"))
    elif task.get("state") == "Disabled" or paused:
        items.append(item("Daily check", "Off", ORANGE, "Turned off" if not paused else "Paused (!resume)"))
    elif last and not last.get("ok"):
        items.append(item("Daily check", "Failed", RED, f"{ago(finished)}: {last.get('note', '')[:100]}"))
    elif finished is not None and finished > timedelta(hours=26):
        items.append(item("Daily check", "Missed", RED, f"Last finished {ago(finished)}"))
    else:
        detail = f"Last {ago(finished)}" if finished else f"Last run {task.get('last', '?')}"
        items.append(item("Daily check", "On", GREEN, f"{detail} · next {task.get('next', '?')}"))

    # Elevate: blocked flag from the crawler.
    if db.get_setting(conn, "elevate_blocked", ""):
        items.append(item("Elevate", "Blocked", RED, "Agent stopped visiting; `unblock` when Ali says"))
    else:
        items.append(item("Elevate", "Reachable", GREEN, "No block recorded"))

    # Sites waiting for a driver.
    need = drivers.still_waiting(conn)
    items.append(item("Drivers", f"{len(need)} waiting" if need else "None waiting", ORANGE if need else GREEN,
                      ", ".join(need)[:120] if need else "Every queued site has a driver"))

    # Claude API key.
    if api:
        key = check_api_key()
        items.append(item("Claude API", "Key valid" if key["ok"] else "Problem", GREEN if key["ok"] else RED, key["note"]))

    # Errors in the last day.
    errors = recent_errors(24)
    items.append(item("Errors", f"{len(errors)} today" if errors else "None today", ORANGE if errors else GREEN,
                      f"Latest: [{errors[-1]['source']}] {errors[-1]['message'][:90]}" if errors else "errors.log is quiet"))
    return items


# ---- alerts --------------------------------------------------------------------------

def alert() -> str:
    """Post to #log only when a problem is new or has cleared (no repeats every 30 min)."""
    from interniq import discord_bot

    conn = db.connect()
    items = check()
    problems = {i["name"]: f"{i['state']}: {i['detail']}" for i in items if i["level"] == RED}
    before = json.loads(db.get_setting(conn, "health_alerted", "") or "{}")
    new = {k: v for k, v in problems.items() if k not in before}
    cleared = [k for k in before if k not in problems]
    lines = [f"🚨 **{k}**: {v}" for k, v in new.items()] + [f"✅ **{k}** is back to normal." for k in cleared]
    db.set_setting(conn, "health_alerted", json.dumps(problems))
    if lines:
        import asyncio

        try:
            asyncio.run(discord_bot.send("DISCORD_LOG_CHANNEL_ID", "\n".join(lines)[:2000]))
        except Exception as e:  # Discord itself may be the problem: keep it in the file
            log_error("health", e)
    return "\n".join(lines) or "no change"
