# Streaming-Continuous-Optical-Nanosecond-Events-SCONE-
SCONE is a project to record an oscillating microbubble at roughly 20 million frames per second, so that when it does break through the blood-brain barrier, we can see what it is doing.

## What this software does

The lab films microbubbles with a Phantom TMX 6410 camera. Each recording is a `.cine` file of
up to ~128 GB, and today the files are sorted into folders by hand while the experiment details
(pressure, sample, operator) live in a separate OneNote. Recordings look alike, so they get
mixed up and nothing is searchable.

**SCONE** is a desktop app that imports `.cine` recordings into one consistent library:

1. **Import**: check the file (supported, readable, complete, not a duplicate), read the camera
   settings automatically, and ask for the experiment details in a validated form.
2. **Store**: copy the file into the library under a unique ID, verified by SHA-256. The
   original is never changed. A JSON metadata file sits next to each copy.
3. **Find**: search by date, operator, sample, ultrasound settings, camera settings and tags.
4. **Export**: make new copies with self-describing JSON metadata (MATLAB `jsondecode`, Python
   `json`) or CSV lists of search results.

Status: **skeleton**. The architecture, shared models, orchestration, fakes and tests are in
place. The five features (F1-F5) are stubs that the team implements next.

## Install

You need **Python 3.11** (3.12 and 3.13 should also work) and Git.

```powershell
git clone https://github.com/Mon7Mon-code/Streaming-Continuous-Optical-Nanosecond-Events-SCONE-.git
cd Streaming-Continuous-Optical-Nanosecond-Events-SCONE-
py -3.11 -m venv .venv              # macOS/Linux: python3.11 -m venv .venv
.venv\Scripts\activate              # macOS/Linux: source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

If pip reports `CERTIFICATE_VERIFY_FAILED` (seen on some university and antivirus-filtered
networks), upgrade pip first with
`python -m pip install --use-feature=truststore --upgrade pip`. Recent pip versions use the
Windows certificate store.

## Run

```powershell
python -m scone                    # or just: scone
python -m scone --fake-backend     # UI with in-memory fakes and example data (nothing is saved)
python -m scone --library-root D:\SCONE-library
```

Settings live in a JSON file: `%APPDATA%\SCONE\config.json` on Windows, or
`~/.config/scone/config.json` elsewhere. The environment variable `SCONE_LIBRARY_ROOT`
overrides the library folder. Example:

```json
{ "library_root": "D:/SCONE-library" }
```

The database (`scone.db`) lives inside the library folder by default.

## Test

```powershell
python -m pytest           # feature tests are skipped until each feature lands
ruff check .
ruff format --check .
```

Optional checks against real recordings. These only read the files; never commit `.cine` files.

```powershell
$env:SCONE_SAMPLE_CINE = "C:\path\to\another_test30359.cine;C:\path\to\30359.cine"
python -m pytest tests/integration -v
```

CI (GitHub Actions) runs ruff and pytest on Ubuntu and Windows for every pull request.

## Architecture

```
                 +-------------------------------------------------------------+
   PySide6 UI    |  MainWindow (shared)   status bar, Worker threads (shared)  |
   (F5)          |  ImportTab | LibraryTab | ExperimentForm   <- F5            |
                 +-----------------------------+-------------------------------+
                                               | calls only services
                 +-----------------------------v-------------------------------+
   Services      |  ImportService: prepare -> commit -> commit_queue           |
   (shared)      |  RecordService: search, update_details, export              |
                 +--+--------------+--------------+---------------+------------+
                    | Protocols in scone/interfaces.py (fakes in scone/fakes/)
        +-----------v--+  +--------v-------+  +---v-----------+  +--v-------------------+
        | F1 importer  |  | F2 metadata    |  | F3 catalogue  |  | F4 storage           |
        | validate,    |  | cinereader     |  | SQLite: add,  |  | chunked SHA-256,     |
        | complete?,   |  | adapter ->     |  | search, edit  |  | verified copy, JSON  |
        | duplicate?,  |  | CameraMetadata |  |               |  | sidecar, export      |
        | recording ID |  |                |  |               |  |                      |
        +--------------+  +----------------+  +---------------+  +----------------------+
                  shared contract: models.py, fields.py, errors.py, progress.py

   Library folder:  <root>/YYYY/YYYY-MM-DD/<ID>__<name>.cine  +  <ID>.json   +  <root>/scone.db
```

Import data flow: **Import -> Check (F1) -> Extract (F2) -> Add details (F5 form) -> Store (F4) ->
Sidecar (F4) -> Catalogue (F3) -> Find (F3/F5) -> Export (F4)**. If a check fails, nothing is
saved. A failure is never reported as success.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for details and
[docs/FEATURES.md](docs/FEATURES.md) for each feature's scope and acceptance criteria.

## Features and owners

| Feature | Package | User stories | Owner |
|---|---|---|---|
| F1 Import and validation | `src/scone/importer/` | US-06, US-10, NFR-02 | TBD |
| F2 Camera metadata extraction | `src/scone/metadata/` | US-05 | TBD |
| F3 Catalogue database and search | `src/scone/catalogue/` | US-06, US-07, US-08, US-09, US-11 | TBD |
| F4 Storage, integrity and export | `src/scone/storage/` | US-07, US-09, NFR-01, NFR-02, NFR-06, UR3 | TBD |
| F5 User interface | `src/scone/ui/` (tabs, form) | UR4, US-02, US-08, US-09, US-10, US-11, NFR-05 | TBD |
| F6 Watch folder (optional stretch) | `src/scone/camera/watch_folder.py` | UR1 (simulated) | TBD |
| Skeleton, shared contract, services | everything else | NFR-04 | Jia Lin |

Out of MVP scope: camera control and automatic download (only a `CameraSource` Protocol stub),
frame preview and trim, HDF5/Zarr conversion, multi-user server.

Key dates: MVP demo to Chris by **11 Dec 2026**. Code freeze **14 Jan 2027, 14:00** (tag
`v1.0-submission`).

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md): one branch per feature (`feature/f<n>-<name>`), one
issue per task, small commits, and a teammate reviews every PR. Shared models and interfaces do
not change without team review.

## Use of AI

This project used **Claude Code** (Anthropic's coding agent CLI, version 2.1.334), running the
model **Claude Opus 5.5** (`claude-opus-5-5`), on 1 Dec 2026. It was used to lay down the
skeleton architecture on branch `chore/skeleton`, under the direction and review of Jia Lin.

Claude Code generated these files:

- packaging and tooling: `pyproject.toml`, `.gitignore`, `.gitattributes`, `.editorconfig`
  (`LICENSE` is the unmodified GPL-3.0 text from gnu.org)
- the shared contract: `src/scone/models.py`, `fields.py`, `errors.py`, `progress.py`,
  `interfaces.py`, `config.py`, `__init__.py`, `__main__.py`, `app.py`
- the orchestration: `src/scone/services/`
- the app shell: `src/scone/ui/main_window.py`, `src/scone/ui/workers.py`
- the stubs (signatures and docstrings only, no feature logic): `src/scone/importer/`,
  `metadata/`, `catalogue/`, `storage/`, `camera/`, `ui/import_tab.py`, `ui/library_tab.py`,
  `ui/experiment_form.py`
- the fakes: `src/scone/fakes/`
- all tests in `tests/` (feature acceptance tests are skipped placeholders for the owners)
- CI and templates: `.github/`
- documentation: this README (apart from the first two lines), `CONTRIBUTING.md`,
  `docs/ARCHITECTURE.md`, `docs/FEATURES.md`

Claude Code also checked the `cinereader` 1.4.3 API by installing it and reading two lab
recordings read-only. The results are recorded in `src/scone/metadata/extractor.py` and
`docs/FEATURES.md`. Feature implementations (F1-F5) are written by the team. Each member
declares any AI use in their own PRs.

## Licence

GPL-3.0-or-later (see [LICENSE](LICENSE)), because SCONE depends on `cinereader`, which is
GPL-3.0-or-later.
