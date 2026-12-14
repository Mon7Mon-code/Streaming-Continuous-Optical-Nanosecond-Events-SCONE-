"""F5 User interface: acceptance tests (pytest-qt, offscreen).

Owner: TBD. Remove the skip mark from each test as you make it pass. Build the UI against
the fakes (``build_fake_backend``) so these tests need no real feature.
"""

from __future__ import annotations

import pytest

from scone.app import build_fake_backend
from scone.config import AppConfig
from scone.fields import EXPERIMENT_FIELDS
from scone.models import RecordingStatus, SearchQuery
from scone.ui.experiment_form import ExperimentForm
from scone.ui.main_window import MainWindow

SKIP = "F5 not implemented"


@pytest.fixture
def window(qtbot, tmp_path):
    config = AppConfig(tmp_path / "lib", tmp_path / "lib" / "scone.db")
    backend = build_fake_backend(config)
    main = MainWindow(config, backend.import_service, backend.record_service, backend.label)
    qtbot.addWidget(main)
    return main


@pytest.mark.skip(reason=SKIP)
def test_form_has_one_input_per_field_spec(qtbot):
    form = ExperimentForm()
    qtbot.addWidget(form)
    # Suggested: keep a dict ``form.inputs`` keyed by FieldSpec.name.
    assert set(form.inputs) == {spec.name for spec in EXPERIMENT_FIELDS}


@pytest.mark.skip(reason=SKIP)
def test_form_round_trips_experiment(qtbot, complete_experiment):
    form = ExperimentForm()
    qtbot.addWidget(form)
    form.set_experiment(complete_experiment)
    assert form.get_experiment() == complete_experiment


@pytest.mark.skip(reason=SKIP)
def test_empty_form_reports_missing_fields_as_warnings(qtbot):
    form = ExperimentForm()
    qtbot.addWidget(form)
    assert form.get_experiment().operator is None
    assert form.validation_issues()


@pytest.mark.skip(reason=SKIP)
def test_adding_a_file_shows_its_camera_settings(window, qtbot, make_cine_file):
    window.import_tab.add_files([make_cine_file()])
    # TODO(F5): wait for the preview, then assert your camera panel shows the fake values,
    # e.g. qtbot.waitUntil(lambda: window.import_tab.frame_rate_label.text() == "180,000 fps")
    pytest.fail("F5: write the assertion for your camera settings panel")


@pytest.mark.skip(reason=SKIP)
def test_import_shows_success_in_status_bar(window, qtbot, make_cine_file, complete_experiment):
    window.import_tab.add_files([make_cine_file()])
    # TODO(F5): fill the form with complete_experiment before starting the queue.
    window.import_tab.start_queue()
    qtbot.waitUntil(lambda: "imported as" in window.status_label.text(), timeout=5000)


@pytest.mark.skip(reason=SKIP)
def test_failed_check_is_shown_and_cannot_be_imported(window, qtbot, make_cine_file):
    window.import_tab.add_files([make_cine_file("notes.txt")])
    qtbot.waitUntil(lambda: "not supported" in window.status_label.text(), timeout=5000)


@pytest.mark.skip(reason=SKIP)
def test_library_lists_records_and_flags_incomplete(window, qtbot):
    window.library_tab.apply_search(SearchQuery())
    # TODO(F5): assert the table has 2 rows (fake backend) and that the row whose status is
    # RecordingStatus.DETAILS_INCOMPLETE is visibly flagged (icon, colour or text).
    pytest.fail(f"F5: assert {RecordingStatus.DETAILS_INCOMPLETE.value} rows are flagged")


@pytest.mark.skip(reason=SKIP)
def test_library_search_filters_rows(window, qtbot):
    window.library_tab.apply_search(SearchQuery(text="another_test"))
    # TODO(F5): assert exactly 1 row is shown.
    pytest.fail("F5: assert the table shows one row")


@pytest.mark.skip(reason=SKIP)
def test_import_runs_in_background_worker(window, qtbot, make_cine_file):
    window.import_tab.add_files([make_cine_file()])
    assert window.workers.active_count >= 1, "work must run through window.workers"
