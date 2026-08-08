"""Analyze one HDF5 file produced by basic_frequency_sweep.py.

The program hides the HDF5 details and exports ordinary CSV, JSON, and PNG
files. By default it averages the full camera image. Use --roi to analyze a
smaller signal region in camera pixel coordinates.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import h5py
import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def newest_h5(directory: Path) -> Path:
    files = sorted(directory.glob("*.h5"), key=lambda path: path.stat().st_mtime)
    if not files:
        raise FileNotFoundError(f"No HDF5 file found under {directory}")
    return files[-1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "h5_path",
        nargs="?",
        type=Path,
        help="Input HDF5 file; default is the newest basic-sweep file",
    )
    parser.add_argument(
        "--roi",
        nargs=4,
        type=int,
        metavar=("X_START", "X_STOP", "Y_START", "Y_STOP"),
        help="Half-open camera ROI; default is the complete image",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Output directory; default is <h5_stem>_analysis beside the H5",
    )
    parser.add_argument(
        "--edge-fraction",
        type=float,
        default=0.10,
        help="Fraction of points at each frequency edge used for baseline fitting",
    )
    parser.add_argument(
        "--smooth-points",
        type=int,
        default=5,
        help="Odd moving-average window used for peak and noise estimates",
    )
    return parser.parse_args()


def validate_roi(
    roi: tuple[int, int, int, int] | None,
    height: int,
    width: int,
) -> tuple[int, int, int, int]:
    if roi is None:
        return 0, width, 0, height
    x_start, x_stop, y_start, y_stop = map(int, roi)
    if not (0 <= x_start < x_stop <= width):
        raise ValueError(f"ROI x range must satisfy 0 <= start < stop <= {width}")
    if not (0 <= y_start < y_stop <= height):
        raise ValueError(f"ROI y range must satisfy 0 <= start < stop <= {height}")
    return x_start, x_stop, y_start, y_stop


def moving_average(values: np.ndarray, window: int) -> np.ndarray:
    window = int(window)
    if window < 1 or window % 2 == 0:
        raise ValueError("smooth-points must be a positive odd integer")
    if window == 1:
        return values.astype(float, copy=True)
    padding = window // 2
    padded = np.pad(values, padding, mode="edge")
    kernel = np.full(window, 1.0 / window)
    return np.convolve(padded, kernel, mode="valid")


def interpolate_crossing(
    frequency: np.ndarray,
    response: np.ndarray,
    target: float,
    reverse: bool = False,
) -> float:
    if reverse:
        frequency = frequency[::-1]
        response = response[::-1]
    crossings = np.flatnonzero(np.diff(np.signbit(response - target)))
    if not len(crossings):
        return float("nan")
    index = int(crossings[0])
    x_pair = np.asarray([frequency[index], frequency[index + 1]], dtype=float)
    y_pair = np.asarray([response[index], response[index + 1]], dtype=float)
    order = np.argsort(y_pair)
    return float(np.interp(target, y_pair[order], x_pair[order]))


def calculate_metrics(
    frequency: np.ndarray,
    raw_curve: np.ndarray,
    edge_fraction: float,
    smooth_points: int,
) -> dict:
    if not 0.02 <= edge_fraction <= 0.40:
        raise ValueError("edge-fraction must be between 0.02 and 0.40")
    count = len(frequency)
    edge_count = max(3, int(round(count * edge_fraction)))
    edge_mask = np.zeros(count, dtype=bool)
    edge_mask[:edge_count] = True
    edge_mask[-edge_count:] = True

    smoothed = moving_average(raw_curve, smooth_points)
    coefficients = np.polyfit(frequency[edge_mask], smoothed[edge_mask], 1)
    baseline = np.polyval(coefficients, frequency)
    response = smoothed - baseline
    peak_index = int(np.argmax(response))
    amplitude = float(response[peak_index])
    half_amplitude = amplitude / 2.0
    left = interpolate_crossing(
        frequency[: peak_index + 1],
        response[: peak_index + 1],
        half_amplitude,
        reverse=True,
    )
    right = interpolate_crossing(
        frequency[peak_index:], response[peak_index:], half_amplitude
    )
    fwhm = float(right - left) if np.isfinite(left) and np.isfinite(right) else None

    residual = raw_curve[edge_mask] - smoothed[edge_mask]
    median = float(np.median(residual))
    noise = float(1.4826 * np.median(np.abs(residual - median)))
    snr = float(amplitude / noise) if noise > 0 else None
    return {
        "smoothed": smoothed,
        "baseline": baseline,
        "response": response,
        "peak_index": peak_index,
        "peak_frequency_mhz": float(frequency[peak_index]),
        "peak_amplitude_r": amplitude,
        "fwhm_mhz": fwhm,
        "noise_r": noise,
        "snr": snr,
        "baseline_edge_points_per_side": edge_count,
    }


def load_frequency_response(
    path: Path,
    requested_roi: tuple[int, int, int, int] | None,
) -> dict:
    with h5py.File(path, "r") as h5:
        required = ("frequencies_mhz", "r_cube", "valid_mask")
        missing = [name for name in required if name not in h5]
        if missing:
            raise KeyError(f"Missing required HDF5 datasets: {missing}")
        cube = h5["r_cube"]
        if cube.ndim != 3:
            raise ValueError(f"Expected r_cube[frequency,y,x], got {cube.shape}")
        frequency_all = np.asarray(h5["frequencies_mhz"], dtype=float)
        valid = np.asarray(h5["valid_mask"], dtype=bool)
        indices = np.flatnonzero(valid)
        if not len(indices):
            raise ValueError("The HDF5 valid_mask contains no completed points")
        height, width = int(cube.shape[1]), int(cube.shape[2])
        roi = validate_roi(requested_roi, height, width)
        x_start, x_stop, y_start, y_stop = roi
        curve = np.empty(len(indices), dtype=float)
        for output_index, source_index in enumerate(indices):
            frame = np.asarray(
                cube[int(source_index), y_start:y_stop, x_start:x_stop],
                dtype=np.float32,
            )
            curve[output_index] = float(np.mean(frame, dtype=np.float64))
        attributes = {
            key: value.item() if isinstance(value, np.generic) else value
            for key, value in h5.attrs.items()
        }
        return {
            "frequency": frequency_all[indices],
            "curve": curve,
            "indices": indices,
            "roi": roi,
            "image_shape": (height, width),
            "attributes": attributes,
        }


def load_peak_map(path: Path, source_index: int) -> np.ndarray:
    with h5py.File(path, "r") as h5:
        return np.asarray(h5["r_cube"][source_index], dtype=np.float32)


def write_csv(
    output: Path,
    frequency: np.ndarray,
    raw_curve: np.ndarray,
    metrics: dict,
) -> None:
    with (output / "frequency_response.csv").open(
        "w", newline="", encoding="utf-8"
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "frequency_mhz",
                "roi_mean_r",
                "smoothed_r",
                "baseline_r",
                "baseline_corrected_r",
            ]
        )
        writer.writerows(
            zip(
                frequency,
                raw_curve,
                metrics["smoothed"],
                metrics["baseline"],
                metrics["response"],
            )
        )


def make_plots(
    output: Path,
    frequency: np.ndarray,
    raw_curve: np.ndarray,
    metrics: dict,
    peak_map: np.ndarray,
    roi: tuple[int, int, int, int],
) -> None:
    figure, axes = plt.subplots(2, 1, figsize=(9, 7), sharex=True, constrained_layout=True)
    axes[0].plot(frequency, raw_curve, lw=1.0, label="ROI mean, unnormalized")
    axes[0].plot(frequency, metrics["smoothed"], lw=1.4, label="moving average")
    axes[0].plot(frequency, metrics["baseline"], "--", lw=1.1, label="linear baseline")
    axes[0].set_ylabel("Corrected R")
    axes[0].legend()
    axes[0].grid(alpha=0.2)
    axes[1].plot(frequency, metrics["response"], lw=1.4)
    axes[1].axvline(metrics["peak_frequency_mhz"], color="tab:red", ls="--")
    axes[1].set_xlabel("Microwave frequency (MHz)")
    axes[1].set_ylabel("Baseline-corrected R")
    axes[1].grid(alpha=0.2)
    figure.savefig(output / "frequency_response.png", dpi=200)
    plt.close(figure)

    x_start, x_stop, y_start, y_stop = roi
    figure, axis = plt.subplots(figsize=(8, 6), constrained_layout=True)
    image = axis.imshow(peak_map, origin="upper", cmap="magma")
    rectangle = plt.Rectangle(
        (x_start, y_start),
        x_stop - x_start,
        y_stop - y_start,
        fill=False,
        edgecolor="cyan",
        linewidth=1.5,
    )
    axis.add_patch(rectangle)
    axis.set(
        title=f"R map at {metrics['peak_frequency_mhz']:.3f} MHz",
        xlabel="Camera X (px)",
        ylabel="Camera Y (px)",
    )
    figure.colorbar(image, ax=axis, label="Corrected R")
    figure.savefig(output / "peak_spatial_map.png", dpi=200)
    plt.close(figure)


def json_safe(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def main() -> None:
    args = parse_args()
    default_data_dir = Path("data") / "paper_basic_frequency_sweep"
    source = (args.h5_path or newest_h5(default_data_dir)).resolve()
    output = (
        args.output_dir or source.parent / f"{source.stem}_analysis"
    ).resolve()
    output.mkdir(parents=True, exist_ok=True)

    loaded = load_frequency_response(source, tuple(args.roi) if args.roi else None)
    metrics = calculate_metrics(
        loaded["frequency"],
        loaded["curve"],
        args.edge_fraction,
        args.smooth_points,
    )
    peak_source_index = int(loaded["indices"][metrics["peak_index"]])
    peak_map = load_peak_map(source, peak_source_index)
    write_csv(output, loaded["frequency"], loaded["curve"], metrics)
    make_plots(
        output,
        loaded["frequency"],
        loaded["curve"],
        metrics,
        peak_map,
        loaded["roi"],
    )

    summary = {
        "source_file": str(source),
        "valid_frequency_points": int(len(loaded["frequency"])),
        "frequency_start_mhz": float(loaded["frequency"][0]),
        "frequency_end_mhz": float(loaded["frequency"][-1]),
        "roi_x_start": loaded["roi"][0],
        "roi_x_stop": loaded["roi"][1],
        "roi_y_start": loaded["roi"][2],
        "roi_y_stop": loaded["roi"][3],
        "peak_frequency_mhz": metrics["peak_frequency_mhz"],
        "peak_amplitude_r": metrics["peak_amplitude_r"],
        "fwhm_mhz": metrics["fwhm_mhz"],
        "noise_r": metrics["noise_r"],
        "snr": metrics["snr"],
        "hdf5_attributes": {
            key: json_safe(value) for key, value in loaded["attributes"].items()
        },
    }
    (output / "analysis_summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    print(json.dumps({key: value for key, value in summary.items() if key != "hdf5_attributes"}, indent=2))
    print(f"Output: {output}")


if __name__ == "__main__":
    main()
