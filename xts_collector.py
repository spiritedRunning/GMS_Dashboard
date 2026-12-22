#!/usr/bin/env python3
"""Data collector and parser for GMS/xTS (CTS, VTS, STS, GTS, etc.) test runs."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


KNOWN_XTS_SUITES = [
    ("cts", "CTS", "Compatibility Test Suite"),
    ("cts-on-gsi", "CTS-on-GSI", "CTS on GSI"),
    ("vts", "VTS", "Vendor Test Suite"),
    ("sts", "STS", "Security Test Suite"),
    ("gts", "GTS", "GMS Test Suite"),
]

# Prior baseline totals for huge multi-batch modules when no local history exists yet
DEFAULT_MODULE_BASELINES: Dict[str, int] = {
    "cts::arm64-v8a CtsDeqpTestCases": 2936634,
}

# Regex patterns for Tradefed logs
RE_TOTAL_MODULES = re.compile(r"\[Total Unique Modules\s*=\s*(\d+)\]")
RE_RUNNING_MODULE = re.compile(r"Running module\s+(.+)$")
RE_MODULE_LISTENER = re.compile(
    r"^(\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+I/ModuleListener:\s+\[(\d+)/(\d+)\]\s+(\S+)\s+(.+?)\s+(PASSED|FAILED|FAILURE|IGNORED|ASSUMPTION_FAILURE)(?::|\s|$)"
)
RE_TEST_STARTED = re.compile(
    r"^(\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+D/ModuleListener:\s+ModuleListener\.testStarted\((.+?)\)\s+on\s+(\S+)"
)
RE_XTS_SUITE_DIR = re.compile(r"^android-([a-z0-9_-]+?)(?:-\d|_|$)", re.IGNORECASE)


@dataclass
class IncrementalLogStats:
    """Cached incremental stats for a single tradefed log file."""

    inode: int
    offset: int = 0
    passed: int = 0
    failed: int = 0
    ignored: int = 0
    assumption_failure: int = 0
    last_case_done: int = 0
    last_case_total: int = 0
    last_case_name: str = ""
    last_case_status: str = ""
    last_case_time: str = ""
    last_device: str = ""
    current_module_hint: str = ""
    current_tf_module: str = ""
    session_mtime: float = 0.0
    file_mtime: float = 0.0
    # Per-module -> per-sub_suite aggregation
    # sub_suites[mod_id][sub_name] = {passed, failed, ignored, assumption_failure,
    #   batches_seq: [[first_done, last_done, total], ...]}
    module_subs: Dict[str, Dict[str, Dict[str, Any]]] = field(default_factory=dict)


class XtsCollector:
    """Collects live and historical test progress across all xTS suites under GMS root."""

    def __init__(
        self,
        gms_root: Optional[str | Path] = None,
        tmp_root: str | Path = "/tmp",
        data_dir: Optional[str | Path] = None,
    ) -> None:
        self.tmp_root = Path(tmp_root)
        self.gms_root = self._resolve_gms_root(gms_root)
        self.data_dir = self._resolve_data_dir(data_dir)
        self._cache_file = self.tmp_root / f".gms_monitor_log_cache_v3_{os.getuid()}.json"
        self._history_file = self.data_dir / "history_reports.json"
        self._log_cache: Dict[str, IncrementalLogStats] = self._load_log_cache()
        self._xml_cache: Dict[str, Tuple[float, int, Dict[str, Any]]] = {}
        self._pb_cache: Dict[str, Tuple[float, int, Dict[str, Any]]] = {}

    def _resolve_data_dir(self, data_dir: Optional[str | Path]) -> Path:
        if data_dir:
            p = Path(data_dir).expanduser().resolve()
            p.mkdir(parents=True, exist_ok=True)
            return p
        try:
            here = Path(__file__).resolve().parent
            if here.is_dir() and str(here) != "/":
                return here
        except Exception:
            pass
        candidate = self.gms_root / "gms-monitor"
        if candidate.is_dir():
            return candidate
        return self.tmp_root

    def _resolve_gms_root(self, gms_root: Optional[str | Path]) -> Path:
        if gms_root:
            return Path(gms_root).expanduser().resolve()
        for candidate in (Path("~/AI_Robot/GMS"), Path("~/GMS")):
            p = candidate.expanduser()
            if p.is_dir():
                return p.resolve()
        for proc in self._detect_running_processes():
            xr = proc.get("xts_root")
            if xr:
                p = Path(xr).resolve()
                # e.g. /home/gverify/GMS/CTS/android-cts-... -> /home/gverify/GMS
                for parent in p.parents:
                    if parent.name.upper() == "GMS":
                        return parent
                return p.parent.parent if p.parent.parent.exists() else p.parent
        return Path("~/GMS").expanduser().resolve()

    def _load_log_cache(self) -> Dict[str, IncrementalLogStats]:
        cache: Dict[str, IncrementalLogStats] = {}
        try:
            if self._cache_file.is_file():
                raw = json.loads(self._cache_file.read_text(encoding="utf-8"))
                for k, v in raw.items():
                    cache[k] = IncrementalLogStats(**v)
        except Exception:
            pass
        return cache

    def _save_log_cache(self, active_session_mtime: float = 0.0) -> None:
        try:
            payload = {
                k: {
                    "inode": v.inode,
                    "offset": v.offset,
                    "passed": v.passed,
                    "failed": v.failed,
                    "ignored": v.ignored,
                    "assumption_failure": v.assumption_failure,
                    "last_case_done": v.last_case_done,
                    "last_case_total": v.last_case_total,
                    "last_case_name": v.last_case_name,
                    "last_case_status": v.last_case_status,
                    "last_case_time": v.last_case_time,
                    "last_device": v.last_device,
                    "current_module_hint": v.current_module_hint,
                    "current_tf_module": v.current_tf_module,
                    "session_mtime": v.session_mtime,
                    "file_mtime": v.file_mtime,
                    "module_subs": v.module_subs,
                }
                for k, v in self._log_cache.items()
                if Path(k).exists() or (active_session_mtime > 0 and abs(v.session_mtime - active_session_mtime) < 60)
            }
            self._cache_file.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            pass

    def _detect_running_processes(self) -> List[Dict[str, Any]]:
        """Detect active AtsConsole / CompatibilityConsole processes."""
        procs: List[Dict[str, Any]] = []
        try:
            out = subprocess.check_output(
                ["ps", "-eo", "pid,etimes,args"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
        except Exception:
            return procs

        for line in out.splitlines()[1:]:
            if "CompatibilityConsole" not in line and "AtsConsole" not in line:
                continue
            parts = line.strip().split(None, 2)
            if len(parts) < 3:
                continue
            pid_str, etimes_str, cmd = parts
            xts_type_m = re.search(r"-DXTS_TYPE=([^\s]+)", cmd)
            xts_root_m = re.search(r"-DXTS_ROOT=([^\s]+)", cmd)
            root_prop_m = re.search(r"-D([A-Z]+)_ROOT=([^\s]+)", cmd)
            xts_type = xts_type_m.group(1).lower() if xts_type_m else ""
            xts_root = xts_root_m.group(1) if xts_root_m else ""
            if not xts_type and root_prop_m:
                xts_type = root_prop_m.group(1).lower()
            if not xts_root and root_prop_m:
                xts_root = os.path.normpath(root_prop_m.group(2))
            if not xts_type:
                jar_m = re.search(r"/([a-z0-9_-]+)-tradefed\.jar", cmd, re.IGNORECASE)
                if jar_m and jar_m.group(1).lower() in {"cts", "vts", "sts", "gts", "tvts", "ats"}:
                    xts_type = jar_m.group(1).lower()
            if re.search(r"(?:^|\s)cts-on-gsi(?:\s|$)", cmd):
                xts_type = "cts-on-gsi"
            serial_m = re.search(r"(?:-s|--serial)\s+([^\s]+)", cmd)
            agent_m = re.search(
                r"-javaagent:[^=]+=([^:\s]+/tf_runtime_info):([^\s]+/tf_test_module_results)",
                cmd,
            )
            procs.append(
                {
                    "pid": int(pid_str),
                    "elapsed_sec": int(etimes_str),
                    "is_child_tf": ("CompatibilityConsole" in cmd) and bool(agent_m),
                    "xts_type": xts_type,
                    "xts_root": xts_root,
                    "serial": serial_m.group(1) if serial_m else "",
                    "runtime_info_path": agent_m.group(1) if agent_m else "",
                    "module_results_path": agent_m.group(2) if agent_m else "",
                }
            )
        return procs

    def discover_suites(self) -> List[Dict[str, Any]]:
        """Discover all installed xTS suites under gms_root plus known standard suites."""
        discovered: Dict[str, Dict[str, Any]] = {}
        for key, label, desc in KNOWN_XTS_SUITES:
            discovered[key] = {
                "id": key,
                "label": label,
                "description": desc,
                "installed": False,
                "paths": [],
                "result_count": 0,
                "is_running": False,
            }

        if self.gms_root.exists():
            for root, dirs, _ in os.walk(self.gms_root):
                depth = len(Path(root).relative_to(self.gms_root).parts)
                if depth > 4:
                    dirs[:] = []
                    continue
                if "results" in dirs and "logs" in dirs and "tools" in dirs:
                    p = Path(root)
                    suite_id = self._infer_suite_id(p)
                    if suite_id not in discovered:
                        discovered[suite_id] = {
                            "id": suite_id,
                            "label": suite_id.upper(),
                            "description": f"{suite_id.upper()} Test Suite",
                            "installed": True,
                            "paths": [],
                            "result_count": 0,
                            "is_running": False,
                        }
                    entry = discovered[suite_id]
                    entry["installed"] = True
                    entry["paths"].append(str(p))
                    results_dir = p / "results"
                    if results_dir.is_dir():
                        for item in results_dir.iterdir():
                            xml_f = item / "test_result.xml"
                            if not item.is_dir() or item.is_symlink() or not xml_f.is_file():
                                continue
                            res_suite = self._infer_result_suite_id(xml_f, suite_id)
                            if res_suite in discovered:
                                discovered[res_suite]["result_count"] += 1
                                if res_suite == "cts-on-gsi":
                                    discovered["cts-on-gsi"]["installed"] = True
                                    if str(p) not in discovered["cts-on-gsi"]["paths"]:
                                        discovered["cts-on-gsi"]["paths"].append(str(p))
                    dirs[:] = []

        procs = self._detect_running_processes()
        has_gsi_child = any(p.get("xts_type") == "cts-on-gsi" for p in procs)
        has_cts_child = any(p.get("is_child_tf") and p.get("xts_type") == "cts" for p in procs)
        for proc in procs:
            suite_id = proc.get("xts_type") or ""
            if suite_id == "cts" and not proc.get("is_child_tf") and has_gsi_child and not has_cts_child:
                continue
            if suite_id and suite_id in discovered:
                discovered[suite_id]["is_running"] = True
                if suite_id == "cts-on-gsi":
                    discovered["cts-on-gsi"]["installed"] = True
                    for cp in discovered.get("cts", {}).get("paths", []):
                        if cp not in discovered["cts-on-gsi"]["paths"]:
                            discovered["cts-on-gsi"]["paths"].append(cp)

        # Order: running first, then installed, then standard order
        order_idx = {k: i for i, (k, _, _) in enumerate(KNOWN_XTS_SUITES)}
        return sorted(
            discovered.values(),
            key=lambda s: (
                not s["is_running"],
                not s["installed"],
                order_idx.get(s["id"], 999),
                s["id"],
            ),
        )

    @staticmethod
    def _infer_suite_id(xts_tool_dir: Path) -> str:
        name = xts_tool_dir.name.lower()
        if "cts-on-gsi" in str(xts_tool_dir).lower():
            return "cts-on-gsi"
        if name.startswith("android-"):
            raw = name[len("android-") :]
            return raw.split("-")[0] if "-" in raw else raw
        parent_name = xts_tool_dir.parent.name.lower()
        for key, _, _ in KNOWN_XTS_SUITES:
            if key in parent_name:
                return key
        return name

    def _find_live_olc_runs(self, suite_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Find active or recent OLC session runs in /tmp/olc_server_gen_files."""
        olc_root = self.tmp_root / "olc_server_gen_files"
        if not olc_root.is_dir():
            return []

        procs = self._detect_running_processes()
        active_result_paths = {
            p["module_results_path"]: p for p in procs if p.get("module_results_path")
        }

        runs: List[Dict[str, Any]] = []
        for mod_file in olc_root.glob("session_*/job_gen_*/test_*/tf_test_module_results"):
            if not mod_file.is_file():
                continue
            proc = active_result_paths.get(str(mod_file))
            # Determine suite type from parent job dir or running proc
            job_dir_name = mod_file.parent.parent.name.lower()
            inferred_suite = "cts"
            if proc and proc.get("xts_type"):
                inferred_suite = proc["xts_type"]
            else:
                for k, _, _ in KNOWN_XTS_SUITES:
                    if k in job_dir_name:
                        inferred_suite = k
                        break
            if suite_id and inferred_suite != suite_id:
                continue

            runtime_file = mod_file.parent / "tf_runtime_info"
            runtime_data = self._read_json_safe(runtime_file) or {}
            invocations = runtime_data.get("invocations") or []
            inv = invocations[0] if invocations else {}
            is_running = bool(proc)
            test_out_file = mod_file.parent / "test_output.txt"
            device_ids = inv.get("deviceIds") or ([proc["serial"]] if proc and proc.get("serial") else [])
            if not device_ids:
                device_ids = self._extract_devices_from_olc_output(test_out_file)
            mtime = max(
                mod_file.stat().st_mtime,
                test_out_file.stat().st_mtime if test_out_file.is_file() else 0.0,
            )

            stage = (
                "MCTS"
                if "mcts" in job_dir_name
                else ("STATIC_XTS" if "static_xts" in job_dir_name else ("MOBLY" if "mobly" in job_dir_name else ""))
            )
            runs.append(
                {
                    "run_id": f"live:{mod_file.parent.name}",
                    "suite_id": inferred_suite,
                    "stage": stage,
                    "is_live": True,
                    "is_running": is_running,
                    "mod_file": str(mod_file),
                    "runtime_file": str(runtime_file),
                    "session_dir": str(mod_file.parent.parent.parent),
                    "device_ids": device_ids,
                    "status_text": inv.get("status", ""),
                    "error_message": inv.get("errorMessage", ""),
                    "elapsed_sec": proc["elapsed_sec"] if proc else 0,
                    "mtime": mtime,
                }
            )

        runs.sort(key=lambda r: (not r["is_running"], -r["mtime"]))
        return runs

    @staticmethod
    def _extract_devices_from_olc_output(path: Path) -> List[str]:
        """Fallback: extract device serial(s) from OLC test_output.txt when tf_runtime_info is cleared."""
        if not path.is_file():
            return []
        try:
            with path.open("r", encoding="utf-8", errors="replace") as f:
                head = f.read(4096)
        except OSError:
            return []
        devices: List[str] = []
        m = re.search(r"on device\(s\)\s+\[([^\]]+)\]", head)
        if m:
            for item in m.group(1).split(","):
                s = item.strip()
                if s and s not in devices:
                    devices.append(s)
        if not devices:
            for m2 in re.finditer(r"^\s*\+\s*Device:\s*(\S+)", head, re.MULTILINE):
                s = m2.group(1).strip()
                if s and s not in devices:
                    devices.append(s)
        return devices

    @staticmethod
    def _read_json_safe(path: Path) -> Optional[Dict[str, Any]]:
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            if not text:
                return None
            return json.loads(text)
        except Exception:
            return None

    def _find_matching_xts_log_dir(self, suite_paths: List[str], run_mtime: float) -> Optional[Path]:
        """Find the xts_tf_output.log file closest to the active OLC run."""
        best_file: Optional[Path] = None
        best_score = float("inf")
        for sp in suite_paths:
            logs_dir = Path(sp) / "logs"
            if not logs_dir.is_dir():
                continue
            for tf_log in logs_dir.glob("*/inv_*/TradefedTest_*/xts_tf_output.log"):
                try:
                    st = tf_log.stat()
                except OSError:
                    continue
                diff = abs(st.st_mtime - run_mtime)
                if diff < best_score:
                    best_score = diff
                    best_file = tf_log
        return best_file

    def _parse_xts_tf_output_meta(self, tf_log: Optional[Path]) -> Dict[str, Any]:
        """Extract total modules, start time, and current running module from xts_tf_output.log."""
        meta: Dict[str, Any] = {
            "total_modules": 0,
            "current_module_from_log": "",
            "started_at": "",
            "elapsed_sec": 0,
            "log_path": str(tf_log) if tf_log else "",
        }
        if not tf_log or not tf_log.is_file():
            return meta
        try:
            with tf_log.open("r", encoding="utf-8", errors="replace") as f:
                # Read head for total modules
                head_lines = []
                for _ in range(120):
                    line = f.readline()
                    if not line:
                        break
                    head_lines.append(line)
                    if not meta["started_at"] and re.match(r"^\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}", line):
                        meta["started_at"] = line[:14]
                    m = RE_TOTAL_MODULES.search(line)
                    if m:
                        meta["total_modules"] = int(m.group(1))

                # Read tail for latest running module
                f.seek(0, os.SEEK_END)
                size = f.tell()
                tail_pos = max(0, size - 256 * 1024)
                f.seek(tail_pos)
                tail_text = f.read()
                for line in reversed(tail_text.splitlines()):
                    if not meta["current_module_from_log"]:
                        m = RE_RUNNING_MODULE.search(line)
                        if m:
                            meta["current_module_from_log"] = m.group(1).strip()
                    if not meta["elapsed_sec"]:
                        em = re.search(r"with elapsed time\s+(\d+)\s+ms", line)
                        if em:
                            meta["elapsed_sec"] = int(em.group(1)) // 1000
                    if meta["current_module_from_log"] and meta["elapsed_sec"]:
                        break
        except Exception:
            pass
        return meta

    def _parse_live_tradefed_logs(self, min_mtime: float) -> Dict[str, Any]:
        """Incrementally parse /tmp/tradefed_log_*.txt modified since run start."""
        summary = {
            "passed": 0,
            "failed": 0,
            "ignored": 0,
            "assumption_failure": 0,
            "last_case_done": 0,
            "last_case_total": 0,
            "last_case_name": "",
            "last_case_status": "",
            "last_case_time": "",
            "current_module_hint": "",
            "active_log_file": "",
            "module_subs": {},
        }
        log_files = []
        existing_keys = set()
        for p in self.tmp_root.glob("tradefed_log_*.txt"):
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_mtime >= min_mtime - 600:
                log_files.append((st.st_mtime, st.st_ino, p))
                existing_keys.add(str(p))

        # Include rotated-out (deleted) log entries cached from the same active session
        archived_entries: List[Tuple[float, str, IncrementalLogStats]] = []
        for k, v in list(self._log_cache.items()):
            if k not in existing_keys and abs(v.session_mtime - min_mtime) < 60:
                archived_entries.append((v.file_mtime, k, v))

        if not log_files and not archived_entries:
            return summary

        log_files.sort(key=lambda x: x[0])
        archived_entries.sort(key=lambda x: x[0])
        latest_path = str(log_files[-1][2]) if log_files else ""
        summary["active_log_file"] = latest_path

        running_tf_module = ""
        for _, _, archived in archived_entries:
            if archived.current_tf_module:
                running_tf_module = archived.current_tf_module
            summary["passed"] += archived.passed
            summary["failed"] += archived.failed
            summary["ignored"] += archived.ignored
            summary["assumption_failure"] += archived.assumption_failure
            for mod_k, subs_map in archived.module_subs.items():
                dst_mod = summary["module_subs"].setdefault(mod_k, {})
                for sub_k, s in subs_map.items():
                    seq = [list(b) for b in s.get("batches_seq", [])]
                    if sub_k not in dst_mod:
                        dst_mod[sub_k] = {
                            "name": sub_k,
                            "passed": s["passed"],
                            "failed": s["failed"],
                            "ignored": s["ignored"],
                            "assumption_failure": s["assumption_failure"],
                            "batches_seq": seq,
                        }
                    else:
                        d = dst_mod[sub_k]
                        d["passed"] += s["passed"]
                        d["failed"] += s["failed"]
                        d["ignored"] += s["ignored"]
                        d["assumption_failure"] += s["assumption_failure"]
                        if seq and d["batches_seq"]:
                            prev_b = d["batches_seq"][-1]
                            first_b = seq[0]
                            if first_b[2] == prev_b[2] and first_b[0] > prev_b[1]:
                                prev_b[1] = first_b[1]
                                d["batches_seq"].extend(seq[1:])
                            else:
                                d["batches_seq"].extend(seq)
                        else:
                            d["batches_seq"].extend(seq)

        for mtime, ino, p in log_files:
            key = str(p)
            cached = self._log_cache.get(key)
            if cached is None or cached.inode != ino:
                cached = IncrementalLogStats(
                    inode=ino,
                    current_tf_module=running_tf_module,
                    session_mtime=min_mtime,
                    file_mtime=mtime,
                )
                self._log_cache[key] = cached
            else:
                cached.session_mtime = min_mtime
                cached.file_mtime = mtime
                if not cached.current_tf_module and running_tf_module:
                    cached.current_tf_module = running_tf_module
            try:
                with p.open("r", encoding="utf-8", errors="replace") as f:
                    f.seek(cached.offset)
                    for line in f:
                        rm = RE_RUNNING_MODULE.search(line)
                        if rm:
                            cached.current_tf_module = rm.group(1).strip()
                            continue
                        m = RE_MODULE_LISTENER.match(line)
                        if not m:
                            continue
                        ts, done_s, total_s, dev, rest, status = m.groups()
                        done_i = int(done_s)
                        total_i = int(total_s)
                        if status == "PASSED":
                            cached.passed += 1
                        elif status in ("FAILED", "FAILURE"):
                            cached.failed += 1
                        elif status == "IGNORED":
                            cached.ignored += 1
                        elif status == "ASSUMPTION_FAILURE":
                            cached.assumption_failure += 1
                        cached.last_case_time = ts
                        cached.last_case_done = done_i
                        cached.last_case_total = total_i
                        cached.last_device = dev
                        cached.last_case_status = status
                        rest_s = rest.strip()
                        cached.last_case_name = rest_s

                        parts = rest_s.split()
                        sub_name = ""
                        if len(parts) >= 3 and parts[0] in ("arm64-v8a", "armeabi-v7a", "x86_64"):
                            sub_name = f"{parts[0]} {parts[1]}"
                            cached.current_module_hint = sub_name
                            cached.last_case_name = parts[-1]
                        else:
                            cached.last_case_name = parts[-1] if parts else rest_s

                        # Attribute to active module (fallback to CtsDeqpTestCases if dEQP line precedes Running module)
                        mod_key = cached.current_tf_module
                        if not mod_key and sub_name and "dEQP" in sub_name:
                            abi = sub_name.split()[0]
                            mod_key = f"{abi} CtsDeqpTestCases"
                        if mod_key:
                            sub_key = sub_name or mod_key
                            mod_dict = cached.module_subs.setdefault(mod_key, {})
                            sub = mod_dict.get(sub_key)
                            if sub is None:
                                sub = {
                                    "name": sub_key,
                                    "passed": 0,
                                    "failed": 0,
                                    "ignored": 0,
                                    "assumption_failure": 0,
                                    "batches_seq": [[done_i, done_i, total_i]],
                                }
                                mod_dict[sub_key] = sub
                            else:
                                last_b = sub["batches_seq"][-1]
                                # New batch if counter resets or batch total changes
                                if done_i < last_b[1] or (total_i != last_b[2] and last_b[2] > 0):
                                    sub["batches_seq"].append([done_i, done_i, total_i])
                                else:
                                    last_b[1] = done_i
                            if status == "PASSED":
                                sub["passed"] += 1
                            elif status in ("FAILED", "FAILURE"):
                                sub["failed"] += 1
                            elif status == "IGNORED":
                                sub["ignored"] += 1
                            elif status == "ASSUMPTION_FAILURE":
                                sub["assumption_failure"] += 1
                    cached.offset = f.tell()
            except OSError:
                continue

            if cached.current_tf_module:
                running_tf_module = cached.current_tf_module

            summary["passed"] += cached.passed
            summary["failed"] += cached.failed
            summary["ignored"] += cached.ignored
            summary["assumption_failure"] += cached.assumption_failure

            # Merge module_subs across rotated log files, stitching batches that span file boundaries
            for mod_k, subs_map in cached.module_subs.items():
                dst_mod = summary["module_subs"].setdefault(mod_k, {})
                for sub_k, s in subs_map.items():
                    seq = [list(b) for b in s.get("batches_seq", [])]
                    if sub_k not in dst_mod:
                        dst_mod[sub_k] = {
                            "name": sub_k,
                            "passed": s["passed"],
                            "failed": s["failed"],
                            "ignored": s["ignored"],
                            "assumption_failure": s["assumption_failure"],
                            "batches_seq": seq,
                        }
                    else:
                        d = dst_mod[sub_k]
                        d["passed"] += s["passed"]
                        d["failed"] += s["failed"]
                        d["ignored"] += s["ignored"]
                        d["assumption_failure"] += s["assumption_failure"]
                        if seq and d["batches_seq"]:
                            prev_b = d["batches_seq"][-1]
                            first_b = seq[0]
                            # Stitch if same batch total and counter continues forward across file boundary
                            if first_b[2] == prev_b[2] and first_b[0] > prev_b[1]:
                                prev_b[1] = first_b[1]
                                d["batches_seq"].extend(seq[1:])
                            else:
                                d["batches_seq"].extend(seq)
                        else:
                            d["batches_seq"].extend(seq)

        for mod_k, subs_map in summary["module_subs"].items():
            for sub_k, d in subs_map.items():
                seq = d.pop("batches_seq", [])
                d["batches"] = len(seq)
                d["completed"] = d["passed"] + d["failed"] + d["ignored"] + d["assumption_failure"]
                d["expected"] = sum(b[2] for b in seq)
                d["cur_batch_done"] = seq[-1][1] if seq else 0
                d["cur_batch_total"] = seq[-1][2] if seq else 0

        self._save_log_cache(active_session_mtime=min_mtime)
        latest_cached = self._log_cache.get(latest_path)
        if latest_cached:
            summary["last_case_done"] = latest_cached.last_case_done
            summary["last_case_total"] = latest_cached.last_case_total
            summary["last_case_name"] = latest_cached.last_case_name
            summary["last_case_status"] = latest_cached.last_case_status
            summary["last_case_time"] = latest_cached.last_case_time
            summary["current_module_hint"] = latest_cached.current_module_hint

        return summary

    def _collect_session_pipeline(
        self,
        session_dir: Path,
        active_runs_map: Dict[str, Dict[str, Any]],
        suite_paths: List[str],
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Inspect all job_gen_* directories under an OLC session to build stage pipeline & total time."""
        if not session_dir.is_dir():
            return [], 0

        stages: List[Dict[str, Any]] = []
        earliest_ts: Optional[float] = None
        latest_end_ts: Optional[float] = None
        any_running = False

        for job_dir in session_dir.iterdir():
            if not job_dir.is_dir() or not job_dir.name.startswith("job_gen_"):
                continue
            dname = job_dir.name
            dlower = dname.lower()
            if "setup" in dlower:
                order, key, label, desc = 1, "SETUP", "SETUP", "环境与动态下载"
            elif "static_xts" in dlower:
                order, key, label, desc = 2, "STATIC_XTS", "STATIC_XTS", "静态主测试"
            elif "xts-tradefed-test-job" in dlower:
                order, key, label, desc = 2, "XTS_TEST", "XTS_TEST", "Tradefed 主测试"
            elif "mcts" in dlower:
                order, key, label, desc = 3, "MCTS", "MCTS", "Mainline 动态"
            elif "mobly" in dlower:
                order, key, label, desc = 4, "MOBLY", "MOBLY", "Mobly 用例"
                m = re.search(r"mobly-aosp-job-[^_]+_([^_]+)_", dname)
                if m:
                    desc = m.group(1)
            elif "teardown" in dlower:
                order, key, label, desc = 5, "TEARDOWN", "TEARDOWN", "报告汇总归档"
            else:
                order, key, label, desc = 6, dname, dname, ""

            job_out = job_dir / "job_output.txt"
            has_job_output = job_out.is_file()
            if has_job_output:
                t_out = job_out.stat().st_mtime
                if earliest_ts is None or t_out < earliest_ts:
                    earliest_ts = t_out
                if latest_end_ts is None or t_out > latest_end_ts:
                    latest_end_ts = t_out

            test_dirs = [p for p in job_dir.iterdir() if p.is_dir() and p.name.startswith("test_")]
            run_id = ""
            mod_done = 0
            mod_total = 0
            stage_duration_sec = 0

            if test_dirs:
                td = test_dirs[0]
                try:
                    t_td = td.stat().st_mtime
                    if earliest_ts is None or t_td < earliest_ts:
                        earliest_ts = t_td
                except OSError:
                    pass
                mod_file = td / "tf_test_module_results"
                if mod_file.is_file():
                    run_id = f"live:{td.name}"
                    data = self._read_json_safe(mod_file) or {}
                    rm = data.get("runningModules") or {}
                    mod_done = sum(1 for v in rm.values() if not v.get("isRunning"))
                    tf_log = self._find_matching_xts_log_dir(suite_paths, mod_file.stat().st_mtime)
                    tf_meta = self._parse_xts_tf_output_meta(tf_log)
                    planned_total = tf_meta.get("total_modules", 0)
                    if planned_total <= 0:
                        planned_total = self._find_classic_total_modules(
                            suite_paths[0] if suite_paths else "", [], mod_file.stat().st_mtime
                        )
                    mod_total = max(planned_total, len(rm))
                    if run_id in active_runs_map:
                        stage_duration_sec = int(active_runs_map[run_id].get("elapsed_sec", 0))
                    elif tf_meta.get("elapsed_sec"):
                        stage_duration_sec = int(tf_meta["elapsed_sec"])
                    else:
                        sum_ms = sum(int(v.get("duration", 0)) for v in rm.values())
                        if sum_ms > 0:
                            stage_duration_sec = sum_ms // 1000

            if run_id and run_id in active_runs_map:
                status = "running"
                any_running = True
            elif has_job_output:
                status = "done"
            elif test_dirs:
                status = "stopped"
            else:
                status = "pending"

            stages.append(
                {
                    "order": order,
                    "key": key,
                    "label": label,
                    "desc": desc,
                    "status": status,
                    "run_id": run_id,
                    "modules_done": mod_done,
                    "modules_total": mod_total,
                    "duration_sec": stage_duration_sec,
                }
            )

        stages.sort(key=lambda s: s["order"])
        for idx, st in enumerate(stages, 1):
            st["order"] = idx
        total_sec = 0
        if earliest_ts:
            end_ts = time.time() if any_running else (latest_end_ts or time.time())
            total_sec = max(0, int(end_ts - earliest_ts))
        return stages, total_sec

    def _build_live_run_detail(self, run: Dict[str, Any], suite_paths: List[str]) -> Dict[str, Any]:
        """Build complete stats for a live/recent OLC run."""
        mod_file = Path(run["mod_file"])
        data = self._read_json_safe(mod_file) or {}
        running_modules: Dict[str, Any] = data.get("runningModules") or {}

        # Estimate run start time from session dir mtime
        try:
            session_mtime = Path(run["session_dir"]).stat().st_mtime
        except OSError:
            session_mtime = run["mtime"] - max(run.get("elapsed_sec", 0), 3600)

        tf_log = self._find_matching_xts_log_dir(suite_paths, run["mtime"])
        tf_meta = self._parse_xts_tf_output_meta(tf_log)
        live_logs = self._parse_live_tradefed_logs(session_mtime) if run["is_running"] else {}

        # Load learned baselines for multi-batch modules
        store = self._load_history_store()
        baselines = dict(DEFAULT_MODULE_BASELINES)
        for k, v in (store.get("module_baselines") or {}).items():
            if isinstance(v, (int, float)) and v > 0:
                baselines[k] = int(v)
        learned_updates: Dict[str, int] = {}

        modules: List[Dict[str, Any]] = []
        active_modules: List[Dict[str, Any]] = []
        mod_passed = 0
        mod_failed = 0
        mod_skipped = 0
        completed_modules = 0

        for mod_id, info in running_modules.items():
            is_mod_running = bool(info.get("isRunning"))
            passed = int(info.get("testsPassed", 0))
            failed = int(info.get("testsFailed", 0))
            skipped = int(info.get("testsSkipped", 0))
            completed = int(info.get("testsCompleted", 0))
            expected = int(info.get("testsExpected", 0))
            duration_ms = int(info.get("duration", 0))

            mod_subs_map = (live_logs.get("module_subs") or {}).get(mod_id) if live_logs else None
            sub_suites: List[Dict[str, Any]] = []
            if mod_subs_map:
                cur_sub_hint = live_logs.get("current_module_hint", "")
                for s in mod_subs_map.values():
                    sub_is_running = is_mod_running and (s["name"] == cur_sub_hint or (not cur_sub_hint and s["name"] == mod_id))
                    sub_suites.append(
                        {
                            "name": s["name"],
                            "passed": s["passed"],
                            "failed": s["failed"],
                            "ignored": s["ignored"],
                            "assumption_failure": s["assumption_failure"],
                            "skipped": s["ignored"] + s["assumption_failure"],
                            "completed": s["completed"],
                            "expected": s["expected"],
                            "batches": s["batches"],
                            "cur_batch_done": s["cur_batch_done"],
                            "cur_batch_total": s["cur_batch_total"],
                            "is_running": sub_is_running,
                        }
                    )
                if is_mod_running:
                    passed = sum(x["passed"] for x in sub_suites)
                    failed = sum(x["failed"] for x in sub_suites)
                    skipped = sum(x["skipped"] for x in sub_suites)
                    completed = sum(x["completed"] for x in sub_suites)
                    expected = sum(x["expected"] for x in sub_suites)

            mod_passed += passed
            mod_failed += failed
            mod_skipped += skipped
            if not is_mod_running:
                completed_modules += 1
                if completed >= 1000:
                    bkey = f"{run['suite_id']}::{mod_id}"
                    if baselines.get(bkey) != completed:
                        learned_updates[bkey] = completed

            is_estimated = False
            baseline_total = baselines.get(f"{run['suite_id']}::{mod_id}", 0)
            if is_mod_running and baseline_total > 0 and expected < baseline_total:
                expected = max(baseline_total, completed)
                is_estimated = True

            mod_entry = {
                "id": mod_id,
                "is_running": is_mod_running,
                "is_estimated": is_estimated,
                "baseline_total": baseline_total,
                "tests_expected": expected,
                "tests_completed": completed,
                "tests_passed": passed,
                "tests_failed": failed,
                "tests_skipped": skipped,
                "duration_ms": duration_ms,
                "status": "running" if is_mod_running else ("failed" if failed > 0 else "passed"),
                "sub_suites": sub_suites if len(sub_suites) > 1 or (is_mod_running and len(sub_suites) >= 1) else [],
            }
            if is_mod_running and live_logs:
                mod_entry["live_case_done"] = live_logs.get("last_case_done", 0)
                mod_entry["live_case_total"] = live_logs.get("last_case_total", 0)
                mod_entry["live_case_name"] = live_logs.get("last_case_name", "")
                mod_entry["live_case_status"] = live_logs.get("last_case_status", "")
                mod_entry["live_sub_hint"] = live_logs.get("current_module_hint", "")
                active_modules.append(mod_entry)
            modules.append(mod_entry)

        total_modules = tf_meta.get("total_modules") or 0
        if total_modules <= 0:
            total_modules = self._find_classic_total_modules(
                suite_paths[0] if suite_paths else "",
                run.get("device_ids") or [],
                session_mtime,
            )
        if total_modules < len(modules):
            total_modules = len(modules)

        # Prefer live_logs totals when running because tf_test_module_results lags for active module
        if run["is_running"] and live_logs and (live_logs["passed"] + live_logs["failed"] + live_logs["ignored"] + live_logs["assumption_failure"]) > 0:
            total_passed = max(mod_passed, live_logs["passed"])
            total_failed = max(mod_failed, live_logs["failed"])
            assumption_failure = live_logs["assumption_failure"]
            ignored = live_logs["ignored"]
        else:
            total_passed = mod_passed
            total_failed = mod_failed
            assumption_failure = 0
            ignored = mod_skipped

        if learned_updates:
            self._update_module_baselines(learned_updates)

        # Calculate overall percentage: completed modules + fractional progress of active module
        fractional = 0.0
        if active_modules:
            am = active_modules[0]
            if am.get("tests_expected", 0) > 0:
                fractional = min(0.99, am["tests_completed"] / am["tests_expected"])
            elif am.get("live_case_total", 0) > 0:
                fractional = min(0.99, am["live_case_done"] / am["live_case_total"])
        overall_pct = round(((completed_modules + fractional) / total_modules) * 100, 2) if total_modules > 0 else 0.0

        # Sort modules: running first, then failed desc, then duration desc
        modules.sort(key=lambda m: (not m["is_running"], -m["tests_failed"], -m["duration_ms"]))

        active_runs_map = {
            r["run_id"]: r
            for r in self._find_live_olc_runs(suite_id=run["suite_id"])
            if r.get("is_running")
        }
        pipeline_stages, pipeline_total_sec = self._collect_session_pipeline(
            Path(run["session_dir"]), active_runs_map, suite_paths
        )

        elapsed_sec = int(run.get("elapsed_sec", 0))
        if elapsed_sec <= 0:
            if tf_meta.get("elapsed_sec"):
                elapsed_sec = int(tf_meta["elapsed_sec"])
            else:
                sum_ms = sum(m.get("duration_ms", 0) for m in modules)
                if sum_ms > 0:
                    elapsed_sec = sum_ms // 1000

        result = {
            "run_id": run["run_id"],
            "suite_id": run["suite_id"],
            "stage": run.get("stage", ""),
            "pipeline_stages": pipeline_stages,
            "pipeline_total_sec": pipeline_total_sec,
            "is_live": True,
            "is_running": run["is_running"],
            "device_serial": ", ".join(run.get("device_ids") or []) or "Unknown",
            "status_text": run.get("status_text", ""),
            "error_message": run.get("error_message", ""),
            "elapsed_sec": elapsed_sec,
            "modules_done": completed_modules,
            "modules_total": total_modules,
            "overall_progress_pct": min(100.0, overall_pct),
            "active_modules": active_modules,
            "current_module_log": tf_meta.get("current_module_from_log", ""),
            "started_at": tf_meta.get("started_at", ""),
            "session_mtime": session_mtime,
            "mtime": run.get("mtime", 0),
            "stats": {
                "passed": total_passed,
                "failed": total_failed,
                "assumption_failure": assumption_failure,
                "ignored": ignored,
                "warning": 0,
                "total_cases": total_passed + total_failed + assumption_failure + ignored,
            },
            "modules": modules,
            "updated_at": time.time(),
        }
        self._record_live_history(result)
        return result

    @staticmethod
    def _pb_read_varint(buf: bytes, pos: int) -> Tuple[int, int]:
        val, shift = 0, 0
        n = len(buf)
        while pos < n:
            b = buf[pos]
            pos += 1
            val |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        return val, pos

    @classmethod
    def _pb_iter_fields(cls, buf: bytes) -> List[Tuple[int, int, Any]]:
        pos, n = 0, len(buf)
        fields: List[Tuple[int, int, Any]] = []
        while pos < n:
            tag, pos = cls._pb_read_varint(buf, pos)
            fn, wt = tag >> 3, tag & 7
            if wt == 0:
                v, pos = cls._pb_read_varint(buf, pos)
                fields.append((fn, wt, v))
            elif wt == 2:
                ln, pos = cls._pb_read_varint(buf, pos)
                fields.append((fn, wt, buf[pos : pos + ln]))
                pos += ln
            elif wt == 1:
                fields.append((fn, wt, buf[pos : pos + 8]))
                pos += 8
            elif wt == 5:
                fields.append((fn, wt, buf[pos : pos + 4]))
                pos += 4
            else:
                break
        return fields

    @classmethod
    def _pb_parse_timestamp_ms(cls, buf: bytes) -> int:
        sec, nanos = 0, 0
        for fn, wt, val in cls._pb_iter_fields(buf):
            if fn == 1 and wt == 0:
                sec = int(val)
            elif fn == 2 and wt == 0:
                nanos = int(val)
        return sec * 1000 + nanos // 1_000_000 if sec > 0 else 0

    @classmethod
    def _pb_count_leaf_statuses(cls, buf: bytes) -> Tuple[int, int, int, int]:
        children: List[bytes] = []
        status = 0
        for fn, wt, val in cls._pb_iter_fields(buf):
            if fn == 5 and wt == 0:
                status = int(val)
            elif fn == 3 and wt == 2:
                for cfn, cwt, cval in cls._pb_iter_fields(val):
                    if cfn == 2 and cwt == 2:
                        children.append(cval)
        if not children:
            if status == 1:
                return (1, 0, 0, 0)
            if status == 2:
                return (0, 1, 0, 0)
            if status == 3:
                return (0, 0, 1, 0)
            if status == 4:
                return (0, 0, 0, 1)
            return (0, 0, 0, 0)
        p = f = ig = af = 0
        for ch in children:
            cp, cf, cig, caf = cls._pb_count_leaf_statuses(ch)
            p += cp
            f += cf
            ig += cig
            af += caf
        return (p, f, ig, af)

    def _parse_pb_test_record(self, pb_path: Path) -> Optional[Dict[str, Any]]:
        """Parse a single delimited Tradefed TestRecord protobuf file with mtime/size caching."""
        try:
            st = pb_path.stat()
        except OSError:
            return None
        key = str(pb_path)
        cached = self._pb_cache.get(key)
        if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            return cached[2]
        try:
            raw = pb_path.read_bytes()
        except OSError:
            return None
        if not raw:
            return None
        ln, pos = self._pb_read_varint(raw, 0)
        msg = raw[pos : pos + ln] if ln > 0 and pos + ln <= len(raw) else raw

        mod_id = ""
        children: List[bytes] = []
        status = 0
        start_ms = 0
        end_ms = 0
        for fn, wt, val in self._pb_iter_fields(msg):
            if fn == 1 and wt == 2:
                mod_id = val.decode("utf-8", errors="replace")
            elif fn == 3 and wt == 2:
                for cfn, cwt, cval in self._pb_iter_fields(val):
                    if cfn == 2 and cwt == 2:
                        children.append(cval)
            elif fn == 5 and wt == 0:
                status = int(val)
            elif fn == 7 and wt == 2:
                start_ms = self._pb_parse_timestamp_ms(val)
            elif fn == 8 and wt == 2:
                end_ms = self._pb_parse_timestamp_ms(val)

        if not mod_id or not children:
            return None

        passed = failed = ignored = assumption_failure = 0
        for ch in children:
            cp, cf, cig, caf = self._pb_count_leaf_statuses(ch)
            passed += cp
            failed += cf
            ignored += cig
            assumption_failure += caf
        if (passed + failed + ignored + assumption_failure) == 0 and status in (1, 2, 3, 4):
            if status == 1:
                passed = 1
            elif status == 2:
                failed = 1
            elif status == 3:
                ignored = 1
            elif status == 4:
                assumption_failure = 1

        skipped = ignored + assumption_failure
        completed = passed + failed + skipped
        duration_ms = max(0, end_ms - start_ms) if start_ms > 0 and end_ms >= start_ms else 0
        parsed = {
            "id": mod_id,
            "passed": passed,
            "failed": failed,
            "ignored": ignored,
            "assumption_failure": assumption_failure,
            "skipped": skipped,
            "completed": completed,
            "duration_ms": duration_ms,
        }
        self._pb_cache[key] = (st.st_mtime, st.st_size, parsed)
        return parsed

    def _find_live_classic_runs(
        self, suite_id: str, suite_paths: List[str], procs: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """Find active/in-progress classic CompatibilityConsole runs (without test_result.xml yet)."""
        if procs is None:
            procs = self._detect_running_processes()
        matching_procs = [
            p for p in procs if p.get("xts_type") == suite_id and not p.get("runtime_info_path")
        ]
        runs: List[Dict[str, Any]] = []
        now = time.time()

        for sp in suite_paths:
            results_dir = Path(sp) / "results"
            if not results_dir.is_dir():
                continue
            for item in results_dir.iterdir():
                if not item.is_dir() or item.name == "latest":
                    continue
                if (item / "test_result.xml").is_file():
                    continue
                proto_dir = item / "proto"
                log_run_dir = Path(sp) / "logs" / item.name
                has_proto = proto_dir.is_dir() and any(proto_dir.glob("test-record.pb*"))
                has_logs = log_run_dir.is_dir() and any(log_run_dir.glob("inv_*"))
                if not has_proto and not has_logs:
                    continue

                latest_mtime = item.stat().st_mtime
                if proto_dir.is_dir():
                    for pb in proto_dir.glob("test-record.pb*"):
                        try:
                            latest_mtime = max(latest_mtime, pb.stat().st_mtime)
                        except OSError:
                            pass
                if log_run_dir.is_dir():
                    for inv in log_run_dir.glob("inv_*"):
                        try:
                            latest_mtime = max(latest_mtime, inv.stat().st_mtime)
                        except OSError:
                            pass

                # Check if a matching classic process is running for this suite path
                proc_match = None
                sp_norm = os.path.normpath(sp)
                for p in matching_procs:
                    xr = os.path.normpath(p.get("xts_root") or "") if p.get("xts_root") else ""
                    if not xr or xr == sp_norm or sp_norm.startswith(xr):
                        proc_match = p
                        break
                is_running = bool(proc_match) and ((now - latest_mtime) < 1800 or len(matching_procs) == 1)

                device_ids: List[str] = []
                if proc_match and proc_match.get("serial"):
                    device_ids.append(proc_match["serial"])
                if not device_ids and log_run_dir.is_dir():
                    for f in log_run_dir.glob("inv_*/device_logcat_setup_*"):
                        m = re.match(r"device_logcat_setup_([^_]+)_", f.name)
                        if m:
                            device_ids.append(m.group(1))
                            break
                if not device_ids and log_run_dir.is_dir():
                    for f in log_run_dir.glob("inv_*/*/inv_*/module_level-*-logcat*"):
                        m = re.search(r"module_level-.+?-([A-Za-z0-9.:_-]+)-logcat", f.name)
                        if m:
                            device_ids.append(m.group(1))
                            break

                runs.append(
                    {
                        "kind": "classic",
                        "run_id": f"classic:{suite_id}:{item.name}",
                        "suite_id": suite_id,
                        "suite_path": sp,
                        "run_name": item.name,
                        "result_dir": str(item),
                        "log_dir": str(log_run_dir),
                        "is_running": is_running,
                        "elapsed_sec": proc_match["elapsed_sec"] if proc_match else 0,
                        "device_ids": device_ids,
                        "stage": "",
                        "status_text": "CompatibilityConsole 运行中" if is_running else "未生成 test_result.xml",
                        "error_message": "",
                        "mtime": latest_mtime,
                    }
                )

        runs.sort(key=lambda r: (not r["is_running"], -r["mtime"]))
        return runs

    def _find_classic_total_modules(
        self, suite_path: str, device_ids: List[str], session_start_ts: float
    ) -> int:
        """Read exact planned module count from Tradefed log startup line, with testcases fallback."""
        pat = re.compile(r"I/ITestSuite:\s+(\S+)\s+running\s+(\d+)\s+modules:")
        candidates: List[Tuple[float, Path]] = []
        for p in self.tmp_root.glob("tradefed_log_*.txt"):
            try:
                st = p.stat()
                if session_start_ts <= 0 or st.st_mtime >= (session_start_ts - 60):
                    candidates.append((st.st_mtime, p))
            except OSError:
                pass
        candidates.sort(key=lambda x: x[0])
        for _, p in candidates:
            try:
                with p.open("r", encoding="utf-8", errors="replace") as f:
                    head = f.read(131072)
                for m in pat.finditer(head):
                    if not device_ids or m.group(1) in device_ids:
                        return int(m.group(2))
            except OSError:
                pass
        # Fallback: count .config modules under testcases/
        tc_dir = Path(suite_path) / "testcases"
        if tc_dir.is_dir():
            count = 0
            try:
                for sub in tc_dir.iterdir():
                    if sub.is_dir() and any(sub.glob("*.config")):
                        count += 1
            except OSError:
                pass
            if count > 0:
                return count
        return 0

    def _build_classic_live_run_detail(self, run: Dict[str, Any], suite_paths: List[str]) -> Dict[str, Any]:
        """Build live dashboard detail for classic CompatibilityConsole runs (proto + inv logs)."""
        result_dir = Path(run["result_dir"])
        proto_dir = result_dir / "proto"
        log_dir = Path(run["log_dir"])

        modules: List[Dict[str, Any]] = []
        completed_names_no_abi: set[str] = set()
        total_passed = 0
        total_failed = 0
        total_ignored = 0
        total_af = 0
        earliest_start_ms = 0

        if proto_dir.is_dir():
            pb_files = sorted(
                proto_dir.glob("test-record.pb*"),
                key=lambda p: p.stat().st_mtime,
            )
            for pb in pb_files:
                if pb.name == "test-record.pb0":
                    continue
                rec = self._parse_pb_test_record(pb)
                if not rec:
                    continue
                mod_id = rec["id"]
                bare_name = mod_id.split(" ", 1)[-1] if " " in mod_id else mod_id
                completed_names_no_abi.add(bare_name)

                total_passed += rec["passed"]
                total_failed += rec["failed"]
                total_ignored += rec["ignored"]
                total_af += rec["assumption_failure"]
                modules.append(
                    {
                        "id": mod_id,
                        "is_running": False,
                        "is_estimated": False,
                        "baseline_total": 0,
                        "tests_expected": rec["completed"],
                        "tests_completed": rec["completed"],
                        "tests_passed": rec["passed"],
                        "tests_failed": rec["failed"],
                        "tests_skipped": rec["skipped"],
                        "duration_ms": rec["duration_ms"],
                        "status": "failed" if rec["failed"] > 0 else "passed",
                        "sub_suites": [],
                    }
                )

        # Detect currently running module(s) from logs/<run>/inv_*/<ModuleName>
        active_modules: List[Dict[str, Any]] = []
        if log_dir.is_dir():
            inv_dirs = sorted(log_dir.glob("inv_*"), key=lambda p: p.stat().st_mtime, reverse=True)
            if inv_dirs:
                top_inv = inv_dirs[0]
                try:
                    earliest_start_ms = int(top_inv.stat().st_ctime * 1000)
                except OSError:
                    pass
                pending_dirs: List[Tuple[float, Path]] = []
                for sub in top_inv.iterdir():
                    if sub.is_dir() and sub.name not in completed_names_no_abi:
                        try:
                            pending_dirs.append((sub.stat().st_mtime, sub))
                        except OSError:
                            pass
                pending_dirs.sort(key=lambda x: x[0], reverse=True)
                if run.get("is_running") and pending_dirs:
                    _, cur_sub = pending_dirs[0]
                    active_entry = {
                        "id": cur_sub.name,
                        "is_running": True,
                        "is_estimated": False,
                        "baseline_total": 0,
                        "tests_expected": 0,
                        "tests_completed": 0,
                        "tests_passed": 0,
                        "tests_failed": 0,
                        "tests_skipped": 0,
                        "duration_ms": 0,
                        "status": "running",
                        "sub_suites": [],
                    }
                    active_modules.append(active_entry)
                    modules.insert(0, active_entry)

        completed_modules = len(modules) - len(active_modules)
        session_start_ts = (earliest_start_ms / 1000.0) if earliest_start_ms else 0.0
        detected_total = self._find_classic_total_modules(
            run["suite_path"], run.get("device_ids") or [], session_start_ts
        )
        total_modules = max(len(modules), detected_total)
        overall_pct = round((completed_modules / total_modules) * 100, 2) if total_modules > 0 else 0.0

        elapsed_sec = int(run.get("elapsed_sec") or 0)
        if elapsed_sec <= 0:
            sum_ms = sum(m.get("duration_ms", 0) for m in modules)
            if sum_ms > 0:
                elapsed_sec = sum_ms // 1000

        modules.sort(key=lambda m: (not m["is_running"], -m["tests_failed"], -m["duration_ms"]))

        result = {
            "run_id": run["run_id"],
            "suite_id": run["suite_id"],
            "stage": run.get("stage", ""),
            "pipeline_stages": [],
            "pipeline_total_sec": elapsed_sec,
            "is_live": True,
            "is_running": bool(run.get("is_running")),
            "device_serial": ", ".join(run.get("device_ids") or []) or "Unknown",
            "status_text": run.get("status_text", ""),
            "error_message": run.get("error_message", ""),
            "elapsed_sec": elapsed_sec,
            "modules_done": completed_modules,
            "modules_total": total_modules,
            "overall_progress_pct": min(100.0, overall_pct),
            "active_modules": active_modules,
            "current_module_log": active_modules[0]["id"] if active_modules else "",
            "started_at": run.get("run_name", "").replace("_", " "),
            "session_mtime": (earliest_start_ms / 1000.0) if earliest_start_ms else run.get("mtime", 0),
            "mtime": run.get("mtime", 0),
            "stats": {
                "passed": total_passed,
                "failed": total_failed,
                "assumption_failure": total_af,
                "ignored": total_ignored,
                "warning": 0,
                "total_cases": total_passed + total_failed + total_af + total_ignored,
            },
            "modules": modules,
            "updated_at": time.time(),
        }
        self._record_live_history(result)
        return result

    @staticmethod
    def _infer_result_suite_id(xml_path: Path, default_suite_id: str) -> str:
        """Distinguish cts-on-gsi results stored under android-cts/results."""
        if default_suite_id != "cts":
            return default_suite_id
        try:
            with xml_path.open("r", encoding="utf-8", errors="replace") as f:
                head = f.read(1024)
            if 'suite_plan="cts-on-gsi"' in head or 'suite_variant="CTS-on-GSI"' in head:
                return "cts-on-gsi"
        except OSError:
            pass
        return default_suite_id

    def _list_result_runs(self, suite_id: str, suite_paths: List[str]) -> List[Dict[str, Any]]:
        """List historical/completed test_result.xml runs for a suite."""
        runs: List[Dict[str, Any]] = []
        for sp in suite_paths:
            results_dir = Path(sp) / "results"
            if not results_dir.is_dir():
                continue
            for item in results_dir.iterdir():
                if not item.is_dir() or item.is_symlink():
                    continue
                xml_file = item / "test_result.xml"
                if not xml_file.is_file():
                    continue
                default_sid = "cts" if suite_id == "cts-on-gsi" and "cts-on-gsi" not in sp.lower() else suite_id
                if self._infer_result_suite_id(xml_file, default_sid) != suite_id:
                    continue
                try:
                    mtime = xml_file.stat().st_mtime
                except OSError:
                    continue
                runs.append(
                    {
                        "run_id": f"result:{item.name}",
                        "name": item.name,
                        "suite_id": suite_id,
                        "is_live": False,
                        "is_running": False,
                        "xml_file": str(xml_file),
                        "mtime": mtime,
                    }
                )
        runs.sort(key=lambda r: -r["mtime"])
        return runs

    def _parse_test_result_xml(self, xml_path: Path, suite_id: str, run_id: str) -> Dict[str, Any]:
        """Parse test_result.xml with mtime/size caching."""
        st = xml_path.stat()
        key = str(xml_path)
        cached = self._xml_cache.get(key)
        if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            return cached[2]

        summary_info: Dict[str, Any] = {}
        build_info: Dict[str, Any] = {}
        # Load learned baselines for multi-batch modules
        store = self._load_history_store()
        baselines = dict(DEFAULT_MODULE_BASELINES)
        for k, v in (store.get("module_baselines") or {}).items():
            if isinstance(v, (int, float)) and v > 0:
                baselines[k] = int(v)
        learned_updates: Dict[str, int] = {}

        modules: List[Dict[str, Any]] = []
        total_assumption_failure = 0
        total_ignored = 0
        total_passed = 0
        total_failed = 0

        result_dir = xml_path.parent
        mod_reports_dir = result_dir / "module_reports"
        existing_mod_reports = (
            {p.name for p in mod_reports_dir.iterdir() if p.is_file()}
            if mod_reports_dir.is_dir()
            else set()
        )
        has_html_report = (result_dir / "test_result.html").is_file()
        has_failures_html = (result_dir / "test_result_failures_suite.html").is_file()

        cur_mod: Optional[Dict[str, Any]] = None
        for event, elem in ET.iterparse(str(xml_path), events=("start", "end")):
            tag = elem.tag
            if event == "start":
                if tag == "Result":
                    summary_info["start_ms"] = int(elem.attrib.get("start", 0) or 0)
                    summary_info["end_ms"] = int(elem.attrib.get("end", 0) or 0)
                    summary_info["start_display"] = elem.attrib.get("start_display", "")
                    summary_info["end_display"] = elem.attrib.get("end_display", "")
                    summary_info["suite_name"] = elem.attrib.get("suite_name", suite_id.upper())
                    summary_info["suite_version"] = elem.attrib.get("suite_version", "")
                    summary_info["command_line_args"] = elem.attrib.get("command_line_args", "")
                    summary_info["devices"] = elem.attrib.get("devices", "")
                elif tag == "Build":
                    build_info = {
                        "model": elem.attrib.get("build_model", ""),
                        "id": elem.attrib.get("build_id", ""),
                        "version_release": elem.attrib.get("build_version_release", ""),
                        "version_sdk": elem.attrib.get("build_version_sdk", ""),
                        "type": elem.attrib.get("build_type", ""),
                        "serial": elem.attrib.get("build_serial", ""),
                    }
                elif tag == "Summary":
                    summary_info["pass"] = int(elem.attrib.get("pass", 0))
                    summary_info["failed"] = int(elem.attrib.get("failed", 0))
                    summary_info["warning"] = int(elem.attrib.get("warning", 0))
                    summary_info["modules_done"] = int(elem.attrib.get("modules_done", 0))
                    summary_info["modules_total"] = int(elem.attrib.get("modules_total", 0))
                elif tag == "Module":
                    abi = elem.attrib.get("abi", "")
                    name = elem.attrib.get("name", "")
                    mod_id = f"{abi} {name}".strip() if abi else name
                    mod_html_name = f"{abi}_{name}.html" if abi else f"{name}.html"
                    cur_mod = {
                        "id": mod_id,
                        "is_running": False,
                        "done": elem.attrib.get("done", "false") == "true",
                        "tests_expected": 0,
                        "tests_completed": 0,
                        "tests_passed": 0,
                        "tests_failed": 0,
                        "tests_skipped": 0,
                        "tests_assumption_failure": 0,
                        "tests_ignored": 0,
                        "duration_ms": int(elem.attrib.get("runtime", 0)),
                        "report_file": f"module_reports/{mod_html_name}" if mod_html_name in existing_mod_reports else "",
                        "reason": "",
                    }
                elif tag == "Reason" and cur_mod is not None:
                    msg = elem.attrib.get("message", "")
                    if msg:
                        cur_mod["reason"] = msg
                elif tag == "Test" and cur_mod is not None:
                    res = elem.attrib.get("result", "")
                    cur_mod["tests_expected"] += 1
                    cur_mod["tests_completed"] += 1
                    if res == "pass":
                        cur_mod["tests_passed"] += 1
                        total_passed += 1
                    elif res == "fail":
                        cur_mod["tests_failed"] += 1
                        total_failed += 1
                    elif res == "ASSUMPTION_FAILURE":
                        cur_mod["tests_assumption_failure"] += 1
                        cur_mod["tests_skipped"] += 1
                        total_assumption_failure += 1
                    elif res == "IGNORED":
                        cur_mod["tests_ignored"] += 1
                        cur_mod["tests_skipped"] += 1
                        total_ignored += 1
            elif event == "end":
                if tag == "Module" and cur_mod is not None:
                    cur_mod["status"] = (
                        "failed"
                        if cur_mod["tests_failed"] > 0
                        else ("passed" if cur_mod["done"] else "incomplete")
                    )
                    modules.append(cur_mod)
                    cur_mod = None
                if tag != "Build":
                    elem.clear()

        modules_done = summary_info.get("modules_done", 0)
        modules_total = summary_info.get("modules_total", len(modules))
        pct = round((modules_done / modules_total) * 100, 2) if modules_total > 0 else 0.0
        final_pass = max(summary_info.get("pass", 0), total_passed)
        final_fail = max(summary_info.get("failed", 0), total_failed)
        warning = summary_info.get("warning", 0)

        modules.sort(key=lambda m: (-m["tests_failed"], not m["done"], -m["duration_ms"]))

        start_ms = summary_info.get("start_ms", 0)
        end_ms = summary_info.get("end_ms", 0)
        if end_ms > start_ms > 0:
            elapsed_sec = max(0, (end_ms - start_ms) // 1000)
        else:
            elapsed_sec = sum(m.get("duration_ms", 0) for m in modules) // 1000

        dev_serial = build_info.get("serial") or summary_info.get("devices", "Unknown")
        pipeline_stages = self._build_completed_pipeline(
            suite_id=suite_id,
            run_id=run_id,
            device_serial=dev_serial,
            start_ts=start_ms / 1000.0 if start_ms > 0 else 0.0,
            end_ts=end_ms / 1000.0 if end_ms > 0 else st.st_mtime,
            modules_done=modules_done,
            modules_total=modules_total,
            store=store,
        )

        result = {
            "run_id": run_id,
            "suite_id": suite_id,
            "result_dir_name": result_dir.name,
            "has_html_report": has_html_report,
            "has_failures_html": has_failures_html,
            "stage": "TEARDOWN" if pipeline_stages else "",
            "pipeline_stages": pipeline_stages,
            "pipeline_total_sec": elapsed_sec,
            "is_live": False,
            "is_running": False,
            "device_serial": dev_serial,
            "build_info": build_info,
            "status_text": f"{summary_info.get('suite_name', suite_id.upper())} {summary_info.get('suite_version', '')} ({summary_info.get('start_display', '')} -> {summary_info.get('end_display', '')})",
            "error_message": "",
            "elapsed_sec": elapsed_sec,
            "modules_done": modules_done,
            "modules_total": modules_total,
            "overall_progress_pct": min(100.0, pct),
            "active_modules": [],
            "current_module_log": "",
            "stats": {
                "passed": final_pass,
                "failed": final_fail,
                "assumption_failure": total_assumption_failure,
                "ignored": total_ignored,
                "warning": warning,
                "total_cases": final_pass + final_fail + total_assumption_failure + total_ignored,
            },
            "modules": modules,
            "updated_at": time.time(),
        }
        self._xml_cache[key] = (st.st_mtime, st.st_size, result)
        return result

    def resolve_result_file(self, suite_id: str, run_dir_name: str, rel_path: str) -> Optional[Path]:
        """Safely resolve a file inside a suite's archived results/<run_dir_name>/ directory."""
        if not suite_id or not run_dir_name or not rel_path:
            return None
        if "/" in run_dir_name or "\\" in run_dir_name or ".." in run_dir_name:
            return None
        suites = self.discover_suites()
        suite_meta = next((s for s in suites if s["id"] == suite_id), None)
        suite_paths = suite_meta["paths"] if suite_meta else []
        for sp in suite_paths:
            res_dir = (Path(sp) / "results" / run_dir_name).resolve()
            if not res_dir.is_dir():
                continue
            target = (res_dir / rel_path.lstrip("/")).resolve()
            if str(target).startswith(str(res_dir) + os.sep) and target.is_file():
                return target
        return None

    @staticmethod
    def _build_completed_pipeline(
        suite_id: str,
        run_id: str,
        device_serial: str,
        start_ts: float,
        end_ts: float,
        modules_done: int,
        modules_total: int,
        store: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Reconstruct completed stage pipeline (with TEARDOWN highlighted) for archived XML results."""
        snaps = (store or {}).get("live_snapshots") or {}
        stage_snaps: Dict[str, Dict[str, Any]] = {}
        for snap in snaps.values():
            if snap.get("suite_id") != suite_id:
                continue
            s_dev = snap.get("device_serial") or ""
            if device_serial and device_serial != "Unknown" and s_dev and s_dev != "Unknown" and s_dev != device_serial:
                continue
            s_ts = float(snap.get("sort_ts") or 0.0)
            if start_ts > 0 and (s_ts < start_ts - 600 or s_ts > end_ts + 600):
                continue
            st_key = snap.get("stage") or ""
            if st_key:
                stage_snaps[st_key] = snap

        if suite_id == "cts":
            defs = [
                (1, "SETUP", "SETUP", "环境与动态下载"),
                (2, "STATIC_XTS", "STATIC_XTS", "静态主测试"),
                (3, "MCTS", "MCTS", "Mainline 动态"),
                (4, "MOBLY", "MOBLY", "Mobly 用例"),
                (5, "TEARDOWN", "TEARDOWN", "报告汇总归档"),
            ]
        else:
            defs = [
                (1, "SETUP", "SETUP", "环境准备"),
                (2, "STATIC_XTS", "STATIC_XTS", "主测试"),
                (3, "TEARDOWN", "TEARDOWN", "报告汇总归档"),
            ]

        stages: List[Dict[str, Any]] = []
        for order, key, label, desc in defs:
            snap = stage_snaps.get(key)
            s_done = int(snap.get("modules_done", 0)) if snap else (modules_done if key == "TEARDOWN" else 0)
            s_total = int(snap.get("modules_total", 0)) if snap else (modules_total if key == "TEARDOWN" else 0)
            s_dur = 0
            if snap and snap.get("end_ts") and snap.get("sort_ts"):
                s_dur = max(0, int(float(snap["end_ts"]) - float(snap["sort_ts"])))
            stages.append(
                {
                    "order": order,
                    "key": key,
                    "label": label,
                    "desc": desc,
                    "status": "done",
                    "run_id": run_id if key == "TEARDOWN" else "",
                    "modules_done": s_done,
                    "modules_total": s_total,
                    "duration_sec": s_dur,
                }
            )
        return stages

    def get_overview(self, suite_id: Optional[str] = None, run_id: Optional[str] = None) -> Dict[str, Any]:
        """Return full dashboard payload for the selected suite & run."""
        suites = self.discover_suites()
        if not suite_id:
            # Prefer running suite, then first installed, else cts
            running = [s for s in suites if s["is_running"]]
            installed = [s for s in suites if s["installed"]]
            suite_id = running[0]["id"] if running else (installed[0]["id"] if installed else "cts")

        suite_meta = next((s for s in suites if s["id"] == suite_id), None)
        suite_paths = suite_meta["paths"] if suite_meta else []

        live_runs = self._find_live_olc_runs(suite_id=suite_id) + self._find_live_classic_runs(
            suite_id=suite_id, suite_paths=suite_paths
        )
        result_runs = self._list_result_runs(suite_id=suite_id, suite_paths=suite_paths)

        available_runs = [
            {
                "run_id": r["run_id"],
                "label": (
                    f"{'LIVE' if r['is_running'] else ('CLASSIC' if r.get('kind') == 'classic' else 'OLC')}"
                    + (f" ({r['stage']})" if r.get("stage") else "")
                    + f" · {', '.join(r.get('device_ids') or ['device'])}"
                ),
                "is_live": True,
                "is_running": r["is_running"],
                "mtime": r["mtime"],
            }
            for r in live_runs
        ] + [
            {
                "run_id": r["run_id"],
                "label": f"RESULT · {r['name']}",
                "is_live": False,
                "is_running": False,
                "mtime": r["mtime"],
            }
            for r in result_runs
        ]
        available_runs.sort(key=lambda r: (not r["is_running"], -r["mtime"]))

        def _build_live(lr: Dict[str, Any]) -> Dict[str, Any]:
            if lr.get("kind") == "classic":
                return self._build_classic_live_run_detail(lr, suite_paths)
            return self._build_live_run_detail(lr, suite_paths)

        detail: Optional[Dict[str, Any]] = None
        if run_id:
            for lr in live_runs:
                if lr["run_id"] == run_id:
                    detail = _build_live(lr)
                    break
            if detail is None:
                # If a classic live run just finished and became result:<name>, match it automatically
                fallback_result_id = (
                    f"result:{run_id.split(':', 2)[-1]}" if run_id.startswith("classic:") else run_id
                )
                for rr in result_runs:
                    if rr["run_id"] in (run_id, fallback_result_id):
                        detail = self._parse_test_result_xml(Path(rr["xml_file"]), suite_id, rr["run_id"])
                        break
        if detail is None:
            running_live = [lr for lr in live_runs if lr.get("is_running")]
            if running_live:
                detail = _build_live(running_live[0])
            elif live_runs and result_runs:
                if live_runs[0].get("mtime", 0) >= result_runs[0].get("mtime", 0):
                    detail = _build_live(live_runs[0])
                else:
                    detail = self._parse_test_result_xml(
                        Path(result_runs[0]["xml_file"]), suite_id, result_runs[0]["run_id"]
                    )
            elif live_runs:
                detail = _build_live(live_runs[0])
            elif result_runs:
                detail = self._parse_test_result_xml(
                    Path(result_runs[0]["xml_file"]), suite_id, result_runs[0]["run_id"]
                )

        return {
            "gms_root": str(self.gms_root),
            "timestamp": time.time(),
            "device_status": self._collect_device_status(),
            "suites": suites,
            "selected_suite": suite_id,
            "available_runs": available_runs,
            "selected_run": detail["run_id"] if detail else "",
            "detail": detail,
        }

    def _collect_device_status(self) -> Dict[str, Any]:
        """Query connected ADB devices and basic build/root/GSI status."""
        adb_bin = shutil.which("adb")
        if not adb_bin:
            cand = Path.home() / "bin" / "adb"
            if cand.is_file():
                adb_bin = str(cand)
        if not adb_bin:
            return {"connected": False, "devices": []}

        try:
            out = subprocess.check_output([adb_bin, "devices"], text=True, stderr=subprocess.DEVNULL, timeout=2)
        except Exception:
            return {"connected": False, "devices": []}

        serials: List[str] = []
        for line in out.splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "device":
                serials.append(parts[0])

        devices: List[Dict[str, Any]] = []
        prop_cmd = (
            "getprop ro.build.type; "
            "getprop ro.system.build.fingerprint; "
            "getprop ro.system.build.tags; "
            "getprop ro.product.system.brand; "
            "getprop ro.product.system.name; "
            "id -u"
        )
        for serial in serials:
            build_type = "unknown"
            fp = ""
            tags = "unknown"
            brand = ""
            sys_name = ""
            uid = ""
            try:
                pout = subprocess.check_output(
                    [adb_bin, "-s", serial, "shell", prop_cmd],
                    text=True,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                )
                lines = [x.strip() for x in pout.splitlines()]
                if len(lines) >= 6:
                    build_type = lines[0] or "unknown"
                    fp = lines[1]
                    tags = lines[2] or (fp.rsplit("/", 1)[-1] if "/" in fp else "unknown")
                    brand = lines[3]
                    sys_name = lines[4]
                    uid = lines[5]
            except Exception:
                pass

            sys_l = sys_name.lower()
            fp_l = fp.lower()
            is_gsi = (
                ("gsi" in sys_l)
                or (brand.lower() == "android" and ("aosp" in sys_l or "generic_system" in sys_l))
                or fp_l.startswith("android/generic_system/")
            )
            gsi_label = "Google GSI" if is_gsi else (f"非GSI ({brand})" if brand else "非GSI")
            devices.append(
                {
                    "serial": serial,
                    "build_type": build_type,
                    "rooted": uid == "0",
                    "is_google_gsi": is_gsi,
                    "system_tags": tags,
                    "system_fingerprint": fp,
                    "gsi_label": gsi_label,
                }
            )
        return {"connected": len(devices) > 0, "devices": devices}

    def _load_history_store(self) -> Dict[str, Any]:
        try:
            if self._history_file.is_file():
                data = json.loads(self._history_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {"xml_reports": {}, "live_snapshots": {}, "hidden_reports": [], "module_baselines": {}}

    def _update_module_baselines(self, updates: Dict[str, int]) -> None:
        if not updates:
            return
        store = self._load_history_store()
        mb = store.setdefault("module_baselines", {})
        changed = False
        for k, v in updates.items():
            if mb.get(k) != v:
                mb[k] = v
                changed = True
        if changed:
            self._save_history_store(store)

    def _save_history_store(self, store: Dict[str, Any]) -> None:
        try:
            self._history_file.write_text(
                json.dumps(store, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    @staticmethod
    def _fmt_ts(ts: float) -> str:
        if not ts or ts <= 0:
            return ""
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))

    def _record_live_history(self, detail: Dict[str, Any]) -> None:
        """Persist lightweight summary snapshot only for named OLC pipeline stages."""
        if not detail or not detail.get("run_id"):
            return
        stage = detail.get("stage", "")
        if stage not in ("SETUP", "STATIC_XTS", "MCTS", "MOBLY", "TEARDOWN"):
            return
        stats = detail.get("stats") or {}
        if stats.get("total_cases", 0) <= 0 and detail.get("modules_done", 0) <= 0:
            return
        store = self._load_history_store()
        snaps = store.setdefault("live_snapshots", {})
        run_id = detail["run_id"]
        failed_mods = [
            {"id": m["id"], "failed": m["tests_failed"], "passed": m["tests_passed"]}
            for m in (detail.get("modules") or [])
            if m.get("tests_failed", 0) > 0
        ][:30]
        start_ts = detail.get("session_mtime") or (time.time() - detail.get("elapsed_sec", 0))
        prev_snap = snaps.get(run_id) or {}
        device_serial = detail.get("device_serial") or "Unknown"
        if device_serial == "Unknown" and prev_snap.get("device_serial") not in (None, "", "Unknown"):
            device_serial = prev_snap["device_serial"]
        end_ts = detail.get("mtime") or detail.get("updated_at") or time.time()
        start_time_str = detail.get("started_at") or prev_snap.get("start_time") or self._fmt_ts(start_ts)
        snaps[run_id] = {
            "report_id": f"{detail['suite_id']}::{run_id}",
            "run_id": run_id,
            "suite_id": detail["suite_id"],
            "suite_label": detail["suite_id"].upper(),
            "stage": detail.get("stage", "") or prev_snap.get("stage", ""),
            "source": "live" if detail.get("is_running") else "snapshot",
            "is_running": bool(detail.get("is_running")),
            "device_serial": device_serial,
            "build_id": "",
            "build_model": "",
            "start_time": start_time_str,
            "end_time": "进行中" if detail.get("is_running") else self._fmt_ts(end_ts),
            "sort_ts": float(start_ts or time.time()),
            "end_ts": float(end_ts),
            "modules_done": detail.get("modules_done", 0),
            "modules_total": detail.get("modules_total", 0),
            "progress_pct": detail.get("overall_progress_pct", 0.0),
            "stats": stats,
            "failed_modules": failed_mods,
            "can_open_detail": True,
        }
        # Keep at most 50 recent snapshots
        if len(snaps) > 50:
            sorted_keys = sorted(snaps.keys(), key=lambda k: snaps[k].get("sort_ts", 0), reverse=True)
            for old_k in sorted_keys[50:]:
                snaps.pop(old_k, None)
        self._save_history_store(store)

    def get_history_reports(self) -> Dict[str, Any]:
        """Return lightweight summary list of all historical XML results and OLC snapshots."""
        suites = self.discover_suites()
        store = self._load_history_store()
        xml_cache = store.setdefault("xml_reports", {})
        store_dirty = False

        # Ensure current live/recent OLC runs are also captured in snapshots
        for lr in self._find_live_olc_runs():
            s_meta = next((s for s in suites if s["id"] == lr["suite_id"]), None)
            s_paths = s_meta["paths"] if s_meta else []
            self._build_live_run_detail(lr, s_paths)
        # Reload after _record_live_history updates
        store = self._load_history_store()
        xml_cache = store.setdefault("xml_reports", {})
        snaps = store.get("live_snapshots", {})

        reports: List[Dict[str, Any]] = []
        seen_xml_keys = set()

        for s in suites:
            if not s["installed"]:
                continue
            suite_id = s["id"]
            for rr in self._list_result_runs(suite_id=suite_id, suite_paths=s["paths"]):
                xml_path = Path(rr["xml_file"])
                try:
                    st = xml_path.stat()
                except OSError:
                    continue
                cache_key = str(xml_path)
                seen_xml_keys.add(cache_key)
                cached = xml_cache.get(cache_key)
                if not cached or cached.get("mtime") != st.st_mtime or cached.get("size") != st.st_size:
                    parsed = self._parse_test_result_xml(xml_path, suite_id, rr["run_id"])
                    binfo = parsed.get("build_info") or {}
                    status_text = parsed.get("status_text", "")
                    start_t, end_t = "", ""
                    if "(" in status_text and "->" in status_text:
                        inner = status_text.split("(", 1)[1].rsplit(")", 1)[0]
                        parts = inner.split("->", 1)
                        start_t = parts[0].strip()
                        end_t = parts[1].strip()
                    failed_mods = [
                        {"id": m["id"], "failed": m["tests_failed"], "passed": m["tests_passed"]}
                        for m in (parsed.get("modules") or [])
                        if m.get("tests_failed", 0) > 0
                    ][:30]
                    cached = {
                        "mtime": st.st_mtime,
                        "size": st.st_size,
                        "report": {
                            "report_id": f"{suite_id}::{rr['run_id']}",
                            "run_id": rr["run_id"],
                            "suite_id": suite_id,
                            "suite_label": suite_id.upper(),
                            "source": "result",
                            "is_running": False,
                            "device_serial": parsed.get("device_serial", "Unknown"),
                            "build_id": binfo.get("id", ""),
                            "build_model": binfo.get("model", ""),
                            "start_time": start_t or rr["name"],
                            "end_time": end_t or self._fmt_ts(st.st_mtime),
                            "sort_ts": st.st_mtime,
                            "modules_done": parsed.get("modules_done", 0),
                            "modules_total": parsed.get("modules_total", 0),
                            "progress_pct": parsed.get("overall_progress_pct", 0.0),
                            "stats": parsed.get("stats", {}),
                            "failed_modules": failed_mods,
                            "can_open_detail": True,
                        },
                    }
                    xml_cache[cache_key] = cached
                    store_dirty = True
                rep = dict(cached["report"])
                rep.setdefault("result_dir_name", rr["name"])
                if "has_html_report" not in rep:
                    rep["has_html_report"] = (xml_path.parent / "test_result.html").is_file()
                reports.append(rep)

        if store_dirty:
            self._save_history_store(store)

        # Add live/snapshot entries
        live_run_ids = {r["run_id"] for r in self._find_live_olc_runs()}
        running_run_ids = {r["run_id"] for r in self._find_live_olc_runs() if r.get("is_running")}
        for snap in snaps.values():
            entry = dict(snap)
            entry["can_open_detail"] = entry["run_id"] in live_run_ids
            entry["is_running"] = entry["run_id"] in running_run_ids
            if not entry["is_running"] and entry.get("stage", "") not in ("SETUP", "STATIC_XTS", "MCTS", "MOBLY", "TEARDOWN"):
                continue
            if not entry["is_running"] and entry.get("source") == "live":
                entry["source"] = "snapshot"
                if entry.get("end_time") == "进行中":
                    entry["end_time"] = self._fmt_ts(entry.get("end_ts") or entry.get("sort_ts", time.time()))
            reports.append(entry)

        hidden_set = set(store.get("hidden_reports") or [])
        reports = [r for r in reports if r.get("report_id") not in hidden_set]
        reports.sort(key=lambda r: (not r.get("is_running", False), -float(r.get("sort_ts", 0))))
        return {
            "gms_root": str(self.gms_root),
            "timestamp": time.time(),
            "reports": reports,
        }

    def delete_history_report(self, report_id: str) -> Dict[str, Any]:
        """Hide/remove a history report entry from the monitor view (keeps raw files intact)."""
        rid = (report_id or "").strip()
        if not rid:
            raise ValueError("report_id 不能为空")
        store = self._load_history_store()
        hidden = store.setdefault("hidden_reports", [])
        if rid not in hidden:
            hidden.append(rid)
        snaps = store.get("live_snapshots") or {}
        for k in list(snaps.keys()):
            if snaps[k].get("report_id") == rid:
                snaps.pop(k, None)
        self._save_history_store(store)
        return {"status": "ok", "deleted": rid}


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Collect GMS/xTS status as JSON")
    parser.add_argument("--gms-root", default=None)
    parser.add_argument("--suite", default=None)
    parser.add_argument("--run", default=None)
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--delete-history", default=None)
    parser.add_argument("--read-report", nargs=3, metavar=("SUITE", "RUN_DIR", "REL_PATH"), default=None)
    args = parser.parse_args()

    collector = XtsCollector(gms_root=args.gms_root)
    if args.read_report:
        rf = collector.resolve_result_file(args.read_report[0], args.read_report[1], args.read_report[2])
        if not rf:
            sys.exit(2)
        sys.stdout.buffer.write(rf.read_bytes())
    elif args.delete_history:
        print(json.dumps(collector.delete_history_report(args.delete_history), ensure_ascii=False))
    elif args.history:
        print(json.dumps(collector.get_history_reports(), ensure_ascii=False))
    else:
        print(json.dumps(collector.get_overview(suite_id=args.suite, run_id=args.run), ensure_ascii=False))
