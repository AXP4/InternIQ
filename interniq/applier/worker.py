"""The apply queue: postings Ali taps Apply on, worked through one at a time.

Ali's Apply tap on a posting card adds it to the queue and starts a worker in the
background. The worker writes the package (resume and cover letter) and then applies
the way that posting needs: the employer's website, email, inside Elevate, or a
submit-it-yourself card when there's nothing to fill. Every application still ends at an
approval card; nothing is submitted without Ali's tap there. Only one worker runs at a
time (a lock file), since two browsers can't share the agent's profile.

Ali's rule: the application being worked on is finished before the next one starts. A
posting leaves the queue only when it is submitted or Ali skips it. If it gets stuck, it
stays first in line, the queue holds on it (setting `queue_hold`), and the worker exits so
the next start runs fixed code; Ali's Retry or Skip tap on the hold message releases it.
"""

import json
import msvcrt
import os
import subprocess

from interniq import config, db, discord_bot, health
from interniq.elevate import clean_title

LOCK = config.ROOT / "data" / "worker.lock"
LOG = config.ROOT / "data" / "worker.log"
PYTHON = config.ROOT / ".venv" / "Scripts" / "python.exe"


def queue(conn) -> list[int]:
    return json.loads(db.get_setting(conn, "apply_queue", "") or "[]")


def enqueue(posting_id: int) -> int:
    """Add a posting to the queue; returns its place in line (1 = next)."""
    conn = db.connect()
    waiting = queue(conn)
    if posting_id not in waiting:
        waiting.append(posting_id)
        db.set_setting(conn, "apply_queue", json.dumps(waiting))
    return waiting.index(posting_id) + 1


def remove(conn, posting_id: int) -> None:
    db.set_setting(conn, "apply_queue", json.dumps([p for p in queue(conn) if p != posting_id]))


def held(conn) -> int | None:
    value = db.get_setting(conn, "queue_hold", "")
    return int(value) if value else None


def release(conn, posting_id: int, retry: bool) -> None:
    """Ali's answer to a hold: retry the job, or drop it (it was submitted or skipped)."""
    if held(conn) == posting_id:
        db.set_setting(conn, "queue_hold", "")
    if not retry:
        remove(conn, posting_id)
    spawn()


def hold(conn, posting_id: int, label: str, why: str) -> None:
    db.set_setting(conn, "queue_hold", str(posting_id))
    app = db.get_application(conn, posting_id)
    if app and app["site"] == "manual" and app["state"] == "pending":
        text = (f"⏸️ **Queue waiting on {label}** (`{posting_id}`): it's yours to submit (card in #approvals). "
                "Tap Submit on that card when it's done; nothing else starts before then.")
    elif "needs its own driver" in why:
        text = (f"🛠️ **Driver needed for {label}** (`{posting_id}`): {why[:400]}\n"
                "The queue waits on this one. Once the driver is built and has passed a no-submit test, "
                "tap 🔁 Retry to apply with it, or Skip.")
    else:
        text = (f"❌ **Stuck on {label}** (`{posting_id}`): {why[:300]}\n"
                "The queue waits on this one; nothing else starts. Tap 🔁 Retry once it's fixed, or Skip.")
    discord_bot.call(discord_bot.send_many("DISCORD_LOG_CHANNEL_ID", [discord_bot.Card(text, "hold", posting_id)]))


def spawn() -> None:
    """Start a worker in the background (it exits at once if one is already running)."""
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as log:
        subprocess.Popen([str(PYTHON), "-u", "-m", "interniq", "worker"], cwd=str(config.ROOT), stdout=log,
                         stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def apply_one(posting_id: int) -> None:
    from interniq.applier import email_apply, handoff, run
    from interniq.writer import package

    conn = db.connect()
    posting = dict(conn.execute("SELECT * FROM postings WHERE id = ?", (posting_id,)).fetchone())
    app = db.get_application(conn, posting_id)
    if app and app["state"] == "submitted":
        print(f"{posting_id}: already submitted")
        return
    if not package.load_summary(posting_id):
        print(f"{posting_id}: writing the resume and cover letter")
        health.step("Writing the resume and cover letter")
        package.write(posting_id)
    health.step("Documents ready")
    if posting["procedure"] == "Employer Email" or (posting["email"] and not posting["link"]):
        health.step("Email card on Discord, waiting for you")
        email_apply.run_email([posting_id])
    elif posting["link"] or posting["procedure"] == "Accumulate Online":
        health.step("Filling the application")
        run.run([posting_id])
    else:
        health.step("Submit-it-yourself card on Discord")
        handoff.run_handoff([posting_id])


def work() -> None:
    """Take postings off the queue until it's empty. One worker at a time."""
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    handle = open(LOCK, "a+")
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        print("a worker is already running; it will pick up the queue")
        handle.close()
        return
    beating = health.keep_beating("worker")
    try:
        conn = db.connect()
        while (waiting := queue(conn)):
            posting_id = waiting[0]
            if held(conn) is not None:
                print(f"queue held on {held(conn)}; waiting for Ali's Retry or Skip", flush=True)
                break
            row = conn.execute("SELECT org, title FROM postings WHERE id = ?", (posting_id,)).fetchone()
            label = f"{row['org']}, {clean_title(row['title'])}" if row else str(posting_id)
            print(f"== {posting_id} {label}", flush=True)
            health.set_job(posting_id, label, "Started")
            why = "no decision on the approval card in time"
            app = db.get_application(conn, posting_id)
            if app and app["state"] == "skipped":  # an old Skip; Ali queued it again, so it's wanted now
                db.set_application_state(conn, posting_id, "pending")
            try:
                apply_one(posting_id)
            except BaseException as e:
                if isinstance(e, KeyboardInterrupt):
                    raise
                why = str(e)
                print(f"{posting_id}: stopped ({e})", flush=True)
                health.log_error(f"worker:{posting_id}", e)
            app = db.get_application(conn, posting_id)
            health.set_job(None)
            if app and app["state"] in ("submitted", "skipped"):
                remove(conn, posting_id)
                continue
            if app and app["state"] == "fixing":
                why = "you asked for a fix; the new version is being written"
            hold(conn, posting_id, label, why)
            break  # exit, so a retry runs any fixed code
        from interniq.applier import run
        run.intent_visit(conn)  # the ✅ messages for anything submitted while we waited
    except BaseException as e:
        health.log_error("worker", e)
        raise
    finally:
        beating.set()
        health.set_job(None)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        handle.close()
