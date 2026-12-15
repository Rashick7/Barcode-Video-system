"""Application exceptions. Every AppError carries a message safe to show to operators."""
from __future__ import annotations

import errno
from typing import Optional


class AppError(Exception):
    def __init__(self, user_message: str, *, detail: Optional[str] = None):
        super().__init__(user_message)
        self.user_message = user_message
        self.detail = detail


class ValidationError(AppError):
    """User input is not acceptable (bad serial, name, file...)."""


class DuplicateSerialError(AppError):
    def __init__(self, serial: str, existing=None):
        super().__init__(f"S.No {serial} is already registered.")
        self.serial = serial
        self.existing = existing


class RecordNotFoundError(AppError):
    pass


class VideoFileError(AppError):
    """The video file is missing, unreadable, corrupt or not a supported format."""


class StorageError(AppError):
    """Folder/permission/disk-space problems."""


class DatabaseError(AppError):
    pass


class OperationCancelled(AppError):
    def __init__(self):
        super().__init__("The operation was cancelled.")


def storage_error_from_oserror(exc: OSError, action: str) -> StorageError:
    if isinstance(exc, PermissionError):
        msg = (f"Permission denied while trying to {action}. Check that the folder is not "
               "read-only and that the file is not open in another program.")
    elif isinstance(exc, FileNotFoundError):
        msg = f"A required file or folder was not found while trying to {action}."
    elif exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
        msg = f"There is not enough free disk space to {action}."
    else:
        msg = f"A file operation failed while trying to {action}: {exc.strerror or exc}"
    return StorageError(msg, detail=repr(exc))
