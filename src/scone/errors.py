"""SCONE exception hierarchy. Every error carries a plain-language message for the user.

FROZEN after the skeleton commit.

Rules for everyone:

* Raise a :class:`SconeError` subclass for any problem the user could cause or fix
  (bad file, full disk, duplicate, ...). Put the sentence the user should read in
  ``user_message`` and technical information (paths, exception text) in ``detail``.
* Never show a raw Python traceback to the user. The services and UI catch ``SconeError``
  and display ``user_message``; anything else is treated as a bug and logged.
"""

from __future__ import annotations


class SconeError(Exception):
    """Base class for all expected SCONE errors.

    Args:
        user_message: A complete sentence a researcher can understand, e.g.
            "The library drive is full: 12.0 GB needed, 3.1 GB free." If omitted, the class's
            ``default_message`` is used.
        detail: Optional technical detail for logs.
    """

    default_message = "Something went wrong."

    def __init__(self, user_message: str | None = None, detail: str | None = None) -> None:
        self.user_message = user_message or self.default_message
        self.detail = detail
        super().__init__(self.user_message)


class ConfigError(SconeError):
    default_message = "The SCONE settings file could not be read."


class UnsupportedFormatError(SconeError):
    default_message = "This file type is not supported. SCONE can import Phantom .cine files only."


class UnreadableFileError(SconeError):
    default_message = (
        "The file could not be opened. It may be corrupt or in use by another program."
    )


class IncompleteRecordingError(SconeError):
    default_message = (
        "The recording is incomplete: the file is smaller than its header says. "
        "It may not have finished downloading."
    )


class DuplicateRecordingError(SconeError):
    """The same file (same SHA-256) is already in the library.

    Args:
        existing_id: ID of the recording that is already stored.
    """

    default_message = "This recording is already in the library."

    def __init__(
        self,
        existing_id: str | None = None,
        user_message: str | None = None,
        detail: str | None = None,
    ) -> None:
        self.existing_id = existing_id
        if user_message is None and existing_id is not None:
            user_message = f"This recording is already in the library as {existing_id}."
        super().__init__(user_message, detail)


class MetadataExtractionError(SconeError):
    default_message = "The camera settings could not be read from this file."


class StorageError(SconeError):
    default_message = "The recording could not be saved to the library."


class InsufficientSpaceError(StorageError):
    default_message = "There is not enough free space in the library to store this recording."


class IntegrityError(StorageError):
    default_message = (
        "The copy in the library does not match the original (checksum mismatch). "
        "The copy was discarded; the original is unchanged."
    )


class ExportError(SconeError):
    default_message = "The recording could not be exported."


class CatalogueError(SconeError):
    default_message = "The recording database could not be updated."


class RecordNotFoundError(CatalogueError):
    default_message = "That recording could not be found in the library."


class InvalidDetailsError(SconeError):
    default_message = (
        "Some experiment details are not valid. Please correct the highlighted fields."
    )


class OperationCancelledError(SconeError):
    default_message = "The operation was cancelled. Nothing was saved."
