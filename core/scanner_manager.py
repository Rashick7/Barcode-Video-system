"""Scanner input handling (keyboard-wedge / USB-HID mode) - no GUI dependencies.

The DCode DC7121 in USB HID keyboard mode types the decoded barcode followed by a
suffix (normally Enter/CR). The GUI collects those keystrokes and hands the raw
text to :class:`ScannerManager`, which cleans it, rejects non-serial payloads
(e.g. UPI QR codes), suppresses duplicate scan events and returns a ScanEvent.
Serial numbers are always strings, so leading zeros are preserved.
"""
from __future__ import annotations

import enum
import glob
import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, Optional, Set

from .errors import ValidationError
from .validation import clean_text, is_upi_payload, is_url_like, validate_serial

log = logging.getLogger(__name__)


class ScanStatus(enum.Enum):
    OK = "ok"
    EMPTY = "empty"
    INVALID_FORMAT = "invalid_format"
    DUPLICATE = "duplicate"


@dataclass(frozen=True)
class ScanEvent:
    status: ScanStatus
    serial: Optional[str]
    raw: str            # cleaned text exactly as received (after whitespace/control-char removal)
    message: str = ""
    timestamp: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status is ScanStatus.OK


@dataclass
class ScannerConfig:
    mode: str = "wedge_enter"
    prefix: str = ""
    suffix: str = ""
    idle_ms: int = 100
    dedupe_ms: int = 1500
    max_length: int = 64
    parse_enabled: bool = False
    parse_regex: str = ""

    @classmethod
    def from_settings(cls, s) -> "ScannerConfig":
        return cls(mode=s.scanner_mode, prefix=s.scanner_prefix, suffix=s.scanner_suffix,
                   idle_ms=s.scanner_idle_ms, dedupe_ms=s.scanner_dedupe_ms,
                   max_length=s.scanner_max_length, parse_enabled=s.scanner_parse_enabled,
                   parse_regex=s.scanner_parse_regex)


def validate_parse_rule(pattern: str) -> re.Pattern:
    """Compile an administrator parsing rule. Group 'serial' (or group 1, or the whole match) is used."""
    if not pattern.strip():
        raise ValidationError("The parsing rule is empty.")
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise ValidationError(f"The parsing rule is not a valid regular expression: {exc}") from exc


class ScannerManager:
    def __init__(self, config: Optional[ScannerConfig] = None, clock: Callable[[], float] = time.monotonic):
        self.config = config or ScannerConfig()
        self._clock = clock
        self._last_key: Optional[str] = None
        self._last_time: float = 0.0

    def update_config(self, config: ScannerConfig) -> None:
        self.config = config

    def reset(self) -> None:
        self._last_key = None
        self._last_time = 0.0

    # ------------------------------------------------------------------
    def process(self, raw) -> ScanEvent:
        now = self._clock()
        text = clean_text(raw)
        cfg = self.config
        if cfg.prefix and text.startswith(cfg.prefix):
            text = text[len(cfg.prefix):]
        if cfg.suffix and text.endswith(cfg.suffix):
            text = text[:-len(cfg.suffix)]
        text = clean_text(text)
        if not text:
            return ScanEvent(ScanStatus.EMPTY, None, "", "Empty scan ignored.", now)

        serial_text = text
        if cfg.parse_enabled and cfg.parse_regex.strip():
            try:
                match = validate_parse_rule(cfg.parse_regex).search(text)
            except ValidationError:
                return ScanEvent(ScanStatus.INVALID_FORMAT, None, text,
                                 "INVALID BARCODE - the configured parsing rule is invalid.", now)
            if not match:
                return ScanEvent(ScanStatus.INVALID_FORMAT, None, text,
                                 "INVALID BARCODE - it does not match the configured parsing rule.", now)
            groups = match.groupdict()
            serial_text = clean_text(groups["serial"] if groups.get("serial") is not None
                                     else (match.group(1) if match.re.groups else match.group(0)))
        elif is_upi_payload(text):
            return ScanEvent(ScanStatus.INVALID_FORMAT, None, text,
                             "INVALID BARCODE - this is a UPI payment QR code, not a serial number.", now)
        elif is_url_like(text):
            return ScanEvent(ScanStatus.INVALID_FORMAT, None, text,
                             "INVALID BARCODE - this is a web/URL code, not a serial number.", now)

        if len(serial_text) > cfg.max_length:
            return ScanEvent(ScanStatus.INVALID_FORMAT, None, text,
                             f"INVALID BARCODE - longer than {cfg.max_length} characters.", now)
        try:
            serial = validate_serial(serial_text)
        except ValidationError:
            return ScanEvent(ScanStatus.INVALID_FORMAT, None, text,
                             "INVALID BARCODE - not a valid serial number "
                             "(letters, digits, '-', '_' and '.' only).", now)

        key = serial.upper()
        if (self._last_key == key and cfg.dedupe_ms > 0
                and (now - self._last_time) * 1000.0 < cfg.dedupe_ms):
            self._last_time = now        # a held-down / bouncing scan keeps being suppressed
            return ScanEvent(ScanStatus.DUPLICATE, serial, text, "Duplicate scan ignored.", now)
        self._last_key, self._last_time = key, now
        return ScanEvent(ScanStatus.OK, serial, text, "", now)


# ----------------------------------------------------------------------------
# Scanner connection monitoring (optional; needs the scanner's USB VID:PID)
# ----------------------------------------------------------------------------
_VIDPID_RE = re.compile(r"VID[_:]?([0-9A-Fa-f]{4})[&:_]+(?:PID[_:]?)?([0-9A-Fa-f]{4})")


def normalize_usb_id(text: str) -> Optional[str]:
    """'1234:abcd' or 'VID_1234&PID_ABCD' -> '1234:ABCD' (None if not recognised)."""
    text = (text or "").strip()
    m = re.fullmatch(r"([0-9A-Fa-f]{4})[:\- ]([0-9A-Fa-f]{4})", text) or _VIDPID_RE.search(text)
    return f"{m.group(1).upper()}:{m.group(2).upper()}" if m else None


def list_usb_device_ids() -> Optional[Set[str]]:
    """IDs ('VVVV:PPPP') of USB devices currently present, or None if the OS can't tell us."""
    try:
        if os.name == "nt":
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "Get-PnpDevice -PresentOnly | ForEach-Object { $_.InstanceId }"],
                capture_output=True, text=True, timeout=15, creationflags=0x08000000,
            ).stdout
            return {f"{m.group(1).upper()}:{m.group(2).upper()}" for m in _VIDPID_RE.finditer(out)}
        if os.path.isdir("/sys/bus/usb/devices"):
            ids = set()
            for vendor in glob.glob("/sys/bus/usb/devices/*/idVendor"):
                base = os.path.dirname(vendor)
                try:
                    with open(vendor) as fv, open(os.path.join(base, "idProduct")) as fp:
                        ids.add(f"{fv.read().strip().upper()}:{fp.read().strip().upper()}")
                except OSError:
                    continue
            return ids
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("USB device listing failed: %s", exc)
    return None


class DeviceState(enum.Enum):
    UNKNOWN = "unknown"            # monitoring not configured or not supported
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"


class ScannerDeviceMonitor:
    """Polls for the scanner's USB id. HID scanners look like keyboards to the app, so this is
    the only way to notice an unplugged scanner. Requires the VID:PID to be configured."""

    def __init__(self, usb_id: str = "", lister: Callable[[], Optional[Set[str]]] = list_usb_device_ids):
        self._lister = lister
        self.usb_id = normalize_usb_id(usb_id) if usb_id else None
        self.state = DeviceState.UNKNOWN

    def set_usb_id(self, usb_id: str) -> None:
        self.usb_id = normalize_usb_id(usb_id) if usb_id else None
        self.state = DeviceState.UNKNOWN

    def check(self) -> DeviceState:
        if not self.usb_id:
            self.state = DeviceState.UNKNOWN
            return self.state
        present = self._lister()
        if present is None:
            new = DeviceState.UNKNOWN
        else:
            new = DeviceState.CONNECTED if self.usb_id in present else DeviceState.DISCONNECTED
        if new is not self.state:
            log.warning("Scanner %s state: %s -> %s", self.usb_id, self.state.value, new.value)
        self.state = new
        return new
