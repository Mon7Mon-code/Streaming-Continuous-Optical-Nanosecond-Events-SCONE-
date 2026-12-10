"""F4 Storage, integrity and export: acceptance tests.

Owner: Josh Leong. Remove the skip mark from each test as you make it pass.
"""

from __future__ import annotations

import csv
import dataclasses
import errno
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta, timezone

import pytest

from scone.errors import (
    ExportError,
    InsufficientSpaceError,
    IntegrityError,
    OperationCancelledError,
    StorageError,
    UnreadableFileError,
)
from scone.fakes import FakeCatalogue, FakeMetadataExtractor, FakeValidator, SequentialIdFactory
from scone.models import (
    FrameTiming,
    IssueCode,
    RecordingStatus,
    SearchQuery,
    ValidationIssue,
)
from scone.progress import CancelToken
from scone.services.import_service import ImportService
from scone.services.record_service import RecordService
from scone.storage.export import CSV_COLUMNS, Exporter
from scone.storage.integrity import copy_with_sha256, sha256_file
from scone.storage.library import PART_SUFFIX, LibraryStore

SKIP = "F4 not implemented"
WHEN = datetime(2026, 12, 1, 14, 32, 5, tzinfo=UTC)
RID = "SCN-20261201-143205-0001"


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "incoming" / "30359.cine"
    path.parent.mkdir()
    path.write_bytes(bytes(range(256)) * 50_000)  # ~12.8 MB, several chunks
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_sha256_matches_hashlib(source):
    assert sha256_file(source) == digest(source)


def test_sha256_reads_in_chunks_with_progress(source):
    calls = []
    sha256_file(source, chunk_size=1024 * 1024, progress=lambda *a: calls.append(a))
    assert len(calls) >= 12
    assert calls[-1][0] == calls[-1][1] == source.stat().st_size


def test_sha256_can_be_cancelled(source):
    cancel = CancelToken()
    cancel.cancel()
    with pytest.raises(OperationCancelledError):
        sha256_file(source, cancel=cancel)


# --- Extra F4 checksum and copy tests (beyond the skeleton's acceptance tests) ---------------


def cancel_after_first_chunk():
    """A CancelToken plus a progress callback that presses Cancel after the first chunk."""
    cancel = CancelToken()
    calls = []

    def progress(*args):
        calls.append(args)
        cancel.cancel()

    return cancel, progress, calls


def test_sha256_of_missing_file_gives_plain_message(tmp_path):
    with pytest.raises(UnreadableFileError) as info:
        sha256_file(tmp_path / "nope.cine")
    assert info.value.user_message  # plain-language sentence for the user
    assert "nope.cine" in info.value.detail  # technical detail kept for logs


def test_sha256_of_empty_file(tmp_path):
    empty = tmp_path / "empty.cine"
    empty.write_bytes(b"")
    calls = []
    assert sha256_file(empty, progress=lambda *a: calls.append(a)) == hashlib.sha256().hexdigest()
    assert calls == [(0, 0, "Checking empty.cine")]


def test_sha256_cancel_part_way_through(source):
    cancel, progress, calls = cancel_after_first_chunk()
    with pytest.raises(OperationCancelledError):
        sha256_file(source, chunk_size=1024 * 1024, progress=progress, cancel=cancel)
    assert len(calls) == 1  # stopped straight after the first chunk


def test_sha256_rejects_bad_chunk_size(source):
    with pytest.raises(ValueError):
        sha256_file(source, chunk_size=0)


def test_copy_with_sha256_makes_identical_copy(tmp_path, source):
    before = (source.read_bytes(), source.stat().st_mtime_ns)
    calls = []
    sha, size = copy_with_sha256(
        source, tmp_path / "copy.cine", chunk_size=1024 * 1024, progress=lambda *a: calls.append(a)
    )
    assert (tmp_path / "copy.cine").read_bytes() == source.read_bytes()
    assert sha == digest(source)
    assert size == source.stat().st_size
    assert calls[-1][0] == calls[-1][1] == size
    assert (source.read_bytes(), source.stat().st_mtime_ns) == before  # source untouched


def test_copy_with_sha256_never_overwrites(tmp_path, source):
    existing = tmp_path / "copy.cine"
    existing.write_bytes(b"precious")
    with pytest.raises(FileExistsError):
        copy_with_sha256(source, existing)
    assert existing.read_bytes() == b"precious"


def test_copy_with_sha256_cancel_removes_partial_copy(tmp_path, source):
    cancel, progress, _ = cancel_after_first_chunk()
    with pytest.raises(OperationCancelledError):
        copy_with_sha256(
            source, tmp_path / "copy.cine", chunk_size=1024 * 1024, progress=progress, cancel=cancel
        )
    assert not (tmp_path / "copy.cine").exists()


def test_copy_with_sha256_missing_source_creates_nothing(tmp_path):
    with pytest.raises(UnreadableFileError):
        copy_with_sha256(tmp_path / "nope.cine", tmp_path / "copy.cine")
    assert not (tmp_path / "copy.cine").exists()


def test_copy_with_sha256_failure_part_way_removes_partial_copy(tmp_path, source):
    """Simulate the disk filling up after the first chunk has been written."""

    def disk_full(*args):
        raise OSError(28, "No space left on device")

    with pytest.raises(OSError):
        copy_with_sha256(source, tmp_path / "copy.cine", chunk_size=1024 * 1024, progress=disk_full)
    assert not (tmp_path / "copy.cine").exists()


def test_destination_uses_utc_date_folders_and_id(tmp_path):
    store = LibraryStore(tmp_path / "lib")
    assert store.destination_for(RID, "30359.cine", WHEN) == f"2026/2026-12-01/{RID}__30359.cine"


def test_store_copies_verifies_and_keeps_source(tmp_path, source):
    store = LibraryStore(tmp_path / "lib")
    before = (source.read_bytes(), source.stat().st_mtime_ns)
    stored = store.store(source, RID, WHEN, digest(source))
    copy = store.absolute_path(stored.library_path)
    assert copy.read_bytes() == source.read_bytes()
    assert stored.sha256 == digest(source)
    assert stored.size_bytes == source.stat().st_size
    assert (source.read_bytes(), source.stat().st_mtime_ns) == before
    assert not list((tmp_path / "lib").rglob(f"*{PART_SUFFIX}"))


def test_store_never_overwrites(tmp_path, source):
    store = LibraryStore(tmp_path / "lib")
    store.store(source, RID, WHEN, digest(source))
    with pytest.raises(StorageError):
        store.store(source, RID, WHEN, digest(source))


def test_checksum_mismatch_discards_copy(tmp_path, source):
    store = LibraryStore(tmp_path / "lib")
    with pytest.raises(IntegrityError):
        store.store(source, RID, WHEN, "0" * 64)
    assert not [p for p in (tmp_path / "lib").rglob("*") if p.is_file()]


def test_cancelled_copy_leaves_nothing(tmp_path, source):
    store = LibraryStore(tmp_path / "lib")
    cancel = CancelToken()
    cancel.cancel()
    with pytest.raises(OperationCancelledError):
        store.store(source, RID, WHEN, digest(source), cancel=cancel)
    assert not [p for p in (tmp_path / "lib").rglob("*") if p.is_file()]


# --- Extra F4 store tests ------------------------------------------------------------------


def library_files(tmp_path):
    lib = tmp_path / "lib"
    return sorted(p.relative_to(lib).as_posix() for p in lib.rglob("*")) if lib.exists() else []


def test_store_reports_copy_then_check_progress(tmp_path, source):
    calls = []
    LibraryStore(tmp_path / "lib").store(
        source, RID, WHEN, digest(source), progress=lambda *a: calls.append(a)
    )
    messages = [message for _, _, message in calls]
    assert messages[0] == "Copying 30359.cine"
    assert messages[-1] == "Checking " + f"{RID}__30359.cine"
    assert calls[-1][0] == calls[-1][1] == source.stat().st_size


def test_store_accepts_upper_case_checksum(tmp_path, source):
    stored = LibraryStore(tmp_path / "lib").store(source, RID, WHEN, digest(source).upper())
    assert stored.sha256 == digest(source)


def test_store_failure_removes_folders_it_created(tmp_path, source):
    with pytest.raises(IntegrityError):
        LibraryStore(tmp_path / "lib").store(source, RID, WHEN, "0" * 64)
    assert library_files(tmp_path) == []  # not even empty date folders are left


def test_store_cancel_part_way_leaves_nothing(tmp_path, source):
    cancel, progress, _ = cancel_after_first_chunk()
    with pytest.raises(OperationCancelledError):
        LibraryStore(tmp_path / "lib").store(
            source, RID, WHEN, digest(source), progress=progress, cancel=cancel
        )
    assert library_files(tmp_path) == []


def test_store_missing_source_gives_plain_message_and_leaves_nothing(tmp_path):
    with pytest.raises(UnreadableFileError):
        LibraryStore(tmp_path / "lib").store(tmp_path / "gone.cine", RID, WHEN, "0" * 64)
    assert library_files(tmp_path) == []


def test_store_leaves_someone_elses_part_file_alone(tmp_path, source):
    store = LibraryStore(tmp_path / "lib")
    final = store.absolute_path(store.destination_for(RID, source.name, WHEN))
    leftover = final.with_name(final.name + PART_SUFFIX)
    leftover.parent.mkdir(parents=True)
    leftover.write_bytes(b"left from a crash")
    with pytest.raises(StorageError):
        store.store(source, RID, WHEN, digest(source))
    assert leftover.read_bytes() == b"left from a crash"
    assert not final.exists()


def test_store_disk_full_while_copying_is_reported_as_no_space(tmp_path, source, monkeypatch):
    def disk_full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr("scone.storage.library.copy_with_sha256", disk_full)
    with pytest.raises(InsufficientSpaceError) as info:
        LibraryStore(tmp_path / "lib").store(source, RID, WHEN, digest(source))
    assert "space" in info.value.user_message
    assert library_files(tmp_path) == []


def test_store_works_when_drive_has_no_hard_links(tmp_path, source, monkeypatch):
    def no_links(*args):
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(os, "link", no_links)
    store = LibraryStore(tmp_path / "lib")
    stored = store.store(source, RID, WHEN, digest(source))
    assert store.absolute_path(stored.library_path).read_bytes() == source.read_bytes()
    assert not list((tmp_path / "lib").rglob(f"*{PART_SUFFIX}"))


def test_store_refuses_if_destination_appears_during_copy(tmp_path, source):
    """Another program creates the same file name while we are copying."""
    store = LibraryStore(tmp_path / "lib")
    final = store.absolute_path(store.destination_for(RID, source.name, WHEN))

    def sneak_in(done, total, message):
        if not final.exists():
            final.write_bytes(b"someone else's file")

    with pytest.raises(StorageError):
        store.store(source, RID, WHEN, digest(source), progress=sneak_in)
    assert final.read_bytes() == b"someone else's file"  # never overwritten
    assert not list((tmp_path / "lib").rglob(f"*{PART_SUFFIX}"))


def test_store_recheck_mismatch_keeps_copy_for_inspection(tmp_path, source, monkeypatch):
    monkeypatch.setattr("scone.storage.library.sha256_file", lambda *a, **k: "f" * 64)
    store = LibraryStore(tmp_path / "lib")
    with pytest.raises(IntegrityError) as info:
        store.store(source, RID, WHEN, digest(source))
    final = store.absolute_path(store.destination_for(RID, source.name, WHEN))
    assert final.exists()  # kept for inspection
    assert str(final) in info.value.user_message  # and the user is told where


def test_store_cancel_during_recheck_removes_copy(tmp_path, source, monkeypatch):
    def cancelled(*args, **kwargs):
        raise OperationCancelledError()

    monkeypatch.setattr("scone.storage.library.sha256_file", cancelled)
    with pytest.raises(OperationCancelledError):
        LibraryStore(tmp_path / "lib").store(source, RID, WHEN, digest(source))
    assert library_files(tmp_path) == []


def test_not_enough_space_is_reported_before_copying(tmp_path):
    store = LibraryStore(tmp_path / "lib")
    with pytest.raises(InsufficientSpaceError) as info:
        store.ensure_free_space(10**18)
    assert "space" in info.value.user_message.lower() or "full" in info.value.user_message


def test_sidecar_is_written_next_to_file_and_round_trips(tmp_path, make_recording):
    store = LibraryStore(tmp_path / "lib")
    recording = make_recording()
    timing = FrameTiming((1, 2), (5.5, 11.0))
    sidecar = store.write_sidecar(recording, timing)
    content = json.loads(sidecar.read_text("utf-8"))
    assert content["recording_id"] == recording.recording_id
    assert content["sha256"] == recording.sha256
    assert store.read_frame_timing(recording) == timing


# --- Extra F4 sidecar tests ----------------------------------------------------------------


def test_sidecar_sits_next_to_the_stored_recording(tmp_path, source, make_recording):
    store = LibraryStore(tmp_path / "lib")
    stored = store.store(source, RID, WHEN, digest(source))
    recording = make_recording(recording_id=RID, library_path=stored.library_path)
    sidecar = store.write_sidecar(recording)
    assert sidecar == store.absolute_path(stored.library_path).with_name(f"{RID}.json")
    assert json.loads(sidecar.read_text("utf-8"))["schema_version"] == 1


def test_sidecar_can_be_replaced_after_an_edit(tmp_path, make_recording):
    store = LibraryStore(tmp_path / "lib")
    timing = FrameTiming((1, 2), (5.5, 11.0))
    store.write_sidecar(make_recording(), timing)
    edited = make_recording(status=RecordingStatus.DETAILS_INCOMPLETE)
    sidecar = store.write_sidecar(edited, store.read_frame_timing(edited))
    content = json.loads(sidecar.read_text("utf-8"))
    assert content["status"] == RecordingStatus.DETAILS_INCOMPLETE.value
    assert store.read_frame_timing(edited) == timing  # timing kept through the edit
    assert [p.name for p in sidecar.parent.iterdir()] == [sidecar.name]  # no temp files left


def test_read_frame_timing_none_when_no_sidecar_or_no_timing(tmp_path, make_recording):
    store = LibraryStore(tmp_path / "lib")
    recording = make_recording()
    assert store.read_frame_timing(recording) is None
    store.write_sidecar(recording)
    assert store.read_frame_timing(recording) is None


@pytest.mark.parametrize(
    "content",
    [
        "{ not json",
        "[1, 2, 3]",
        '{"schema_version": 99}',
        '{"schema_version": 1, "frame_timing": {"frame_numbers": [1]}}',
        '{"schema_version": 1, "frame_timing": {"frame_numbers": [1], '
        '"time_from_trigger_us": [1.0, 2.0]}}',
    ],
)
def test_damaged_sidecar_gives_plain_message(tmp_path, make_recording, content):
    store = LibraryStore(tmp_path / "lib")
    recording = make_recording()
    sidecar = store.sidecar_path(recording)
    sidecar.parent.mkdir(parents=True)
    sidecar.write_text(content, encoding="utf-8")
    with pytest.raises(StorageError) as info:
        store.read_frame_timing(recording)
    assert "could not be read" in info.value.user_message


def test_sidecar_with_unrelated_problem_still_gives_timing(tmp_path, make_recording):
    """A bad field elsewhere must not block editing (which reads timing, then rewrites)."""
    store = LibraryStore(tmp_path / "lib")
    recording = make_recording()
    sidecar = store.write_sidecar(recording, FrameTiming((1,), (2.0,)))
    content = json.loads(sidecar.read_text("utf-8"))
    content["imported_at_utc"] = "not a date"
    sidecar.write_text(json.dumps(content), encoding="utf-8")
    assert store.read_frame_timing(recording) == FrameTiming((1,), (2.0,))


def test_sidecar_refuses_not_a_number_and_writes_nothing(tmp_path, make_recording):
    store = LibraryStore(tmp_path / "lib")
    recording = make_recording()
    with pytest.raises(StorageError):
        store.write_sidecar(recording, FrameTiming((1,), (float("nan"),)))
    assert library_files(tmp_path) == []


def test_failed_sidecar_write_keeps_old_version(tmp_path, make_recording, monkeypatch):
    store = LibraryStore(tmp_path / "lib")
    recording = make_recording()
    sidecar = store.write_sidecar(recording, FrameTiming((1,), (2.0,)))
    before = sidecar.read_text("utf-8")

    def replace_fails(*args):
        raise PermissionError("file is open in another program")

    monkeypatch.setattr(os, "replace", replace_fails)
    with pytest.raises(StorageError):
        store.write_sidecar(make_recording(status=RecordingStatus.FAILED))
    monkeypatch.undo()
    assert sidecar.read_text("utf-8") == before  # old version untouched
    assert [p.name for p in sidecar.parent.iterdir()] == [sidecar.name]  # temp file removed


@pytest.mark.parametrize("bad_id", ["", "..", "../evil", "a/b", "a\\b", "x:y"])
def test_sidecar_refuses_ids_that_are_not_safe_file_names(tmp_path, make_recording, bad_id):
    with pytest.raises(StorageError):
        LibraryStore(tmp_path / "lib").write_sidecar(make_recording(recording_id=bad_id))


def test_sidecar_is_plain_ascii_json_for_matlab(tmp_path, make_recording):
    store = LibraryStore(tmp_path / "lib")
    recording = make_recording(original_filename="µbubbles_30359.cine")
    sidecar = store.write_sidecar(recording)
    raw = sidecar.read_bytes()
    assert raw.isascii()  # "µ" is written as \u00b5, which every JSON reader understands
    assert json.loads(raw)["original_filename"] == "µbubbles_30359.cine"


def test_paths_outside_the_library_are_refused(tmp_path):
    with pytest.raises(StorageError):
        LibraryStore(tmp_path / "lib").absolute_path("../../etc/passwd")


# --- Extra F4 library path and free-space tests -----------------------------------------


def test_destination_uses_utc_date_even_for_other_time_zones(tmp_path):
    # 00:30 on 2 Dec in UTC+2 is 22:30 on 1 Dec in UTC, so it belongs in the 1 Dec folder.
    plus_two = timezone(timedelta(hours=2))
    when = datetime(2026, 12, 2, 0, 30, tzinfo=plus_two)
    path = LibraryStore(tmp_path / "lib").destination_for(RID, "30359.cine", when)
    assert path.startswith("2026/2026-12-01/")


def test_destination_refuses_time_without_time_zone(tmp_path):
    with pytest.raises(ValueError):
        LibraryStore(tmp_path / "lib").destination_for(RID, "a.cine", datetime(2026, 12, 1))


def test_destination_replaces_characters_windows_forbids(tmp_path):
    path = LibraryStore(tmp_path / "lib").destination_for(RID, 'run<1>:"a/b\\c|?*.cine', WHEN)
    assert path == f"2026/2026-12-01/{RID}__run_1___a_b_c___.cine"


def test_absolute_path_maps_library_path_under_root(tmp_path):
    store = LibraryStore(tmp_path / "lib")
    result = store.absolute_path(f"2026/2026-12-01/{RID}__30359.cine")
    assert result == (tmp_path / "lib" / "2026" / "2026-12-01" / f"{RID}__30359.cine").absolute()


@pytest.mark.parametrize(
    "bad",
    ["", ".", "/etc/passwd", "C:/Windows/x", "2026\\..\\..\\x", "2026/../../outside", "a/../.."],
)
def test_absolute_path_refuses_unsafe_paths(tmp_path, bad):
    with pytest.raises(StorageError) as info:
        LibraryStore(tmp_path / "lib").absolute_path(bad)
    assert "library" in info.value.user_message


def test_free_space_ok_for_small_file_and_library_folder_not_created(tmp_path):
    root = tmp_path / "lib" / "not" / "yet"
    LibraryStore(root).ensure_free_space(1024)  # does not raise
    assert not root.exists()  # only checks; never creates folders


def test_free_space_message_shows_sizes_in_gb(tmp_path):
    with pytest.raises(InsufficientSpaceError) as info:
        LibraryStore(tmp_path).ensure_free_space(10**18)
    message = info.value.user_message
    assert message.startswith("The library drive is full:")
    assert "GB needed" in message and "GB free" in message


def test_export_makes_new_copy_and_json(tmp_path, source, make_recording):
    store = LibraryStore(tmp_path / "lib")
    stored = store.store(source, RID, WHEN, digest(source))
    recording = make_recording(library_path=stored.library_path, sha256=stored.sha256)
    store.write_sidecar(recording)
    exported = Exporter(store).export_recording(recording, tmp_path / "out")
    assert digest(exported) == stored.sha256
    assert (tmp_path / "out" / f"{RID}.json").exists()
    assert store.absolute_path(stored.library_path).exists()  # library untouched


def test_export_refuses_to_overwrite(tmp_path, source, make_recording):
    store = LibraryStore(tmp_path / "lib")
    stored = store.store(source, RID, WHEN, digest(source))
    recording = make_recording(library_path=stored.library_path, sha256=stored.sha256)
    exporter = Exporter(store)
    exporter.export_recording(recording, tmp_path / "out")
    with pytest.raises(ExportError):
        exporter.export_recording(recording, tmp_path / "out")


def test_csv_has_header_and_one_row_per_recording(tmp_path, make_recording):
    csv_path = Exporter(LibraryStore(tmp_path)).export_csv(
        [make_recording(), make_recording(recording_id="SCN-20261201-143205-0002")],
        tmp_path / "r.csv",
    )
    lines = csv_path.read_text("utf-8").splitlines()
    assert lines[0].startswith("recording_id")
    assert len(lines) == 3


# --- Extra F4 export tests -----------------------------------------------------------------


@pytest.fixture
def stored(tmp_path, source, make_recording):
    """A recording really stored in a library, with a sidecar that has frame timing."""
    store = LibraryStore(tmp_path / "lib")
    result = store.store(source, RID, WHEN, digest(source))
    recording = make_recording(
        recording_id=RID,
        original_filename=source.name,
        library_path=result.library_path,
        sha256=result.sha256,
        file_size_bytes=result.size_bytes,
    )
    store.write_sidecar(recording, FrameTiming((1, 2), (5.5, 11.0)))
    return store, recording


def out_files(tmp_path):
    out = tmp_path / "out"
    return sorted(p.name for p in out.iterdir()) if out.exists() else []


def test_export_json_has_details_and_frame_timing(tmp_path, stored):
    store, recording = stored
    exported = Exporter(store).export_recording(recording, tmp_path / "out")
    assert exported.name == f"{RID}__30359.cine"
    content = json.loads((tmp_path / "out" / f"{RID}.json").read_text("utf-8"))
    assert content["recording_id"] == RID
    assert content["sha256"] == recording.sha256
    assert content["experiment"]["operator"] == "Test Operator"
    assert content["frame_timing"] == {"frame_numbers": [1, 2], "time_from_trigger_us": [5.5, 11.0]}
    assert out_files(tmp_path) == [f"{RID}.json", f"{RID}__30359.cine"]  # no .part left


def test_export_reports_progress_and_creates_folder(tmp_path, stored):
    store, recording = stored
    calls = []
    Exporter(store).export_recording(
        recording, tmp_path / "out" / "new", progress=lambda *a: calls.append(a)
    )
    assert calls[0][2] == f"Exporting {RID}"
    assert calls[-1][0] == calls[-1][1] == recording.file_size_bytes


def test_export_refuses_if_only_the_json_exists(tmp_path, stored):
    store, recording = stored
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / f"{RID}.json").write_text("mine", encoding="utf-8")
    with pytest.raises(ExportError):
        Exporter(store).export_recording(recording, tmp_path / "out")
    assert out_files(tmp_path) == [f"{RID}.json"]
    assert (tmp_path / "out" / f"{RID}.json").read_text("utf-8") == "mine"


def test_export_missing_library_file_gives_plain_message(tmp_path, stored):
    store, recording = stored
    store.absolute_path(recording.library_path).unlink()
    with pytest.raises(ExportError) as info:
        Exporter(store).export_recording(recording, tmp_path / "out")
    assert "missing from the library" in info.value.user_message


def test_export_of_damaged_library_copy_is_refused(tmp_path, stored):
    store, recording = stored
    library_copy = store.absolute_path(recording.library_path)
    data = bytearray(library_copy.read_bytes())
    data[1000] ^= 0xFF  # flip one byte, as a failing drive might
    library_copy.write_bytes(bytes(data))
    with pytest.raises(IntegrityError):
        Exporter(store).export_recording(recording, tmp_path / "out")
    assert out_files(tmp_path) == []


def test_export_cancel_part_way_leaves_nothing(tmp_path, stored):
    store, recording = stored
    cancel, progress, _ = cancel_after_first_chunk()
    with pytest.raises(OperationCancelledError):
        Exporter(store).export_recording(recording, tmp_path / "out", progress, cancel)
    assert out_files(tmp_path) == []


def test_export_failure_after_json_removes_it(tmp_path, stored, monkeypatch):
    store, recording = stored

    def move_fails(part, final):
        raise StorageError(detail="simulated")

    monkeypatch.setattr("scone.storage.export.rename_no_overwrite", move_fails)
    with pytest.raises(ExportError):
        Exporter(store).export_recording(recording, tmp_path / "out")
    assert out_files(tmp_path) == []


def test_export_into_the_library_is_refused(tmp_path, stored):
    store, recording = stored
    before = library_files(tmp_path)
    with pytest.raises(ExportError) as info:
        Exporter(store).export_recording(recording, tmp_path / "lib" / "exports")
    assert "outside the SCONE library" in info.value.user_message
    assert library_files(tmp_path) == before


def test_export_with_damaged_sidecar_gives_export_error(tmp_path, stored):
    store, recording = stored
    store.sidecar_path(recording).write_text("{ broken", encoding="utf-8")
    with pytest.raises(ExportError):
        Exporter(store).export_recording(recording, tmp_path / "out")
    assert out_files(tmp_path) == []


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_csv_has_every_field_once_and_reads_back(tmp_path, make_recording):
    recording = make_recording()
    recording = dataclasses.replace(
        recording,
        experiment=dataclasses.replace(
            recording.experiment, tags=("good run", "repeat"), notes='line 1, "quoted"\nline 2'
        ),
    )
    path = Exporter(LibraryStore(tmp_path / "lib")).export_csv([recording], tmp_path / "r.csv")
    rows = read_csv(path)
    assert len(CSV_COLUMNS) == len(set(CSV_COLUMNS))  # no duplicate column names
    assert list(rows[0]) == CSV_COLUMNS
    row = rows[0]
    assert row["recording_id"] == recording.recording_id
    assert row["sha256"] == recording.sha256
    assert row["status"] == recording.status.value
    assert row["frame_rate_fps"] == "180000.0"
    assert row["operator"] == "Test Operator"
    assert row["tags"] == "good run;repeat"
    assert row["notes"] == 'line 1, "quoted"\nline 2'  # commas, quotes, new lines survive
    assert row["description"] == ""  # unknown (None) -> empty cell


def test_csv_with_no_recordings_has_just_the_header(tmp_path):
    path = Exporter(LibraryStore(tmp_path / "lib")).export_csv([], tmp_path / "r.csv")
    assert path.read_text("utf-8").splitlines() == [",".join(CSV_COLUMNS)]


def test_csv_refuses_to_overwrite(tmp_path, make_recording):
    existing = tmp_path / "r.csv"
    existing.write_text("precious", encoding="utf-8")
    with pytest.raises(ExportError):
        Exporter(LibraryStore(tmp_path / "lib")).export_csv([make_recording()], existing)
    assert existing.read_text("utf-8") == "precious"


def test_csv_in_missing_folder_gives_plain_message(tmp_path, make_recording):
    with pytest.raises(ExportError) as info:
        Exporter(LibraryStore(tmp_path / "lib")).export_csv(
            [make_recording()], tmp_path / "no" / "such" / "r.csv"
        )
    assert "could not be created" in info.value.user_message


# --- End to end: real F4 inside the shared services, with F1-F3 fakes -----------------------
# These run the same code path as the app (ImportService / RecordService), so they show that
# F4 fits the frozen services, not just its own tests.


class ContentHashingValidator(FakeValidator):
    """The F1 fake, but with a real content SHA-256 (the fake hashes name + size, which the
    real store would rightly reject as a mismatch). Stands in for F1 until it lands."""

    def validate(self, path, find_by_checksum, progress=None, cancel=None):
        result = super().validate(path, find_by_checksum, progress, cancel)
        if result.sha256 is None:
            return result
        sha = sha256_file(path)
        existing = find_by_checksum(sha)
        if existing is not None:
            issue = ValidationIssue(IssueCode.DUPLICATE, f"Already in the library as {existing}.")
            return dataclasses.replace(result, sha256=sha, issues=(issue,))
        return dataclasses.replace(result, sha256=sha)


@pytest.fixture
def services(tmp_path, complete_experiment):
    store = LibraryStore(tmp_path / "lib")
    catalogue = FakeCatalogue()
    importer = ImportService(
        validator=ContentHashingValidator(),
        extractor=FakeMetadataExtractor(),
        storage=store,
        catalogue=catalogue,
        id_factory=SequentialIdFactory(),
        clock=lambda: WHEN,
    )
    records = RecordService(catalogue, store, Exporter(store), clock=lambda: WHEN)
    return importer, records, store, complete_experiment


def import_file(importer, path, experiment):
    preview = importer.prepare(path)
    assert preview.can_import, preview.issues
    return importer.commit(preview, experiment)


def test_end_to_end_import_edit_export(tmp_path, source, services):
    importer, records, store, experiment = services
    source_before = source.read_bytes()

    # Import: verified copy + sidecar (with frame timing) + catalogue row.
    outcome = import_file(importer, source, experiment)
    assert outcome.success, outcome.message
    recording = outcome.recording
    copy = store.absolute_path(recording.library_path)
    assert copy.read_bytes() == source_before
    assert recording.library_path.startswith("2026/2026-12-01/")
    assert store.read_frame_timing(recording) is not None
    assert source.read_bytes() == source_before  # original untouched

    # Edit: sidecar rewritten, frame timing kept, video untouched.
    new_details = dataclasses.replace(experiment, pressure_kpa=450.0)
    updated = records.update_details(recording.recording_id, new_details)
    sidecar = json.loads(store.sidecar_path(updated).read_text("utf-8"))
    assert sidecar["experiment"]["pressure_kpa"] == 450.0
    assert store.read_frame_timing(updated) is not None
    assert digest(copy) == recording.sha256

    # Export one recording, then the search results as CSV.
    exported = records.export(recording.recording_id, tmp_path / "out")
    assert digest(exported) == recording.sha256
    assert (
        json.loads((tmp_path / "out" / f"{recording.recording_id}.json").read_text("utf-8"))[
            "experiment"
        ]["pressure_kpa"]
        == 450.0
    )
    csv_path = records.export_search_csv(SearchQuery(), tmp_path / "out" / "results.csv")
    rows = read_csv(csv_path)
    assert [row["recording_id"] for row in rows] == [recording.recording_id]
    assert rows[0]["pressure_kpa"] == "450.0"


def test_end_to_end_same_file_twice_is_refused(source, services):
    importer, _, store, experiment = services
    first = import_file(importer, source, experiment)
    assert first.success
    preview = importer.prepare(source)
    assert not preview.can_import
    assert first.recording.recording_id in " ".join(i.message for i in preview.issues)


def test_end_to_end_full_library_is_reported_and_nothing_saved(tmp_path, source, services):
    importer, records, store, experiment = services
    preview = importer.prepare(source)
    store.ensure_free_space = lambda size: LibraryStore.ensure_free_space(store, 10**18)
    outcome = importer.commit(preview, experiment)
    assert not outcome.success
    assert "full" in outcome.message
    assert library_files(tmp_path) == []
    assert records.search(SearchQuery()) == []
