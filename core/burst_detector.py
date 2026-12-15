"""Tells a barcode scanner apart from a person typing, for background (global) scanning.

A keyboard-wedge scanner "types" the whole code within a few milliseconds per key, then Enter.
A person types much slower. A scan is accepted only if every key in it arrived within
``max_interval_s`` of the previous one. GUI independent and fully unit-tested."""
from __future__ import annotations

from typing import Optional


class BurstDetector:
    def __init__(self, max_interval_s: float = 0.06, min_length: int = 3, max_length: int = 128):
        self.max_interval = max_interval_s
        self.min_length = min_length
        self.max_length = max_length
        self._buf: list[str] = []
        self._last = 0.0
        self._overflow = False

    def reset(self) -> None:
        self._buf.clear()
        self._overflow = False

    def feed_char(self, ch: str, now: float) -> None:
        if self._buf and now - self._last > self.max_interval:
            self._buf.clear()                       # too slow: a new burst starts here
            self._overflow = False
        self._buf.append(ch)
        if len(self._buf) > self.max_length:
            self._buf.clear()
            self._overflow = True                   # runaway input: ignore until it ends
        self._last = now

    def feed_enter(self, now: float) -> Optional[str]:
        """Enter/CR ends a scan. Returns the scanned text, or None if it was not scanner-fast."""
        text = None
        if not self._overflow and len(self._buf) >= self.min_length and now - self._last <= self.max_interval * 3:
            text = "".join(self._buf)
        self._buf.clear()
        self._overflow = False
        return text

    def poll(self, now: float, idle_s: float) -> Optional[str]:
        """For scanners with no Enter suffix: the burst is complete after ``idle_s`` of silence."""
        if self._buf and now - self._last >= idle_s:
            ok = len(self._buf) >= self.min_length and not self._overflow
            text = "".join(self._buf) if ok else None
            self._buf.clear()
            self._overflow = False
            return text
        return None
