"""The app shell launches (offscreen) and the background worker helper behaves."""

from __future__ import annotations

import pytest

from scone.app import build_fake_backend, build_real_backend, parse_args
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
