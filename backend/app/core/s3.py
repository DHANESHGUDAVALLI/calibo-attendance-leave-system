"""Backwards-compatible import path.

The storage abstraction now lives in :mod:`app.core.storage`; this module keeps the
old ``app.core.s3`` names importable so existing code and tests keep working.
"""

from app.core.storage import (  # noqa: F401
    ALLOWED_EXTENSIONS,
    ALLOWED_MIME_TYPES,
    MAX_FILE_SIZE_BYTES,
    S3StorageService,
    StorageError,
    StorageService,
    validate_upload_file,
)

__all__ = [
    "ALLOWED_EXTENSIONS",
    "ALLOWED_MIME_TYPES",
    "MAX_FILE_SIZE_BYTES",
    "S3StorageService",
    "StorageError",
    "StorageService",
    "validate_upload_file",
]
