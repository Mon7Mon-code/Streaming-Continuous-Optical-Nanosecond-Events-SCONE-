"""F5 User interface: acceptance tests (pytest-qt, offscreen).

Owner: Polina. Build the UI against
the fakes (``build_fake_backend``) so these tests need no real feature.
"""

from __future__ import annotations

import threading
from dataclasses import replace

import pytest
from PySide6.QtCore import QDate, QLocale, QMimeData, QPoint, QPointF, QSettings, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QDragEnterEvent, QDropEvent, QGuiApplication
from PySide6.QtWidgets import QScrollArea

from scone.app import build_fake_backend, build_real_backend
from scone.config import AppConfig
from scone.fields import EXPERIMENT_FIELDS, FieldKind
from scone.models import IssueSeverity, RecordingStatus, SearchQuery
from scone.ui import library_tab
from scone.ui.experiment_form import ACCENT, INVALID_STYLE, PRIMARY_BUTTON_STYLE, ExperimentForm
from scone.ui.import_tab import recent_values as ui_recent
from scone.ui.library_tab import (
    COLUMNS,
    COMPLETE_TEXT,
    COPY_BUTTON_TEXT,
    INCOMPLETE_COLOUR,
    INCOMPLETE_TEXT,
    MISSING_TEXT,
    STATUS_COLUMN,
    format_size,
    unused_name,
)
from scone.ui.main_window import MainWindow


@pytest.fixture(autouse=True)
def separate_ui_settings(tmp_path):
    """Keep what the UI remembers between runs out of the real user settings."""
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "ui"))


@pytest.fixture
def window(qtbot, tmp_path):
    config = AppConfig(tmp_path / "lib", tmp_path / "lib" / "scone.db")
    backend = build_fake_backend(config)
    main = MainWindow(config, backend.import_service, backend.record_service, backend.label)
    qtbot.addWidget(main)
    return main


def test_form_has_one_input_per_field_spec(qtbot):
    form = ExperimentForm()
    qtbot.addWidget(form)
    # Suggested: keep a dict ``form.inputs`` keyed by FieldSpec.name.
    assert set(form.inputs) == {spec.name for spec in EXPERIMENT_FIELDS}


def test_form_round_trips_experiment(qtbot, complete_experiment):
    form = ExperimentForm()
    qtbot.addWidget(form)
    form.set_experiment(complete_experiment)
    assert form.get_experiment() == complete_experiment


def test_empty_form_reports_missing_fields_as_warnings(qtbot):
    form = ExperimentForm()
    qtbot.addWidget(form)
    assert form.get_experiment().operator is None
    issues = form.validation_issues()
    assert issues
    assert all(issue.severity == IssueSeverity.WARNING for issue in issues)


def test_form_flags_text_in_a_number_field_as_invalid(qtbot):
    form = ExperimentForm()
    qtbot.addWidget(form)
    number_spec = next(spec for spec in EXPERIMENT_FIELDS if spec.kind == FieldKind.NUMBER)
    form.inputs[number_spec.name].setText("abc")
    errors = [i for i in form.validation_issues() if i.severity == IssueSeverity.ERROR]
    assert [i.detail for i in errors] == [number_spec.name]
    assert form.inputs[number_spec.name].styleSheet() == INVALID_STYLE


def test_date_calendar_is_in_english_whatever_the_system_language(qtbot):
    QLocale.setDefault(QLocale(QLocale.Language.Russian, QLocale.Country.Russia))
    try:
        form = ExperimentForm()
        qtbot.addWidget(form)
        date_spec = next(spec for spec in EXPERIMENT_FIELDS if spec.kind == FieldKind.DATE)
        calendar = form.inputs[date_spec.name].calendarWidget()
        assert calendar.locale().language() == QLocale.Language.English
        assert calendar.locale().monthName(1) == "January"
    finally:
        QLocale.setDefault(QLocale.c())


def test_date_calendar_opens_on_today_but_date_stays_unset(qtbot):
    form = ExperimentForm()
    qtbot.addWidget(form)
    form.show()
    date_spec = next(spec for spec in EXPERIMENT_FIELDS if spec.kind == FieldKind.DATE)
    edit = form.inputs[date_spec.name]
    calendar = edit.calendarWidget()
    qtbot.mouseClick(edit, Qt.MouseButton.LeftButton, pos=QPoint(edit.width() - 5, 5))
    qtbot.waitUntil(calendar.isVisible, timeout=2000)
    today = QDate.currentDate()
    assert (calendar.yearShown(), calendar.monthShown()) == (today.year(), today.month())
    assert getattr(form.get_experiment(), date_spec.name) is None


def test_form_accepts_a_decimal_comma(qtbot):
    form = ExperimentForm()
    qtbot.addWidget(form)
    number_spec = next(spec for spec in EXPERIMENT_FIELDS if spec.kind == FieldKind.NUMBER)
    form.inputs[number_spec.name].setText("1,5")
    assert getattr(form.get_experiment(), number_spec.name) == 1.5


def _wait_until_ready(qtbot, tab, count):
    qtbot.waitUntil(lambda: all(p is not None for p in tab.previews.values()), timeout=5000)
    assert len(tab.previews) == count


def test_each_file_keeps_its_own_details(window, qtbot, make_cine_file, complete_experiment):
    tab = window.import_tab
    first, second = make_cine_file("a.cine"), make_cine_file("b.cine")
    tab.add_files([first, second])
    _wait_until_ready(qtbot, tab, 2)
    tab.queue_list.setCurrentRow(0)
    tab.form.set_experiment(complete_experiment)
    tab.form.changed.emit()  # what typing does
    tab.queue_list.setCurrentRow(1)
    tab.queue_list.setCurrentRow(0)
    assert tab.form.get_experiment() == complete_experiment
    assert tab.experiments[first] == complete_experiment


def test_next_file_is_prefilled_with_session_details(
    window, qtbot, make_cine_file, complete_experiment
):
    tab = window.import_tab
    tab.add_files([make_cine_file("a.cine"), make_cine_file("b.cine")])
    _wait_until_ready(qtbot, tab, 2)
    tab.queue_list.setCurrentRow(0)
    tab.form.set_experiment(complete_experiment)
    tab.form.changed.emit()
    tab.queue_list.setCurrentRow(1)
    second = tab.form.get_experiment()
    for spec in EXPERIMENT_FIELDS:
        expected = getattr(complete_experiment, spec.name)
        if spec.kind in (FieldKind.DATE, FieldKind.TEXT):
            assert getattr(second, spec.name) == expected
        elif spec.kind == FieldKind.NUMBER:
            assert getattr(second, spec.name) is None


def test_form_is_disabled_for_a_file_that_cannot_be_imported(window, qtbot, make_cine_file):
    tab = window.import_tab
    tab.add_files([make_cine_file("notes.txt")])
    _wait_until_ready(qtbot, tab, 1)
    assert not tab.form.isEnabled()
    assert tab.form.issues_label.text() == "", "no 'missing details' nagging for a bad file"


def test_adding_a_file_shows_its_camera_settings(window, qtbot, make_cine_file):
    window.import_tab.add_files([make_cine_file()])
    tab = window.import_tab
    qtbot.waitUntil(lambda: tab.frame_rate_label.text() == "180,000 fps", timeout=5000)
    assert tab.camera_labels["exposure"].text() == "0.4 µs"
    assert tab.camera_labels["resolution"].text() == "512 × 384 px"
    assert "Ready to import" in tab.queue_list.item(0).text()


def test_adding_a_file_shows_checking_first(window, qtbot, make_cine_file):
    window.import_tab.add_files([make_cine_file()])
    assert "Checking" in window.import_tab.queue_list.item(0).text()
    window.workers.wait_for_done(5000)


def test_same_file_is_not_queued_twice(window, qtbot, make_cine_file):
    path = make_cine_file()
    window.import_tab.add_files([path])
    window.import_tab.add_files([path])
    assert window.import_tab.queue_list.count() == 1
    window.workers.wait_for_done(5000)


def test_import_shows_success_in_status_bar(window, qtbot, make_cine_file, complete_experiment):
    tab = window.import_tab
    tab.add_files([make_cine_file()])
    _wait_until_ready(qtbot, tab, 1)
    tab.form.set_experiment(complete_experiment)
    tab.form.changed.emit()
    tab.start_queue()
    qtbot.waitUntil(lambda: "imported as" in window.status_label.text(), timeout=5000)
    assert tab.results_list.count() == 1
    assert tab.results_list.item(0).text().startswith("✓")
    assert tab.queue_list.count() == 0, "imported files leave the queue"
    assert not tab.importing and tab.add_button.isEnabled()


def test_import_with_missing_details_is_flagged(window, qtbot, make_cine_file):
    tab = window.import_tab
    tab.add_files([make_cine_file()])
    _wait_until_ready(qtbot, tab, 1)
    tab.start_queue()
    qtbot.waitUntil(lambda: tab.results_list.count() == 1, timeout=5000)
    result = tab.results_list.item(0).text()
    assert result.startswith("!") and "missing" in result
    assert "Library tab" in window.status_label.text()


def test_invalid_details_block_the_import(window, qtbot, make_cine_file):
    tab = window.import_tab
    tab.add_files([make_cine_file()])
    _wait_until_ready(qtbot, tab, 1)
    number_spec = next(spec for spec in EXPERIMENT_FIELDS if spec.kind == FieldKind.NUMBER)
    tab.form.inputs[number_spec.name].setText("abc")
    tab.start_queue()
    assert not tab.importing
    assert "Please fix" in window.status_label.text()
    assert tab.queue_list.count() == 1


def test_import_button_waits_for_checks(window, qtbot, make_cine_file):
    tab = window.import_tab
    assert not tab.import_button.isEnabled()
    tab.add_files([make_cine_file()])
    assert not tab.import_button.isEnabled()
    _wait_until_ready(qtbot, tab, 1)
    assert tab.import_button.isEnabled()


def test_cancel_still_reports_files_imported_before_it(window, qtbot, make_cine_file, monkeypatch):
    tab = window.import_tab
    tab.add_files([make_cine_file("a.cine"), make_cine_file("b.cine")])
    _wait_until_ready(qtbot, tab, 2)
    service = tab.import_service
    real_commit = service.commit
    cancel_pressed = threading.Event()

    def slow_queue(items, progress=None, cancel=None):
        outcomes = [real_commit(*items[0])]  # the first file finishes...
        cancel_pressed.wait(5)  # ...then the user presses Cancel
        outcomes.append(real_commit(*items[1], cancel=cancel))
        return outcomes

    monkeypatch.setattr(service, "commit_queue", slow_queue)
    tab.start_queue()
    assert tab.importing and tab.cancel_button.isEnabled()
    tab.cancel_import()
    cancel_pressed.set()
    qtbot.waitUntil(lambda: not tab.importing, timeout=5000)
    assert "cancelled" in window.status_label.text().lower()
    assert "1 of 2" in window.status_label.text()
    texts = [tab.results_list.item(i).text() for i in range(tab.results_list.count())]
    assert texts[0].startswith("!") and texts[1].startswith("✗")
    assert tab.queue_list.count() == 1, "the cancelled file stays in the queue"


def test_failed_check_is_shown_and_cannot_be_imported(window, qtbot, make_cine_file):
    window.import_tab.add_files([make_cine_file("notes.txt")])
    qtbot.waitUntil(lambda: "not supported" in window.status_label.text(), timeout=5000)
    assert "Cannot be imported" in window.import_tab.queue_list.item(0).text()
    preview = window.import_tab.previews[make_cine_file("notes.txt")]
    assert preview is not None and not preview.can_import


def _library_rows(qtbot, window, count):
    tab = window.library_tab
    qtbot.waitUntil(lambda: tab.table.rowCount() == count, timeout=5000)
    window.workers.wait_for_done(5000)
    return [tab.row_recording(row) for row in range(tab.table.rowCount())]


def test_library_lists_records_and_flags_incomplete(window, qtbot):
    window.library_tab.apply_search(SearchQuery())
    rows = _library_rows(qtbot, window, 2)
    tab = window.library_tab
    status_column = STATUS_COLUMN
    for row, recording in enumerate(rows):
        status = tab.table.item(row, status_column).text()
        if recording.status == RecordingStatus.DETAILS_INCOMPLETE:
            assert status == INCOMPLETE_TEXT
            assert tab.table.item(row, 0).background().color() == INCOMPLETE_COLOUR
        else:
            assert status == COMPLETE_TEXT
    assert "1 with details missing" in tab.count_label.text()


def test_library_shows_newest_first_and_numbers_readably(window, qtbot):
    window.library_tab.apply_search(SearchQuery())
    rows = _library_rows(qtbot, window, 2)
    assert rows[0].imported_at_utc >= rows[1].imported_at_utc
    texts = [window.library_tab.table.item(0, c).text() for c in range(len(COLUMNS))]
    assert "180,000" in texts


def test_library_search_filters_rows(window, qtbot):
    window.library_tab.apply_search(SearchQuery(text="another_test"))
    (recording,) = _library_rows(qtbot, window, 1)
    assert "another_test" in recording.original_filename


def test_library_filters_build_the_query(window, qtbot):
    tab = window.library_tab
    tab.search_box.setText("sono")
    tab.status_combo.setCurrentIndex(2)
    tab.range_field.setCurrentIndex(tab.range_field.findData("pressure_kpa"))
    tab.range_min.setText("100")
    tab.range_max.setText("1000,5")
    query = tab.build_query()
    assert query.text == "sono"
    assert query.status == RecordingStatus.DETAILS_INCOMPLETE
    # Not just equal: the real catalogue needs the enum, not the plain str Qt hands back.
    assert type(query.status) is RecordingStatus
    assert query.ranges[0].field == "pressure_kpa"
    assert (query.ranges[0].minimum, query.ranges[0].maximum) == (100.0, 1000.5)


def test_status_filter_works_with_the_real_catalogue(qtbot, tmp_path, make_recording):
    library = tmp_path / "lib"
    library.mkdir()
    config = AppConfig(library, library / "scone.db")
    backend = build_real_backend(config)
    catalogue = backend.record_service.catalogue
    catalogue.add(make_recording())
    catalogue.add(
        make_recording(
            recording_id="SCN-20261201-143205-0002",
            sha256="b" * 64,
            status=RecordingStatus.DETAILS_INCOMPLETE,
        )
    )
    main = MainWindow(config, backend.import_service, backend.record_service, backend.label)
    qtbot.addWidget(main)
    tab = main.library_tab
    tab.status_combo.setCurrentIndex(tab.status_combo.findData(RecordingStatus.STORED))
    tab._search_from_filters()
    (recording,) = _library_rows(qtbot, main, 1)
    assert recording.status == RecordingStatus.STORED
    assert "search failed" not in main.status_label.text()
    catalogue.close()


def test_library_bad_range_gives_a_message_not_a_crash(window, qtbot):
    tab = window.library_tab
    tab.range_field.setCurrentIndex(tab.range_field.findData("pressure_kpa"))
    tab.range_min.setText("500")
    tab.range_max.setText("100")
    with pytest.raises(ValueError, match="minimum is larger"):
        tab.build_query()
    tab._search_from_filters()
    assert "minimum is larger" in window.status_label.text()


@pytest.mark.parametrize("text", ["nan", "NaN", "inf", "-inf", "infinity"])
def test_library_non_finite_range_limit_is_rejected(window, qtbot, text):
    tab = window.library_tab
    tab.range_field.setCurrentIndex(tab.range_field.findData("pressure_kpa"))
    tab.range_min.setText(text)
    with pytest.raises(ValueError, match="range limits must be numbers"):
        tab.build_query()
    tab._search_from_filters()
    assert "range limits must be numbers" in window.status_label.text()


def test_library_typing_searches_automatically(window, qtbot):
    tab = window.library_tab
    tab.apply_search(SearchQuery())
    _library_rows(qtbot, window, 2)
    tab.search_box.setText("another_test")
    _library_rows(qtbot, window, 1)
    tab.clear_filters()
    _library_rows(qtbot, window, 2)


def _select_library_row(qtbot, window, status):
    tab = window.library_tab
    tab.apply_search(SearchQuery())
    rows = _library_rows(qtbot, window, 2)
    row = next(i for i, r in enumerate(rows) if r.status == status)
    tab.table.selectRow(row)
    tab.open_selected()
    return tab, rows[row]


def test_selected_row_is_highlighted_across_every_cell(window, qtbot):
    tab = window.library_tab
    window.tabs.setCurrentWidget(tab)
    window.show()
    tab.apply_search(SearchQuery())
    rows = _library_rows(qtbot, window, 2)
    # Pick the amber "details missing" row: its colour used to hide the selection.
    row = next(i for i, r in enumerate(rows) if r.status == RecordingStatus.DETAILS_INCOMPLETE)
    tab.table.selectRow(row)
    image = tab.table.viewport().grab().toImage()
    for column in range(tab.table.columnCount()):
        rect = tab.table.visualRect(tab.table.model().index(row, column))
        if rect.isEmpty() or not tab.table.viewport().rect().contains(rect.topLeft()):
            continue
        assert image.pixelColor(rect.left() + 1, rect.top() + 1).name() == ACCENT, column


def test_a_selected_row_can_be_unselected(window, qtbot):
    tab = window.library_tab
    window.tabs.setCurrentWidget(tab)
    window.show()
    tab.apply_search(SearchQuery())
    _library_rows(qtbot, window, 2)
    table = tab.table

    def cell_centre(row):
        return table.visualRect(table.model().index(row, 0)).center()

    # Esc clears the selection.
    table.selectRow(0)
    assert tab.details_button.isEnabled()
    qtbot.keyClick(table, Qt.Key.Key_Escape)
    assert not table.selectedItems()
    assert not tab.details_button.isEnabled()

    # Clicking the empty space below the rows clears it too.
    table.selectRow(0)
    empty = table.viewport().rect().bottomLeft() + QPoint(5, -5)
    assert not table.indexAt(empty).isValid()
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=empty)
    assert not table.selectedItems()

    # Ctrl+click on the selected row unselects it.
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=cell_centre(1))
    assert table.selectedItems()
    qtbot.mouseClick(
        table.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ControlModifier,
        cell_centre(1),
    )
    assert not table.selectedItems()


def test_selecting_a_recording_shows_its_details(window, qtbot):
    tab, recording = _select_library_row(qtbot, window, RecordingStatus.STORED)
    assert tab.shown_recording == recording
    assert tab.details_dialog.detail_labels["recording_id"].text() == recording.recording_id
    assert tab.details_dialog.detail_labels["camera.frame_rate"].text() == "180,000 fps"
    assert tab.details_dialog.detail_labels["sha256"].text().replace("\n", "") == recording.sha256
    assert tab.details_dialog.isVisible()
    screen = tab.details_dialog.screen().availableGeometry()
    assert tab.details_dialog.height() <= screen.height(), "the window fits on the screen"
    # The action buttons are outside the scrolling part, so they are always visible.
    scroll = tab.details_dialog.findChild(QScrollArea)
    assert not scroll.isAncestorOf(tab.details_dialog.edit_button)
    assert tab.details_dialog.copy_path_button.isEnabled()


def test_details_open_in_a_window_on_double_click(window, qtbot):
    tab = window.library_tab
    tab.apply_search(SearchQuery())
    rows = _library_rows(qtbot, window, 2)
    assert not tab.details_button.isEnabled(), "nothing selected yet"
    tab.table.selectRow(1)
    assert tab.details_button.isEnabled()
    tab.table.cellDoubleClicked.emit(1, 0)
    assert tab.details_dialog is not None and tab.details_dialog.isVisible()
    assert tab.shown_recording == rows[1]
    assert rows[1].recording_id in tab.details_dialog.windowTitle()


def test_details_flag_missing_experiment_details(window, qtbot):
    tab, recording = _select_library_row(qtbot, window, RecordingStatus.DETAILS_INCOMPLETE)
    missing = [
        spec.name
        for spec in EXPERIMENT_FIELDS
        if spec.required and getattr(recording.experiment, spec.name) in (None, "")
    ]
    assert missing
    for name in missing:
        assert tab.details_dialog.detail_labels[f"experiment.{name}"].text() == MISSING_TEXT
    assert "missing" in tab.details_dialog.title.text()


def test_copy_path_puts_the_stored_file_path_on_the_clipboard(window, qtbot):
    tab, recording = _select_library_row(qtbot, window, RecordingStatus.STORED)
    tab.copy_path()
    expected = str(tab.record_service.absolute_path(recording))
    assert QGuiApplication.clipboard().text() == expected
    assert "Copied" in window.status_label.text()
    assert expected in tab.details_dialog.message_label.text()
    assert tab.details_dialog.copy_path_button.text() == "✓ Copied"
    qtbot.waitUntil(
        lambda: tab.details_dialog.copy_path_button.text() == COPY_BUTTON_TEXT, timeout=4000
    )


def test_open_folder_explains_a_missing_folder(window, qtbot, monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    tab, recording = _select_library_row(qtbot, window, RecordingStatus.STORED)
    tab.open_folder()  # the fake library folder does not exist on disk
    assert opened == []
    assert "does not exist" in window.status_label.text()
    assert "does not exist" in tab.details_dialog.message_label.text(), "said in the window too"
    folder = tab.record_service.absolute_path(recording).parent
    folder.mkdir(parents=True)
    tab.open_folder()
    assert len(opened) == 1 and opened[0].toLocalFile() == str(folder).replace("\\", "/")


def test_size_is_readable():
    assert format_size(83_773_468) == "83.8 MB (83,773,468 bytes)"
    assert format_size(512) == "512 bytes"


def test_import_selected_imports_only_that_file(window, qtbot, make_cine_file):
    tab = window.import_tab
    first, second = make_cine_file("a.cine"), make_cine_file("b.cine")
    tab.add_files([first, second])
    _wait_until_ready(qtbot, tab, 2)
    tab.queue_list.setCurrentRow(1)
    assert tab.import_selected_button.isEnabled()
    tab.import_selected()
    qtbot.waitUntil(lambda: tab.results_list.count() == 1, timeout=5000)
    assert "b.cine" in tab.results_list.item(0).text()
    assert list(tab.previews) == [first], "the other file is still waiting"


def test_import_selected_is_disabled_for_a_bad_file(window, qtbot, make_cine_file):
    tab = window.import_tab
    tab.add_files([make_cine_file("notes.txt")])
    _wait_until_ready(qtbot, tab, 1)
    assert not tab.import_selected_button.isEnabled()
    tab.import_selected()
    assert not tab.importing
    assert "cannot be imported" in window.status_label.text()


def test_completing_missing_details_saves_them(window, qtbot, complete_experiment):
    tab, recording = _select_library_row(qtbot, window, RecordingStatus.DETAILS_INCOMPLETE)
    dialog = tab.details_dialog
    assert dialog.edit_button.text() == "Edit details"
    for button in (dialog.edit_button, dialog.copy_path_button, dialog.open_folder_button):
        assert button.toolTip(), f"{button.text()} needs a tooltip explaining it"
    tab.edit_details(recording)
    assert dialog.editing and dialog.form.isVisible()
    assert dialog.form.get_experiment() == recording.experiment, "form starts with saved values"
    dialog.form.set_experiment(complete_experiment)
    tab.save_edits()
    qtbot.waitUntil(lambda: not dialog.editing, timeout=5000)
    saved = tab.record_service.get(recording.recording_id)
    assert saved.experiment == complete_experiment
    assert saved.status == RecordingStatus.STORED
    assert "complete" in dialog.message_label.text()
    assert tab.shown_recording == saved
    assert dialog.detail_labels["experiment.operator"].text() == complete_experiment.operator
    window.workers.wait_for_done(5000)


def test_edited_names_appear_in_the_filter_drop_downs(window, qtbot, complete_experiment):
    tab, recording = _select_library_row(qtbot, window, RecordingStatus.DETAILS_INCOMPLETE)
    window.workers.wait_for_done(5000)
    assert tab.operator_combo.findText("New Operator") == -1
    tab.edit_details(recording)
    edited = replace(complete_experiment, operator="New Operator", sample_type="New Sample")
    tab.details_dialog.form.set_experiment(edited)
    tab.save_edits()
    qtbot.waitUntil(lambda: tab.operator_combo.findText("New Operator") >= 0, timeout=5000)
    qtbot.waitUntil(lambda: tab.sample_combo.findText("New Sample") >= 0, timeout=5000)
    window.workers.wait_for_done(5000)


def test_invalid_edit_is_not_saved(window, qtbot):
    tab, recording = _select_library_row(qtbot, window, RecordingStatus.STORED)
    tab.edit_details(recording)
    dialog = tab.details_dialog
    number_spec = next(spec for spec in EXPERIMENT_FIELDS if spec.kind == FieldKind.NUMBER)
    dialog.form.inputs[number_spec.name].setText("abc")
    tab.save_edits()
    assert dialog.editing
    assert "Please fix" in dialog.message_label.text()
    assert tab.record_service.get(recording.recording_id) == recording
    dialog.stop_editing()
    window.workers.wait_for_done(5000)


def test_unsaved_edits_are_not_lost_without_asking(window, qtbot, monkeypatch):
    answers = []
    monkeypatch.setattr(library_tab, "confirm_discard", lambda parent: answers.pop(0))
    tab, recording = _select_library_row(qtbot, window, RecordingStatus.STORED)
    tab.edit_details(recording)
    dialog = tab.details_dialog
    dialog.form.inputs["operator"].setText("Someone Else")

    answers.append(False)  # "Cancel": keep editing
    tab.cancel_edit()
    assert dialog.editing

    other_row = 1 - tab.table.currentRow()
    tab.table.selectRow(other_row)
    answers.append(False)  # opening another recording also asks
    tab.open_selected()
    assert dialog.editing and tab.shown_recording == recording

    answers.append(True)  # "Discard"
    tab.cancel_edit()
    assert not dialog.editing
    assert tab.record_service.get(recording.recording_id) == recording
    window.workers.wait_for_done(5000)


def test_importing_the_same_file_again_is_refused_as_a_duplicate(
    window, qtbot, make_cine_file, complete_experiment
):
    tab = window.import_tab
    path = make_cine_file()
    tab.add_files([path])
    _wait_until_ready(qtbot, tab, 1)
    tab.start_queue()
    qtbot.waitUntil(lambda: "imported as" in window.status_label.text(), timeout=5000)
    recording_id = tab.results_list.item(0).text().split("imported as ")[1].split()[0].rstrip(",.")

    tab.add_files([path])  # the same file again
    _wait_until_ready(qtbot, tab, 1)
    assert "Cannot be imported" in tab.queue_list.item(0).text()
    assert "already in the library" in window.status_label.text()
    assert recording_id in window.status_label.text(), "the message names the existing record"
    assert not tab.import_button.isEnabled() and not tab.import_selected_button.isEnabled()


def test_export_copies_the_recording_to_the_chosen_folder(window, qtbot, tmp_path, monkeypatch):
    destination = tmp_path / "usb-stick"
    monkeypatch.setattr(library_tab, "ask_export_folder", lambda parent: destination)
    done = []
    monkeypatch.setattr(library_tab, "show_done", lambda *args: done.append(args))
    tab, recording = _select_library_row(qtbot, window, RecordingStatus.STORED)
    tab.export_selected()
    qtbot.waitUntil(lambda: "Exported" in window.status_label.text(), timeout=5000)
    assert (destination / f"{recording.recording_id}__{recording.original_filename}").exists()
    assert (destination / f"{recording.recording_id}.json").exists()
    assert "Exported" in tab.details_dialog.message_label.text()
    assert len(done) == 1 and done[0][3] == destination, "a pop-up confirms where it went"
    assert tab.details_dialog.export_button.isVisibleTo(tab.details_dialog)


def test_export_failure_is_reported_not_hidden(window, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(library_tab, "ask_export_folder", lambda parent: tmp_path)
    monkeypatch.setattr(library_tab, "show_done", lambda *args: None)
    problems = []
    monkeypatch.setattr(library_tab, "show_problem", lambda *args: problems.append(args))
    tab, recording = _select_library_row(qtbot, window, RecordingStatus.STORED)
    tab.export_selected()
    qtbot.waitUntil(lambda: "Exported" in window.status_label.text(), timeout=5000)
    tab.export_selected()  # same folder again: the copy already exists, nothing is overwritten
    qtbot.waitUntil(lambda: "was not exported" in window.status_label.text(), timeout=5000)
    assert len(problems) == 1 and "another folder" in problems[0][2]
    assert tab.details_dialog.export_button.isVisibleTo(tab.details_dialog), "can try again"


def test_csv_name_suggestion_never_reuses_a_taken_name(tmp_path):
    first = unused_name(tmp_path, "scone-recordings", ".csv")
    assert first.name == "scone-recordings.csv"
    first.write_text("x")
    assert unused_name(tmp_path, "scone-recordings", ".csv").name == "scone-recordings-2.csv"


def test_success_pop_up_offers_show_in_folder(window, qtbot, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    box = library_tab.show_done(window, "Export finished", "Done.", tmp_path)
    assert box.isVisible()
    show = next(b for b in box.buttons() if b.text() == "Show in folder")
    show.click()
    assert opened and opened[0].toLocalFile() == str(tmp_path).replace("\\", "/")


def test_show_problem_does_not_block(window, qtbot):
    box = library_tab.show_problem(window, "Title", "Something went wrong.")
    assert box.isVisible() and box.text() == "Something went wrong."
    box.close()


def test_export_asks_and_does_nothing_if_cancelled(window, qtbot, monkeypatch):
    monkeypatch.setattr(library_tab, "ask_export_folder", lambda parent: None)
    tab, _recording = _select_library_row(qtbot, window, RecordingStatus.STORED)
    tab.export_selected()
    assert tab._export_worker is None


def test_export_list_as_csv(window, qtbot, tmp_path, monkeypatch):
    csv_path = tmp_path / "results.csv"
    monkeypatch.setattr(library_tab, "ask_csv_path", lambda parent, suggested: csv_path)
    problems = []
    monkeypatch.setattr(library_tab, "show_problem", lambda *args: problems.append(args))
    done = []
    monkeypatch.setattr(library_tab, "show_done", lambda *args: done.append(args))
    tab = window.library_tab
    tab.apply_search(SearchQuery(text="another_test"))
    _library_rows(qtbot, window, 1)
    tab.export_csv()
    qtbot.waitUntil(lambda: "Saved 1 recording" in window.status_label.text(), timeout=5000)
    lines = csv_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2, "a header plus the one recording that matched the search"
    assert len(done) == 1 and str(csv_path) in done[0][2]
    tab.export_csv()  # the file exists now: refused, never overwritten
    qtbot.waitUntil(lambda: "was not saved" in window.status_label.text(), timeout=5000)
    assert len(problems) == 1, "a refusal pops up a warning, not just the status bar"


def test_a_file_can_be_removed_from_the_list(window, qtbot, make_cine_file):
    tab = window.import_tab
    first, second = make_cine_file("a.cine"), make_cine_file("b.cine")
    tab.add_files([first, second])
    _wait_until_ready(qtbot, tab, 2)
    tab.queue_list.setCurrentRow(0)
    assert tab.remove_button.isEnabled()
    tab.remove_selected()
    assert list(tab.previews) == [second]
    assert tab.queue_list.count() == 1
    assert first.exists(), "the file on disk is never touched"
    assert "removed" in window.status_label.text()
    tab.add_files([first])  # and it can be added again
    _wait_until_ready(qtbot, tab, 2)


def test_removing_a_file_while_it_is_checked_is_safe(window, qtbot, make_cine_file):
    tab = window.import_tab
    tab.add_files([make_cine_file()])
    tab.queue_list.setCurrentRow(0)
    tab.remove_selected()  # its check is probably still running
    window.workers.wait_for_done(5000)
    qtbot.wait(50)
    assert tab.queue_list.count() == 0 and not tab.previews


def _drop(widget, paths):
    """Simulate dragging ``paths`` from File Explorer and dropping them on ``widget``."""
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    point = QPointF(10, 10)
    actions = Qt.DropAction.CopyAction
    buttons, modifiers = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    enter = QDragEnterEvent(point, actions, mime, buttons, modifiers)
    widget.dragEnterEvent(enter)
    accepted = enter.isAccepted()
    widget.dropEvent(QDropEvent(point, actions, mime, buttons, modifiers))
    return accepted


def test_dropping_files_adds_them(window, qtbot, make_cine_file):
    tab = window.import_tab
    files = [make_cine_file("a.cine"), make_cine_file("b.cine")]
    assert _drop(tab, files)
    _wait_until_ready(qtbot, tab, 2)
    assert list(tab.previews) == files


def test_dropping_a_folder_adds_the_cine_files_inside(window, qtbot, make_cine_file):
    tab = window.import_tab
    cine = make_cine_file("a.cine")
    make_cine_file("notes.txt")  # same folder, not a recording
    _drop(tab, [cine.parent])
    _wait_until_ready(qtbot, tab, 1)
    assert list(tab.previews) == [cine]


def test_details_can_be_copied_to_all_files(window, qtbot, make_cine_file, complete_experiment):
    tab = window.import_tab
    files = [make_cine_file(f"{n}.cine") for n in "abc"] + [make_cine_file("notes.txt")]
    tab.add_files(files)
    _wait_until_ready(qtbot, tab, 4)
    tab.queue_list.setCurrentRow(0)
    tab.form.set_experiment(complete_experiment)
    tab.form.changed.emit()
    assert tab.apply_all_button.isEnabled()
    tab.apply_details_to_all()
    assert "2 other file" in window.status_label.text()
    for path in files[1:3]:
        assert tab.experiments[path] == complete_experiment
    assert files[3] not in tab.experiments, "files that cannot be imported are left alone"
    tab.queue_list.setCurrentRow(2)
    assert tab.form.get_experiment() == complete_experiment


def test_library_columns_follow_the_field_list(window, qtbot):
    headings = [heading for heading, _ in COLUMNS]
    for spec in EXPERIMENT_FIELDS:
        if spec.kind != FieldKind.LONG_TEXT:
            assert any(h.startswith(spec.label) for h in headings), spec.name
    window.library_tab.apply_search(SearchQuery(text="30359.cine"))
    rows = _library_rows(qtbot, window, 2)
    complete = rows.index(next(r for r in rows if r.status == RecordingStatus.STORED))
    texts = [window.library_tab.table.item(complete, c).text() for c in range(len(COLUMNS))]
    assert "SonoVue" in texts and "2026-02-06" in texts


def test_view_in_library_after_import(window, qtbot, make_cine_file):
    tab = window.import_tab
    assert not tab.view_library_button.isVisibleTo(tab)
    tab.add_files([make_cine_file()])
    _wait_until_ready(qtbot, tab, 1)
    tab.start_queue()
    qtbot.waitUntil(lambda: tab.view_library_button.isVisibleTo(tab), timeout=5000)
    window.library_tab.search_box.setText("something that matches nothing")
    tab.go_to_library()
    assert window.tabs.currentWidget() is window.library_tab
    library = window.library_tab
    qtbot.waitUntil(lambda: library.selected_recording() is not None, timeout=5000)
    assert library.selected_recording().recording_id == tab.last_imported_ids[0]
    assert library.search_box.text() == "", "filters are cleared so the new file is visible"
    window.workers.wait_for_done(5000)


def test_filters_can_be_hidden(window, qtbot):
    tab = window.library_tab
    tab.filters_button.click()
    assert not tab.filters_box.isVisibleTo(tab)
    assert tab.filters_button.text() == "Show filters"
    tab.filters_button.click()
    assert tab.filters_box.isVisibleTo(tab)
    assert tab.filters_button.text() == "Hide filters"


def test_operator_and_sample_are_remembered_for_next_time(
    window, qtbot, make_cine_file, complete_experiment, tmp_path
):
    tab = window.import_tab
    tab.add_files([make_cine_file("a.cine")])
    _wait_until_ready(qtbot, tab, 1)
    tab.form.set_experiment(complete_experiment)
    tab.form.changed.emit()
    tab.start_queue()
    qtbot.waitUntil(lambda: "imported as" in window.status_label.text(), timeout=5000)

    # "Restart the app": a brand-new window starts with the remembered operator and sample.
    config = AppConfig(tmp_path / "lib2", tmp_path / "lib2" / "scone.db")
    backend = build_fake_backend(config)
    new = MainWindow(config, backend.import_service, backend.record_service, backend.label)
    qtbot.addWidget(new)
    new.import_tab.add_files([make_cine_file("b.cine")])
    _wait_until_ready(qtbot, new.import_tab, 1)
    details = new.import_tab.form.get_experiment()
    assert details.operator == complete_experiment.operator
    assert details.sample_type == complete_experiment.sample_type
    assert details.pressure_kpa is None, "numbers change per scan, so they are not remembered"
    assert ui_recent("operator") == [complete_experiment.operator]
    window.workers.wait_for_done(5000)


def test_status_messages_start_with_an_icon(window, qtbot, make_cine_file):
    window.import_tab.add_files([make_cine_file("notes.txt")])
    qtbot.waitUntil(lambda: "not supported" in window.status_label.text(), timeout=5000)
    assert window.status_label.text().startswith("✗")


def test_main_actions_are_highlighted(window):
    assert window.import_tab.import_button.styleSheet() == PRIMARY_BUTTON_STYLE


def test_empty_lists_show_a_hint(window):
    assert "Drag .cine files" in window.import_tab.queue_list.hint
    assert window.import_tab.queue_list.count() == 0
    assert "Clear filters" in window.library_tab.table.hint


def test_import_runs_in_background_worker(window, qtbot, make_cine_file):
    window.import_tab.add_files([make_cine_file()])
    assert window.workers.active_count >= 1, "work must run through window.workers"
    window.workers.wait_for_done(5000)
