"""Minimal fixed-position PS-square ODMR frequency sweep.

Required hardware:
- CEYEAR 1466L-V microwave source
- heliCam C4 lock-in camera
- Swabian Instruments Pulse Streamer 8/2

PulseStreamer supplies the microwave gate, camera reference, and camera
RecordingStart. No motion stage or auxiliary reference generator is used.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from time import sleep

import h5py
import numpy as np

from hardware.C4Camera_hardware import HeliCamC4
from hardware.Ceyear1466_Hardware import Ceyear1466Hardware
from hardware.pulser_hardware import PS_hardware
from hardware_settings import (
    CEYEAR_RESOURCE,
    PULSESTREAMER_IP,
    validate_current_hardware_settings,
)


@dataclass(frozen=True)
class SweepSettings:
    """All user-editable settings for one basic measurement."""

    microwave_power_dbm: float = 7.5
    frequency_start_mhz: float = 2360.0
    frequency_end_mhz: float = 2520.0
    frequency_step_mhz: float = 1.0
    microwave_settle_s: float = 0.05

    reference_hz: float = 1000.0
    camera_sensitivity: float = 0.5
    camera_periods: int = 10
    camera_frames: int = 20
    camera_coupling: str = "AC"

    ps_aom_channel: int = 0
    ps_gate_channel: int = 6
    ps_camera_reference_channel: int = 2
    ps_camera_recording_channel: int = 3
    recording_pulse_width_ns: int = 5000

    output_dir: Path = Path("data") / "paper_basic_frequency_sweep"
    flush_every_points: int = 10
    keep_pulsestreamer_running: bool = True

    def frequency_axis(self) -> np.ndarray:
        count = int(
            round(
                (self.frequency_end_mhz - self.frequency_start_mhz)
                / self.frequency_step_mhz
            )
        ) + 1
        return np.linspace(
            self.frequency_start_mhz,
            self.frequency_end_mhz,
            count,
            dtype=float,
        )

    def validate(self) -> None:
        if self.frequency_end_mhz <= self.frequency_start_mhz:
            raise ValueError("frequency_end_mhz must exceed frequency_start_mhz")
        if self.frequency_step_mhz <= 0:
            raise ValueError("frequency_step_mhz must be positive")
        axis = self.frequency_axis()
        if abs(axis[-1] - self.frequency_end_mhz) > 1e-9:
            raise ValueError("Frequency range must be divisible by the step")
        if not 305.0 <= self.reference_hz <= 135000.0:
            raise ValueError("Camera reference must be within 305-135000 Hz")
        if self.camera_periods <= 0 or self.camera_frames < 4:
            raise ValueError("camera_periods must be positive and camera_frames >= 4")
        channels = (
            self.ps_aom_channel,
            self.ps_gate_channel,
            self.ps_camera_reference_channel,
            self.ps_camera_recording_channel,
        )
        if len(set(channels)) != len(channels):
            raise ValueError("PulseStreamer channel assignments must be unique")


def normalize_camera_frames(value: int) -> int:
    """Round up to a common heliCam burst-frame increment of two."""

    frames = max(4, int(value))
    return frames if (frames - 4) % 2 == 0 else frames + 1


def build_pulsestreamer_channels(settings: SweepSettings):
    """Build one repeated period for gating and camera timing."""

    period_ns = int(round(1e9 / settings.reference_hz))
    half_period_ns = period_ns // 2
    recording_width = min(
        max(1, int(settings.recording_pulse_width_ns)), period_ns - 1
    )
    channels = [
        (settings.ps_aom_channel, [0], [period_ns]),
        (settings.ps_gate_channel, [0], [half_period_ns]),
        (settings.ps_camera_reference_channel, [0], [half_period_ns]),
        (settings.ps_camera_recording_channel, [0], [recording_width]),
    ]
    return channels, period_ns


def mean_iq(camera: HeliCamC4) -> tuple[np.ndarray, np.ndarray]:
    """Acquire one camera burst and return temporal mean I/Q maps."""

    i_raw, q_raw = camera.get_raw_iq_data()
    return (
        np.mean(i_raw, axis=0, dtype=np.float64).astype(np.float32),
        np.mean(q_raw, axis=0, dtype=np.float64).astype(np.float32),
    )


def corrected_r(
    i_on: np.ndarray,
    q_on: np.ndarray,
    i_off: np.ndarray,
    q_off: np.ndarray,
) -> np.ndarray:
    """Calculate R after RF-off background subtraction in complex I/Q space."""

    return np.hypot(i_on - i_off, q_on - q_off).astype(np.float32)


def print_summary(settings: SweepSettings, dry_run: bool) -> None:
    axis = settings.frequency_axis()
    mode = "DRY RUN - no hardware connection" if dry_run else "HARDWARE ACQUISITION"
    print("=" * 72)
    print(f"Minimal PS-square ODMR frequency sweep | {mode}")
    print("=" * 72)
    print(f"Microwave source : CEYEAR 1466L-V at {settings.microwave_power_dbm:g} dBm")
    print(
        f"Frequency        : {axis[0]:g}-{axis[-1]:g} MHz, "
        f"step {settings.frequency_step_mhz:g} MHz, {len(axis)} points"
    )
    print(f"Camera reference : PulseStreamer, {settings.reference_hz:g} Hz")
    print(
        "Camera settings  : "
        f"sensitivity={settings.camera_sensitivity:g}, "
        f"periods={settings.camera_periods}, "
        f"frames={normalize_camera_frames(settings.camera_frames)}"
    )
    print("Pulse channels   : ch0=AOM, ch6=gate, ch2=reference, ch3=recording")
    print("Background       : RF-off mean I/Q subtraction")
    print("Stage motion     : none")
    print(f"Output           : {settings.output_dir.resolve()}")
    print("=" * 72)


def create_output_file(
    settings: SweepSettings,
    frequency: np.ndarray,
    i_background: np.ndarray,
    q_background: np.ndarray,
) -> tuple[h5py.File, Path]:
    settings.output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = settings.output_dir / (
        f"PSsquare_P{settings.microwave_power_dbm:g}dBm_"
        f"f{frequency[0]:g}_to_{frequency[-1]:g}_"
        f"step{settings.frequency_step_mhz:g}MHz_{timestamp}.h5"
    )
    height, width = i_background.shape
    h5 = h5py.File(path, "w")
    h5.create_dataset("frequencies_mhz", data=frequency)
    h5.create_dataset(
        "r_cube",
        shape=(len(frequency), height, width),
        dtype=np.float32,
        compression="lzf",
    )
    h5.create_dataset("valid_mask", shape=(len(frequency),), dtype=np.uint8)
    h5.create_dataset("background_i", data=i_background, compression="lzf")
    h5.create_dataset("background_q", data=q_background, compression="lzf")
    h5.create_dataset(
        "background_r",
        data=np.hypot(i_background, q_background).astype(np.float32),
        compression="lzf",
    )
    for key, value in asdict(settings).items():
        h5.attrs[key] = str(value) if isinstance(value, Path) else value
    h5.attrs["created_at"] = datetime.now().isoformat(timespec="seconds")
    h5.attrs["microwave_source"] = "CEYEAR 1466L-V"
    h5.attrs["camera_reference_source"] = "PulseStreamer"
    h5.attrs["position_mode"] = "fixed manually; no stage motion"
    h5.attrs["r_calculation"] = (
        "sqrt((mean(I_on)-mean(I_off))^2 + (mean(Q_on)-mean(Q_off))^2)"
    )
    h5.attrs["completed_points"] = 0
    h5.flush()
    return h5, path


def run_acquisition(settings: SweepSettings) -> Path:
    """Run the complete background plus frequency sweep."""

    validate_current_hardware_settings(CEYEAR_RESOURCE, PULSESTREAMER_IP)
    frequency = settings.frequency_axis()
    ps = camera = source = h5 = None
    output_path = None
    try:
        channels, period_ns = build_pulsestreamer_channels(settings)
        ps = PS_hardware()
        ps.connect(PULSESTREAMER_IP, 1, "Internal", "INT")
        ps.update_seq(channels, period_ns)

        camera = HeliCamC4()
        camera.connect()
        camera.configure(
            sensitivity=settings.camera_sensitivity,
            n_periods=settings.camera_periods,
            ref_freq=settings.reference_hz,
            n_frames=normalize_camera_frames(settings.camera_frames),
            ref_source="External",
            ref_signal="RTIO6",
            coupling=settings.camera_coupling,
            recording_trigger_source="RTIO7",
            recording_trigger_enabled=True,
        )

        source = Ceyear1466Hardware(channel=1)
        source.connect(CEYEAR_RESOURCE)
        source.setPower(settings.microwave_power_dbm)
        source.RF_OFF()
        sleep(settings.microwave_settle_s)
        print("Acquiring RF-off I/Q background...", flush=True)
        i_background, q_background = mean_iq(camera)

        h5, output_path = create_output_file(
            settings, frequency, i_background, q_background
        )
        source.RF_ON()
        for index, frequency_mhz in enumerate(frequency):
            source.setFreq(float(frequency_mhz), "MHz")
            sleep(settings.microwave_settle_s)
            i_on, q_on = mean_iq(camera)
            h5["r_cube"][index] = corrected_r(
                i_on, q_on, i_background, q_background
            )
            h5["valid_mask"][index] = 1
            h5.attrs["completed_points"] = index + 1
            if (index + 1) % settings.flush_every_points == 0:
                h5.flush()
            print(
                f"[{index + 1:04d}/{len(frequency):04d}] "
                f"{frequency_mhz:.3f} MHz",
                flush=True,
            )
        h5.attrs["completed"] = True
        h5.flush()
        return output_path
    finally:
        if h5 is not None:
            h5.close()
        if source is not None:
            try:
                source.RF_OFF()
            finally:
                source.disconnect(rf_off=False)
        if camera is not None:
            camera.disconnect()
        if ps is not None and not settings.keep_pulsestreamer_running:
            ps.stop_output()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and display settings without connecting to hardware",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    settings = SweepSettings()
    settings.validate()
    print_summary(settings, args.dry_run)
    if args.dry_run:
        return
    output = run_acquisition(settings)
    print(f"Finished: {output.resolve()}", flush=True)


if __name__ == "__main__":
    main()
