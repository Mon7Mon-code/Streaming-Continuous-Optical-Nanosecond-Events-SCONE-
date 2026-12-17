"""F6 Watch folder and auto-import: acceptance tests.

Owner: Moniejan. The UI tests use the fake back end, so no real .cine file is needed.
"""

from __future__ import annotations

import os
import threading

import pytest
from PySide6.QtCore import QSettings

from scone.app import build_fake_backend
from scone.camera.source import CameraSource
from scone.camera.watch_folder import WatchFolderSource
from scone.config import AppConfig
from scone.fields import EXPERIMENT_FIELDS, FieldKind
from scone.models import ExperimentMetadata, IssueCode, ValidationIssue
from scone.ui.auto_import import START_TEXT, STOP_TEXT, SessionDetailsDialog
from scone.ui.main_window import MainWindow


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "incoming"
    path.mkdir()
    return path


@pytest.fixture
def source(folder, clock):
    return WatchFolderSource(folder, settle_seconds=5, clock=clock)


# ---- WatchFolderSource -----------------------------------------------------------------


def test_source_satisfies_the_protocol(source):
    assert isinstance(source, CameraSource)


def test_stable_files_are_listed_once(source, folder, clock):
    for name in ("b.cine", "a.CINE", "notes.txt"):
        (folder / name).write_bytes(b"CI")
    (folder / "sub.cine").mkdir()
    assert source.list_completed_recordings() == []
    clock.now = 4.9
    assert source.list_completed_recordings() == []
    clock.now = 5
    assert [p.name for p in source.list_completed_recordings()] == ["a.CINE", "b.cine"]
    clock.now = 100
    assert source.list_completed_recordings() == []


def test_growing_file_is_not_listed_until_it_stops(source, folder, clock):
    path = folder / "a.cine"
    for step in range(5):
        path.write_bytes(b"x" * (step + 1))
        clock.now = step * 10
        assert source.list_completed_recordings() == []
    clock.now += 5
    assert source.list_completed_recordings() == [path]


def test_same_size_but_still_being_written_is_not_listed(source, folder, clock):
    """Some programs reserve the full size first, then fill the file in."""
    path = folder / "a.cine"
    path.write_bytes(b"CI")
    source.list_completed_recordings()
    os.utime(path, ns=(1, 1))
    clock.now = 10
    assert source.list_completed_recordings() == []


def test_file_that_changes_after_being_listed_is_listed_again(source, folder, clock):
    path = folder / "a.cine"
    path.write_bytes(b"CI")
    source.list_completed_recordings()
    clock.now = 5
    assert source.list_completed_recordings() == [path]
    path.write_bytes(b"CI and the rest")
    clock.now = 6
    assert source.list_completed_recordings() == []
    clock.now = 11
    assert source.list_completed_recordings() == [path]


def test_missing_folder_is_not_connected(source, folder):
    assert source.is_connected()
    folder.rmdir()
    assert not source.is_connected()
    assert source.list_completed_recordings() == []


# ---- Auto-import in the Import tab -----------------------------------------------------


@pytest.fixture
def window(qtbot, tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "ui"))
    config = AppConfig(tmp_path / "lib", tmp_path / "lib" / "scone.db")
    backend = build_fake_backend(config)
    main = MainWindow(config, backend.import_service, backend.record_service, backend.label)
    qtbot.addWidget(main)
    main.import_tab.auto_import.timer.setInterval(10)
    yield main
    main.import_tab.auto_import.timer.stop()
    main.workers.wait_for_done()


def results(tab) -> list[str]:
    return [tab.results_list.item(i).text() for i in range(tab.results_list.count())]


def saved(tab, name):
    """The catalogue's record of the file called ``name``."""
    records = tab.import_service.catalogue.records.values()
    return next(r for r in records if r.original_filename == name)


def test_many_files_are_imported_without_clicking(window, qtbot, folder, complete_experiment):
    tab = window.import_tab
    for i in range(6):
        (folder / f"run{i}.cine").write_bytes(b"CI")
    tab.auto_import.start(folder, complete_experiment, settle_seconds=0)
    qtbot.waitUntil(lambda: len(results(tab)) == 6, timeout=5000)
    assert all(text.startswith("✓") for text in results(tab))
    assert saved(tab, "run3.cine").experiment == complete_experiment
    assert len(list(folder.iterdir())) == 6  # originals are left alone

    (folder / "later.cine").write_bytes(b"CI")  # saved while we are watching
    qtbot.waitUntil(lambda: len(results(tab)) == 7, timeout=5000)
    assert tab.queue_list.count() == 0


def test_missing_details_are_flagged(window, qtbot, folder):
    tab = window.import_tab
    (folder / "a.cine").write_bytes(b"CI")
    tab.auto_import.start(folder, ExperimentMetadata(operator="Ana"), settle_seconds=0)
    qtbot.waitUntil(lambda: len(results(tab)) == 1, timeout=5000)
    assert results(tab)[0].startswith("!")


def test_bad_file_stays_in_the_list_and_does_not_stop_the_others(
    window, qtbot, folder, complete_experiment
):
    tab = window.import_tab
    tab.import_service.validator.issues_by_name["bad.cine"] = [
        ValidationIssue(IssueCode.INCOMPLETE, "This file is incomplete.")
    ]
    for name in ("bad.cine", "good.cine"):
        (folder / name).write_bytes(b"CI")
    tab.auto_import.start(folder, complete_experiment, settle_seconds=0)
    qtbot.waitUntil(lambda: len(results(tab)) == 1, timeout=5000)
    assert "good.cine" in results(tab)[0]
    assert [p.name for p in tab.previews] == ["bad.cine"]

    # The rest of the file arrives later: it is checked again and imported.
    tab.import_service.validator.issues_by_name.clear()
    (folder / "bad.cine").write_bytes(b"CI and the rest")
    qtbot.waitUntil(lambda: len(results(tab)) == 2, timeout=5000)
    assert not tab.previews


def test_files_already_in_the_library_are_skipped(window, qtbot, folder, complete_experiment):
    tab = window.import_tab
    panel = tab.auto_import
    (folder / "a.cine").write_bytes(b"CI")
    panel.start(folder, complete_experiment, settle_seconds=0)
    qtbot.waitUntil(lambda: len(results(tab)) == 1, timeout=5000)
    panel.stop()
    panel.start(folder, complete_experiment, settle_seconds=0)
    qtbot.waitUntil(lambda: "Skipped 1 file" in window.status_label.text(), timeout=5000)
    assert len(results(tab)) == 1
    assert not tab.previews


def test_failed_import_is_not_retried_forever(
    window, qtbot, folder, complete_experiment, monkeypatch
):
    tab = window.import_tab
    calls = []

    def fail(*args, **kwargs):
        calls.append(args)
        raise OSError("disk problem")

    monkeypatch.setattr(tab.import_service.storage, "store", fail)
    (folder / "a.cine").write_bytes(b"CI")
    tab.auto_import.start(folder, complete_experiment, settle_seconds=0)
    qtbot.waitUntil(lambda: len(results(tab)) == 1, timeout=5000)
    assert results(tab)[0].startswith("✗")
    qtbot.wait(150)
    assert len(calls) == 1
    assert len(tab.previews) == 1  # still listed, so the user can try again


def test_files_added_by_hand_are_not_imported_automatically(
    window, qtbot, folder, tmp_path, complete_experiment
):
    tab = window.import_tab
    mine = tmp_path / "mine.cine"
    mine.write_bytes(b"CI by hand")
    tab.add_files([mine])
    (folder / "a.cine").write_bytes(b"CI")
    tab.auto_import.start(folder, complete_experiment, settle_seconds=0)
    qtbot.waitUntil(lambda: len(results(tab)) == 1, timeout=5000)
    qtbot.wait(100)
    assert list(tab.previews) == [mine]


def test_files_found_during_an_import_wait_for_it(
    window, qtbot, folder, complete_experiment, monkeypatch
):
    tab = window.import_tab
    release = threading.Event()
    real_store = tab.import_service.storage.store

    def slow_store(*args, **kwargs):
        release.wait(5)
        return real_store(*args, **kwargs)

    monkeypatch.setattr(tab.import_service.storage, "store", slow_store)
    (folder / "a.cine").write_bytes(b"CI")
    tab.auto_import.start(folder, complete_experiment, settle_seconds=0)
    qtbot.waitUntil(lambda: tab.importing, timeout=5000)
    (folder / "b.cine").write_bytes(b"CI")
    qtbot.wait(100)
    assert len(tab.previews) == 1
    release.set()
    qtbot.waitUntil(lambda: len(results(tab)) == 2, timeout=5000)


def test_stop_stops_importing_new_files(window, qtbot, folder, complete_experiment):
    tab = window.import_tab
    panel = tab.auto_import
    panel.start(folder, complete_experiment, settle_seconds=0)
    assert panel.button.text() == STOP_TEXT
    panel.button.click()
    assert panel.button.text() == START_TEXT
    (folder / "a.cine").write_bytes(b"CI")
    qtbot.wait(100)
    assert not tab.previews and not results(tab)


def test_unreachable_folder_is_reported_and_recovers(window, qtbot, folder, complete_experiment):
    tab = window.import_tab
    folder.rmdir()
    tab.auto_import.start(folder, complete_experiment, settle_seconds=0)
    qtbot.waitUntil(lambda: "cannot be reached" in window.status_label.text(), timeout=5000)
    folder.mkdir()
    (folder / "a.cine").write_bytes(b"CI")
    qtbot.waitUntil(lambda: len(results(tab)) == 1, timeout=5000)


def test_dialog_blocks_invalid_details_but_allows_missing_ones(qtbot, folder):
    dialog = SessionDetailsDialog(folder, ExperimentMetadata())
    qtbot.addWidget(dialog)
    assert dialog.start_button.isEnabled()
    number = next(s.name for s in EXPERIMENT_FIELDS if s.kind == FieldKind.NUMBER)
    dialog.form.inputs[number].setText("abc")
    assert not dialog.start_button.isEnabled()
