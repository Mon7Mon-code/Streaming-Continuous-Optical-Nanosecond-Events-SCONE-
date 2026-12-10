# SCONE features (F1-F6)

Each feature has its own package, its own fake and its own acceptance tests. Owners are TBD.
Work only in your own files (see CONTRIBUTING.md). Develop against the fakes of the others.
Un-skip your tests in `tests/features/` as they pass.

| | Feature | Owner | Branch |
|---|---|---|---|
| F1 | Import and validation | TBD | `feature/f1-import` |
| F2 | Camera metadata extraction | TBD | `feature/f2-metadata` |
| F3 | Catalogue database and search | TBD | `feature/f3-catalogue` |
| F4 | Storage, integrity and export | TBD | `feature/f4-storage` |
| F5 | User interface | TBD | `feature/f5-ui` |
| F6 | Watch folder (optional stretch) | TBD | `feature/f6-watch-folder` |

**Suggested order for the 11 Dec demo.** All five can start today against the fakes. Merge
order: F4 integrity → F1 → F2 → F3 → F4 storage/export → F5. Run `python -m scone` after each
merge.

---

## F1 Import and validation

**Scope.** Decide whether a file may be imported. Supported format, opens, complete (size vs
header), SHA-256, duplicate. Plain-language errors, never a crash. Generate unique recording IDs.

**User stories.** US-06 (unique ID), US-10 (clear failures), NFR-02 (never report a failed
import as success).

**Files owned.** `src/scone/importer/validator.py`, `src/scone/importer/ids.py`,
`src/scone/fakes/fake_importer.py`, `tests/features/test_f1_importer.py` (plus a synthetic-cine
helper you write in `tests/features/`).

**Interface.**
```python
class CineValidator:
    def validate(self, path: Path, find_by_checksum: Callable[[str], str | None],
                 progress: ProgressCallback | None = None,
                 cancel: CancelToken | None = None) -> ValidationResult
def new_recording_id(now_utc: datetime) -> str        # SCN-YYYYMMDD-HHMMSS-xxxx (UTC)
```

**Acceptance criteria.**
- A valid file gives `result.ok`, with `sha256` and equal `expected_size`/`actual_size`.
- A wrong extension, or no `CI` magic bytes, gives UNSUPPORTED_FORMAT.
- A missing, locked or corrupt header gives UNREADABLE, not an exception.
- A truncated file (or one with extra bytes) gives INCOMPLETE, and the message says how much
  is missing.
- A file already in the library gives DUPLICATE, and the message names the existing ID.
- Progress is reported while hashing, and cancel works.
- The file is never modified.
- IDs match `RECORDING_ID_PATTERN`, use UTC, and differ when made within the same second.

**Completeness rule.** Verified on both lab files with an exact match. Both files are
uncompressed (`Compression = 0`, `Version = 1`).
```
header (44 bytes, little-endian): "CI", HeaderSize u16, Compression u16, Version u16,
  FirstMovieImage i32, TotalImageCount u32, FirstImageNo i32, ImageCount u32,
  OffImageHeader u32, OffSetup u32, OffImageOffsets u32, TriggerTime u64
image offsets: ImageCount × int64 at OffImageOffsets
each image: annotation size u32 at its offset, then the annotation, then biSizeImage bytes
expected_size = last_offset + annotation_size(at last_offset) + biSizeImage
```
| File | ImageCount | biSizeImage | last offset | annotation | expected = actual |
|---|---|---|---|---|---|
| another_test30359.cine | 254 | 131,072 | 33,181,148 | 8 | 33,312,228 |
| 30359.cine | 213 | 393,216 | 83,380,244 | 8 | 83,773,468 |

**Dependencies.** F4 `sha256_file` (use the F4 fake behaviour or `hashlib` in tests until it
lands). The catalogue lookup arrives as a plain function, so no F3 is needed.

**What to fake.** Nothing upstream. Pass `lambda sha: None` or `lambda sha: "SCN-..."` as
`find_by_checksum`. Synthetic `.cine` bytes come from your own helper.

---

## F2 Camera metadata extraction

**Scope.** A `cinereader` adapter that returns `CameraMetadata`. Missing fields become `None`.
It never loads frames. Per-frame timing goes to the sidecar only.

**User stories.** US-05.

**Files owned.** `src/scone/metadata/extractor.py`, `src/scone/fakes/fake_metadata.py`,
`tests/features/test_f2_metadata.py`.

**Interface.**
```python
class CineMetadataExtractor:
    def extract(self, path: Path) -> CameraMetadata
    def extract_frame_timing(self, path: Path) -> FrameTiming | None
```

**Acceptance criteria.**
- Both lab files return their known values (the integration test, with `SCONE_SAMPLE_CINE`).
- Missing attributes become `None`.
- Trigger time is decoded to timezone-aware UTC.
- Reader failures become `MetadataExtractionError` with the detail kept.
- `read`, `read_image` and `read_image_range` are never called.
- Frame timing has one entry per saved frame, and a file with no time block gives `None`.

**cinereader 1.4.3, as verified on 2026-12-01** (installed and inspected, both lab files read
read-only):

| CameraMetadata | cinereader | another_test30359 | 30359 | Status |
|---|---|---|---|---|
| frame_rate_fps | `FrameRate` | 180000.0 | 180000.0 | VERIFIED |
| exposure_us | `ExposureTime` (= ShutterNs / 1000) | 0.2 | 0.4 | VERIFIED, unit µs from the source code |
| width_px / height_px | `ImWidth` / `ImHeight` | 256 / 256 | 512 / 384 | VERIFIED |
| bit_depth | `RealBPP` | 12 | 12 | VERIFIED |
| storage_bits_per_pixel | `biBitCount` | 16 | 16 | VERIFIED |
| frames_saved | `ImageCount` | 254 | 213 | VERIFIED |
| frames_recorded | `TotalImageCount` | 331,753 | 191,844 | VERIFIED |
| first_frame_number | `FirstImageNo` | 279,293 | 55,217 | VERIFIED |
| post_trigger_frames | `PostTrigger` | 327,600 | 187,200 | VERIFIED |
| trigger_time_utc | `TriggerTime` (u64: `>>32` = Unix seconds UTC, low 32 bits / 2³² = fraction) | 2025-10-07 16:25:36.58 | 2026-02-06 18:15:19.52 | VERIFIED (`TriggerTime_displ` gives the same as text) |
| camera_serial | `Serial` (int) | 30359 | 30359 | VERIFIED |
| camera_model | `CameraModel` | Phantom TMX 6410 | Phantom TMX 6410 | VERIFIED |
| software_version | `SoftwareVersion` (int) | 806 | 804 | VERIFIED |
| description | (none) | | | NOT AVAILABLE: cinereader skips the field, so it stays None |

Functions: `read_metadata(cine_path)`, `read_timestamps(metadata, cine_path)`,
`read_time_from_trigger(metadata, cine_path)`. **The metadata object comes first.**

Cost:
- `read_metadata` takes about 17 ms and about 32 kB.
- `read_timestamps` takes about 10 ms and under 100 kB for 213-254 frames. It reads only the
  tagged time block, never pixels, so it passes the "cheap" check for sidecar timestamps.

Known limitations:
- `read_timestamps` returns **seconds within the current minute**. `read_time_from_trigger`
  (µs) subtracts the trigger's seconds-within-minute, so values are wrong if frames and trigger
  fall in different minutes.
- A file without time block 1002 raises `UnboundLocalError`.
- `import cinereader` pulls in numba (slow first import), so import it inside methods.

UNVERIFIED (not used yet):
- the meaning of `TrigFrame` (commented as sync mode, but it is 5 on one file);
- per-frame exposures (block 1003 is read by cinereader and then discarded).

**Dependencies.** None.

**What to fake.** Monkeypatch `cinereader.read_metadata` and `read_time_from_trigger` with
`SimpleNamespace` objects (examples in the test file).

---

## F3 Catalogue database and search

**Scope.** SQLite schema, repository CRUD, duplicate lookup, search by any field including
numeric ranges, and editing experiment details.

**User stories.** US-06, US-07, US-08, US-09, US-11.

**Files owned.** `src/scone/catalogue/schema.py`, `src/scone/catalogue/repository.py`,
`src/scone/fakes/fake_catalogue.py`, `tests/features/test_f3_catalogue.py`.

**Interface.**
```python
class CatalogueRepository:
    def __init__(self, db_path: Path)
    def initialise(self) -> None
    def add(self, recording: Recording) -> None
    def get(self, recording_id: str) -> Recording
    def find_by_checksum(self, sha256: str) -> Recording | None
    def search(self, query: SearchQuery) -> list[Recording]
    def update_experiment(self, recording_id, experiment, status, updated_at_utc) -> Recording
    def distinct_values(self, field_name: str) -> list[str]
    def close(self) -> None
```

**Acceptance criteria.**
- A recording reads back exactly as written, including after the database is reopened.
- `initialise` is idempotent.
- A duplicate SHA-256 or ID gives `DuplicateRecordingError(existing_id)`.
- Search covers free text, operator (case-insensitive), all tags, date range, status, and
  numeric ranges on every key of `SEARCHABLE_NUMERIC_FIELDS`, newest first.
- An unknown range field gives ValueError.
- The search is SQL-injection safe (parameterised queries).
- `update_experiment` changes only experiment fields, status and `updated_at_utc`.
- `distinct_values` works for operator, sample_type and tags.
- Database errors give `CatalogueError`.

**Design notes.** Use flat columns for camera and experiment fields, a `tags` table, ISO-8601
UTC text for datetimes, `PRAGMA user_version` for the schema version, and no WAL. Never store
frame timing.

**Dependencies.** None (models only).

**What to fake.** Nothing. Use `make_recording` from `tests/conftest.py`.

---

## F4 Storage, integrity and export

**Scope.**
- Copy into a configurable library root with automatic naming.
- Chunked SHA-256.
- Write to a `.part` temp file, then rename, then re-hash. Never overwrite.
- Check free space first.
- JSON sidecars.
- Export the recording plus metadata as JSON (MATLAB/Python) and search results as CSV.

**User stories.** US-07, US-09, NFR-01, NFR-02, NFR-06, UR3.

**Files owned.** `src/scone/storage/integrity.py`, `library.py`, `export.py`,
`src/scone/fakes/fake_storage.py`, `tests/features/test_f4_storage.py`.

**Interface.**
```python
def sha256_file(path, chunk_size=8 MiB, progress=None, cancel=None) -> str
class LibraryStore:
    def __init__(self, root: Path)
    def destination_for(self, recording_id, original_filename, imported_at_utc) -> str
    def ensure_free_space(self, required_bytes: int) -> None
    def store(self, source, recording_id, imported_at_utc, expected_sha256,
              progress=None, cancel=None) -> StoredFile
    def write_sidecar(self, recording, frame_timing=None) -> Path
    def read_frame_timing(self, recording) -> FrameTiming | None
    def absolute_path(self, library_path: str) -> Path
class Exporter:
    def __init__(self, store: LibraryStore)
    def export_recording(self, recording, destination_dir, progress=None, cancel=None) -> Path
    def export_csv(self, recordings, csv_path) -> Path
```

**Acceptance criteria.**
- `sha256_file` matches `hashlib`, reports chunked progress and can be cancelled.
- The library path is `YYYY/YYYY-MM-DD/<ID>__<name>.cine`, using the UTC date.
- A stored copy is byte-identical and the source is untouched.
- No `.part` file is left after success, failure or cancel.
- A second store to the same destination raises StorageError and never overwrites.
- A checksum mismatch gives IntegrityError and the copy is discarded.
- Insufficient space gives a plain message before any copying.
- The sidecar round-trips, including frame timing.
- `../` paths are refused.
- An export is a verified NEW copy plus JSON, never overwrites, and the library is untouched.
- The CSV has a header and one row per recording.

**Dependencies.** None (models only). F1 and the services call `sha256_file`.

**What to fake.** Nothing. Use `tmp_path` files and `make_recording`.

---

## F5 User interface

**Scope.**
- **Import tab:** file picker (several files), queue with per-file check result and progress,
  auto-filled camera settings, a validated experiment form generated from
  `fields.EXPERIMENT_FIELDS`, and success/failure feedback.
- **Library tab:**
  - a table with DETAILS_INCOMPLETE rows clearly flagged;
  - search and filters;
  - a detail panel;
  - edit details, export, export CSV, "Open containing folder" and "Copy path".
- All work runs in background workers; the status bar is always current.

**User stories.** UR4, US-02, US-08, US-09, US-10, US-11, NFR-05.

**Files owned.** `src/scone/ui/import_tab.py`, `library_tab.py`, `experiment_form.py`,
`tests/features/test_f5_ui.py`. `main_window.py` and `workers.py` are shared and frozen.

**Interface.** The constructors are fixed by `main_window.py`:
```python
ImportTab(import_service: ImportService, workers: WorkerRunner, show_status, parent=None)
LibraryTab(record_service: RecordService, workers: WorkerRunner, show_status, parent=None)
ExperimentForm(parent=None)  # set_camera, set_experiment, get_experiment, validation_issues
```

**Acceptance criteria.**
- The form has one input per FieldSpec, with no hard-coded field names. Empty inputs give
  `None`, and missing or invalid fields are highlighted.
- Adding files shows "Checking…" and then camera settings or a plain-language reason.
- An import shows live progress and can be cancelled. The window never freezes.
- Every file gets a green or red result, and incomplete details are flagged.
- The Library tab lists recordings in local time, filters work, edit saves via
  `RecordService.update_details`, and export asks the user where to save.
- Operator and sample are pre-filled from the last import.

**Dependencies.** The services only.

**What to fake.** Everything. Run `python -m scone --fake-backend` (two example recordings,
nothing is saved), and use `build_fake_backend` in tests.

---

## F6 Watch folder (optional stretch goal)

**Scope.** A simulated auto-ingest for the UR1 demo. `WatchFolderSource(folder)` implements
`CameraSource` and lists `.cine` files whose size has been stable for `settle_seconds`. The
Import tab can poll it and queue new files. It only reads the folder and never moves or
deletes anything.

**User stories.** UR1 (simulated), US-03.

**Files owned.** `src/scone/camera/watch_folder.py`, plus a new `tests/features/test_f6_watch_folder.py`.

**Acceptance criteria.**
- A file that is still growing is not listed.
- A stable `.cine` file is listed once.
- A missing folder gives `is_connected() == False`.

**Dependencies.** None. Integrate with F5 only after F5 is merged.
