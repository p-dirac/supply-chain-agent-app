import logging
import logging.handlers
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.config import get_settings

router = APIRouter(prefix="/api/client-errors", tags=["client-errors"])

_logger: logging.Logger | None = None


def _get_logger() -> logging.Logger:
    """Lazy singleton file logger for browser-side errors, mirroring the
    pattern in app/agents/reasoning_log.py. Kept separate from that file
    (and from uvicorn's own logs) because this captures a different thing:
    errors that happened in the user's BROWSER TAB (uncaught exceptions,
    unhandled promise rejections, failed API calls) rather than anything
    that ran on the server — so a backend crash or restart has no effect on
    whether these get recorded, and vice versa.
    """
    global _logger
    if _logger is not None:
        return _logger

    settings = get_settings()
    log_path = Path(settings.frontend_error_log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("frontend_errors")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        # RotatingFileHandler caps this file at 2MB and keeps 3 rotated
        # backups (frontend_errors.log.1, .2, .3) before the oldest is
        # discarded, so a flood of browser errors (e.g. every failed
        # dashboard fetch, every page load) can't grow this file forever.
        handler = logging.handlers.RotatingFileHandler(
            log_path, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
        logger.addHandler(handler)
    _logger = logger
    return logger


class ClientErrorIn(BaseModel):
    message: str
    source: str = "unknown"  # e.g. "fetch", "window.onerror", "unhandledrejection"
    url: str | None = None
    stack: str | None = None


@router.post("", status_code=204)
def report_client_error(err: ClientErrorIn):
    """Best-effort sink for browser-side errors so they leave a trail on
    disk instead of only existing in whichever browser tab happened to be
    open at the time (and only if DevTools happened to be open too).

    Deliberately simple and tolerant: this must never itself throw in a way
    that could cascade back into the page that's already failing, so there
    is no validation beyond the schema and no dependency on the database.
    """
    block = (
        f"--- client error | {err.source} | {err.url or '(no url)'} ---\n"
        f"{err.message}\n"
        + (f"{err.stack}\n" if err.stack else "")
    )
    _get_logger().info(block)
    return None
