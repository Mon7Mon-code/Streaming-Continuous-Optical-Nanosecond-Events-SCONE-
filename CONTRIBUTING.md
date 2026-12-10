# Contributing to SCONE

Six people, five features, one deadline. These rules keep our branches merging cleanly and
our Git history readable (it is part of the marking).

## 1. One feature, one package, one branch

| Feature | Branch | You own |
|---|---|---|
| F1 Import and validation | `feature/f1-import` | `src/scone/importer/`, `src/scone/fakes/fake_importer.py`, `tests/features/test_f1_importer.py` |
| F2 Camera metadata | `feature/f2-metadata` | `src/scone/metadata/`, `src/scone/fakes/fake_metadata.py`, `tests/features/test_f2_metadata.py` |
| F3 Catalogue and search | `feature/f3-catalogue` | `src/scone/catalogue/`, `src/scone/fakes/fake_catalogue.py`, `tests/features/test_f3_catalogue.py` |
| F4 Storage and export | `feature/f4-storage` | `src/scone/storage/`, `src/scone/fakes/fake_storage.py`, `tests/features/test_f4_storage.py` |
| F5 User interface | `feature/f5-ui` | `src/scone/ui/import_tab.py`, `library_tab.py`, `experiment_form.py`, `tests/features/test_f5_ui.py` |
| F6 Watch folder (stretch) | `feature/f6-watch-folder` | `src/scone/camera/watch_folder.py` |

Branch naming: `feature/f<n>-<short-name>` for feature work, `fix/<short-name>` for bug fixes,
`docs/<short-name>` for documentation, `chore/<short-name>` for tooling.

You may add new files inside your own package (and new test files under `tests/features/`).

## 2. Shared files are frozen

These files are the contract between features. **Do not change them without team review**:

- `src/scone/models.py`, `fields.py`, `errors.py`, `interfaces.py`, `progress.py`
- `src/scone/services/`, `src/scone/ui/main_window.py`, `src/scone/ui/workers.py`, `src/scone/app.py`
- `pyproject.toml`, `.github/`, `tests/conftest.py`, `tests/test_fakes_contract.py`

If you need a change, open an issue labelled `shared-change`, explain why, and get agreement in
the team chat. Then make the change in a **separate, small PR** that everyone can review. Do not
bury it inside your feature PR. `tests/test_fakes_contract.py` fails if a method signature
drifts from `src/scone/interfaces.py`.

The planned exception: when Chris confirms the experiment fields, update
`src/scone/fields.py` and `ExperimentMetadata` in `models.py` together in one reviewed PR.

New dependencies need team agreement too (add them to `pyproject.toml` with an exact `==` pin).

## 3. Workflow

1. **One issue per task.** Use the "Feature task" issue template. Keep tasks small (a day or
   less), e.g. "F3: search by numeric ranges".
2. **Branch from an up-to-date `main`:**
   ```bash
   git switch main && git pull
   git switch -c feature/f3-catalogue      # first time
   git switch feature/f3-catalogue && git merge main   # later, to pick up others' work
   ```
3. **Small commits** with clear messages in
   [Conventional Commits](https://www.conventionalcommits.org/) style, referencing the issue:
   ```
   feat(catalogue): search by numeric ranges (#14)
   fix(storage): remove .part file when copy is cancelled (#21)
   test(importer): un-skip truncated-file test (#9)
   ```
   Types: `feat`, `fix`, `test`, `docs`, `refactor`, `chore`, `ci`.
4. **Develop against fakes.** You do not need the other features. Use `scone.fakes` in tests and
   `python -m scone --fake-backend` for the UI.
5. **Un-skip your acceptance tests** in `tests/features/` as you make them pass. Add more.
6. **Before pushing:** `ruff format .`, `ruff check .`, `python -m pytest`.
7. **Open a pull request** into `main` using the template. **A teammate must review and approve
   it before merge.** CI must be green on Ubuntu and Windows.
8. **Merge with a merge commit** (not squash), so everyone's commits stay visible in the
   history. Delete the branch afterwards.

## 4. Code style

- Python 3.11, type hints on public functions, docstrings that say inputs, outputs, errors.
- Clear names over clever code. No metaprogramming.
- **Errors:** raise a `SconeError` subclass with a plain-language `user_message`. Never let a raw
  traceback reach the user. Never report a failure as success.
- **Large files:** never read a whole recording into memory. Stream in chunks.
- **Originals are read-only:** nothing in SCONE writes to, moves or deletes a source recording.
- Store datetimes as timezone-aware UTC. Show local time in the UI.

## 5. Data rules

- **Never commit `.cine` files**, databases, lab data or credentials. `.gitignore` blocks the
  usual ones, but check `git status` before committing.
- Use synthetic data in tests. For real-file checks use `SCONE_SAMPLE_CINE` (see README).

## 6. Dates

- MVP demo to Chris: **11 Dec 2026**. Aim to merge F1-F5 by 9 Dec.
- Code freeze: **14 Jan 2027, 14:00**, tagged `v1.0-submission`. Nothing merges after that.
