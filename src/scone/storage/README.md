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
| `library.py` | `LibraryStore`: verified `store`, JSON sidecars | To do |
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
   │  4. rename .part → final name, never overwriting       ✗ → delete .part, StorageError
   │  5. sha256_file() the final copy and compare again     ✗ → keep for inspection, IntegrityError
   ▼
StoredFile(library_path, sha256, size_bytes)
```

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
rewrites the sidecar; the video is never touched.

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
Windows-illegal file names, unsafe library paths, free-space messages, and refusing
to overwrite. Run `python -m pytest` and `ruff check .` before every commit.
