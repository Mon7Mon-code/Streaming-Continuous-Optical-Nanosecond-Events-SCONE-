"""The app shell launches (offscreen) and the background worker helper behaves."""

from __future__ import annotations

import pytest

from scone.app import (
    build_fake_backend,
    build_real_backend,
    create_library_folders,
    main,
    missing_library_folders,
    parse_args,
)
from scone.config import AppConfig
from scone.errors import StorageError
from scone.ui.main_window import MainWindow
from scone.ui.workers import WorkerRunner


@pytest.fixture
def config(tmp_path) -> AppConfig:
    root = tmp_path / "library"
    return AppConfig(library_root=root, db_path=root / "scone.db")


def make_window(qtbot, config, fake: bool) -> MainWindow:
    backend = build_fake_backend(config) if fake else build_real_backend(config)
    window = MainWindow(config, backend.import_service, backend.record_service, backend.label)
    qtbot.addWidget(window)
    if backend.startup_message:
        window.show_status(backend.startup_message, ok=False)
    return window


def test_window_has_import_and_library_tabs(qtbot, config):
    window = make_window(qtbot, config, fake=True)
    window.show()
    titles = [window.tabs.tabText(i) for i in range(window.tabs.count())]
    assert titles == ["Import", "Library"]


def test_status_bar_shows_library_location_and_backend(qtbot, config):
    window = make_window(qtbot, config, fake=True)
    assert str(config.library_root) in window.library_label.text()
    assert "fake" in window.library_label.text()


def test_status_messages_are_shown(qtbot, config):
    window = make_window(qtbot, config, fake=True)
    window.show_status("Import failed: file incomplete.", ok=False)
    assert window.status_label.text() == "Import failed: file incomplete."
    assert "color" in window.status_label.styleSheet()


def test_real_backend_launches_even_before_features_exist(qtbot, config):
    window = make_window(qtbot, config, fake=False)
    window.show()
    assert window.tabs.count() == 2
    assert not config.library_root.exists(), "starting the app must not create files"


def test_fake_backend_has_example_recordings(config):
    from scone.models import SearchQuery

    backend = build_fake_backend(config)
    assert len(backend.record_service.search(SearchQuery())) == 2


def test_command_line_options():
    assert parse_args(["--fake-backend"]).fake_backend is True
    assert parse_args([]).library_root is None


# ----------------------------------------------------------------------------- workers


def test_worker_delivers_result_and_progress(qtbot):
    runner = WorkerRunner()
    results, progress = [], []

    def work(report, cancel):
        report(1, 2, "half way")
        return 42

    runner.start(work, on_finished=results.append, on_progress=lambda *a: progress.append(a))
    qtbot.waitUntil(lambda: results == [42], timeout=5000)
    assert (1, 2, "half way") in progress
    qtbot.waitUntil(lambda: runner.active_count == 0, timeout=5000)


def test_worker_reports_scone_errors_in_plain_language(qtbot):
    runner = WorkerRunner()
    failures = []

    def work(report, cancel):
        raise StorageError("The library drive is full.")

    runner.start(work, on_failed=failures.append)
    qtbot.waitUntil(lambda: failures == ["The library drive is full."], timeout=5000)


def test_worker_reports_unexpected_errors_without_crashing(qtbot):
    runner = WorkerRunner()
    failures = []

    def work(report, cancel):
        raise ZeroDivisionError("bug")

    runner.start(work, on_failed=failures.append)
    qtbot.waitUntil(lambda: len(failures) == 1, timeout=5000)
    assert "ZeroDivisionError" in failures[0]


def test_worker_can_be_cancelled(qtbot):
    from scone.progress import check_cancelled

    runner = WorkerRunner()
    cancelled = []

    def work(report, cancel):
        cancel.cancel()  # simulate the user pressing Cancel mid-way
        check_cancelled(cancel)
        return "should not be delivered"

    runner.start(work, on_cancelled=lambda: cancelled.append(True))
    qtbot.waitUntil(lambda: cancelled == [True], timeout=5000)


# ------------------------------------------------------------- fresh install (bug 1)


def test_missing_library_folders_lists_library_and_separate_database_folder(tmp_path):
    same = AppConfig(tmp_path / "lib", tmp_path / "lib" / "scone.db")
    assert missing_library_folders(same) == [tmp_path / "lib"]
    apart = AppConfig(tmp_path / "lib", tmp_path / "db" / "scone.db")
    assert missing_library_folders(apart) == [tmp_path / "lib", tmp_path / "db"]


def test_created_library_folder_lets_the_real_backend_start_cleanly(config):
    assert create_library_folders(missing_library_folders(config)) is None
    backend = build_real_backend(config)
    assert backend.startup_message is None
    assert config.db_path.exists()


def test_folder_that_cannot_be_created_gives_a_message(tmp_path):
    blocker = tmp_path / "a-file"
    blocker.write_text("not a folder")
    message = create_library_folders([blocker / "lib"])
    assert message is not None and "could not create" in message


@pytest.fixture
def main_without_event_loop(qtbot, monkeypatch):
    """Run scone.app.main() with the given answer to "Create it now?", without blocking."""
    from PySide6.QtWidgets import QApplication, QMessageBox

    monkeypatch.setattr(QApplication, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: None)
    monkeypatch.setattr("scone.ui.main_window.MainWindow.show", lambda self: None)

    def run(root, answer):
        asked = []

        def question(*args):
            asked.append(args)
            return answer

        monkeypatch.setattr(QMessageBox, "question", question)
        assert main(["--library-root", str(root)]) == 0
        return asked

    return run


def test_first_start_creates_the_library_when_the_user_agrees(tmp_path, main_without_event_loop):
    from PySide6.QtWidgets import QMessageBox

    root = tmp_path / "SCONElibrary"
    asked = main_without_event_loop(root, QMessageBox.StandardButton.Yes)
    assert len(asked) == 1
    assert root.is_dir()


def test_first_start_creates_nothing_when_the_user_declines(tmp_path, main_without_event_loop):
    from PySide6.QtWidgets import QMessageBox

    root = tmp_path / "SCONElibrary"
    asked = main_without_event_loop(root, QMessageBox.StandardButton.No)
    assert len(asked) == 1
    assert not root.exists(), "declining must not create files"


def test_existing_library_is_not_asked_about(tmp_path, main_without_event_loop):
    from PySide6.QtWidgets import QMessageBox

    root = tmp_path / "SCONElibrary"
    root.mkdir()
    assert main_without_event_loop(root, QMessageBox.StandardButton.No) == []
