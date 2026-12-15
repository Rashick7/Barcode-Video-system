"""Application configuration: paths, persistent settings, admin PIN and logging.

This module is UI-independent and is shared by the desktop and Android builds.
Location of runtime data can be overridden with the ``BVS_HOME`` environment
variable (the Android entry point uses this to point at app-private storage).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import tempfile
from dataclasses import asdict, dataclass, fields, replace
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Optional

APP_NAME = "Barcode Video System"
APP_DIR_NAME = "BarcodeVideoSystem"
VIDEO_EXTENSIONS = (".mp4", ".avi", ".mov", ".mkv")
SCANNER_MODES = ("wedge_enter", "wedge_timeout")
THEMES = ("dark", "light")

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
def is_android() -> bool:
    return "ANDROID_ARGUMENT" in os.environ or "ANDROID_STORAGE" in os.environ


def app_root() -> Path:
    """Folder that contains the program (EXE folder when frozen)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_path(*parts: str) -> Path:
    """Read-only bundled resources (works from source and from PyInstaller)."""
    base = Path(getattr(sys, "_MEIPASS", app_root()))
    return base.joinpath(*parts)


def _user_data_fallback() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
    return base / APP_DIR_NAME


def _is_writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path, prefix=".bvs_write_test_"):
            pass
        return True
    except OSError:
        return False


@dataclass(frozen=True)
class AppPaths:
    root: Path

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def db_file(self) -> Path:
        return self.data_dir / "database.db"

    @property
    def settings_file(self) -> Path:
        return self.data_dir / "settings.json"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def default_library_dir(self) -> Path:
        return self.root / "Video_Library"

    def ensure(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)


def resolve_paths(root: Optional[Path] = None) -> AppPaths:
    """Pick a writable application root.

    Order: explicit argument, ``BVS_HOME``, program folder, per-user data folder.
    """
    if root is not None:
        candidates = [Path(root)]
    elif os.environ.get("BVS_HOME"):
        candidates = [Path(os.environ["BVS_HOME"])]
    else:
        candidates = [app_root(), _user_data_fallback()]
    for candidate in candidates:
        if _is_writable_dir(candidate):
            paths = AppPaths(candidate.resolve())
            paths.ensure()
            return paths
    raise PermissionError(
        "No writable folder is available for the application's data. "
        "Run the program from a folder you can write to."
    )


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
@dataclass
class Settings:
    library_dir: str = ""                # empty -> <root>/Video_Library
    scanner_mode: str = "wedge_enter"    # wedge_enter | wedge_timeout
    scanner_prefix: str = ""
    scanner_suffix: str = ""
    scanner_idle_ms: int = 100           # end-of-scan timeout for wedge_timeout
    scanner_dedupe_ms: int = 1500        # ignore identical re-scans inside window
    scanner_max_length: int = 64
    scanner_parse_enabled: bool = False
    scanner_parse_regex: str = ""
    scanner_usb_id: str = ""             # "VID:PID" for connection monitoring
    scanner_burst_ms: int = 60           # max gap between keys for background-scan detection
    autoplay: bool = True
    fullscreen_playback: bool = True     # play in a separate full-screen window
    run_in_background: bool = True       # closing the window keeps the app running in the tray
    start_minimized: bool = False
    global_scan: bool = True             # scanner works even when another window is active
    return_to_scan: bool = True
    volume: int = 80
    theme: str = "dark"
    admin_pin_salt: str = ""
    admin_pin_hash: str = ""

    # -- validation -------------------------------------------------------
    def sanitize(self) -> "Settings":
        def clamp(value: Any, lo: int, hi: int, default: int) -> int:
            try:
                return max(lo, min(hi, int(value)))
            except (TypeError, ValueError):
                return default

        defaults = Settings()
        self.library_dir = str(self.library_dir or "").strip()
        self.scanner_mode = self.scanner_mode if self.scanner_mode in SCANNER_MODES else defaults.scanner_mode
        self.scanner_prefix = str(self.scanner_prefix or "")
        self.scanner_suffix = str(self.scanner_suffix or "")
        self.scanner_idle_ms = clamp(self.scanner_idle_ms, 20, 2000, defaults.scanner_idle_ms)
        self.scanner_dedupe_ms = clamp(self.scanner_dedupe_ms, 0, 30000, defaults.scanner_dedupe_ms)
        self.scanner_max_length = clamp(self.scanner_max_length, 1, 256, defaults.scanner_max_length)
        self.scanner_parse_enabled = bool(self.scanner_parse_enabled)
        self.scanner_parse_regex = str(self.scanner_parse_regex or "")
        self.scanner_usb_id = str(self.scanner_usb_id or "").strip()
        self.scanner_burst_ms = clamp(self.scanner_burst_ms, 10, 500, defaults.scanner_burst_ms)
        self.run_in_background = bool(self.run_in_background)
        self.start_minimized = bool(self.start_minimized)
        self.global_scan = bool(self.global_scan)
        self.autoplay = bool(self.autoplay)
        self.fullscreen_playback = bool(self.fullscreen_playback)
        self.return_to_scan = bool(self.return_to_scan)
        self.volume = clamp(self.volume, 0, 100, defaults.volume)
        self.theme = self.theme if self.theme in THEMES else defaults.theme
        self.admin_pin_salt = str(self.admin_pin_salt or "")
        self.admin_pin_hash = str(self.admin_pin_hash or "")
        return self

    # -- admin PIN ----------------------------------------------------------
    @property
    def has_admin_pin(self) -> bool:
        return bool(self.admin_pin_hash and self.admin_pin_salt)

    @staticmethod
    def _hash_pin(pin: str, salt_hex: str) -> str:
        return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt_hex), 200_000).hex()

    def set_admin_pin(self, pin: Optional[str]) -> None:
        if not pin:
            self.admin_pin_salt = self.admin_pin_hash = ""
            return
        self.admin_pin_salt = secrets.token_hex(16)
        self.admin_pin_hash = self._hash_pin(pin, self.admin_pin_salt)

    def verify_admin_pin(self, pin: str) -> bool:
        if not self.has_admin_pin:
            return True
        try:
            candidate = self._hash_pin(pin or "", self.admin_pin_salt)
        except ValueError:
            return False
        return hmac.compare_digest(candidate, self.admin_pin_hash)


class SettingsStore:
    """Loads and atomically saves :class:`Settings` as JSON."""

    def __init__(self, paths: AppPaths):
        self.paths = paths
        self.values = Settings()

    def load(self) -> Settings:
        path = self.paths.settings_file
        if not path.exists():
            self.values = Settings().sanitize()
            return self.values
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("settings file is not a JSON object")
        except (OSError, ValueError) as exc:
            backup = path.with_suffix(".corrupt")
            log.error("Settings file unreadable (%s); using defaults. Copy kept at %s", exc, backup)
            try:
                os.replace(path, backup)
            except OSError:
                pass
            self.values = Settings().sanitize()
            return self.values
        known = {f.name for f in fields(Settings)}
        self.values = Settings(**{k: v for k, v in data.items() if k in known}).sanitize()
        return self.values

    def save(self) -> None:
        self.values.sanitize()
        path = self.paths.settings_file
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self.values), indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def update(self, **changes: Any) -> Settings:
        self.values = replace(self.values, **changes).sanitize()
        self.save()
        return self.values

    def replace_all(self, new_values: Settings) -> Settings:
        self.values = new_values.sanitize()
        self.save()
        return self.values

    def library_dir(self) -> Path:
        configured = self.values.library_dir
        return Path(configured) if configured else self.paths.default_library_dir


# --------------------------------------------------------------------------
# Logging
# --------------------------------------------------------------------------
def setup_logging(logs_dir: Path, level: int = logging.INFO) -> Path:
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / "app.log"
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        if getattr(handler, "_bvs", False):
            root.removeHandler(handler)
            handler.close()
    fmt = logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(fmt)
    file_handler._bvs = True  # type: ignore[attr-defined]
    root.addHandler(file_handler)
    if sys.stderr is not None:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(fmt)
        console._bvs = True  # type: ignore[attr-defined]
        root.addHandler(console)
    return log_file
