"""Which driver fills which application site, and what happens on a site nobody has seen.

A site is named by its platform when sites.detect_site knows it (workday, dayforce, ...),
otherwise by the job link's host (teksystems.com). Lookup order:
1. a built-in driver in run.DRIVERS (workday, icims, ...);
2. a site driver in interniq/applier/site_drivers/<key>.py, written from a recon dossier;
3. the catch-all generic driver, only for sites where it already got applications through;
4. otherwise the site is new: a recon run (fill every page, never submit) saves a
   dossier to data/recon/<key>/, the posting waits in the queue, and #log says a driver
   is needed. Once the driver exists and passed a dry run, Retry on that message applies.
"""

import importlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from interniq import config, db
from interniq.applier import generic

RECON_DIR = config.ROOT / "data" / "recon"

# Sites the catch-all driver has taken all the way to a confirmed submit (or to the
# site's own bot refusal, which hands the job to Ali). Anything else gets a recon first.
GENERIC_PROVEN = {"bamboohr", "adp", "oleeo", "dayforce", "breezy", "lever",
                  "tourmalineoil.com", "teksystems.com"}

# Platforms that live on many company subdomains (acme.breezy.hr): named by the platform.
PLATFORM_HOSTS = {"breezy.hr": "breezy", "csod.com": "csod", "sapsf.com": "successfactors",
                  "successfactors.com": "successfactors", "successfactors.eu": "successfactors",
                  "bamboohr.com": "bamboohr", "lever.co": "lever", "dayforcehcm.com": "dayforce"}


class DriverNeeded(generic.Blocked):
    """The site has no trusted driver yet; a recon dossier was saved."""


def site_key(site: str | None, url: str | None) -> str:
    if site and site not in ("custom", "generic"):
        return site
    host = (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    for suffix, name in PLATFORM_HOSTS.items():
        if host == suffix or host.endswith("." + suffix):
            return name
    return host or "unknown"


def module_name(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_")


def site_driver(key: str):
    """The driver module written for this site, or None."""
    name = module_name(key)
    if not (Path(__file__).parent / "site_drivers" / f"{name}.py").exists():
        return None
    return importlib.import_module(f"interniq.applier.site_drivers.{name}")


def driver_for(site: str | None, url: str | None, built_in: dict):
    """(driver module or None, site key). None means: no trusted driver, recon first."""
    key = site_key(site, url)
    if site in built_in:
        return built_in[site], key
    found = site_driver(key)
    if found:
        return found, key
    if key in GENERIC_PROVEN:
        return generic, key
    return None, key


# ---- waiting list ---------------------------------------------------------------------

def waiting(conn) -> dict:
    return json.loads(db.get_setting(conn, "drivers_waiting", "") or "{}")


def mark_waiting(conn, key: str, posting_id: int, dossier: Path, outcome: str) -> None:
    items = waiting(conn)
    items[key] = {"posting_id": posting_id, "dossier": str(dossier.relative_to(config.ROOT)),
                  "outcome": outcome[:400], "at": time.strftime("%Y-%m-%d %H:%M")}
    db.set_setting(conn, "drivers_waiting", json.dumps(items))


def still_waiting(conn) -> dict:
    """Waiting sites that have no driver yet (a built driver drops off the list)."""
    items = waiting(conn)
    done = [k for k in items if site_driver(k)]
    if done:
        for k in done:
            items.pop(k)
        db.set_setting(conn, "drivers_waiting", json.dumps(items))
    return items


# ---- recon ----------------------------------------------------------------------------

class Recorder:
    """Wraps the generic driver for a recon run. Every new page it reads is saved to the
    dossier: a full screenshot, the HTML (main page and frames), and the fields as read."""

    def __init__(self, page, folder: Path):
        self._page, self.folder, self.pages, self._seen = page, folder, [], set()
        folder.mkdir(parents=True, exist_ok=True)

    def __getattr__(self, name):
        return getattr(generic, name)

    def read_page(self, page):
        snapshot = generic.read_page(page)
        mark = (page.url.split("#")[0], snapshot["step"], len(snapshot["fields"]))
        if mark not in self._seen:
            self._seen.add(mark)
            self.save(page, snapshot)
        return snapshot

    def save(self, page, snapshot: dict | None = None, name: str | None = None) -> None:
        n = len(self.pages) + 1
        stem = name or f"page{n:02d}"
        try:
            page.screenshot(path=str(self.folder / f"{stem}.png"), full_page=True)
        except Exception:
            pass
        parts = []
        for frame in page.frames:
            try:
                parts.append(f"<!-- FRAME {frame.url} -->\n{frame.content()}")
            except Exception:
                continue
        (self.folder / f"{stem}.html").write_text("\n\n".join(parts), encoding="utf-8")
        if snapshot is not None:
            (self.folder / f"{stem}_fields.json").write_text(
                json.dumps(snapshot, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        self.pages.append({"file": stem, "url": page.url, "step": (snapshot or {}).get("step"),
                           "fields": len((snapshot or {}).get("fields") or []),
                           "buttons": [generic.button_text(b) for b in generic.buttons(page)][:30]
                           if snapshot is not None else []})

    def finish(self, posting: dict, url: str, key: str, outcome: str) -> None:
        try:
            self.save(self._page, name="last")
        except Exception:
            pass
        summary = {"posting_id": posting["id"], "org": posting["org"], "title": posting["title"],
                   "site": posting.get("site"), "key": key, "job_url": url, "outcome": outcome,
                   "pages": self.pages, "at": time.strftime("%Y-%m-%d %H:%M")}
        (self.folder / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False),
                                                   encoding="utf-8")


def recon_folder(key: str, posting_id: int) -> Path:
    return RECON_DIR / module_name(key) / str(posting_id)
