"""F4 checks against REAL lab recordings. Skipped unless ``SCONE_SAMPLE_CINE`` is set.

Owner: Josh Leong (F4). Results and how to run: ``src/scone/storage/README.md``, section
"Real-file testing".

Set ``SCONE_SAMPLE_CINE`` to one or more .cine paths separated by the OS path separator
(";" on Windows, ":" on macOS/Linux)::

    # macOS / Linux
    SCONE_SAMPLE_CINE=~/Downloads/another_test30359.cine:~/Downloads/30359.cine \\
        python -m pytest tests/integration/test_f4_real_files.py -v

    # Windows PowerShell
    $env:SCONE_SAMPLE_CINE = "C:\\data\\another_test30359.cine;C:\\data\\30359.cine"
    python -m pytest tests/integration/test_f4_real_files.py -v

Safety: the real files are only ever READ. Every copy goes into pytest's temporary folder
(deleted automatically), and each test checks that the original's size, modified time and
fingerprint are unchanged afterwards. No .cine file is ever added to the repository.

Unlike F1/F2, F4 never interprets .cine contents (it copies and fingerprints bytes), so
these tests confirm that the real files behave exactly like the synthetic test data.
"""

from __future__ import annotations

import csv
import hashlib
import os
import tracemalloc
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scone.errors import StorageError
from scone.models import ExperimentMetadata, FrameTiming, Recording, RecordingStatus
from scone.storage.export import CSV_COLUMNS, Exporter
from scone.storage.integrity import CHUNK_SIZE_BYTES, sha256_file
from scone.storage.library import PART_SUFFIX, LibraryStore

ENV_VAR = "SCONE_SAMPLE_CINE"

#: Known sizes (from docs) and SHA-256 fingerprints of the lab sample files. A fingerprint is
#: only listed once someone has computed it independently (e.g. ``shasum -a 256`` or
#: PowerShell ``Get-FileHash``); unknown ones are simply not checked.
KNOWN = {
    "another_test30359.cine": dict(
        size=33_312_228,
        # Checked 2026-12-10 with macOS `shasum -a 256` and with sha256_file.
        sha256="cf6b208982aa5a9536a2e89755d9dada5583a97f68f35f0b0537eaf35c310b31",
    ),
    "30359.cine": dict(size=83_773_468, sha256=None),
}

WHEN = datetime(2026, 12, 1, 14, 32, 5, tzinfo=UTC)
RID = "SCN-20261201-143205-f4f4"


def sample_paths() -> list[Path]:
    value = os.environ.get(ENV_VAR, "")
    return [Path(part).expanduser() for part in value.split(os.pathsep) if part.strip()]


pytestmark = pytest.mark.skipif(not sample_paths(), reason=f"{ENV_VAR} not set")

PATHS = sample_paths() or [Path("unset.cine")]


def fingerprint_of_original(path: Path) -> tuple[int, int, str]:
    """(size, modified time, SHA-256) computed with hashlib only, independent of F4."""
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, digest


@pytest.fixture(params=PATHS, ids=lambda p: p.name)
def real_file(request):
    """One real recording; after the test, assert the original was not changed at all."""
    path: Path = request.param
    if not path.is_file():
        pytest.fail(f"{ENV_VAR} points to a file that does not exist: {path}")
    before = fingerprint_of_original(path)
    yield path, before[2]
    assert fingerprint_of_original(path) == before, "the original recording was modified!"


def make_recording(path: Path, library_path: str, sha256: str) -> Recording:
    return Recording(
        recording_id=RID,
        original_filename=path.name,
        source_path=str(path),
        library_path=library_path,
        file_size_bytes=path.stat().st_size,
        sha256=sha256,
        imported_at_utc=WHEN,
        updated_at_utc=WHEN,
        status=RecordingStatus.STORED,
        experiment=ExperimentMetadata(operator="F4 real-file test", tags=("µ test", "real file")),
    )


def test_file_is_the_complete_known_sample(real_file):
    path, sha = real_file
    known = KNOWN.get(path.name)
    if known is None:
        pytest.skip(f"no known values for {path.name}")
    assert path.stat().st_size == known["size"], "incomplete or different download"
    if known["sha256"] is not None:
        assert sha == known["sha256"]


def test_sha256_file_matches_hashlib_with_progress(real_file):
    path, sha = real_file
    calls = []
    assert sha256_file(path, progress=lambda *a: calls.append(a)) == sha
    size = path.stat().st_size
    assert len(calls) == -(-size // CHUNK_SIZE_BYTES)  # one call per 8 MiB chunk
    assert calls[-1] == (size, size, f"Checking {path.name}")


def test_memory_stays_flat_while_hashing(real_file):
    """Python memory must stay around one chunk, not grow with the recording's size."""
    path, _ = real_file
    tracemalloc.start()
    try:
        sha256_file(path)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 3 * CHUNK_SIZE_BYTES, f"peak {peak / 1e6:.1f} MB"


def test_store_sidecar_export_and_csv(real_file, tmp_path):
    path, sha = real_file
    store = LibraryStore(tmp_path / "lib")
    store.ensure_free_space(path.stat().st_size)

    # Store: verified, byte-identical copy in the right place, no .part left behind.
    messages = []
    stored = store.store(path, RID, WHEN, sha, progress=lambda d, t, m: messages.append(m))
    copy = store.absolute_path(stored.library_path)
    assert stored.library_path == f"2026/2026-12-01/{RID}__{path.name}"
    assert (stored.sha256, stored.size_bytes) == (sha, path.stat().st_size)
    assert fingerprint_of_original(copy)[2] == sha
    assert list(dict.fromkeys(messages)) == [f"Copying {path.name}", f"Checking {copy.name}"]
    assert not list((tmp_path / "lib").rglob(f"*{PART_SUFFIX}"))

    # Storing again never overwrites.
    with pytest.raises(StorageError):
        store.store(path, RID, WHEN, sha)

    # Sidecar with realistic frame timing (254 frames at 180,000 fps).
    recording = make_recording(path, stored.library_path, sha)
    timing = FrameTiming(tuple(range(279_293, 279_293 + 254)), tuple(i / 0.18 for i in range(254)))
    sidecar = store.write_sidecar(recording, timing)
    assert sidecar.read_bytes().isascii()
    assert store.read_frame_timing(recording) == timing

    # Export: verified copy + JSON, then a CSV.
    exporter = Exporter(store)
    exported = exporter.export_recording(recording, tmp_path / "out")
    assert fingerprint_of_original(exported)[2] == sha
    assert (tmp_path / "out" / f"{RID}.json").is_file()
    csv_path = exporter.export_csv([recording], tmp_path / "out" / "results.csv")
    with csv_path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert list(rows[0]) == CSV_COLUMNS
    assert rows[0]["sha256"] == sha
    assert rows[0]["tags"] == "µ test;real file"
