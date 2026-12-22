#!/usr/bin/env python3
"""Lightweight HTTP server for GMS/xTS real-time test progress monitoring."""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
import shlex
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from xts_collector import XtsCollector


RE_SAFE_TARGET = re.compile(r"^[a-zA-Z0-9._:@/\-]+$")
RE_SAFE_ARG = re.compile(r"^[a-zA-Z0-9._:\-]+$")


class MonitorState:
    """Thread-safe collector wrapper with short TTL caching and remote node proxy."""

    def __init__(self, gms_root: Path, static_dir: Path, cache_ttl: float = 2.0) -> None:
        self.gms_root = gms_root
        self.static_dir = static_dir
        self.collector_path = Path(__file__).resolve().parent / "xts_collector.py"
        self.cache_ttl = cache_ttl
        self.collector = XtsCollector(gms_root=gms_root)
        self._lock = threading.Lock()
        self._cache: Dict[Tuple[str, str, str], Tuple[float, Dict[str, Any]]] = {}
        self._ssh_user_cache: Dict[str, str] = {}

    def _is_local_target(self, target: str) -> bool:
        t = target.strip().lower()
        return t in ("", "local", "localhost", "127.0.0.1")

    def _fetch_http(self, base_url: str, endpoint: str, params_dict: Dict[str, str], timeout: float = 3.0) -> Dict[str, Any]:
        params = urllib.parse.urlencode(params_dict)
        url = f"{base_url.rstrip('/')}{endpoint}" + (f"?{params}" if params else "")
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        data["node_target"] = base_url
        data["node_mode"] = "http"
        return data

    def _fetch_ssh_bytes(self, target: str, remote_args: List[str]) -> bytes:
        script_bytes = self.collector_path.read_bytes()
        remote_cmd = " ".join(shlex.quote(a) for a in remote_args)

        if "@" in target:
            candidates = [target]
        else:
            cached_user = self._ssh_user_cache.get(target)
            if cached_user is not None:
                candidates = [f"{cached_user}@{target}" if cached_user else target]
            else:
                candidates = [target, f"gverify@{target}", f"ubuntu@{target}", f"root@{target}"]

        last_err = ""
        for dest in candidates:
            try:
                proc = subprocess.run(
                    [
                        "ssh",
                        "-o",
                        "BatchMode=yes",
                        "-o",
                        "StrictHostKeyChecking=accept-new",
                        "-o",
                        "ConnectTimeout=4",
                        dest,
                        remote_cmd,
                    ],
                    input=script_bytes,
                    capture_output=True,
                    timeout=15,
                )
            except subprocess.TimeoutExpired:
                last_err = f"SSH 连接 {dest} 超时"
                continue

            if proc.returncode == 0:
                if "@" not in target:
                    user = dest.split("@", 1)[0] if "@" in dest else ""
                    self._ssh_user_cache[target] = user
                return proc.stdout

            err_msg = proc.stderr.decode("utf-8", errors="replace").strip()
            last_err = err_msg or f"SSH exit {proc.returncode}"
            if "Permission denied" not in err_msg:
                break

        raise RuntimeError(f"无法连接远端 {target}: {last_err}")

    def read_report(self, target: str, suite_id: str, run_dir: str, rel_path: str) -> Optional[bytes]:
        target_clean = (target or "").strip()
        if self._is_local_target(target_clean):
            rf = self.collector.resolve_result_file(suite_id, run_dir, rel_path)
            return rf.read_bytes() if rf else None

        rel_enc = "/".join(urllib.parse.quote(p, safe="") for p in rel_path.split("/"))
        report_path = f"/report/{urllib.parse.quote(suite_id, safe='')}/{urllib.parse.quote(run_dir, safe='')}/{rel_enc}"

        if target_clean.startswith(("http://", "https://")):
            url = f"{target_clean.rstrip('/')}{report_path}"
            with urllib.request.urlopen(url, timeout=4.0) as resp:
                return resp.read()
        if ":" in target_clean and "@" not in target_clean:
            url = f"http://{target_clean}{report_path}"
            with urllib.request.urlopen(url, timeout=4.0) as resp:
                return resp.read()

        if not RE_SAFE_TARGET.match(target_clean):
            raise ValueError(f"无效的节点地址: {target_clean}")
        host_only = target_clean.split("@", 1)[-1]
        try:
            url = f"http://{host_only}:8765{report_path}"
            with urllib.request.urlopen(url, timeout=1.2) as resp:
                return resp.read()
        except Exception:
            try:
                return self._fetch_ssh_bytes(target_clean, ["python3", "-", "--read-report", suite_id, run_dir, rel_path])
            except Exception:
                return None

    def _fetch_ssh(self, target: str, remote_args: List[str]) -> Dict[str, Any]:
        script_bytes = self.collector_path.read_bytes()
        remote_cmd = " ".join(shlex.quote(a) for a in remote_args)

        if "@" in target:
            candidates = [target]
        else:
            cached_user = self._ssh_user_cache.get(target)
            if cached_user is not None:
                candidates = [f"{cached_user}@{target}" if cached_user else target]
            else:
                candidates = [target, f"gverify@{target}", f"ubuntu@{target}", f"root@{target}"]

        last_err = ""
        for dest in candidates:
            try:
                proc = subprocess.run(
                    [
                        "ssh",
                        "-o",
                        "BatchMode=yes",
                        "-o",
                        "StrictHostKeyChecking=accept-new",
                        "-o",
                        "ConnectTimeout=4",
                        dest,
                        remote_cmd,
                    ],
                    input=script_bytes,
                    capture_output=True,
                    timeout=15,
                )
            except subprocess.TimeoutExpired:
                last_err = f"SSH 连接 {dest} 超时"
                continue

            if proc.returncode == 0:
                stdout = proc.stdout.decode("utf-8", errors="replace").strip()
                data = json.loads(stdout)
                if "@" not in target:
                    user = dest.split("@", 1)[0] if "@" in dest else ""
                    self._ssh_user_cache[target] = user
                data["node_target"] = dest
                data["node_mode"] = "ssh"
                return data

            err_msg = proc.stderr.decode("utf-8", errors="replace").strip()
            last_err = err_msg or f"SSH exit {proc.returncode}"
            if "Permission denied" not in err_msg:
                break

        raise RuntimeError(f"无法连接远端 {target}: {last_err}")

    def get_overview(self, target: str, suite: str, run: str) -> Dict[str, Any]:
        target_clean = target.strip()
        key = (target_clean, suite, run)
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(key)
            if cached and (now - cached[0]) < self.cache_ttl:
                return cached[1]

        if self._is_local_target(target_clean):
            payload = self.collector.get_overview(suite_id=suite or None, run_id=run or None)
            payload["node_target"] = "local"
            payload["node_mode"] = "local"
        elif target_clean.startswith(("http://", "https://")):
            payload = self._fetch_http(target_clean, "/api/overview", {"suite": suite, "run": run})
        elif ":" in target_clean and "@" not in target_clean:
            payload = self._fetch_http(f"http://{target_clean}", "/api/overview", {"suite": suite, "run": run})
        else:
            if not RE_SAFE_TARGET.match(target_clean):
                raise ValueError(f"无效的节点地址: {target_clean}")
            host_only = target_clean.split("@", 1)[-1]
            remote_args = ["python3", "-"]
            if suite and RE_SAFE_ARG.match(suite):
                remote_args.extend(["--suite", suite])
            if run and RE_SAFE_ARG.match(run):
                remote_args.extend(["--run", run])
            try:
                payload = self._fetch_http(f"http://{host_only}:8765", "/api/overview", {"suite": suite, "run": run}, timeout=1.2)
            except Exception:
                payload = self._fetch_ssh(target_clean, remote_args)

        with self._lock:
            self._cache[key] = (time.monotonic(), payload)
        return payload

    def delete_history(self, target: str, report_id: str) -> Dict[str, Any]:
        target_clean = target.strip()
        if self._is_local_target(target_clean):
            res = self.collector.delete_history_report(report_id)
        elif target_clean.startswith(("http://", "https://")):
            res = self._post_http(target_clean, "/api/history/delete", {"report_id": report_id})
        elif ":" in target_clean and "@" not in target_clean:
            res = self._post_http(f"http://{target_clean}", "/api/history/delete", {"report_id": report_id})
        else:
            if not RE_SAFE_TARGET.match(target_clean):
                raise ValueError(f"无效的节点地址: {target_clean}")
            if not RE_SAFE_ARG.match(report_id):
                raise ValueError(f"无效的 report_id: {report_id}")
            host_only = target_clean.split("@", 1)[-1]
            try:
                res = self._post_http(f"http://{host_only}:8765", "/api/history/delete", {"report_id": report_id}, timeout=2.0)
            except Exception:
                res = self._fetch_ssh(target_clean, ["python3", "-", "--delete-history", report_id])

        with self._lock:
            self._cache.pop(("__history__", target_clean, ""), None)
        return res

    def _post_http(self, base_url: str, endpoint: str, body: Dict[str, Any], timeout: float = 4.0) -> Dict[str, Any]:
        url = f"{base_url.rstrip('/')}{endpoint}"
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "Accept": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def get_history(self, target: str) -> Dict[str, Any]:
        target_clean = target.strip()
        key = ("__history__", target_clean, "")
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(key)
            if cached and (now - cached[0]) < max(self.cache_ttl, 4.0):
                return cached[1]

        if self._is_local_target(target_clean):
            payload = self.collector.get_history_reports()
            payload["node_target"] = "local"
            payload["node_mode"] = "local"
        elif target_clean.startswith(("http://", "https://")):
            payload = self._fetch_http(target_clean, "/api/history", {}, timeout=10.0)
        elif ":" in target_clean and "@" not in target_clean:
            payload = self._fetch_http(f"http://{target_clean}", "/api/history", {}, timeout=10.0)
        else:
            if not RE_SAFE_TARGET.match(target_clean):
                raise ValueError(f"无效的节点地址: {target_clean}")
            host_only = target_clean.split("@", 1)[-1]
            try:
                payload = self._fetch_http(f"http://{host_only}:8765", "/api/history", {}, timeout=1.5)
            except Exception:
                payload = self._fetch_ssh(target_clean, ["python3", "-", "--history"])

        with self._lock:
            self._cache[key] = (time.monotonic(), payload)
        return payload

    def delete_history(self, target: str, report_id: str) -> Dict[str, Any]:
        target_clean = target.strip()
        if self._is_local_target(target_clean):
            res = self.collector.delete_history_report(report_id)
        elif target_clean.startswith(("http://", "https://")):
            res = self._post_http(target_clean, "/api/history/delete", {"report_id": report_id})
        elif ":" in target_clean and "@" not in target_clean:
            res = self._post_http(f"http://{target_clean}", "/api/history/delete", {"report_id": report_id})
        else:
            if not RE_SAFE_TARGET.match(target_clean):
                raise ValueError(f"无效的节点地址: {target_clean}")
            if not RE_SAFE_ARG.match(report_id):
                raise ValueError(f"无效的 report_id: {report_id}")
            host_only = target_clean.split("@", 1)[-1]
            try:
                res = self._post_http(f"http://{host_only}:8765", "/api/history/delete", {"report_id": report_id}, timeout=2.0)
            except Exception:
                res = self._fetch_ssh(target_clean, ["python3", "-", "--delete-history", report_id])

        with self._lock:
            self._cache.pop(("__history__", target_clean, ""), None)
        return res

    def _post_http(self, base_url: str, endpoint: str, body: Dict[str, Any], timeout: float = 4.0) -> Dict[str, Any]:
        url = f"{base_url.rstrip('/')}{endpoint}"
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "Accept": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))


def make_handler(state: MonitorState):
    class MonitorHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Quiet standard request logs except errors
            return

        def _send_bytes(self, code: int, content_type: str, data: bytes) -> None:
            try:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                no_cache = content_type.startswith(("application/json", "text/html", "text/css", "application/javascript"))
                self.send_header("Cache-Control", "no-store, must-revalidate" if no_cache else "public, max-age=60")
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _send_json(self, code: int, obj: Any) -> None:
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send_bytes(code, "application/json; charset=utf-8", data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"status": "ok", "gms_root": str(state.gms_root)})
                return

            if path == "/api/history":
                qs = parse_qs(parsed.query)
                target = (qs.get("target") or [""])[0].strip()
                try:
                    payload = state.get_history(target)
                    self._send_json(HTTPStatus.OK, payload)
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY if target else HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return

            if path == "/api/overview":
                qs = parse_qs(parsed.query)
                target = (qs.get("target") or [""])[0].strip()
                suite = (qs.get("suite") or [""])[0].strip().lower()
                run = (qs.get("run") or [""])[0].strip()
                try:
                    payload = state.get_overview(target, suite, run)
                    self._send_json(HTTPStatus.OK, payload)
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY if target else HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return

            if path.startswith("/report/"):
                parts = path[len("/report/") :].split("/", 2)
                if len(parts) < 3:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                    return
                suite_id_p, run_dir_p, rel_p = unquote(parts[0]), unquote(parts[1]), unquote(parts[2])
                report_qs = parse_qs(parsed.query)
                target_node = (report_qs.get("target") or [""])[0].strip()
                if not target_node:
                    ref = self.headers.get("Referer") or ""
                    if ref:
                        ref_qs = parse_qs(urlparse(ref).query)
                        target_node = (ref_qs.get("target") or [""])[0].strip()
                try:
                    data = state.read_report(target_node, suite_id_p, run_dir_p, rel_p)
                except Exception:
                    data = None
                if data is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Report file not found"})
                    return
                mime, _ = mimetypes.guess_type(rel_p)
                if not mime:
                    mime = "application/octet-stream"
                if mime.startswith("text/") or mime in ("application/javascript", "image/svg+xml"):
                    mime = f"{mime}; charset=utf-8"
                self._send_bytes(HTTPStatus.OK, mime, data)
                return

            # Static files
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            if rel.startswith("static/"):
                rel = rel[len("static/") :]
            target = (state.static_dir / rel).resolve()
            if not str(target).startswith(str(state.static_dir.resolve())) or not target.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return

            mime, _ = mimetypes.guess_type(str(target))
            if not mime:
                mime = "application/octet-stream"
            if mime.startswith("text/") or mime in ("application/javascript", "image/svg+xml"):
                mime = f"{mime}; charset=utf-8"
            self._send_bytes(HTTPStatus.OK, mime, target.read_bytes())

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/history/delete":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                body = json.loads(raw.decode("utf-8"))
                report_id = str(body.get("report_id") or "").strip()
                target = str(body.get("target") or "").strip()
                res = state.delete_history(target, report_id)
                self._send_json(HTTPStatus.OK, res)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    return MonitorHandler


def main() -> None:
    parser = argparse.ArgumentParser(description="GMS / xTS Real-time Progress Monitor Server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument(
        "--gms-root",
        default=str(Path(__file__).resolve().parent.parent),
        help="Path to GMS root directory (default: parent of gms-monitor)",
    )
    args = parser.parse_args()

    static_dir = Path(__file__).resolve().parent / "static"
    state = MonitorState(gms_root=Path(args.gms_root), static_dir=static_dir)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(state))
    print(f"GMS Monitor listening on http://{args.host}:{args.port} (gms_root={state.gms_root})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down GMS Monitor...", flush=True)
        server.shutdown()


if __name__ == "__main__":
    main()
