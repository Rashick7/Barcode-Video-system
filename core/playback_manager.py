"""Turns a scanned serial number into something the player can play. GUI independent."""
from __future__ import annotations

import enum
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .database import Database
from .errors import AppError
from .video_manager import resolve_record_path

log = logging.getLogger(__name__)

MSG_NOT_FOUND = "VIDEO NOT FOUND"
MSG_FILE_MISSING = "VIDEO FILE MISSING"


class PlaybackStatus(enum.Enum):
    READY = "ready"
    NOT_FOUND = "not_found"
    FILE_MISSING = "file_missing"
    ERROR = "error"


@dataclass(frozen=True)
class PlaybackRequest:
    status: PlaybackStatus
    serial: str
    video_name: str = ""
    video_path: Optional[Path] = None
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.status is PlaybackStatus.READY


@dataclass
class RuntimeState:
    """Everything here is in-memory only, so it is reset on every application start."""
    last_serial: Optional[str] = None
    last_status: Optional[PlaybackStatus] = None
    last_message: str = ""
    current_video: Optional[Path] = None
    notification: str = ""
    session_status: str = "ready"

    def reset(self) -> None:
        self.last_serial = None
        self.last_status = None
        self.last_message = ""
        self.current_video = None
        self.notification = ""
        self.session_status = "ready"


class PlaybackManager:
    def __init__(self, db: Database, library_dir_provider: Callable[[], Path]):
        self.db = db
        self._library_dir = library_dir_provider
        self.runtime = RuntimeState()

    def reset_runtime(self) -> None:
        self.runtime.reset()

    def finish(self) -> None:
        self.runtime.current_video = None
        self.runtime.session_status = "ready"

    def request(self, serial: str) -> PlaybackRequest:
        result = self._lookup(serial)
        rt = self.runtime
        rt.last_serial, rt.last_status, rt.last_message = result.serial, result.status, result.message
        if result.ok:
            rt.current_video, rt.session_status = result.video_path, "playing"
        else:
            rt.current_video, rt.session_status = None, "error"
        log.info("Playback request S.No=%s -> %s %s", serial, result.status.value, result.video_path or "")
        return result

    def _lookup(self, serial: str) -> PlaybackRequest:
        try:
            record = self.db.get_by_serial(serial)
        except AppError as exc:
            return PlaybackRequest(PlaybackStatus.ERROR, serial, message="DATABASE ERROR - see log file")
        if record is None:
            return PlaybackRequest(PlaybackStatus.NOT_FOUND, serial, message=MSG_NOT_FOUND)
        try:
            path = resolve_record_path(self._library_dir(), record.video_path)
        except AppError:
            return PlaybackRequest(PlaybackStatus.ERROR, record.serial_number, record.video_name,
                                   message="INVALID VIDEO PATH - see log file")
        if not path.is_file():
            return PlaybackRequest(PlaybackStatus.FILE_MISSING, record.serial_number, record.video_name,
                                   message=MSG_FILE_MISSING)
        try:
            with open(path, "rb") as fh:
                fh.read(1)
        except OSError:
            return PlaybackRequest(PlaybackStatus.ERROR, record.serial_number, record.video_name,
                                   message="CANNOT READ VIDEO FILE (permission problem)")
        return PlaybackRequest(PlaybackStatus.READY, record.serial_number, record.video_name, path)
