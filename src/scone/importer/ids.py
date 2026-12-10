"""F1 Unique recording IDs (US-06).

Owner: TBD. See docs/FEATURES.md, section F1.
"""

from __future__ import annotations

from datetime import datetime


def new_recording_id(now_utc: datetime) -> str:
    """Make a new unique recording ID.

    Format: ``SCN-YYYYMMDD-HHMMSS-xxxx``, using the UTC date and time of ``now_utc`` and 4
    random lowercase hex characters (use ``secrets.token_hex(2)``). It must match
    ``scone.models.RECORDING_ID_PATTERN``. Example: ``SCN-20261201-143205-7f3a``.

    Args:
        now_utc: A timezone-aware datetime. Convert it to UTC before formatting
            (``now_utc.astimezone(timezone.utc)``).

    Returns:
        The new ID.

    Errors:
        ValueError if ``now_utc`` is naive (no timezone).

    Acceptance criteria:
        matches RECORDING_ID_PATTERN; uses UTC even if given a non-UTC aware datetime;
        1000 IDs made in the same second are (with overwhelming probability) distinct -- the
        catalogue's unique constraint is the final guard.
    """
    raise NotImplementedError("F1: owner TBD")
