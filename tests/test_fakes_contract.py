"""Guard against interface drift: the real classes and the fakes must match the Protocols.

If one of these tests fails after you change a method signature, you have changed a shared
interface -- that needs team review (see CONTRIBUTING.md).
"""

from __future__ import annotations

import inspect
import math
from pathlib import Path

import pytest

from scone.catalogue.repository import CatalogueRepository
from scone.fakes import (
    FakeCatalogue,
    FakeExporter,
    FakeLibraryStorage,
    FakeMetadataExtractor,
    FakeValidator,
    SequentialIdFactory,
)
from scone.importer.validator import CineValidator
from scone.interfaces import Catalogue, Exporter, LibraryStorage, MetadataExtractor, Validator
from scone.metadata.extractor import CineMetadataExtractor
from scone.storage.export import Exporter as RealExporter
from scone.storage.library import LibraryStore

ROOT = Path("library")

CASES = [
    (Validator, CineValidator(), FakeValidator()),
    (MetadataExtractor, CineMetadataExtractor(), FakeMetadataExtractor()),
    (LibraryStorage, LibraryStore(ROOT), FakeLibraryStorage(ROOT)),
    (Exporter, RealExporter(LibraryStore(ROOT)), FakeExporter(FakeLibraryStorage(ROOT))),
    (Catalogue, CatalogueRepository(ROOT / "scone.db"), FakeCatalogue()),
]


def _protocol_methods(protocol: type) -> list[str]:
    return [
        name
        for name, value in vars(protocol).items()
        if callable(value) and not name.startswith("_")
    ]


def _parameter_names(function) -> list[str]:
    return [p for p in inspect.signature(function).parameters if p != "self"]


@pytest.mark.parametrize("protocol, real, fake", CASES, ids=lambda x: getattr(x, "__name__", ""))
def test_real_and_fake_satisfy_protocol(protocol, real, fake):
    assert isinstance(real, protocol)
    assert isinstance(fake, protocol)


@pytest.mark.parametrize("protocol, real, fake", CASES, ids=lambda x: getattr(x, "__name__", ""))
def test_parameter_names_match_protocol(protocol, real, fake):
    for method_name in _protocol_methods(protocol):
        expected = _parameter_names(getattr(protocol, method_name))
        assert _parameter_names(getattr(type(real), method_name)) == expected, method_name
        assert _parameter_names(getattr(type(fake), method_name)) == expected, method_name


def test_id_factories_take_one_datetime():
    from scone.importer.ids import new_recording_id

    assert _parameter_names(new_recording_id) == ["now_utc"]
    assert _parameter_names(SequentialIdFactory.__call__) == ["now_utc"]


@pytest.mark.parametrize("bound", ["minimum", "maximum"])
def test_both_catalogues_reject_a_nan_range_bound(tmp_path, make_recording, bound):
    from scone.fakes import FakeCatalogue
    from scone.models import NumericRange, SearchQuery

    real = CatalogueRepository(tmp_path / "scone.db")
    real.initialise()
    query = SearchQuery(ranges=(NumericRange("pressure_kpa", **{bound: math.nan}),))
    try:
        for catalogue in (real, FakeCatalogue()):
            catalogue.add(make_recording())
            with pytest.raises(ValueError, match="NaN"):
                catalogue.search(query)
    finally:
        real.close()
