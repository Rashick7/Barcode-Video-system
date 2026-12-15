"""Video file + database operations, kept synchronised.

Every mutating operation is written so that a failure part-way leaves both the
folder and the database exactly as they were (copy to a temp file, then atomic
rename; database changes last; roll back file changes if the database fails).
"""
from __future__ import annotations

import logging
import os
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from .database import Database, VideoRecord
from .errors import (AppError, DuplicateSerialError, OperationCancelled, RecordNotFoundError,
                     StorageError, VideoFileError, storage_error_from_oserror)
from .validation import format_size, validate_serial, validate_video_file, validate_video_name

log = logging.getLogger(__name__)

CHUNK = 4 * 1024 * 1024
FREE_SPACE_MARGIN = 20 * 1024 * 1024

ProgressFn = Callable[[int, int], None]
CancelFn = Callable[[], bool]


def _silent_unlink(path: Optional[Path]) -> None:
    if path is None:
        return
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        log.warning("Could not remove %s", path, exc_info=True)


def _silent_rmdir(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        pass


def copy_file(src: Path, dst: Path, progress: Optional[ProgressFn] = None,
              cancelled: Optional[CancelFn] = None) -> None:
    """Chunked copy with progress/cancel; verifies the written size."""
    total = src.stat().st_size
    done = 0
    try:
        with open(src, "rb") as fin, open(dst, "wb") as fout:
            while True:
                if cancelled and cancelled():
                    raise OperationCancelled()
                chunk = fin.read(CHUNK)
                if not chunk:
                    break
                fout.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
            fout.flush()
            os.fsync(fout.fileno())
    except OSError as exc:
        raise storage_error_from_oserror(exc, "copy the video file") from exc
    if dst.stat().st_size != total:
        raise StorageError("The video was not copied completely. Please try again.")


def ensure_free_space(target_dir: Path, needed: int) -> None:
    probe = target_dir
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError as exc:
        raise storage_error_from_oserror(exc, "check free disk space") from exc
    if free < needed + FREE_SPACE_MARGIN:
        raise StorageError(
            f"There is not enough free disk space. About {format_size(needed + FREE_SPACE_MARGIN)} "
            f"is needed but only {format_size(free)} is available."
        )


def resolve_record_path(library_dir: Path, relative_path: str) -> Path:
    """library_dir / relative_path, refusing anything that escapes the library."""
    root = Path(library_dir).resolve()
    candidate = (root / relative_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise StorageError("A video record points outside the video library and was ignored.",
                           detail=relative_path) from exc
    return candidate


@dataclass
class DeleteResult:
    file_removed: bool = False
    folder_removed: bool = False
    leftover_files: List[str] = field(default_factory=list)


class VideoManager:
    def __init__(self, db: Database, library_dir_provider: Callable[[], Path]):
        self.db = db
        self._library_dir = library_dir_provider

    # -- paths ------------------------------------------------------------
    @property
    def library_dir(self) -> Path:
        return Path(self._library_dir())

    def path_for(self, record: VideoRecord) -> Path:
        return resolve_record_path(self.library_dir, record.video_path)

    def _ensure_library(self) -> Path:
        lib = self.library_dir
        try:
            lib.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise storage_error_from_oserror(exc, f"create the video library folder ({lib})") from exc
        if not os.access(lib, os.W_OK):
            raise StorageError(f"The video library folder is read-only: {lib}")
        return lib

    def _require(self, serial: str) -> VideoRecord:
        record = self.db.get_by_serial(validate_serial(serial))
        if record is None:
            raise RecordNotFoundError(f"S.No {serial} is not registered.")
        return record

    @staticmethod
    def _relative(folder_name: str, filename: str) -> str:
        return f"{folder_name}/{filename}"

    # -- add ----------------------------------------------------------------
    def add_video(self, serial, name, source, progress: Optional[ProgressFn] = None,
                  cancelled: Optional[CancelFn] = None) -> VideoRecord:
        serial = validate_serial(serial)
        name = validate_video_name(name)
        src, ext = validate_video_file(source)
        existing = self.db.get_by_serial(serial)
        if existing is not None:
            raise DuplicateSerialError(serial, existing)

        lib = self._ensure_library()
        size = src.stat().st_size
        ensure_free_space(lib, size)
        folder = resolve_record_path(lib, serial)
        filename = f"{name}{ext}"
        final = folder / filename
        created_folder = placed = False
        temp: Optional[Path] = None

        def cleanup() -> None:
            _silent_unlink(temp)
            if placed:
                _silent_unlink(final)
            if created_folder:
                _silent_rmdir(folder)

        try:
            if not folder.exists():
                folder.mkdir()
                created_folder = True
            if final.exists():
                raise StorageError(f"A file named '{filename}' already exists in the folder for S.No {serial}.")
            temp = folder / f".{uuid.uuid4().hex}.part"
            copy_file(src, temp, progress, cancelled)
            os.replace(temp, final)
            temp, placed = None, True
            record = self.db.insert(
                serial_number=serial, video_name=name, video_filename=filename,
                video_path=self._relative(folder.name, filename), file_size=size, file_format=ext[1:].upper(),
            )
        except OSError as exc:
            cleanup()
            raise storage_error_from_oserror(exc, "save the video") from exc
        except BaseException:
            cleanup()
            raise
        log.info("Added video S.No=%s name=%r file=%s (%d bytes)", serial, name, final, size)
        return record

    # -- replace (also used for confirmed overwrite of a duplicate S.No) -----
    def replace_video(self, serial, source, new_name: Optional[str] = None,
                      progress: Optional[ProgressFn] = None, cancelled: Optional[CancelFn] = None) -> VideoRecord:
        record = self._require(serial)
        name = validate_video_name(new_name) if new_name is not None else record.video_name
        src, ext = validate_video_file(source)
        lib = self._ensure_library()
        size = src.stat().st_size
        ensure_free_space(lib, size)

        old_path = self.path_for(record)
        folder = old_path.parent
        filename = f"{name}{ext}"
        final = folder / filename
        same_target = final == old_path
        if final.exists() and not same_target:
            raise StorageError(f"A file named '{filename}' already exists in this S.No folder.")

        temp: Optional[Path] = None
        backup: Optional[Path] = None
        placed = False
        created_folder = False

        def rollback() -> None:
            _silent_unlink(temp)
            if placed:
                _silent_unlink(final)
            if backup is not None:
                try:
                    os.replace(backup, old_path)
                except OSError:
                    log.error("Could not restore previous video %s", old_path, exc_info=True)
            if created_folder:
                _silent_rmdir(folder)

        try:
            if not folder.exists():
                folder.mkdir(parents=True)
                created_folder = True
            temp = folder / f".{uuid.uuid4().hex}.part"
            copy_file(src, temp, progress, cancelled)
            if old_path.exists():
                backup = folder / f".{uuid.uuid4().hex}.bak"
                os.replace(old_path, backup)
            os.replace(temp, final)
            temp, placed = None, True
            updated = self.db.update(
                record.serial_number, video_name=name, video_filename=filename,
                video_path=self._relative(folder.name, filename), file_size=size, file_format=ext[1:].upper(),
            )
        except OSError as exc:
            rollback()
            raise storage_error_from_oserror(exc, "replace the video") from exc
        except BaseException:
            rollback()
            raise
        _silent_unlink(backup)
        log.info("Replaced video S.No=%s -> %s", record.serial_number, final)
        return updated

    # -- rename ---------------------------------------------------------------
    def rename_video(self, serial, new_name) -> VideoRecord:
        name = validate_video_name(new_name)
        record = self._require(serial)
        old = self.path_for(record)
        if not old.is_file():
            raise VideoFileError("VIDEO FILE MISSING - use 'Replace video' to attach a new file to this record.")
        new_filename = f"{name}{old.suffix}"
        new = old.with_name(new_filename)
        if new_filename == record.video_filename:
            return self.db.update(record.serial_number, video_name=name)
        if new.exists() and new_filename.lower() != old.name.lower():
            raise StorageError(f"A file named '{new_filename}' already exists in this S.No folder.")
        try:
            os.replace(old, new)
        except OSError as exc:
            raise storage_error_from_oserror(exc, "rename the video file") from exc
        try:
            updated = self.db.update(
                record.serial_number, video_name=name, video_filename=new_filename,
                video_path=self._relative(old.parent.name, new_filename),
            )
        except BaseException:
            try:
                os.replace(new, old)
            except OSError:
                log.error("Could not undo rename of %s", old, exc_info=True)
            raise
        log.info("Renamed S.No=%s to %r", record.serial_number, name)
        return updated

    # -- delete ---------------------------------------------------------------
    def delete_video(self, serial) -> DeleteResult:
        record = self._require(serial)
        path = self.path_for(record)
        folder = path.parent
        lib = self.library_dir.resolve()
        result = DeleteResult()
        trash: Optional[Path] = None
        try:
            if path.is_file():
                trash = folder / f".{uuid.uuid4().hex}.deleted"
                os.replace(path, trash)
            self.db.delete(record.serial_number)
        except OSError as exc:
            if trash is not None:
                try:
                    os.replace(trash, path)
                except OSError:
                    pass
            raise storage_error_from_oserror(exc, "delete the video") from exc
        except BaseException:
            if trash is not None:
                try:
                    os.replace(trash, path)
                except OSError:
                    log.error("Could not restore %s after failed delete", path, exc_info=True)
            raise
        if trash is not None:
            _silent_unlink(trash)
            result.file_removed = True
        # Only ever remove the S.No folder itself, and only if it is now empty.
        if folder.parent == lib and folder.is_dir():
            try:
                folder.rmdir()
                result.folder_removed = True
            except OSError:
                result.leftover_files = sorted(p.name for p in folder.iterdir())
        log.info("Deleted record S.No=%s (file_removed=%s folder_removed=%s leftover=%s)",
                 record.serial_number, result.file_removed, result.folder_removed, result.leftover_files)
        return result

    # -- integrity / migration -------------------------------------------------
    def find_missing(self) -> List[VideoRecord]:
        missing = []
        for rec in self.db.list_all():
            try:
                if not self.path_for(rec).is_file():
                    missing.append(rec)
            except AppError:
                missing.append(rec)
        return missing

    def migrate_library(self, new_dir, progress: Optional[Callable[[int, int], None]] = None,
                        cancelled: Optional[CancelFn] = None) -> int:
        """Copy every registered video into ``new_dir`` (old files are left untouched)."""
        new_dir = Path(new_dir)
        old_dir = self.library_dir
        if new_dir.resolve() == old_dir.resolve():
            return 0
        records = self.db.list_all()
        sources = []
        for rec in records:
            try:
                src = resolve_record_path(old_dir, rec.video_path)
            except AppError:
                continue
            if src.is_file():
                sources.append((rec, src))
        try:
            new_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise storage_error_from_oserror(exc, f"create the folder {new_dir}") from exc
        ensure_free_space(new_dir, sum(s.stat().st_size for _, s in sources))
        copied = 0
        for index, (rec, src) in enumerate(sources, 1):
            if cancelled and cancelled():
                raise OperationCancelled()
            dst = resolve_record_path(new_dir, rec.video_path)
            if not (dst.exists() and dst.stat().st_size == src.stat().st_size):
                try:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise storage_error_from_oserror(exc, "create a video folder") from exc
                temp = dst.parent / f".{uuid.uuid4().hex}.part"
                try:
                    copy_file(src, temp, None, cancelled)
                    os.replace(temp, dst)
                except OSError as exc:
                    raise storage_error_from_oserror(exc, "copy a video") from exc
                finally:
                    _silent_unlink(temp)
                copied += 1
            if progress:
                progress(index, len(sources))
        log.info("Migrated %d video(s) from %s to %s", copied, old_dir, new_dir)
        return copied
