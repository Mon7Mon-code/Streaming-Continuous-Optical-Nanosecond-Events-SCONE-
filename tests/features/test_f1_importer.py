"""F1 Import and validation: acceptance tests.

Owner: Moniejan. Synthetic .cine files come from ``cine_builder.py``.
Never commit a real lab recording.
"""

from __future__ import annotations

import hashlib
import re
import struct
from datetime import UTC, datetime, timedelta, timezone

import pytest

import scone.importer.validator as validator_module
from scone.errors import CatalogueError, OperationCancelledError
from scone.importer.ids import new_recording_id
from scone.importer.validator import CineValidator
from scone.models import RECORDING_ID_PATTERN, IssueCode
from scone.progress import CancelToken, check_cancelled, report
from scone.storage import integrity

from .cine_builder import cine_bytes, write_cine

HASH_CHUNK = 8 * 1024 * 1024


def no_duplicates(_sha256: str) -> None:
    return None


def _stand_in_sha256_file(path, chunk_size=HASH_CHUNK, progress=None, cancel=None):
    """hashlib stand-in used only while F4's sha256_file is still a stub on main."""
    total = path.stat().st_size
    digest = hashlib.sha256()
    done = 0
    with path.open("rb") as handle:
        while True:
            check_cancelled(cancel)
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
            done += len(chunk)
            report(progress, done, total, f"Checking {path.name}")
    if total == 0:
        report(progress, 0, 0, f"Checking {path.name}")
    return digest.hexdigest()


@pytest.fixture(autouse=True)
def _sha256_until_f4_lands(tmp_path, monkeypatch):
    """Use F4's real sha256_file when it exists; otherwise a hashlib stand-in."""
    probe = tmp_path / "probe.bin"
    probe.write_bytes(b"x")
    try:
        integrity.sha256_file(probe)
    except NotImplementedError:
        monkeypatch.setattr(validator_module, "sha256_file", _stand_in_sha256_file)
    probe.unlink()


@pytest.fixture
def cine(tmp_path):
    return write_cine(tmp_path / "recording.cine")


def test_valid_file_passes_and_has_sha256(cine):
    result = CineValidator().validate(cine, no_duplicates)
    assert result.ok, result.issues
    assert result.sha256 == hashlib.sha256(cine.read_bytes()).hexdigest()
    assert result.expected_size == result.actual_size == cine.stat().st_size


def test_upper_case_extension_is_accepted(tmp_path):
    path = write_cine(tmp_path / "RECORDING.CINE")
    assert CineValidator().validate(path, no_duplicates).ok


def test_wrong_extension_is_unsupported(tmp_path):
    path = tmp_path / "video.avi"
    path.write_bytes(b"RIFF....")
    result = CineValidator().validate(path, no_duplicates)
    assert not result.ok
    assert result.issues[0].code == IssueCode.UNSUPPORTED_FORMAT


def test_cine_extension_without_ci_magic_is_unsupported(tmp_path):
    path = tmp_path / "fake.cine"
    path.write_bytes(b"NOT A CINE FILE")
    assert CineValidator().validate(path, no_duplicates).issues[0].code in (
        IssueCode.UNSUPPORTED_FORMAT,
        IssueCode.UNREADABLE,
    )


def test_missing_file_is_unreadable_not_a_crash(tmp_path):
    result = CineValidator().validate(tmp_path / "gone.cine", no_duplicates)
    assert result.issues[0].code == IssueCode.UNREADABLE


def test_folder_named_cine_is_unreadable(tmp_path):
    folder = tmp_path / "folder.cine"
    folder.mkdir()
    assert CineValidator().validate(folder, no_duplicates).issues[0].code == IssueCode.UNREADABLE


def test_corrupt_header_is_unreadable(tmp_path):
    path = tmp_path / "corrupt.cine"
    path.write_bytes(b"CI" + b"\xff" * 10)  # header cut short
    assert CineValidator().validate(path, no_duplicates).issues[0].code == IssueCode.UNREADABLE


def test_offset_table_beyond_end_is_unreadable(tmp_path):
    path = tmp_path / "cut.cine"
    path.write_bytes(cine_bytes()[:100])  # header intact, offset table missing
    assert CineValidator().validate(path, no_duplicates).issues[0].code == IssueCode.UNREADABLE


def test_zero_annotation_size_is_unreadable(tmp_path):
    data = bytearray(cine_bytes())
    image_count = struct.unpack_from("<I", data, 20)[0]
    off_image_offsets = struct.unpack_from("<I", data, 32)[0]
    last_offset = struct.unpack_from("<q", data, off_image_offsets + (image_count - 1) * 8)[0]
    struct.pack_into("<I", data, last_offset, 0)
    path = tmp_path / "bad_annotation.cine"
    path.write_bytes(bytes(data))
    assert CineValidator().validate(path, no_duplicates).issues[0].code == IssueCode.UNREADABLE


def test_truncated_file_is_incomplete_with_sizes(tmp_path):
    path = tmp_path / "truncated.cine"
    path.write_bytes(cine_bytes(width=64, height=64)[:-1000])
    result = CineValidator().validate(path, no_duplicates)
    assert result.issues[0].code == IssueCode.INCOMPLETE
    assert result.actual_size == result.expected_size - 1000
    message = result.issues[0].message.lower()
    assert "incomplete" in message
    assert "1.0 kb shorter" in message


def test_file_cut_before_last_frame_is_incomplete(tmp_path):
    data = cine_bytes(width=64, height=64)
    path = tmp_path / "very_short.cine"
    path.write_bytes(data[: len(data) - 64 * 64 * 2 - 6])  # stops inside last annotation
    result = CineValidator().validate(path, no_duplicates)
    assert result.issues[0].code == IssueCode.INCOMPLETE
    assert not result.ok


def test_file_with_extra_bytes_is_incomplete(tmp_path):
    path = tmp_path / "padded.cine"
    path.write_bytes(cine_bytes() + b"junk")
    assert CineValidator().validate(path, no_duplicates).issues[0].code == IssueCode.INCOMPLETE


def test_duplicate_names_existing_recording(cine):
    result = CineValidator().validate(cine, lambda sha: "SCN-20261201-143205-7f3a")
    assert result.issues[0].code == IssueCode.DUPLICATE
    assert "SCN-20261201-143205-7f3a" in result.issues[0].message
    assert not result.ok


def test_duplicate_lookup_receives_the_file_sha256(cine):
    seen = []
    CineValidator().validate(cine, lambda sha: seen.append(sha))
    assert seen == [hashlib.sha256(cine.read_bytes()).hexdigest()]


def test_file_is_never_modified(cine):
    before = (cine.read_bytes(), cine.stat().st_mtime_ns)
    CineValidator().validate(cine, no_duplicates)
    assert (cine.read_bytes(), cine.stat().st_mtime_ns) == before


def test_progress_reported_while_hashing(tmp_path):
    # 3 frames of 3 MiB each: larger than one 8 MiB hashing chunk.
    path = write_cine(tmp_path / "big.cine", width=1024, height=1536, bytes_per_pixel=2)
    assert path.stat().st_size > HASH_CHUNK
    calls = []
    result = CineValidator().validate(path, no_duplicates, progress=lambda *a: calls.append(a))
    assert result.ok
    assert len(calls) >= 2
    assert calls[-1][0] == calls[-1][1] == path.stat().st_size


def test_cancel_stops_validation(cine):
    token = CancelToken()
    token.cancel()
    with pytest.raises(OperationCancelledError):
        CineValidator().validate(cine, no_duplicates, cancel=token)


def test_duplicate_lookup_errors_are_passed_on(cine):
    # A database problem is not a problem with the file: F1 must not hide it as an issue.
    def broken_lookup(_sha256: str) -> None:
        raise CatalogueError("The library database could not be read.")

    with pytest.raises(CatalogueError):
        CineValidator().validate(cine, broken_lookup)


def test_new_id_matches_pattern_and_uses_utc():
    london_winter = datetime(2026, 12, 1, 14, 32, 5, tzinfo=UTC)
    tokyo = london_winter.astimezone(timezone(timedelta(hours=9)))
    recording_id = new_recording_id(tokyo)
    assert RECORDING_ID_PATTERN.match(recording_id)
    assert recording_id.startswith("SCN-20261201-143205-")
    assert re.fullmatch(r"[0-9a-f]{4}", recording_id[-4:])


def test_ids_made_in_the_same_second_are_distinct():
    now = datetime(2026, 12, 1, 14, 32, 5, tzinfo=UTC)
    assert len({new_recording_id(now) for _ in range(50)}) > 1


def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError):
        new_recording_id(datetime(2026, 12, 1, 14, 32, 5))
