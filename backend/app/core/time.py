"""Small timestamp helper.

Replaces the deprecated ``datetime.utcnow()`` (removed in a future Python
version) with the recommended ``datetime.now(datetime.UTC)`` while keeping
the exact same stored value shape: every ``DateTime`` column in this app is
timezone-naive (no ``timezone=True``), so ``utcnow()`` here strips the
timezone info back off before returning, giving a naive UTC datetime that
behaves identically to the old ``datetime.utcnow()`` for storage and for
comparisons against other naive datetimes elsewhere in the codebase.
"""
from datetime import datetime, timezone


def utcnow() -> datetime:
    """Naive UTC "now" - a drop-in replacement for datetime.utcnow()."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
