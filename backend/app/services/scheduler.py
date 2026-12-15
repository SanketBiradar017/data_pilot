"""In-process background scheduler: one daemon thread that wakes every few seconds and runs due jobs (data refresh, report schedules).
Each tick opens its own DB session and swallows errors, so a failing job never stops the loop. `tick()` is callable directly (tests)."""
from __future__ import annotations

import logging
import threading

from backend.app.config import settings
from backend.app.db.session import SessionLocal

log = logging.getLogger("datapilot.scheduler")
_stop = threading.Event()
_thread: threading.Thread | None = None


def tick() -> dict:
    out = {"refreshed": 0, "reports": 0}
    from backend.app.services import refresh

    with SessionLocal() as db:
        try:
            out["refreshed"] = refresh.run_due(db)
        except Exception:  # noqa: BLE001
            log.exception("refresh tick failed")
            db.rollback()
    try:
        from backend.app.services import report_schedules
    except ImportError:  # report scheduling arrives in a later phase
        return out
    with SessionLocal() as db:
        try:
            out["reports"] = report_schedules.run_due(db)
        except Exception:  # noqa: BLE001
            log.exception("report schedule tick failed")
            db.rollback()
    return out


def _loop() -> None:
    while not _stop.wait(settings.scheduler_tick_seconds):
        tick()


def start() -> None:
    global _thread
    if not settings.scheduler_enabled or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="datapilot-scheduler", daemon=True)
    _thread.start()
    log.info("scheduler started (tick=%ss)", settings.scheduler_tick_seconds)


def stop() -> None:
    _stop.set()
    if _thread:
        _thread.join(timeout=5)
