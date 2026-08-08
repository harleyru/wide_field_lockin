"""Minimal heliCam C4 interface for raw lock-in I/Q acquisition."""
from __future__ import annotations

import os
from time import sleep

import numpy as np
from harvesters.core import Harvester
from packaging.version import parse


class HeliCamC4:
    """Connect, configure, acquire raw I/Q frames, and disconnect safely."""

    def __init__(self, cti_path: str | None = None):
        self.cti_path = cti_path or os.environ.get("DIAPHUS_GENTL64_FILE")
        if not self.cti_path:
            raise ValueError(
                "No GenTL CTI file is configured. Set DIAPHUS_GENTL64_FILE."
            )
        self.h = Harvester()
        self.h.add_file(self.cti_path)
        self.camera = None
        self.is_connected = False

    def connect(self, device_index: int | None = None) -> None:
        """Open one discovered camera without changing acquisition settings."""

        self.h.update()
        if not self.h.device_info_list:
            raise ConnectionError("No heliCam/Diaphus device was discovered.")
        index = 0 if device_index is None else int(device_index)
        info = self.h.device_info_list[index]
        print(
            "[CAM CONNECT] discovered "
            f"index={index}, model={info.model}, serial={info.serial_number}, "
            f"id={info.id_}, access_status={info.access_status}",
            flush=True,
        )
        try:
            self.camera = self.h.create(index)
        except Exception as exc:
            self.camera = None
            raise ConnectionError(
                "The camera was discovered but could not be opened. Close other "
                "camera applications and Python processes. If TCP error 10061 "
                f"persists, restart the camera/Diaphus board. Original error: {exc}"
            ) from exc
        self.is_connected = True
        model = self.camera.remote_device.node_map.DeviceModelName.value
        print(f"[CAM CONNECT] connected: {model}", flush=True)

    def configure(
        self,
        sensitivity: float = 0.5,
        n_periods: int = 10,
        ref_freq: float = 1000.0,
        n_frames: int = 20,
        s_amplitude: float = 10.0,
        s_offset: float = 20.0,
        s_freq: float = 1000.0,
        ref_source: str = "External",
        ref_signal: str = "RTIO6",
        coupling: str = "AC",
        enable_light_controller: bool = False,
        recording_trigger_source: str | None = None,
        recording_trigger_enabled: bool = False,
    ) -> None:
        """Configure raw-I/Q lock-in acquisition using an external reference."""

        if self.camera is None:
            raise RuntimeError("Camera is not connected.")
        nm = self.camera.remote_device.node_map
        print(
            "[CAM CONFIG] begin | "
            f"ref={ref_freq:g} Hz, periods={n_periods}, frames={n_frames}, "
            f"sensitivity={sensitivity:g}",
            flush=True,
        )

        nm.TriggerSelector.value = "FrameStart"
        nm.TriggerMode.value = "On"
        nm.TriggerSource.value = "Software"
        nm.TriggerSelector.value = "RecordingStart"
        if recording_trigger_enabled:
            nm.TriggerMode.value = "On"
            nm.TriggerSource.value = str(recording_trigger_source or "RTIO7")
            print(
                f"[CAM CONFIG] RecordingStart source: {nm.TriggerSource.value}",
                flush=True,
            )
        else:
            nm.TriggerMode.value = "Off"

        nm.DeviceOperationMode.value = "LockInCam"
        nm.Scan3dExtractionMethod.value = "rawIQ"
        nm.LockInSensitivity.value = float(sensitivity)
        nm.LockInTargetTimeConstantNPeriods.value = int(n_periods)
        nm.LockInCoupling.value = str(coupling)
        nm.LockInTargetReferenceFrequency.value = float(ref_freq)
        nm.LockInReferenceSourceType.value = str(ref_source)
        if str(ref_source).lower() == "external":
            nm.LockInReferenceSourceSignal.value = str(ref_signal)
            nm.LockInExpectedFrequencyDeviation.value = 5
        else:
            nm.LockInReferenceSourceType.value = "Internal"

        actual_frames = max(int(n_frames), int(nm.AcquisitionBurstFrameCount.min))
        nm.AcquisitionBurstFrameCount.value = actual_frames

        try:
            nm.LightControllerSelector.value = "LightController0"
            if enable_light_controller:
                nm.SignalGeneratorOffset.value = float(s_offset)
                nm.SignalGeneratorAmplitude.value = float(s_amplitude)
                nm.SignalGeneratorFrequency.value = float(s_freq)
                nm.SignalGeneratorModulationMode.value = "On"
                nm.LightControllerSource.value = "SignalGenerator"
            else:
                nm.SignalGeneratorModulationMode.value = "Off"
        except Exception:
            # Light-controller nodes are optional and firmware-dependent.
            pass

        sleep(2.5)
        print("[CAM CONFIG] complete", flush=True)

    def acquire_raw_data(self, timeout: float = 30) -> np.ndarray:
        """Acquire one burst with component order [I/Q, frame, y, x]."""

        if self.camera is None:
            raise RuntimeError("Camera is not connected.")
        nm = self.camera.remote_device.node_map
        shape = (
            2,
            int(nm.AcquisitionBurstFrameCount.value),
            int(nm.Height.value),
            int(nm.Width.value),
        )
        self.camera.start()
        try:
            nm.TriggerSelector.value = "FrameStart"
            nm.TriggerSoftware.execute()
            with self.camera.fetch(timeout=timeout) as buffer:
                components = [
                    image.data % (2**15) // 4
                    for image in buffer.payload.components
                ]
                return np.asarray(components).reshape(shape)
        finally:
            self.camera.stop()

    def get_processed_data(
        self, remove_offset: bool = True
    ) -> tuple[np.ndarray, np.ndarray]:
        """Return floating-point I/Q stacks, optionally mean-centered in time."""

        raw = self.acquire_raw_data()
        firmware = self.camera.remote_device.node_map.DeviceFirmwareVersion.value
        discard = 0 if parse(firmware) > parse("1.9.2") else 2
        i_data = raw[0, discard:].astype(float)
        q_data = raw[1, discard:].astype(float)
        if remove_offset:
            i_data -= np.mean(i_data, axis=0)
            q_data -= np.mean(q_data, axis=0)
        return i_data, q_data

    def get_raw_iq_data(self) -> tuple[np.ndarray, np.ndarray]:
        """Acquire raw I/Q frames without temporal mean subtraction."""

        return self.get_processed_data(remove_offset=False)

    def get_external_trigger_frequency(
        self, source_signal: str = "RTIO6"
    ) -> float | None:
        """Read the measured external reference frequency when available."""

        if not self.is_connected:
            return None
        nm = self.camera.remote_device.node_map
        try:
            nm.LockInReferenceSourceType.value = "External"
            nm.LockInReferenceSourceSignal.value = str(source_signal)
            nm.LockInExpectedFrequencyDeviation.value = 5
            return float(nm.LockInActualReferenceFrequency.value)
        except Exception as exc:
            print(f"[CAM CONFIG] could not read external frequency: {exc}")
            return None

    def disconnect(self) -> None:
        """Release the camera and reset the Harvester object."""

        if self.camera is not None:
            self.camera.destroy()
        self.camera = None
        self.is_connected = False
        if self.h is not None:
            self.h.reset()
        print("[CAM CONNECT] disconnected", flush=True)

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.disconnect()
