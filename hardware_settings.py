"""Hardware endpoints loaded from environment or an ignored local config.

Copy ``hardware_settings.example.py`` to ``local_hardware_settings.py`` and
fill in laboratory-specific values. Environment variables take precedence.
"""
from __future__ import annotations

import os

try:
    import local_hardware_settings as _local
except ImportError:
    _local = None


def _value(environment: str, local_name: str, placeholder: str) -> str:
    from_environment = os.environ.get(environment)
    if from_environment:
        return from_environment
    if _local is not None:
        local_value = getattr(_local, local_name, None)
        if local_value:
            return str(local_value)
    return placeholder


CEYEAR_RESOURCE = _value(
    "ODMR_CEYEAR_RESOURCE", "CEYEAR_RESOURCE", "TCPIP0::CHANGE_ME::5025::SOCKET"
)
PULSESTREAMER_IP = _value(
    "ODMR_PULSESTREAMER_IP", "PULSESTREAMER_IP", "CHANGE_ME"
)


def validate_current_hardware_settings(*values: str) -> None:
    invalid = [value for value in values if "CHANGE_ME" in str(value)]
    if invalid:
        raise RuntimeError(
            "Hardware endpoints are not configured. Copy "
            "hardware_settings.example.py to local_hardware_settings.py and "
            "enter the local VISA resources/IP addresses."
        )
