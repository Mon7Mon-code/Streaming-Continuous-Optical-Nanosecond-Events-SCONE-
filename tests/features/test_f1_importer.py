"""F1 Import and validation: acceptance tests.

Owner: TBD. Remove the skip mark from each test as you make it pass.

You will need synthetic .cine bytes. Write a small helper in this folder (e.g.
``cine_builder.py``) that writes a 44-byte CINEFILEHEADER, a 40-byte BITMAPINFOHEADER, an
image-offset table and N fake frames -- see docs/FEATURES.md (F1) for the verified layout.
Never commit a real lab recording.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone

import pytest

from scone.importer.ids import new_recording_id
from scone.importer.validator import CineValidator
from scone.models import RECORDING_ID_PATTERN, IssueCode

SKIP = "F1 not implemented"


def no_duplicates(_sha256: str) -> None:
    return None


@pytest.mark.skip(reason=SKIP)
def test_valid_file_passes_and_has_sha256(tmp_path):
    path = ...  # build a complete synthetic .cine with your helper
    result = CineValidator().validate(path, no_duplicates)
    assert result.ok
    assert re.fullmatch(r"[0-9a-f]{64}", result.sha256)
    assert result.expected_size == result.actual_size


@pytest.mark.skip(reason=SKIP)
def test_wrong_extension_is_unsupported(tmp_path):
    path = tmp_path / "video.avi"
    path.write_bytes(b"RIFF....")
    result = CineValidator().validate(path, no_duplicates)
    assert not result.ok
    assert result.issues[0].code == IssueCode.UNSUPPORTED_FORMAT


@pytest.mark.skip(reason=SKIP)
def test_cine_extension_without_ci_magic_is_unsupported(tmp_path):
    path = tmp_path / "fake.cine"
    path.write_bytes(b"NOT A CINE FILE")
    assert CineValidator().validate(path, no_duplicates).issues[0].code in (
        IssueCode.UNSUPPORTED_FORMAT,
        IssueCode.UNREADABLE,
    )


@pytest.mark.skip(reason=SKIP)
def test_missing_file_is_unreadable_not_a_crash(tmp_path):
    result = CineValidator().validate(tmp_path / "gone.cine", no_duplicates)
    assert result.issues[0].code == IssueCode.UNREADABLE


@pytest.mark.skip(reason=SKIP)
def test_corrupt_header_is_unreadable(tmp_path):
    path = tmp_path / "corrupt.cine"
    path.write_bytes(b"CI" + b"\xff" * 10)  # header cut short
    assert CineValidator().validate(path, no_duplicates).issues[0].code == IssueCode.UNREADABLE


@pytest.mark.skip(reason=SKIP)
def test_truncated_file_is_incomplete_with_sizes():
    path = ...  # complete synthetic file with the last 1000 bytes removed
    result = CineValidator().validate(path, no_duplicates)
    assert result.issues[0].code == IssueCode.INCOMPLETE
    assert result.actual_size == result.expected_size - 1000
    assert "incomplete" in result.issues[0].message.lower()


@pytest.mark.skip(reason=SKIP)
def test_file_with_extra_bytes_is_incomplete():
    path = ...  # complete synthetic file with junk appended
    assert CineValidator().validate(path, no_duplicates).issues[0].code == IssueCode.INCOMPLETE


@pytest.mark.skip(reason=SKIP)
def test_duplicate_names_existing_recording():
    path = ...  # complete synthetic file
    result = CineValidator().validate(path, lambda sha: "SCN-20261201-143205-7f3a")
    assert result.issues[0].code == IssueCode.DUPLICATE
    assert "SCN-20261201-143205-7f3a" in result.issues[0].message


@pytest.mark.skip(reason=SKIP)
def test_file_is_never_modified():
    path = ...  # complete synthetic file
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    CineValidator().validate(path, no_duplicates)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


@pytest.mark.skip(reason=SKIP)
def test_progress_reported_while_hashing():
    path = ...  # synthetic file larger than one hashing chunk
    calls = []
    CineValidator().validate(path, no_duplicates, progress=lambda *a: calls.append(a))
    assert calls and calls[-1][0] == calls[-1][1]


@pytest.mark.skip(reason=SKIP)
def test_new_id_matches_pattern_and_uses_utc():
    london_winter = datetime(2026, 12, 1, 14, 32, 5, tzinfo=UTC)
    tokyo = london_winter.astimezone(timezone(timedelta(hours=9)))
    recording_id = new_recording_id(tokyo)
    assert RECORDING_ID_PATTERN.match(recording_id)
    assert recording_id.startswith("SCN-20261201-143205-")


@pytest.mark.skip(reason=SKIP)
def test_ids_made_in_the_same_second_are_distinct():
    now = datetime(2026, 12, 1, 14, 32, 5, tzinfo=UTC)
    assert len({new_recording_id(now) for _ in range(50)}) > 1


@pytest.mark.skip(reason=SKIP)
def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError):
        new_recording_id(datetime(2026, 12, 1, 14, 32, 5))
