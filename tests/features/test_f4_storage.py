"""F4 Storage, integrity and export: acceptance tests.

Owner: TBD. Remove the skip mark from each test as you make it pass.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

import pytest

from scone.errors import (
    ExportError,
    InsufficientSpaceError,
    IntegrityError,
    OperationCancelledError,
    StorageError,
)
from scone.models import FrameTiming
from scone.progress import CancelToken
from scone.storage.export import Exporter
from scone.storage.integrity import sha256_file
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


@pytest.mark.skip(reason=SKIP)
def test_sha256_matches_hashlib(source):
    assert sha256_file(source) == digest(source)


@pytest.mark.skip(reason=SKIP)
def test_sha256_reads_in_chunks_with_progress(source):
    calls = []
    sha256_file(source, chunk_size=1024 * 1024, progress=lambda *a: calls.append(a))
    assert len(calls) >= 12
    assert calls[-1][0] == calls[-1][1] == source.stat().st_size


@pytest.mark.skip(reason=SKIP)
def test_sha256_can_be_cancelled(source):
    cancel = CancelToken()
    cancel.cancel()
    with pytest.raises(OperationCancelledError):
        sha256_file(source, cancel=cancel)


@pytest.mark.skip(reason=SKIP)
def test_destination_uses_utc_date_folders_and_id(tmp_path):
    store = LibraryStore(tmp_path / "lib")
    assert store.destination_for(RID, "30359.cine", WHEN) == f"2026/2026-12-01/{RID}__30359.cine"


@pytest.mark.skip(reason=SKIP)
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


@pytest.mark.skip(reason=SKIP)
def test_store_never_overwrites(tmp_path, source):
    store = LibraryStore(tmp_path / "lib")
    store.store(source, RID, WHEN, digest(source))
    with pytest.raises(StorageError):
        store.store(source, RID, WHEN, digest(source))


@pytest.mark.skip(reason=SKIP)
def test_checksum_mismatch_discards_copy(tmp_path, source):
    store = LibraryStore(tmp_path / "lib")
    with pytest.raises(IntegrityError):
        store.store(source, RID, WHEN, "0" * 64)
    assert not [p for p in (tmp_path / "lib").rglob("*") if p.is_file()]


@pytest.mark.skip(reason=SKIP)
def test_cancelled_copy_leaves_nothing(tmp_path, source):
    store = LibraryStore(tmp_path / "lib")
    cancel = CancelToken()
    cancel.cancel()
    with pytest.raises(OperationCancelledError):
        store.store(source, RID, WHEN, digest(source), cancel=cancel)
    assert not [p for p in (tmp_path / "lib").rglob("*") if p.is_file()]


@pytest.mark.skip(reason=SKIP)
def test_not_enough_space_is_reported_before_copying(tmp_path):
    store = LibraryStore(tmp_path / "lib")
    with pytest.raises(InsufficientSpaceError) as info:
        store.ensure_free_space(10**18)
    assert "space" in info.value.user_message.lower() or "full" in info.value.user_message


@pytest.mark.skip(reason=SKIP)
def test_sidecar_is_written_next_to_file_and_round_trips(tmp_path, make_recording):
    store = LibraryStore(tmp_path / "lib")
    recording = make_recording()
    timing = FrameTiming((1, 2), (5.5, 11.0))
    sidecar = store.write_sidecar(recording, timing)
    content = json.loads(sidecar.read_text("utf-8"))
    assert content["recording_id"] == recording.recording_id
    assert content["sha256"] == recording.sha256
    assert store.read_frame_timing(recording) == timing


@pytest.mark.skip(reason=SKIP)
def test_paths_outside_the_library_are_refused(tmp_path):
    with pytest.raises(StorageError):
        LibraryStore(tmp_path / "lib").absolute_path("../../etc/passwd")


@pytest.mark.skip(reason=SKIP)
def test_export_makes_new_copy_and_json(tmp_path, source, make_recording):
    store = LibraryStore(tmp_path / "lib")
    stored = store.store(source, RID, WHEN, digest(source))
    recording = make_recording(library_path=stored.library_path, sha256=stored.sha256)
    store.write_sidecar(recording)
    exported = Exporter(store).export_recording(recording, tmp_path / "out")
    assert digest(exported) == stored.sha256
    assert (tmp_path / "out" / f"{RID}.json").exists()
    assert store.absolute_path(stored.library_path).exists()  # library untouched


@pytest.mark.skip(reason=SKIP)
def test_export_refuses_to_overwrite(tmp_path, source, make_recording):
    store = LibraryStore(tmp_path / "lib")
    stored = store.store(source, RID, WHEN, digest(source))
    recording = make_recording(library_path=stored.library_path, sha256=stored.sha256)
    exporter = Exporter(store)
    exporter.export_recording(recording, tmp_path / "out")
    with pytest.raises(ExportError):
        exporter.export_recording(recording, tmp_path / "out")


@pytest.mark.skip(reason=SKIP)
def test_csv_has_header_and_one_row_per_recording(tmp_path, make_recording):
    csv_path = Exporter(LibraryStore(tmp_path)).export_csv(
        [make_recording(), make_recording(recording_id="SCN-20261201-143205-0002")],
        tmp_path / "r.csv",
    )
    lines = csv_path.read_text("utf-8").splitlines()
    assert lines[0].startswith("recording_id")
    assert len(lines) == 3
