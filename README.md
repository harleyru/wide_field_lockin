# Minimal PS-square ODMR acquisition example

A minimal, self-contained example that acquires a microwave-frequency sweep
with a wide-field lock-in camera (widefield ODMR / NV RF spectrum analyzer).
It is the smallest practical acquisition used with the setup described in the
accompanying paper, plus an analysis script that exports plain CSV/JSON/PNG
results from the recorded HDF5 file.

## Devices

- **Lock-in camera:** Heliotis heliCam C4
- **Microwave source:** CEYEAR 1466L-V
- **Pulse generator:** Swabian Instruments Pulse Streamer 8/2

No motion stage is required; the example measures at a fixed position.

## Timing and connections

- PulseStreamer channel 0: AOM enable, continuously high.
- PulseStreamer channel 6: 1 kHz, 50% duty microwave gate signal.
- PulseStreamer channel 2: camera reference, connected to camera `RTIO6`.
- PulseStreamer channel 3: camera RecordingStart, connected to camera `RTIO7`.
- CEYEAR RF output: connected to the coplanar waveguide/microwave antenna.

The stored response is calculated after an RF-off background measurement:

```text
R = sqrt((mean(I_on) - mean(I_off))^2
       + (mean(Q_on) - mean(Q_off))^2)
```

## Installation

Python 3.10+ with the packages in `requirements.txt`:

```powershell
pip install -r requirements.txt
```

### Camera driver

The heliCam C4 is accessed through GenICam. Install the Heliotis SDK (it
ships the GenTL producer, a `.cti` file) and point the environment variable
`DIAPHUS_GENTL64_FILE` at that file, for example:

```powershell
$env:DIAPHUS_GENTL64_FILE = "C:\Program Files\Heliotis\...\TLSimu64.cti"
```

Without this variable the camera class refuses to start.

## Local hardware configuration

Instrument addresses are laboratory-specific and are never committed. Copy
the public template once:

```powershell
Copy-Item hardware_settings.example.py local_hardware_settings.py
```

Then edit `local_hardware_settings.py` and enter the CEYEAR VISA resource and
the PulseStreamer IP address. This local file is ignored by Git (see
`.gitignore`).

Alternatively, the environment variables `ODMR_CEYEAR_RESOURCE` and
`ODMR_PULSESTREAMER_IP` override the local file when set.

## Run the example

From this folder:

```powershell
python basic_frequency_sweep.py --dry-run   # validate settings, no hardware
python basic_frequency_sweep.py             # full acquisition
```

Default example settings:

- CEYEAR power: 7.5 dBm
- Microwave frequency: 2360–2520 MHz
- Frequency step: 1 MHz
- Camera sensitivity: 0.5
- Camera periods: 10
- Camera frames: 20
- Camera reference: 1 kHz from PulseStreamer
- Full camera pattern saved

The example writes one HDF5 file under `data/paper_basic_frequency_sweep/`.
After acquisition, the CEYEAR RF output is turned off. The PulseStreamer
output is intentionally left running, matching the laboratory workflow.

## Analyze an HDF5 file

Analyze the newest file without writing any h5py code:

```powershell
python analyze_frequency_sweep.py
```

Analyze a specified file and camera ROI. ROI bounds use half-open Python
coordinates: `x_start x_stop y_start y_stop`.

```powershell
python analyze_frequency_sweep.py path/to/measurement.h5 --roi 350 430 130 210
```

The analysis creates:

- `frequency_response.csv`
- `analysis_summary.json`
- `frequency_response.png`
- `peak_spatial_map.png`

## Layout

```
basic_frequency_sweep.py       acquisition script (settings at the top)
analyze_frequency_sweep.py     HDF5 -> CSV/JSON/PNG analysis
hardware/C4Camera_hardware.py  heliCam C4 raw-I/Q interface
hardware/Ceyear1466_Hardware.py CEYEAR 1466 VISA driver
hardware/pulser_hardware.py    Pulse Streamer sequence helper
hardware_settings.py           configuration loader (env vars / local file)
hardware_settings.example.py   template for local_hardware_settings.py
```

## Citation

If you use this code, please cite the accompanying paper (reference will be
added upon publication).

## License

[MIT + NO CLAUDE License (MITNC-1.0)](LICENSE).
