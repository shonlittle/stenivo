"""Storage-level errors mapped to HTTP responses by the API layer."""

from __future__ import annotations


class StorageError(Exception):
    """Base class."""


class NotFoundError(StorageError):
    pass


class ConflictError(StorageError):
    """The request is valid but conflicts with the meeting's current state."""


class InvalidReferenceError(StorageError):
    """The request names something that does not exist (e.g. a template)."""
