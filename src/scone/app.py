"""Application entry point: ``python -m scone`` or the ``scone`` command.

Options:
    --fake-backend       Use the in-memory fakes instead of F1-F4 (for UI development/demo).
    --library-root PATH  Use this library folder for this run (overrides the config file).
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path

from scone.config import DATABASE_FILENAME, AppConfig, load_config
from scone.errors import SconeError
from scone.models import ExperimentMetadata, Recording, RecordingStatus
from scone.services import ImportService, RecordService

logger = logging.getLogger("scone")


@dataclass
class Backend:
    """The services the UI uses, plus a label and any start-up problem to show the user."""

    import_service: ImportService
    record_service: RecordService
    label: str
    startup_message: str | None = None


def build_real_backend(config: AppConfig) -> Backend:
    """Wire the real F1-F4 implementations. Features that are not implemented yet are
    reported in the status bar instead of crashing the app."""
    from scone.catalogue.repository import CatalogueRepository
    from scone.importer.ids import new_recording_id
    from scone.importer.validator import CineValidator
    from scone.metadata.extractor import CineMetadataExtractor
    from scone.storage.export import Exporter
    from scone.storage.library import LibraryStore

    store = LibraryStore(config.library_root)
    catalogue = CatalogueRepository(config.db_path)
    startup_message = None
    try:
        catalogue.initialise()
    except NotImplementedError:
        startup_message = "The catalogue (F3) is not implemented yet: import and search are off."
    except SconeError as error:
        startup_message = error.user_message

    return Backend(
        import_service=ImportService(
            validator=CineValidator(),
            extractor=CineMetadataExtractor(),
            storage=store,
            catalogue=catalogue,
            id_factory=new_recording_id,
        ),
        record_service=RecordService(catalogue, store, Exporter(store)),
        label="",
        startup_message=startup_message,
    )


def build_fake_backend(config: AppConfig) -> Backend:
    """Wire the in-memory fakes, with two example recordings so the Library tab has data."""
    from scone.fakes import (
        SAMPLE_CAMERA_30359,
        FakeCatalogue,
        FakeExporter,
        FakeLibraryStorage,
        FakeMetadataExtractor,
        FakeValidator,
        SequentialIdFactory,
    )

    storage = FakeLibraryStorage(config.library_root)
    catalogue = FakeCatalogue()
    imported = datetime(2026, 12, 1, 14, 32, 5, tzinfo=UTC)
    examples = [
        Recording(
            recording_id="SCN-20261201-143205-0a01",
            original_filename="30359.cine",
            source_path="C:/fake/30359.cine",
            library_path="2026/2026-12-01/SCN-20261201-143205-0a01__30359.cine",
            file_size_bytes=83_773_468,
            sha256="0" * 64,
            imported_at_utc=imported,
            updated_at_utc=imported,
            status=RecordingStatus.STORED,
            camera=SAMPLE_CAMERA_30359,
            experiment=ExperimentMetadata(
                experiment_date=date(2026, 2, 6),
                operator="Example Operator",
                sample_type="SonoVue",
                pressure_kpa=300.0,
                frequency_mhz=1.0,
                pulse_length_cycles=10.0,
                tags=("good run",),
            ),
        ),
        Recording(
            recording_id="SCN-20261201-143911-0a02",
            original_filename="another_test30359.cine",
            source_path="C:/fake/another_test30359.cine",
            library_path="2026/2026-12-01/SCN-20261201-143911-0a02__another_test30359.cine",
            file_size_bytes=33_312_228,
            sha256="1" * 64,
            imported_at_utc=imported.replace(minute=39, second=11),
            updated_at_utc=imported.replace(minute=39, second=11),
            status=RecordingStatus.DETAILS_INCOMPLETE,
            camera=replace(
                SAMPLE_CAMERA_30359,
                exposure_us=0.2,
                width_px=256,
                height_px=256,
                frames_saved=254,
            ),
            experiment=ExperimentMetadata(operator="Example Operator"),
        ),
    ]
    for recording in examples:
        catalogue.add(recording)

    return Backend(
        import_service=ImportService(
            validator=FakeValidator(),
            extractor=FakeMetadataExtractor(),
            storage=storage,
            catalogue=catalogue,
            id_factory=SequentialIdFactory(),
        ),
        record_service=RecordService(catalogue, storage, FakeExporter(storage)),
        label="fake back end: nothing is saved",
    )


def missing_library_folders(config: AppConfig) -> list[Path]:
    """The library folder and the database's folder (if elsewhere) that do not exist yet."""
    folders = dict.fromkeys([config.library_root, config.db_path.parent])
    return [folder for folder in folders if not folder.is_dir()]


def create_library_folders(folders: list[Path]) -> str | None:
    """Create ``folders``. Returns a plain-language error message, or None on success."""
    for folder in folders:
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            return (
                f"SCONE could not create the folder {folder} ({error.strerror or error}). "
                "Check the library location in the SCONE settings, or create the folder "
                "yourself, then start SCONE again."
            )
    return None


def offer_to_create_library(config: AppConfig) -> None:
    """On a fresh install the library folder does not exist yet: ask before creating it.

    Nothing is created unless the user answers Yes (starting SCONE must not create files on
    its own). On No, start as before: the status bar explains the folder is missing.
    """
    from PySide6.QtWidgets import QMessageBox

    missing = missing_library_folders(config)
    if not missing:
        return
    listed = "\n".join(str(folder) for folder in missing)
    answer = QMessageBox.question(
        None,
        "SCONE",
        f"The SCONE library folder does not exist yet:\n{listed}\n\nCreate it now?",
    )
    if answer != QMessageBox.StandardButton.Yes:
        return
    error = create_library_folders(missing)
    if error:
        QMessageBox.critical(None, "SCONE", error)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="scone", description="SCONE recording manager")
    parser.add_argument(
        "--fake-backend",
        action="store_true",
        help="use in-memory fakes instead of the real features (nothing is saved)",
    )
    parser.add_argument("--library-root", type=Path, help="library folder for this run")
    return parser.parse_args(argv)


def resolve_config(args: argparse.Namespace) -> AppConfig:
    config = load_config()
    if args.library_root is not None:
        root = args.library_root.expanduser()
        config = AppConfig(library_root=root, db_path=root / DATABASE_FILENAME)
    return config


def main(argv: list[str] | None = None) -> int:
    """Start the desktop app. Returns the process exit code."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    args = parse_args(argv)

    from PySide6.QtWidgets import QApplication, QMessageBox

    from scone.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv)

    try:
        config = resolve_config(args)
    except SconeError as error:
        QMessageBox.critical(None, "SCONE", error.user_message)
        return 1

    if not args.fake_backend:
        offer_to_create_library(config)
    backend = build_fake_backend(config) if args.fake_backend else build_real_backend(config)
    window = MainWindow(
        config, backend.import_service, backend.record_service, backend_label=backend.label
    )
    if backend.startup_message:
        window.show_status(backend.startup_message, ok=False)
    window.show()
    return app.exec()
