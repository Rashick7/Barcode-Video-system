"""Wires the shared (desktop + Android) business-logic objects together."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from config import AppPaths, SettingsStore, resolve_paths
from .database import Database
from .playback_manager import PlaybackManager
from .scanner_manager import ScannerConfig, ScannerManager
from .video_manager import VideoManager


@dataclass
class AppContext:
    paths: AppPaths
    store: SettingsStore
    db: Database
    videos: VideoManager
    playback: PlaybackManager
    scanner: ScannerManager

    @classmethod
    def create(cls, paths: Optional[AppPaths] = None) -> "AppContext":
        paths = paths or resolve_paths()
        store = SettingsStore(paths)
        store.load()
        db = Database(paths.db_file)
        db.initialize()
        videos = VideoManager(db, store.library_dir)
        playback = PlaybackManager(db, store.library_dir)
        playback.reset_runtime()          # runtime state never survives a restart
        scanner = ScannerManager(ScannerConfig.from_settings(store.values))
        return cls(paths, store, db, videos, playback, scanner)

    @property
    def settings(self):
        return self.store.values

    @property
    def library_dir(self) -> Path:
        return self.store.library_dir()

    def apply_settings(self) -> None:
        self.scanner.update_config(ScannerConfig.from_settings(self.store.values))
