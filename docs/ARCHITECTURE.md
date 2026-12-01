# SCONE architecture

## Goals that shaped the design

| Requirement | How the architecture meets it |
|---|---|
| NFR-04 Maintainability | Four back-end responsibilities (validate, extract, store, catalogue) plus UI, each in its own package behind a Protocol, each unit-tested. |
| Five people, five branches | Each feature lives in its own package and owns its own fake and tests, so branches touch disjoint files. Shared files are frozen after the skeleton. |
| NFR-01/02 Integrity, reliability | Chunked SHA-256, copy to `.part`, verify, rename, re-hash. The services never report a failure as success. |
| NFR-05 Usability | All slow work runs in background workers with progress and cancel. A status bar always shows the current operation and its result. |
| NFR-06 Performance | Nothing loads a whole recording. Headers are read with `cinereader.read_metadata`, and files are hashed and copied in 8 MiB chunks. |
| US-10 Clear failures | `SconeError.user_message` everywhere. Unexpected exceptions are caught at the service and worker boundaries and shown as plain sentences. |

## Layers

```
ui/ (PySide6)            MainWindow, Worker/WorkerRunner (shared) + ImportTab, LibraryTab,
                         ExperimentForm (F5)
        │  calls
services/ (shared)       ImportService, RecordService: the only place features meet
        │  depends on Protocols only
interfaces.py            Validator, MetadataExtractor, LibraryStorage, Exporter, Catalogue
        │  implemented by
importer/ (F1)  metadata/ (F2)  catalogue/ (F3)  storage/ (F4)        fakes/ (one per feature)
        │  all use
models.py  fields.py  errors.py  progress.py  config.py   (shared contract)
```

Rules:

- The UI never touches SQLite, files or cinereader directly. It calls the services through
  `WorkerRunner`.
- The services never import a concrete feature class. `app.py` wires concrete classes (or
  fakes, with `--fake-backend`) into the services.
- Features do not import each other. The one allowed exception: F1 may call F4's
  `storage.integrity.sha256_file`.
- Everything crossing a boundary is a frozen dataclass from `models.py`.

## Import pipeline (`services/import_service.py`)

```
prepare(path)                                   writes nothing
  ├─ F1 validator.validate(path, find_by_checksum)   format, opens, complete, SHA-256, duplicate
  ├─ F2 extractor.extract(path)                      CameraMetadata (None fields allowed)
  └─ F2 extractor.extract_frame_timing(path)         optional; failure = warning only
        → ImportPreview (UI shows camera settings and the experiment form)

commit(preview, experiment)
  1. preview has errors?                → fail, nothing saved
  2. fields.validate_experiment          invalid value → fail, nothing saved
                                         missing value → status DETAILS_INCOMPLETE
  3. re-check duplicate (same file may be queued twice)
  4. F1 id_factory(now_utc)              SCN-YYYYMMDD-HHMMSS-xxxx
  5. F4 storage.ensure_free_space(size)
  6. F4 storage.store(...)               .part → verify → rename → re-hash
     any failure here                    → fail, nothing saved
  7. F4 storage.write_sidecar(rec, timing)
  8. F3 catalogue.add(rec)
     failure in 7 or 8                   → fail, copy kept, sidecar marked FAILED,
                                           recovery_path reported
  → ImportOutcome(success, message, recording, issues, recovery_path)

commit_queue([(preview, experiment), ...])   one failure does not stop the rest; cancel
                                             stops the remaining files
```

## Storage layout

```
<library root>/
  scone.db                                         SQLite catalogue (F3)
  2026/
    2026-12-01/                                    UTC import date
      SCN-20261201-143205-7f3a__30359.cine         verified copy (never overwritten)
      SCN-20261201-143205-7f3a.json                sidecar: build_sidecar(recording, timing)
```

The sidecar holds everything (ID, checksum, library path, camera and experiment metadata, and
optional per-frame timing), so the library folder describes itself. Per-frame timestamps go
**only** in the sidecar, never in the database.

### Sharing (UR3) and SQLite on a network drive

For the MVP the library is a local folder. Later it moves to a lab share, with **one writer at
a time**. SQLite file locking is unreliable over SMB, so:

- do not use WAL mode (it needs shared memory, which network drives do not provide);
- only one person imports at a time; others browse and export;
- because every recording has a complete JSON sidecar, the database can be rebuilt from the
  folder if it is ever damaged (possible future "rebuild index" command).

A multi-user server is out of MVP scope.

## Threading (`ui/workers.py`)

`WorkerRunner.start(fn, on_finished, on_failed, on_progress, on_cancelled)` runs
`fn(progress, cancel)` on a `QThreadPool` thread. Signals deliver results back on the UI thread.
`SconeError` becomes `failed(user_message)`. `OperationCancelledError` becomes `cancelled()`.
Any other exception is logged and becomes `failed("Unexpected error: ...")`.

## Configuration (`config.py`)

There is a JSON file (`%APPDATA%\SCONE\config.json` or `~/.config/scone/config.json`) with
`library_root` and optional `db_path`. The `SCONE_LIBRARY_ROOT` environment variable overrides
the root, and `--library-root` overrides both for one run.

## Out of scope (stubs only)

`camera/source.py` defines a read-only `CameraSource` Protocol for future camera integration
(UR1, US-01, US-03, US-04). It has no destructive methods (NFR-03). `camera/watch_folder.py` is
an optional F6 stretch goal that simulates auto-ingest from a folder.
