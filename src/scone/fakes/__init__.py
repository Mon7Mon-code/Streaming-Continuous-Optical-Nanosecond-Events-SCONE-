"""In-memory fakes of every feature interface, for tests and UI development.

Use them to work on your feature before the others exist:

* tests: ``from scone.fakes import FakeCatalogue`` (see ``tests/conftest.py``);
* the real UI with fake back ends: ``python -m scone --fake-backend``.

Each fake belongs to the owner of the feature it imitates (fake_importer.py -> F1, ...).
Keep a fake's behaviour in step with the real class's docstring, so tests written against
the fake still pass against the real thing. Fakes never touch real .cine files' contents and
never write to disk (except FakeExporter, which writes into the folder you give it).
"""

from scone.fakes.fake_catalogue import FakeCatalogue
from scone.fakes.fake_importer import FakeValidator, SequentialIdFactory
from scone.fakes.fake_metadata import SAMPLE_CAMERA_30359, FakeMetadataExtractor
from scone.fakes.fake_storage import FakeExporter, FakeLibraryStorage

__all__ = [
    "SAMPLE_CAMERA_30359",
    "FakeCatalogue",
    "FakeExporter",
    "FakeLibraryStorage",
    "FakeMetadataExtractor",
    "FakeValidator",
    "SequentialIdFactory",
]
