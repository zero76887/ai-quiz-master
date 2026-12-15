"""USB serial link to the Arduino Nano (pyserial is imported lazily)."""

from __future__ import annotations

import time
from typing import Any, Callable

try:
    from .hardware_protocol import parse_device_line
except ImportError:
    from hardware_protocol import parse_device_line

_MISSING = "pyserial is not installed. Run: python -m pip install pyserial"


class SerialLinkError(Exception):
    """The serial port is missing, unreadable, unplugged or silent."""


def _import_serial() -> Any:
    try:
        import serial  # type: ignore
    except ImportError as exc:
        raise SerialLinkError(_MISSING) from exc
    return serial


def list_ports() -> list[str]:
    _import_serial()
    try:
        from serial.tools import list_ports as lp  # type: ignore
    except ImportError as exc:
        raise SerialLinkError(_MISSING) from exc
    return sorted(f"{p.device} - {p.description}" for p in lp.comports())


class SerialManager:
    def __init__(
        self,
        port: str,
        baud: int = 9600,
        ready_timeout: float = 10.0,
        serial_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.port = port
        self.baud = baud
        self.ready_timeout = ready_timeout
        self._factory = serial_factory
        self._ser: Any = None
        self._buffer = b""

    def open(self) -> None:
        factory = self._factory
        errors: tuple[type[BaseException], ...] = (OSError,)
        if factory is None:
            serial = _import_serial()
            factory = serial.Serial
            errors = (OSError, serial.SerialException)
        try:
            self._ser = factory(self.port, self.baud, timeout=0.1)
        except errors as exc:
            raise SerialLinkError(f"Cannot open {self.port}: {exc}") from exc
        self._errors = errors
        try:
            self._ser.reset_input_buffer()
        except errors as exc:
            self.close()
            raise SerialLinkError(f"Cannot use {self.port}: {exc}") from exc
        deadline = time.monotonic() + self.ready_timeout
        while time.monotonic() < deadline:
            try:
                line = self._next_line()
            except SerialLinkError:
                self.close()
                raise
            if line is not None:
                event = parse_device_line(line)
                if event is not None and event.kind == "READY":
                    return
        self.close()
        raise SerialLinkError(
            f"No READY from the Arduino on {self.port} within {self.ready_timeout:g}s. "
            "Check the port, the uploaded sketch, and that Serial Monitor is closed."
        )

    def _next_line(self) -> str | None:
        """One non-blocking-ish read step; returns a full line or None."""
        if self._ser is None:
            raise SerialLinkError("Serial port is not open.")
        try:
            chunk = self._ser.readline()
        except self._errors as exc:
            raise SerialLinkError(f"Serial read failed: {exc}") from exc
        self._buffer += chunk
        index = self._buffer.find(b"\n")
        if index < 0:
            return None
        raw, self._buffer = self._buffer[:index], self._buffer[index + 1 :]
        return raw.decode("ascii", errors="replace").strip("\r")

    def read_line(self, timeout: float) -> str | None:
        deadline = time.monotonic() + timeout
        while True:
            line = self._next_line()
            if line is not None:
                return line
            if time.monotonic() >= deadline:
                return None

    def send_line(self, line: str) -> None:
        if self._ser is None:
            raise SerialLinkError("Serial port is not open.")
        data = (line + "\n").encode("ascii")  # UnicodeEncodeError is a ValueError
        try:
            self._ser.write(data)
        except self._errors as exc:
            raise SerialLinkError(f"Serial write failed: {exc}") from exc

    def close(self) -> None:
        ser, self._ser = self._ser, None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
