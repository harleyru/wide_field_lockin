# -*- coding: utf-8 -*-
"""PyVISA driver for CEYEAR 1466-series signal generators.

The interface follows a conventional CW source pattern so acquisition code
can switch between sources with minimal changes::

    source = Ceyear1466Hardware(channel=1)
    source.connect("TCPIP0::192.168.1.100::inst0::INSTR")
    source.setChannel(1)
    source.setFreq(6.5, "GHz")
    source.setPower(7.5)
    source.RF_ON()

The CEYEAR 1466 programming manual defines channel-qualified SCPI commands:

* ``:SOURce[1]|2:FREQuency:CW``
* ``:SOURce[1]|2:POWer:LEVel:IMMediate:AMPLitude``
* ``:OUTPut[1]|2:STATe``

Use ``Ceyear1466Hardware.list_resources()`` to discover the exact VISA resource
string exposed by the installed VISA backend.  LAN instruments commonly use
VXI-11 (``TCPIP0::<ip>::inst0::INSTR``); a raw socket resource can be built with
``resource_from_ip(ip, interface="socket", port=<instrument LAN port>)``.
"""

from __future__ import annotations

import math
import re
import socket
from typing import Any

import pyvisa as visa


class _NativeSocketInstrument:
    """Small VISA-like wrapper for CEYEAR's line-oriented SCPI TCP port."""

    def __init__(self, host: str, port: int, timeout_ms: int):
        self._socket = socket.create_connection(
            (host, int(port)), timeout=float(timeout_ms) / 1000.0
        )
        self._timeout = int(timeout_ms)
        self._socket.settimeout(float(timeout_ms) / 1000.0)
        self.read_termination = "\n"
        self.write_termination = "\n"

    @property
    def timeout(self) -> int:
        return self._timeout

    @timeout.setter
    def timeout(self, timeout_ms: int) -> None:
        self._timeout = int(timeout_ms)
        self._socket.settimeout(float(timeout_ms) / 1000.0)

    def write(self, cmd: str) -> int:
        message = str(cmd)
        termination = self.write_termination or ""
        if termination and not message.endswith(termination):
            message += termination
        payload = message.encode("ascii")
        self._socket.sendall(payload)
        return len(payload)

    def read(self) -> str:
        termination = (self.read_termination or "\n").encode("ascii")
        received = bytearray()
        while True:
            block = self._socket.recv(4096)
            if not block:
                break
            received.extend(block)
            if termination and termination in received:
                break
        return received.decode("ascii", errors="replace")

    def query(self, cmd: str) -> str:
        self.write(cmd)
        return self.read()

    def close(self) -> None:
        try:
            self._socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._socket.close()


class Ceyear1466Hardware:
    """Minimal CW-control driver for CEYEAR 1466C/D/E/G/H/L/N/P models."""

    _FREQUENCY_UNITS = {"HZ", "KHZ", "MHZ", "GHZ"}

    def __init__(self, channel: int = 1, resource_manager: Any | None = None):
        self.device = None
        self.connect_label = False
        self.channel = 1
        self._resource_manager = resource_manager
        self._owns_resource_manager = resource_manager is None
        self.resource_name: str | None = None
        self.idn: str | None = None
        self._native_socket = False
        self.setChannel(channel)

    # ------------------------------------------------------------------
    # VISA connection and low-level I/O
    # ------------------------------------------------------------------
    @staticmethod
    def resource_from_ip(
        ip: str,
        *,
        interface: str = "vxi11",
        board: int = 0,
        port: int = 5025,
    ) -> str:
        """Build a VISA LAN resource string.

        ``interface="vxi11"`` returns ``TCPIP0::<ip>::inst0::INSTR``.
        ``interface="socket"`` returns ``TCPIP0::<ip>::<port>::SOCKET``.
        The raw-socket port is configurable on the instrument, so verify it on
        the front panel instead of assuming that 5025 is always active.
        """
        ip = str(ip).strip()
        if not ip:
            raise ValueError("CEYEAR IP address cannot be empty.")
        mode = str(interface).strip().lower()
        if mode in {"vxi11", "instr", "instrument"}:
            return f"TCPIP{int(board)}::{ip}::inst0::INSTR"
        if mode in {"socket", "raw"}:
            if not 1 <= int(port) <= 65535:
                raise ValueError("Socket port must be in the range 1..65535.")
            return f"TCPIP{int(board)}::{ip}::{int(port)}::SOCKET"
        raise ValueError("interface must be 'vxi11' or 'socket'.")

    @classmethod
    def list_resources(cls, query: str = "?*") -> tuple[str, ...]:
        """Return VISA resources visible to the current PyVISA backend."""
        manager = visa.ResourceManager()
        try:
            return tuple(manager.list_resources(query))
        finally:
            manager.close()

    def _require_connection(self):
        if not self.connect_label or self.device is None:
            raise RuntimeError("CEYEAR 1466 signal generator is not connected.")
        return self.device

    def write(self, cmd: str):
        return self._require_connection().write(str(cmd))

    def read(self) -> str:
        return self._require_connection().read()

    def query(self, cmd: str) -> str:
        return self._require_connection().query(str(cmd))

    def connect(self, resource: str, timeout: int = 10000):
        """Open a VISA resource and verify communication with ``*IDN?``."""
        if self.connect_label:
            return self.device

        try:
            resource_text = str(resource).strip()
            socket_match = re.fullmatch(
                r"TCPIP\d*::([^:]+)::(\d+)::SOCKET",
                resource_text,
                flags=re.IGNORECASE,
            )
            if socket_match:
                try:
                    if self._resource_manager is None:
                        self._resource_manager = visa.ResourceManager("@py")
                        self._owns_resource_manager = True
                    self.device = self._resource_manager.open_resource(resource_text)
                    self._native_socket = False
                except Exception:
                    if self._owns_resource_manager and self._resource_manager is not None:
                        try:
                            self._resource_manager.close()
                        except Exception:
                            pass
                        self._resource_manager = None
                    self.device = _NativeSocketInstrument(
                        socket_match.group(1), int(socket_match.group(2)), int(timeout)
                    )
                    self._native_socket = True
            else:
                if self._resource_manager is None:
                    self._resource_manager = visa.ResourceManager()
                    self._owns_resource_manager = True
                self.device = self._resource_manager.open_resource(resource_text)
                self._native_socket = False
            self.device.read_termination = "\n"
            self.device.write_termination = "\n"
            self.device.timeout = int(timeout)
            self.connect_label = True
            self.resource_name = str(resource)
            self.idn = self.query("*IDN?").strip()
            print(self.idn)
            if "1466" not in self.idn.upper():
                print(
                    "[WARN] Connected instrument ID does not contain '1466'; "
                    "verify the VISA resource before enabling RF."
                )
            return self.device
        except Exception:
            self.connect_label = False
            if self.device is not None:
                try:
                    self.device.close()
                except Exception:
                    pass
            self.device = None
            self.resource_name = None
            self.idn = None
            self._native_socket = False
            if self._owns_resource_manager and self._resource_manager is not None:
                try:
                    self._resource_manager.close()
                except Exception:
                    pass
                self._resource_manager = None
            raise

    def disconnect(self, rf_off: bool = False) -> None:
        """Close the VISA session; optionally request RF OFF first."""
        if self.connect_label and self.device is not None:
            if rf_off:
                try:
                    self.RF_OFF()
                except Exception:
                    pass
            self.device.close()
        self.device = None
        self.connect_label = False
        self.resource_name = None
        self._native_socket = False
        if self._owns_resource_manager and self._resource_manager is not None:
            self._resource_manager.close()
            self._resource_manager = None

    def __enter__(self):
        if not self.connect_label:
            raise RuntimeError("Call connect() before entering the context manager.")
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.disconnect(rf_off=True)
        return False

    # ------------------------------------------------------------------
    # Identification, status, and synchronization
    # ------------------------------------------------------------------
    def device_Info(self) -> list[str]:
        return [part.strip() for part in self.query("*IDN?").strip().split(",")]

    def device_model(self) -> str:
        info = self.device_Info()
        return info[1] if len(info) > 1 else ""

    def device_SN(self) -> str:
        info = self.device_Info()
        return info[2] if len(info) > 2 else ""

    def get_error(self) -> str:
        """Read the next entry from the CEYEAR SCPI error queue."""
        return self.query(":SYSTem:ERRor:NEXT?").strip()

    def clear_status(self) -> None:
        self.write("*CLS")

    def reset(self, wait: bool = True) -> None:
        self.write("*RST")
        if wait:
            self.wait_done()

    def wait_done(self) -> str:
        return self.query("*OPC?").strip()

    # ------------------------------------------------------------------
    # Channel and command prefixes
    # ------------------------------------------------------------------
    def setChannel(self, channel: int) -> int:
        channel = int(channel)
        if channel not in (1, 2):
            raise ValueError("CEYEAR 1466 channel must be 1 or 2.")
        self.channel = channel
        return self.channel

    def getChannel(self) -> int:
        return self.channel

    def _source(self) -> str:
        return f":SOURce{self.channel}"

    def _output(self) -> str:
        return f":OUTPut{self.channel}"

    # ------------------------------------------------------------------
    # CW frequency, output power, and RF state
    # ------------------------------------------------------------------
    @classmethod
    def _normalize_frequency_unit(cls, unit: str) -> str:
        normalized = str(unit).strip().upper()
        if normalized not in cls._FREQUENCY_UNITS:
            allowed = ", ".join(sorted(cls._FREQUENCY_UNITS))
            raise ValueError(f"Unsupported frequency unit {unit!r}; use {allowed}.")
        return normalized

    @staticmethod
    def _finite_number(value: float, name: str) -> float:
        result = float(value)
        if not math.isfinite(result):
            raise ValueError(f"{name} must be finite, got {value!r}.")
        return result

    def readFreq(self) -> str:
        """Return the current channel's CW frequency response (normally Hz)."""
        return self.query(f"{self._source()}:FREQuency:CW?").strip()

    def setFreq(self, freq_value: float, unit: str = "Hz") -> None:
        frequency = self._finite_number(freq_value, "Frequency")
        frequency_unit = self._normalize_frequency_unit(unit)
        self.write(f"{self._source()}:FREQuency:CW {frequency:.12g}{frequency_unit}")

    def readPower(self) -> str:
        """Return the current channel's immediate CW power, normally in dBm."""
        return self.query(
            f"{self._source()}:POWer:LEVel:IMMediate:AMPLitude?"
        ).strip()

    def setPower(self, power: float) -> None:
        power_dbm = self._finite_number(power, "Power")
        self.write(
            f"{self._source()}:POWer:LEVel:IMMediate:AMPLitude "
            f"{power_dbm:.12g}DBM"
        )

    def readOutputState(self) -> bool:
        value = self.query(f"{self._output()}:STATe?").strip().upper()
        return value.startswith("1") or value.startswith("ON")

    def outputState(self) -> bool:
        state = self.readOutputState()
        print(f"RF{self.channel} output {'ON' if state else 'OFF'}.")
        return state

    def RF_ON(self) -> None:
        self.write(f"{self._output()}:STATe ON")

    def RF_OFF(self) -> None:
        self.write(f"{self._output()}:STATe OFF")

    # ------------------------------------------------------------------
    # Optional modulation helpers
    # ------------------------------------------------------------------
    def setModState(self, state: bool) -> None:
        status = "ON" if bool(state) else "OFF"
        self.write(f"{self._output()}:MODulation:STATe {status}")

    def setPulseState(self, state: bool) -> None:
        status = "ON" if bool(state) else "OFF"
        self.write(f"{self._source()}:PULM:STATe {status}")

    def setIQState(self, state: bool) -> None:
        status = "ON" if bool(state) else "OFF"
        self.write(f"{self._source()}:DM:STATe {status}")


# Compatibility aliases for alternate capitalization used in lab scripts.
Ceyear1466LHardware = Ceyear1466Hardware
Ceyear1466Lhardware = Ceyear1466Hardware


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Safe CEYEAR VISA discovery/identity check; never enables RF."
    )
    parser.add_argument("--list-resources", action="store_true")
    parser.add_argument("--resource", help="Explicit VISA resource to identify")
    parser.add_argument("--timeout", type=int, default=10000)
    args = parser.parse_args()
    if args.list_resources:
        for visa_resource in Ceyear1466Hardware.list_resources():
            print(visa_resource)
    elif args.resource:
        source = Ceyear1466Hardware(channel=1)
        try:
            source.connect(args.resource, timeout=args.timeout)
            print("Model:", source.device_model())
            print("Serial:", source.device_SN())
            print("RF state:", "ON" if source.readOutputState() else "OFF")
            print("SCPI error:", source.get_error())
        finally:
            source.disconnect(rf_off=False)
    else:
        parser.print_help()
