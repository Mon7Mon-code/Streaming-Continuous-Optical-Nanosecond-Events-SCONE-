"""Contract tests for the SconeError hierarchy."""

from __future__ import annotations

import pytest

from scone import errors
from scone.errors import DuplicateRecordingError, InsufficientSpaceError, SconeError, StorageError

ALL_ERROR_CLASSES = [
    obj for obj in vars(errors).values() if isinstance(obj, type) and issubclass(obj, SconeError)
]


@pytest.mark.parametrize("error_class", ALL_ERROR_CLASSES, ids=lambda c: c.__name__)
def test_every_error_has_a_plain_language_default_message(error_class):
    error = error_class()
    assert error.user_message.strip().endswith(".")
    assert str(error) == error.user_message
    assert error.detail is None


def test_custom_message_and_detail_are_kept():
    error = StorageError("Disk unplugged.", detail="OSError 5")
    assert error.user_message == "Disk unplugged."
    assert error.detail == "OSError 5"


def test_duplicate_error_names_the_existing_recording():
    error = DuplicateRecordingError("SCN-20261201-143205-7f3a")
    assert error.existing_id == "SCN-20261201-143205-7f3a"
    assert "SCN-20261201-143205-7f3a" in error.user_message


def test_space_error_is_a_storage_error():
    assert issubclass(InsufficientSpaceError, StorageError)
