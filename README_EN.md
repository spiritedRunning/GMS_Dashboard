# Google GMS/xTS Real-time Progress Dashboard

[简体中文](README.md) | [English](README_EN.md)

A lightweight, zero-dependency (Python standard library + Vanilla HTML/CSS/JS) **Google GMS / xTS real-time monitoring dashboard** for tracking **CTS, CTS-on-GSI, VTS, STS, and GTS** test progress, execution stage pipelines, module breakdowns, history reports, and remote test hosts.

## Live Preview

![Google GMS/xTS Real-time Progress Dashboard (English)](docs/preview-en.jpg)

---

## Key Features

- **Automatic xTS Suite Discovery**
  - Automatically scans `CTS`, `CTS-on-GSI`, `VTS`, `STS`, and `GTS` installations and archived results under `gms_root`.
  - Automatically distinguishes `run cts-on-gsi` processes and `suite_plan="cts-on-gsi"` XML reports running from a shared `cts-tradefed` directory.
  - Supports both **OLC mode** (`AtsConsole` + `tf_test_module_results`) and **Classic mode** (`CompatibilityConsole` logs).
- **Real-time Progress & Large-Module Aggregation**
  - Incrementally parses rotated Tradefed logs with configurable auto-refresh (`5s / 8s / 10s / Off`) for overall progress, elapsed time, pass rate, and `Passed / Failed / Assumption Failure / Ignored` counts.
  - Aggregates multi-sub-suite / multi-batch modules (such as `CtsDeqpTestCases`) and estimates total case counts from learned historical baselines.
- **Execution Stage Pipeline**
  - Visualizes **`SETUP → STATIC_XTS → MCTS → MOBLY → TEARDOWN`** stage status and durations, highlighting `TEARDOWN` upon final XML archival.
- **Live ADB Device Status Bar**
  - Displays connected device serials, `user / userdebug` build type, Root status, `ro.system.build.fingerprint`, and **Google GSI** detection badges.
- **Direct HTML Report Links & Failure Reason Inspection**
  - Provides one-click access to **`All result report ↗`** (`test_result.html`), **`Failure result report ↗`** (`test_result_failures_suite.html`), and per-module **`Report ↗`** (`module_reports/*.html`).
  - Supports status filters (`All / Running / Failed / Incomplete / Passed`), search, and pagination (`20 / 50 / 100 / Show All`). For `Incomplete` modules that failed during `TargetPreparer` before running any test cases (`Total = 0`), click **`Reason ▾`** to expand the `<Reason>` stack trace directly from `test_result.xml`.
- **History Reports & Setup Guide**
  - **History Reports** consolidates archived XML `RESULT` entries and OLC stage records with bidirectional suite filtering, failure summaries, HTML jumps, and list deletion (`history_reports.json`).
  - **Setup Guide** includes quick-reference package, device configuration, and command tips for CTS, CTS-on-GSI, VTS, STS, and GTS.
- **Multi-Node Monitoring & Bilingual UI**
  - Switch between local and remote test hosts (`IP` or `user@IP`, using remote `:8765` HTTP with automatic SSH fallback) and save frequent nodes in a dropdown.
  - Instant **`中文 / EN`** language toggle at the top-right corner.

---

## Project Structure

```text
gms-monitor/
├── server.py            # HTTP server & remote node proxy (Python ThreadingHTTPServer)
├── xts_collector.py     # Suite discovery, process detection, log & XML result parser
├── start.sh             # Daemon helper script (start / stop / status)
├── static/
│   ├── index.html       # Dashboard HTML layout
│   ├── style.css        # Dark-tech styling & responsive layout
│   ├── app.js           # Frontend state, charts, pagination & i18n
│   └── hero-banner.jpg  # Header banner background
├── tests/
│   └── test_collector.py
├── README.md
└── README_EN.md
```

---

## Quick Start

### Requirements
- Python **3.8+** (no third-party `pip` packages required)
- `adb` available in `PATH` (optional, for live device status bar)

### Run the Server

Place `gms-monitor/` inside your GMS workspace (e.g. `~/GMS/gms-monitor`; by default `--gms-root` points to the parent directory):

```bash
# Option 1: Using start.sh (background daemon on port 8765)
./start.sh start 8765
./start.sh status
./start.sh stop

# Option 2: Direct execution with custom root & port
python3 server.py --host 0.0.0.0 --port 8765 --gms-root /path/to/GMS
```

Open in your browser:
- Local: `http://127.0.0.1:8765`
- Remote: `http://<host-ip>:8765`

---

## Common xTS Run Commands

Once the dashboard is running, start tests from the corresponding suite's `tools/` directory and progress will be detected automatically:

```bash
# CTS
./cts-tradefed
> run cts -s <serial>

# CTS-on-GSI (reusing the CTS runner)
./cts-tradefed
> run cts-on-gsi -s <serial>

# VTS / STS / GTS
./vts-tradefed   # > run vts -s <serial>
./sts-tradefed   # > run sts-dynamic-full -s <serial>
./gts-tradefed   # > run gts -s <serial>

# Retry only failed / incomplete modules
> list results
> run retry --retry <session_id> -s <serial>
```
