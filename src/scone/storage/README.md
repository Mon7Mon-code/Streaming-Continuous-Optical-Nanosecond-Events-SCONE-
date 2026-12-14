# F4 Storage, integrity and export

Owner: Josh Leong · Branch: `feature/f4-storage` · Spec: `docs/FEATURES.md` section F4

F4 looks after the **recording files themselves**. F3 (the catalogue database) knows *about*
recordings; F4 *holds* them: it copies each `.cine` into the library, proves the copy is
perfect, keeps a JSON "sidecar" of details next to it, and makes verified copies for sharing.

Covers US-07 (store without overwriting), US-09 (retrieve), NFR-01 (integrity), NFR-02
(never report a failed copy as success), NFR-06 (large files), UR3 (sharing).

## Files

| File | What it does | Status |
|---|---|---|
| `integrity.py` | `sha256_file` (fingerprint a file) and `copy_with_sha256` (copy + fingerprint in one pass) | Done |
| `library.py` | `LibraryStore`: library paths, free-space check, path safety | Done |
| `library.py` | `LibraryStore`: verified `store` | Done |
| `library.py` | `LibraryStore`: JSON sidecars | Done |
| `export.py` | `Exporter`: verified copy + JSON to a chosen folder, search results as CSV | Done |

## The full flow

F4 is never called by the UI directly. The UI calls the shared services (`ImportService`,
`RecordService`), and they call F4 alongside F1 (checks), F2 (camera settings) and F3
(database). The four journeys a recording takes, and exactly what F4 does in each:

### Journey 1: importing a recording

```
 User picks 30359.cine
        │
        ▼
 ┌─ PREPARE (nothing written) ───────────────────────────────────────────────┐
 │ F1 validate   is it a complete .cine? fingerprint it with F4 sha256_file  │
 │               already in the catalogue? → refused, names the existing ID  │
 │ F2 extract    camera settings + per-frame timing                          │
 └───────────────────────────────────────────────────────────────────────────┘
        │  user fills in the experiment form
        ▼
 ┌─ COMMIT (written to disk) ────────────────────────────────────────────────┐
 │ new ID        SCN-20261201-143205-7f3a                                    │
 │ F4 ensure_free_space   file size + 1 GB margin, or stop: "drive is full"  │
 │ F4 store               the verified copy (steps 1–6 below)                │
 │ F4 write_sidecar       <ID>.json next to the copy                         │
 │ F3 add                 the database row                                   │
 └───────────────────────────────────────────────────────────────────────────┘
        │
        ▼
 "30359.cine imported as SCN-20261201-143205-7f3a."
```

What `store` does, step by step:

| # | Step | If it goes wrong |
|---|---|---|
| 1 | Work out `2026/2026-12-01/<ID>__30359.cine` (UTC date, Windows-safe name); refuse if a file is already there | `StorageError`, nothing copied |
| 2 | Create the date folders if needed | `StorageError` |
| 3 | Copy in 8 MB chunks to `<name>.part`, fingerprinting as it goes; progress "Copying…"; Cancel works; `fsync` | Partial copy deleted; disk full → "ran out of space" |
| 4 | Compare the copy's fingerprint with F1's | Copy deleted, `IntegrityError` |
| 5 | Rename `.part` → final name, never overwriting | `.part` deleted, `StorageError` |
| 6 | Read the final copy back and fingerprint it again; progress "Checking…" | Mismatch: copy **kept for inspection**, path in the message. Cancel: copy deleted |

Any failure removes the date folders `store` created (if empty), and the import is never
reported as a success. The original file is only ever read.

If the copy succeeds but the sidecar or database step fails, the import service marks the
sidecar `FAILED` and tells the user where the copy is, so nothing is lost and nothing is
reported as complete.

### Journey 2: editing a recording's details

```
 Library tab: user changes pressure 300 → 450 kPa
        │
        ▼
 F3 update_experiment       database row updated (status + updated_at)
 F4 read_frame_timing       take the per-frame timing from the existing sidecar
 F4 write_sidecar           rewrite <ID>.json with the new details + the same timing
        │                    (temp file → fsync → os.replace: never half a file)
        ▼
 The .cine is never opened. Its fingerprint is unchanged.
```

### Journey 3: exporting a recording to share

```
 User picks a recording and a folder (outside the library)
        │
        ▼
 F4 export_recording
   1. find the library copy and read its sidecar timing      missing/damaged → ExportError
   2. refuse if <ID>__30359.cine or <ID>.json already exists in the folder
   3. copy to .part in chunks, fingerprinting; progress "Exporting…"; Cancel works
   4. fingerprint must equal the one recorded at import       else IntegrityError, nothing kept
   5. write <ID>.json (never overwrite)
   6. rename .part → <ID>__30359.cine (never overwrite)
        │                    any failure removes everything this export created
        ▼
 out/SCN-…__30359.cine  +  out/SCN-….json   (the library is only read)
```

### Journey 4: exporting search results as a spreadsheet

```
 Library tab: user searches, then "Export CSV"
        │
        ▼
 F3 search                  the matching recordings
 F4 export_csv              one row per recording, every field, tags as "a;b",
        │                    blanks for unknown values; refuses to overwrite;
        ▼                    a half-written file is deleted
 results.csv  →  Excel, MATLAB readtable, pandas read_csv
```

### Who calls what

| F4 function | Called by | When |
|---|---|---|
| `sha256_file` | F1 validator; `store` (re-check) | Prepare; commit |
| `ensure_free_space` | `ImportService.commit` | Before every copy |
| `store` | `ImportService.commit` | Import |
| `write_sidecar` | `ImportService.commit`; `RecordService.update_details` | Import; edit; marking a failed import |
| `read_frame_timing` | `RecordService.update_details`; `export_recording` | Edit; export |
| `absolute_path` | `RecordService.absolute_path`; store; sidecars; export | Retrieve the file for a record |
| `export_recording` | `RecordService.export` | Export |
| `export_csv` | `RecordService.export_search_csv` | Export CSV |

## Core ideas

### 1. Fingerprints (SHA-256)
A SHA-256 is a 64-character fingerprint of every byte in a file. Change one byte and it
changes completely. We use it to:
- spot duplicate imports (F1 compares against the catalogue);
- prove a copy is identical to its source;
- let anyone re-check a file years later (the fingerprint is in the database and sidecar).

### 2. Stream, never load
Recordings range from ~33 MB to over 100 GB. Every read is done in **8 MiB chunks**: read a
chunk, use it, discard it. Memory use stays at one chunk whatever the file size.
Between chunks we **report progress** (so the UI shows a progress bar) and **check for
Cancel** (so the Cancel button responds within one chunk).

### 3. Never touch the original, never overwrite anything
- Sources are opened **read-only** (`"rb"`).
- New files are created with mode **`"xb"`** ("create, fail if it exists"). This is enforced
  by the operating system, so even a race with another program cannot cause an overwrite.

### 4. Never report a failure as success
A file is only reported as stored after it has been copied, flushed to disk (`fsync`),
fingerprint-checked, moved into place and **fingerprint-checked again**. Any failure or
cancellation deletes the partial file and raises a `SconeError` with a plain-language
`user_message` (technical details go in `detail`, never shown as a traceback).

## How storing a recording works (`LibraryStore.store`)

```
source .cine (read-only)
   │  1. destination_for(): 2026/2026-12-01/<ID>__<name>.cine   (refuse if it exists)
   │  2. copy_with_sha256() ──► <name>.cine.part   (chunked, progress, cancel, fsync)
   │  3. compare fingerprint with the one F1 computed     ✗ → delete .part, IntegrityError
   │     (last chance to Cancel before the copy becomes visible)
   │  4. rename .part → final name, never overwriting       ✗ → delete .part, StorageError
   │  5. sha256_file() the final copy and compare again     ✗ → keep for inspection, IntegrityError
   │                                                       Cancel → delete copy
   ▼
StoredFile(library_path, sha256, size_bytes)
```

Any date folders that `store` created are removed again if it fails (only while empty, so
nothing else can ever be deleted). A copy that fails its re-check in step 5 is the one thing
deliberately left behind: its location is in the error message so someone can inspect the
drive. It is never reported as stored.

Before any of this, the import service calls `ensure_free_space(size)`, which refuses with
e.g. *"The library drive is full: 13.0 GB needed (including a 1.0 GB safety margin), 3.1 GB
free."* The check runs on the nearest folder that exists (the library folder may not have
been created yet) and never creates folders itself. "GB" means 1024³ bytes, matching what
Windows Explorer shows.

### Library paths: stored relative, resolved safely
The database and sidecars store each location as a **library path**: relative to the
library root, always with forward slashes (`2026/2026-12-01/SCN-…__30359.cine`). Because it
is relative, the whole library folder can be moved or opened from another PC without
rewriting the database.

`absolute_path()` is the **only** place a library path becomes a real location on disk. It
refuses (with `StorageError`) anything that could escape the library: empty paths, absolute
paths (`/etc/x`), drive letters (`C:/x`), backslashes, and `..` segments that climb out of the
root (checked again after resolving symbolic links). So a damaged or edited database entry
can never make SCONE read, export or write a file elsewhere on the computer.

### Library layout
```
<library root>/
  scone.db                                   ← F3's database
  2026/2026-12-01/
    SCN-20261201-143205-7f3a__30359.cine     ← verified copy (never modified)
    SCN-20261201-143205-7f3a.json            ← sidecar
```
Dates are the **UTC** import date, so a recording imported at 00:30 on 2 Dec in UTC+2 goes
in the `2026-12-01` folder on every PC. A time without a time zone is refused as a
programming error. Characters Windows does not allow in file names (`< > : " / \ | ? *` and
invisible control characters) are replaced with `_`, so the library works on the lab's
Windows PCs.

### Sidecars (`<ID>.json`)
The content is `scone.models.build_sidecar(recording, frame_timing)`: ID, checksum, library
path, camera and experiment details, per-frame timing and `schema_version`. A `.cine` file
cannot hold experiment details itself, so the sidecar keeps them **with the video**: the
details survive even without the database, and MATLAB (`jsondecode(fileread(p))`) and
Python (`json.load`) can read them directly. Sidecars are written to a temporary file and
swapped in with `os.replace`, so a crash never leaves half a sidecar. Editing details
rewrites the sidecar; the video is never touched. The JSON is plain ASCII (e.g. `µ` is
written as `\u00b5`) and contains no `NaN`, so every JSON reader, including older MATLAB
versions, can open it.

## Export (`Exporter`)
- **One recording:** a NEW copy of the `.cine` plus its JSON into a folder the user picks.
  The copy is fingerprinted while copying and must match the fingerprint recorded at
  import, so a damaged library file is never handed out as good. Never overwrites; refuses
  to export into the library itself; partial files are removed on failure or Cancel; the
  library is only ever read.
- **Search results:** one CSV row per recording with every field (tags joined with `;`),
  readable by Excel, MATLAB `readtable` and pandas. Column names match the JSON field names.

```
out/
  SCN-20261201-143205-7f3a__30359.cine   ← same name as in the library
  SCN-20261201-143205-7f3a.json          ← same content as the sidecar, incl. frame timing
```

## Errors used
| Situation | Error |
|---|---|
| Source missing / unreadable / locked | `UnreadableFileError` |
| Not enough free space | `InsufficientSpaceError` |
| Destination exists, cannot write, path outside library | `StorageError` |
| Fingerprint mismatch | `IntegrityError` |
| User pressed Cancel | `OperationCancelledError` |
| Export problem (incl. missing library file, damaged sidecar) | `ExportError` |
| Library copy no longer matches its recorded fingerprint (on export) | `IntegrityError` |

## Testing
`tests/features/test_f4_storage.py` uses only temporary folders and synthetic bytes (never
real lab files). Skeleton acceptance tests are un-skipped as each part lands; extra tests
cover cancelling part-way, empty and missing files, disk-full during a copy, time zones,
Windows-illegal file names, unsafe library paths, free-space messages, refusing
to overwrite (including a file appearing mid-copy), leftover `.part` files, drives without
hard links, a failed re-check, and cancelling during the re-check. Sidecar tests cover
round-tripping, replacing after an edit, missing and damaged sidecars, NaN values, a failed
replace keeping the old version, unsafe IDs, and ASCII output for MATLAB. Export tests
cover the JSON content (incl. frame timing), progress, existing files, a missing or damaged
library file, Cancel, failure after the JSON is written, exporting into the library,
a damaged sidecar, and CSV round-trips (every column once, tags, quotes, new lines, empty
cells, header-only, refusing to overwrite, missing folder).

**End-to-end tests** run the real F4 inside the shared `ImportService` and `RecordService`
(with the F1–F3 fakes; the F1 fake is given a real content fingerprint): import → edit →
export → CSV, importing the same file twice, and a full library drive. They show F4 fits
the frozen services, not just its own tests.

**Fake:** `fakes/fake_storage.py`'s `FakeExporter.export_csv` uses the real `CSV_COLUMNS`
and `csv_row`, so `python -m scone --fake-backend` produces the same CSV as the real app.

### Real-file testing

`tests/integration/test_f4_real_files.py` runs F4 on the **real lab recordings**. It is
skipped unless `SCONE_SAMPLE_CINE` is set, so CI never needs the files, and no `.cine` file
is ever committed. F4 never interprets `.cine` contents (it copies and fingerprints bytes),
so these tests confirm the real files behave exactly like the synthetic test data.

**How to run** (paths separated by `:` on macOS/Linux, `;` on Windows):
```bash
# macOS / Linux
SCONE_SAMPLE_CINE=~/Downloads/another_test30359.cine:~/Downloads/30359.cine \
    python -m pytest tests/integration/test_f4_real_files.py -v
```
```powershell
# Windows PowerShell
$env:SCONE_SAMPLE_CINE = "C:\data\another_test30359.cine;C:\data\30359.cine"
python -m pytest tests/integration/test_f4_real_files.py -v
```

**Safety.** The originals are only read. Every copy goes into pytest's temporary folder
(deleted automatically), and a fixture checks after **every** test that each original's
size, modified time and SHA-256 (computed with `hashlib`, independently of F4) are
unchanged.

**What the tests check**

| Test | Checks |
|---|---|
| `test_file_is_the_complete_known_sample` | Size matches the documented value (complete download); SHA-256 matches the recorded fingerprint where one is known |
| `test_sha256_file_matches_hashlib_with_progress` | `sha256_file` equals `hashlib`; one progress call per 8 MiB chunk, ending at 100 % |
| `test_memory_stays_flat_while_hashing` | Python memory peak under 3 chunks (24 MiB) while hashing (`tracemalloc`) |
| `test_store_sidecar_export_and_csv` | `store` gives a byte-identical copy at `2026/2026-12-01/<ID>__<name>`, progress "Copying…" then "Checking…", no `.part` left; storing again is refused; sidecar with 254 realistic frame timings is ASCII and round-trips; export copy's fingerprint matches; CSV has every column, the right fingerprint and `µ` in tags intact |

**Results**

Run on 2026-12-10, macOS, Python 3.13, internal SSD.

| File | Size | SHA-256 | Result |
|---|---|---|---|
| `another_test30359.cine` | 33,312,228 B (matches docs) | `cf6b2089…5c310b31` (matches macOS `shasum -a 256`) | 4/4 passed; original unchanged |
| `30359.cine` | 83,773,468 B (docs) | not yet recorded | Not yet run |

Measurements from the same session (manual script, not part of the test suite):

| Operation | 33 MB lab file | 1 GB synthetic file |
|---|---|---|
| `sha256_file` | 15 ms | 0.5 s |
| `store` (copy + check + re-check) | 32 ms | 0.9 s |
| `export_recording` | 18 ms | n/a |
| Process memory growth | n/a | ~18 MB (same as for small files: does not grow with size) |

Times above are for an internal SSD with the file already cached by the OS. On the lab's
network drive the drive's speed is the limit (a 100 GB recording may take minutes), but
memory stays flat and the progress bar and Cancel keep working.

**To do before the demo:** run with `30359.cine` too, and add its fingerprint to `KNOWN`
in the test once it has been checked with `shasum -a 256` (macOS) or `Get-FileHash`
(Windows). Once F1–F3 are merged, also run the team's `tests/integration/test_sample_cine.py`
and import both files through the real app. Run `python -m pytest` and `ruff check .` before every commit.

---

# Technical reference

Per-function detail for maintainers. Sections are added as each part is built.
Progress callbacks are always `progress(done, total, message)`; cancellation always uses
`scone.progress.check_cancelled(cancel)`, which raises `OperationCancelledError`.

## `integrity.py`

### `CHUNK_SIZE_BYTES = 8 * 1024 * 1024`
Default read size (8 MiB). Large enough that per-call overhead is negligible and Cancel is
still checked many times per second; small enough that memory use is trivial.

### `sha256_file(path, chunk_size=CHUNK_SIZE_BYTES, progress=None, cancel=None) -> str`
Returns the lower-case 64-character hex SHA-256 of the file. Used by F1 (duplicate check)
and by `store` (re-hash of the final copy).

How it works:
1. Rejects `chunk_size <= 0` with `ValueError` (`read(0)` would loop forever, `read(-1)`
   would load the whole file).
2. Opens the file with mode `"rb"` (read-only, binary): it cannot be modified through this
   handle.
3. Gets the total size with `os.fstat(handle.fileno())`, i.e. from the file actually open,
   not by looking the path up again.
4. Loop: `check_cancelled` **before** each read (so a cancel costs no further disk work) →
   `read(chunk_size)` → stop on empty bytes (end of file) → `hasher.update(chunk)` → add to
   `done` → `progress(done, total, "Checking <name>")`.
5. An empty file never enters the loop body, so one final `progress(0, 0, message)` is sent.

Errors:
| Cause | Raised |
|---|---|
| Any `OSError` opening or reading (missing, permission, locked, I/O error) | `UnreadableFileError` (path + OS message in `detail`) |
| Cancel requested | `OperationCancelledError` |
| `chunk_size <= 0` | `ValueError` (programming error) |

Memory: one chunk at a time. With 8 MiB chunks a 12.8 MB file gives 2 progress calls; with
1 MiB chunks it gives 13.

### `copy_with_sha256(source_path, destination_path, chunk_size=..., progress=None, cancel=None, message=None) -> (sha256, bytes_copied)`
Copies a file and hashes the bytes **as they are written**, in one pass. Internal to F4;
used by `store` (writing the `.part` file) and by export.

How it works:
1. Opens the source with `"rb"` **first**. If that fails, nothing has been created.
2. Opens the destination with `"xb"`: *exclusive create*. The operating system refuses
   (`FileExistsError`) if the file already exists, so even a race with another program can
   never cause an overwrite. The destination's folder must already exist.
3. Same loop as `sha256_file`, plus `destination.write(chunk)`. Progress message defaults to
   `"Copying <name>"`.
4. After the loop: `flush()` (Python buffer → OS) then `os.fsync()` (OS cache → physical
   disk), so the copy is really on disk before anyone verifies or reports it.
5. Cleanup: the whole write phase is wrapped in `except BaseException` → delete the
   destination → re-raise. `BaseException` (not `Exception`) also covers Ctrl+C and
   interpreter shutdown. Deleting is safe because `"xb"` guarantees we created the file.

Errors:
| Cause | Raised |
|---|---|
| Source cannot be opened or read | `UnreadableFileError` |
| Destination already exists | `FileExistsError` (raw `OSError`) |
| Destination write fails (disk full, permission) | raw `OSError` |
| Cancel requested | `OperationCancelledError` |

Destination problems are deliberately left as raw `OSError`s so each caller converts them
into its own plain-language error: `StorageError` in the library, `ExportError` in exports.

## `library.py` (paths, free space, path safety)

### Constants
| Name | Value | Why |
|---|---|---|
| `PART_SUFFIX` | `".part"` | Temporary name while copying; renamed only after verification |
| `SAFETY_MARGIN_BYTES` | 1024³ (1 GB) | Never fill the drive completely (would break other programs and the database) |
| `_BYTES_PER_GB` | 1024³ | Messages match what Windows Explorer calls a GB |
| `_UNSAFE_FILENAME_CHARS` | regex `[<>:"/\\|?*\x00-\x1f]` | Characters Windows forbids in file names, plus control characters |

### `LibraryStore(root)`
Only stores `root`. Creates no folders: the library is created lazily on the first `store`,
so constructing a store (e.g. at app start) never touches the disk.

### `destination_for(recording_id, original_filename, imported_at_utc) -> str`
Returns the **library path** `YYYY/YYYY-MM-DD/<ID>__<safe name>`.

1. Refuses a naive datetime (`tzinfo is None`) with `ValueError`. Python would otherwise
   guess local time, silently filing recordings under the wrong day on some PCs.
2. Converts to UTC with `astimezone(UTC)` and takes the year and date from that.
3. Replaces every unsafe character in the original file name with `_`. This also removes
   `/` and `\`, so a file name can never add extra folders.
4. Joins with `PurePosixPath`, which always uses `/` whatever the operating system.

Pure function: no disk access. Example: `("SCN-20261201-143205-0001", "30359.cine",
2026-12-01 14:32:05 UTC)` → `"2026/2026-12-01/SCN-20261201-143205-0001__30359.cine"`.

### `ensure_free_space(required_bytes) -> None`
1. Rejects negative sizes with `ValueError`.
2. Finds the nearest existing folder at or above `root` (`_nearest_existing_folder`): the
   library may not exist yet, but its parent is on the same drive.
3. `shutil.disk_usage(folder).free`. An `OSError` here (e.g. a disconnected network drive)
   becomes `StorageError` ("…Check that the library drive is connected.").
4. If `required_bytes + SAFETY_MARGIN_BYTES > free`, raises `InsufficientSpaceError`:
   *"The library drive is full: X GB needed (including a 1.0 GB safety margin), Y GB free.
   Free up space or choose another library folder, then try again."* Raw byte counts go in
   `detail`.

Never creates folders; only reads.

### `absolute_path(library_path) -> Path`
The **single gateway** from a stored library path to a real file. Two layers of checks,
both raising the same `StorageError` ("…not inside the library folder… The library
database may be damaged."):

1. **Text checks** on the string, refusing:
   - empty or `"."` (no parts);
   - absolute paths (`/etc/passwd`);
   - backslashes (library paths always use `/`; on Windows `\` is a separator and could
     hide a `..`);
   - a colon in the first part (Windows drive letters such as `C:/…`).
2. **Location check**: build `root / parts`, normalise it with `os.path.abspath` (which
   removes `..` segments in the text), then `resolve()` both it and the root (following
   symbolic links) and require the result to be **inside** the root and **not the root
   itself** (`Path.is_relative_to`).

Returns the normalised absolute path (not the symlink-resolved one), so the path shown to
users matches the library folder they configured.

### Helpers
- `_nearest_existing_folder(path)`: walk up `parent` until something exists, stopping at
  the drive root.
- `_gb(n)`: format bytes as `"12.0 GB"` (one decimal place, 1024³ bytes per GB).

## `library.py` (verified store)

### `store(source, recording_id, imported_at_utc, expected_sha256, progress=None, cancel=None) -> StoredFile`
Called by the import service after `ensure_free_space`. `expected_sha256` is the
fingerprint F1 computed during validation; it is compared in lower case.

Step by step:
1. **Destination.** `destination_for(..., source.name, ...)` gives the library path;
   `absolute_path` turns it into `final`; `part = final + ".part"`. If `final` already exists
   → `StorageError` (nothing copied).
2. **Folders.** `_missing_folders` records which date folders do not exist yet, then
   `mkdir(parents=True)` creates them (`OSError` → `StorageError`).
3. **Copy.** `copy_with_sha256(source, part, ...)` with progress `"Copying <name>"`. It
   deletes its own partial file on failure. Its raw `OSError`s are converted here:
   - `FileExistsError` (a `.part` left by an earlier crash) → `StorageError`. The leftover is
     **not ours**, so it is left alone.
   - `errno.ENOSPC` (disk filled up despite the earlier check, e.g. another program wrote
     to it) → `InsufficientSpaceError`.
   - any other `OSError` → `StorageError` ("…check the drive is connected…").
   - `UnreadableFileError` and `OperationCancelledError` pass through unchanged.
4. **Compare** the copy's fingerprint with `expected_sha256`; mismatch → `IntegrityError`.
   Then one last `check_cancelled`, so Cancel still works between copy and rename.
5. **Rename** with `rename_no_overwrite(part, final)`. A `finally` block always deletes
   `part` (a no-op after a successful rename), so no `.part` file survives steps 4–5.
6. **Re-check** with `_verify_final_copy`: `sha256_file(final)` (progress
   `"Checking <ID>__<name>"`, honours Cancel) and compare again:
   - Cancel → the final copy is deleted. It is not in the catalogue yet, so keeping it would
     leave an orphan file nobody knows about.
   - Mismatch → `IntegrityError`; the copy is **kept** for inspection and its path is in
     the message.
   - Unreadable → `IntegrityError` (same wording as a mismatch, copy kept).
7. Any failure in steps 3–6 → `_remove_empty_folders(created)` then re-raise.
8. Returns `StoredFile(library_path, sha256, size_bytes)`.

Progress: the bar fills once for the copy (`Copying…`) and once more for the re-check
(`Checking…`), each counting bytes 0 → file size.

### `rename_no_overwrite(part, final)`
Moves `part` to `final` and refuses (`StorageError`) if `final` already exists.

| System | Method | Why |
|---|---|---|
| Windows | `os.rename` | Already refuses to replace an existing file, atomically |
| macOS / Linux | `os.link(part, final)`, then the caller removes `part` | `os.rename` would silently replace an existing file; `os.link` refuses atomically |
| macOS / Linux, drive without hard links (some network shares) | check `final` does not exist, then `os.rename` | Small race window, acceptable because recording IDs are unique |

Any other `OSError` → `StorageError` ("…could not be moved into place…").

### Helpers
- `_copy_error(source, error)`: maps an `OSError` from writing the copy to
  `InsufficientSpaceError` (`ENOSPC`) or `StorageError`.
- `_missing_folders(folder)`: folders from `folder` upwards that do not exist yet, deepest
  first.
- `_remove_empty_folders(folders)`: `rmdir` each, deepest first, stopping at the first that
  is not empty. `rmdir` refuses non-empty folders, so this can never delete files.

## `library.py` (sidecars)

### `sidecar_path(recording) -> Path`
`absolute_path(recording.library_path)` with the file name replaced by `<ID>.json`, so the
sidecar always sits next to the `.cine` copy. Raises `StorageError` if the ID is empty,
`.` or `..`, or contains a character from `_UNSAFE_FILENAME_CHARS` (which includes `/` and
`\`), so an ID can never point outside the date folder. Also used by export.

### `write_sidecar(recording, frame_timing=None) -> Path`
Writes or **replaces** `<ID>.json` (replacing is allowed for sidecars, never for
recordings). Called by the import service after `store`, by the import service again to
mark a failed import, and by `RecordService` after an edit.

1. `sidecar_path(recording)`.
2. Build the text **before touching the disk**:
   `json.dumps(build_sidecar(recording, frame_timing), indent=2, allow_nan=False)`.
   - `ensure_ascii` (default on): non-ASCII characters become `\uXXXX` escapes, so the file
     is pure ASCII and any reader decodes it correctly.
   - `allow_nan=False`: `NaN`/`Infinity` are not valid JSON → `ValueError` →
     `StorageError` ("…values are not valid numbers."). Nothing is written.
3. `mkdir(parents=True)` for the folder (a sidecar may be written before or without a copy,
   e.g. in tests).
4. `_write_text_atomically(path, text + "\n")`. Any `OSError` in 3–4 → `StorageError`
   ("…check the drive is connected…").
5. Returns the sidecar's absolute path.

### `read_frame_timing(recording) -> FrameTiming | None`
Used by `RecordService` (edit: read timing, then rewrite the sidecar) and by export.

- No sidecar file → `None`.
- Sidecar without a `frame_timing` key → `None`.
- Otherwise returns `FrameTiming.from_dict(content["frame_timing"])`.

It deliberately checks **only** what it needs: valid UTF-8 JSON, a JSON object,
`schema_version == SIDECAR_SCHEMA_VERSION` and a well-formed `frame_timing`. It does not
parse the whole recording. If it did, a damaged unrelated field would make every edit fail,
and editing is how the user rewrites (and so repairs) the sidecar.

Errors: `OSError`, `ValueError` (bad JSON, bad UTF-8, wrong version, bad numbers, list
lengths that differ), `KeyError` and `TypeError` (wrong shape) all become `StorageError`
("The details file for <ID> could not be read. It may be damaged.").

### `_write_text_atomically(path, text)`
Readers only ever see the old file or the new one, never half of one.
1. `tempfile.mkstemp` in the **same folder**, named `.<name>.<random>.tmp` (same drive, so
   the final rename is a single operation; the leading dot hides it in most file browsers).
2. Write as UTF-8 with `\n` line endings (identical bytes on Windows and macOS), `flush`,
   `fsync`.
3. `os.replace(temp, path)`: atomically swaps the new file in, replacing any old version.
4. On any `BaseException` the temp file is deleted and the old sidecar is left untouched.

## `export.py`

### `CSV_COLUMNS`
The recording's own fields (`recording_id`, `original_filename`, `source_path`,
`library_path`, `file_size_bytes`, `sha256`, `imported_at_utc`, `updated_at_utc`, `status`),
then every key of `CameraMetadata().to_dict()`, then every key of
`ExperimentMetadata().to_dict()`. Built from the shared models, so a field added there
appears in the CSV automatically; names are the same as in the JSON. A test checks there are
no duplicates.

### `Exporter(store)`
Holds the `LibraryStore` it exports from. Uses `store.absolute_path`,
`store.sidecar_path` and `store.read_frame_timing`; never writes to the library.

### `export_recording(recording, destination_dir, progress=None, cancel=None) -> Path`
1. **Read the library side.** `absolute_path`, `sidecar_path` (for the JSON name) and
   `read_frame_timing`. A `StorageError` (unsafe path, unsafe ID, damaged sidecar) becomes
   `ExportError` with the same explanation. A missing `.cine` → `ExportError` ("…missing
   from the library (expected at …)").
2. **Build the JSON text** (`build_sidecar`, ASCII, `allow_nan=False`) before touching the
   destination; `NaN` → `ExportError`.
3. **Check the destination.** Refuse a folder that is the library or inside it
   (`_is_inside`, after resolving links). Refuse if `<ID>__<name>.cine` or `<ID>.json`
   already exists (nothing created). Create the folder if needed (`OSError` →
   `ExportError`).
4. **Copy** with `copy_with_sha256(library_copy, <cine>.part, …)`, progress
   `"Exporting <ID>"`. `UnreadableFileError` → `ExportError` ("library drive may be…
   faulty"); a leftover `.part` (`FileExistsError`) → `ExportError`, left alone; other
   `OSError` → `_write_error` (`ENOSPC` gets an "ran out of space" message).
5. **Verify**: the copy's fingerprint must equal `recording.sha256` (case-insensitive),
   otherwise `IntegrityError` ("…no longer matches the fingerprint recorded when it was
   imported…"). Then a last `check_cancelled`.
6. **Write the JSON** with mode `"x"` (never overwrite), `\n` line endings, `fsync`.
7. **Move** `.part` → `<ID>__<name>.cine` with `rename_no_overwrite`.
8. Cleanup: any failure in 5–7 deletes the JSON if this export created it; a `finally`
   always deletes the `.part`. The destination folder itself is left (the user chose it).

Unlike `store`, there is no second re-hash: the copy was hashed as it was written and
`fsync`-ed, and it is a disposable copy, while the library copy is the archive.

### `export_csv(recordings, csv_path) -> Path`
1. Build every row first (`csv_row`), so a data problem cannot leave a partial file.
2. Open `csv_path` with mode `"x"`: exists → `ExportError` (file untouched); other
   `OSError` (e.g. folder missing) → `ExportError` ("…could not be created…").
3. `csv.DictWriter` with `CSV_COLUMNS`: header row, then one row per recording. UTF-8, no
   byte-order mark; the `csv` module quotes commas, quotes and line breaks correctly.
4. `flush` + `fsync`. On any failure the half-written file is deleted, so a partial CSV is
   never mistaken for a complete one.

### `csv_row(recording)`
Flattens `recording.to_dict()`: record fields + `camera` + `experiment`. Tags are joined
with `TAG_SEPARATOR` (`";"`). `None` → empty cell (blank in Excel, `NaN` in pandas, missing
in MATLAB). Dates are the same ISO-8601 UTC text as in the JSON.

### Known limitations
- **No byte-order mark.** Excel on Windows may show non-ASCII characters (e.g. `µ` in notes)
  wrongly when the CSV is double-clicked; *Data → From Text/CSV* with UTF-8 reads it
  correctly. Adding a BOM would break the agreed "header starts with `recording_id`" check
  and some tools.
- **Spreadsheet formulas.** A note typed as `=…` would be treated as a formula if the CSV is
  opened in Excel. The value is exported as typed, unchanged, so MATLAB and pandas get the
  real data.

## Design decisions log
| Decision | Choice | Reason |
|---|---|---|
| Chunk size | 8 MiB | Flat memory for 100 GB+ files; Cancel stays responsive |
| Never overwrite | `"xb"` exclusive create | Enforced by the OS, so no race window |
| Durability | `flush` + `fsync` before verifying | Verify what is really on disk |
| Partial files | Deleted on any `BaseException` | Never leave half a copy, even on Ctrl+C |
| Destination errors from the copy helper | Raw `OSError` | Each caller words its own message |
| Date folders | UTC date; naive datetimes refused | Same folder on every PC |
| GB unit | 1024³ | Matches Windows Explorer |
| Free-space margin | 1 GB | Never fill the drive completely |
| Path storage | Relative, `/`-separated | Library folder can be moved or shared |
| Path safety | Text checks + resolved containment | Damaged data cannot escape the library |
| No-overwrite rename | `os.rename` on Windows; `os.link` elsewhere, fallback check + rename | Atomic refusal where the system allows it |
| Leftover `.part` from a crash | Refuse, leave it alone | Not ours to delete; the user just retries |
| Re-check fails | Keep the copy, report its path | Evidence of a faulty drive; never reported as stored |
| Cancel during re-check | Delete the copy | Not catalogued yet, so it would be an orphan |
| Failed store | Remove date folders it created (if empty) | Library stays tidy |
| Store progress | Two passes: `Copying…` then `Checking…` | Honest about the verification pass |
| Sidecar writes | Temp file in the same folder + `fsync` + `os.replace` | Never half a sidecar; old version kept on failure |
| Sidecar encoding | ASCII JSON (`\u` escapes), `\n` line endings, no `NaN` | Readable by every JSON reader, including older MATLAB |
| Reading timing | Check only version + timing, not every field | A damaged field must not block the edit that would repair it |
| Recording ID as file name | Refuse unsafe IDs | An ID can never point outside the date folder |
| Export verification | Hash while copying, compare with the recorded fingerprint | Never hand out a damaged copy; no second pass needed for a disposable copy |
| Export into the library | Refused | Exports are for sharing; the library must stay unchanged |
| Exported file names | Same as in the library (`<ID>__<name>.cine`, `<ID>.json`) | Unique, and matches the archive |
| CSV columns | Built from the shared models' `to_dict`, JSON names | Stays complete if fields are added |
| CSV encoding | UTF-8, no BOM, `csv` module quoting | Works in pandas, MATLAB and Excel; matches the agreed header check |
| `rename_no_overwrite` | Public, shared by store and export | One implementation of the no-overwrite move |
