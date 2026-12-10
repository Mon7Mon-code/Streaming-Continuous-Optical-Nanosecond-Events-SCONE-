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
| `export.py` | `Exporter`: verified copy + JSON to a chosen folder, search results as CSV | To do |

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
- **One recording:** a verified NEW copy of the `.cine` plus its JSON into a folder the user
  picks. Never overwrites; partial files are removed on failure; the library is unchanged.
- **Search results:** one CSV row per recording with every field (tags joined with `;`),
  readable by Excel, MATLAB `readtable` and pandas.

## Errors used
| Situation | Error |
|---|---|
| Source missing / unreadable / locked | `UnreadableFileError` |
| Not enough free space | `InsufficientSpaceError` |
| Destination exists, cannot write, path outside library | `StorageError` |
| Fingerprint mismatch | `IntegrityError` |
| User pressed Cancel | `OperationCancelledError` |
| Export problem | `ExportError` |

## Testing
`tests/features/test_f4_storage.py` uses only temporary folders and synthetic bytes (never
real lab files). Skeleton acceptance tests are un-skipped as each part lands; extra tests
cover cancelling part-way, empty and missing files, disk-full during a copy, time zones,
Windows-illegal file names, unsafe library paths, free-space messages, refusing
to overwrite (including a file appearing mid-copy), leftover `.part` files, drives without
hard links, a failed re-check, and cancelling during the re-check. Sidecar tests cover
round-tripping, replacing after an edit, missing and damaged sidecars, NaN values, a failed
replace keeping the old version, unsafe IDs, and ASCII output for MATLAB. Run `python -m pytest` and `ruff check .` before every commit.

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
5. **Rename** with `_rename_no_overwrite(part, final)`. A `finally` block always deletes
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

### `_rename_no_overwrite(part, final)`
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
