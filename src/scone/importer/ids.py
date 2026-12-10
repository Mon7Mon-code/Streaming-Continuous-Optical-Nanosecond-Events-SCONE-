"""F1 Unique recording IDs (US-06).

Owner: Moniejan. See docs/FEATURES.md, section F1.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime


def new_recording_id(now_utc: datetime) -> str:
    """Make a new unique recording ID.

    Format: ``SCN-YYYYMMDD-HHMMSS-xxxx``, using the UTC date and time of ``now_utc`` and 4
    random lowercase hex characters. It matches ``scone.models.RECORDING_ID_PATTERN``.
    Example: ``SCN-20261201-143205-7f3a``.

    Args:
        now_utc: A timezone-aware datetime. It is converted to UTC before formatting.

    Returns:
        The new ID.

    Errors:
        ValueError if ``now_utc`` is naive (no timezone).

    IDs made in the same second differ with overwhelming probability; the catalogue's unique
    constraint is the final guard.
    """
    if now_utc.tzinfo is None or now_utc.utcoffset() is None:
        raise ValueError("new_recording_id needs a timezone-aware datetime, got a naive one.")
    stamp = now_utc.astimezone(UTC).strftime("%Y%m%d-%H%M%S")
    return f"SCN-{stamp}-{secrets.token_hex(2)}"
