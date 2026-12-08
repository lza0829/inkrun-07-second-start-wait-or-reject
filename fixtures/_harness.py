"""验袋共用夹具：起停真 API、发请求、等条件。

每个验袋脚本独立起一个临时库与临时证据目录，跑完即弃，不碰 data/ 正式库。
用法：在仓库根执行 `python fixtures/<脚本>.py`，退出码 0 即过关。
需要环境：后端依赖（fastapi/uvicorn）已装；如用虚拟环境，设 INKRUN_PYTHON 指向其 python。
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def call(self, method: str, path: str, body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        url = self.base + urllib.parse.quote(path, safe="/")
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                text = r.read().decode("utf-8")
                return r.status, (json.loads(text) if text else None)
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8")
            try:
                payload = json.loads(text) if text else None
            except json.JSONDecodeError:
                payload = text
            return e.code, payload

    def ok(self, method: str, path: str, body=None):
        code, payload = self.call(method, path, body)
        if code >= 400:
            raise AssertionError(f"{method} {path} 期望成功，实得 {code}: {payload}")
        return payload

    def get(self, path):
        return self.ok("GET", path)

    def post(self, path, body=None):
        return self.ok("POST", path, body)

    def job(self, jid: int):
        for j in self.get("/作业"):
            if j["id"] == jid:
                return j
        raise AssertionError(f"找不到作业#{jid}")

    def head_state(self, head_id: str):
        for h in self.get("/机头"):
            if h["id"] == head_id:
                return h["state"]
        raise AssertionError(f"找不到机头 {head_id}")

    def lock(self, head_id: str):
        for lk in self.get("/独占"):
            if lk["head_id"] == head_id:
                return lk
        raise AssertionError(f"找不到机头闩 {head_id}")

    def seam(self):
        return self.get("/合缝")


class Env:
    """隔离的一套 API + 临时库 + 临时证据目录。with 语法保证收尾。"""

    def __init__(self, start_delay_ms: int = 0):
        self.tmp = Path(tempfile.mkdtemp(prefix="inkrun-fixture-"))
        self.db = self.tmp / "inkrun.db"
        self.port = _free_port()
        self.start_delay_ms = start_delay_ms
        self.proc: subprocess.Popen | None = None
        self.api: Api | None = None

    # ---- 进程

    def _python(self):
        return os.environ.get("INKRUN_PYTHON") or sys.executable

    def start_api(self):
        env = dict(os.environ)
        env["INKRUN_DB"] = str(self.db)
        env["INKRUN_HOME"] = str(self.tmp)
        env["INKRUN_START_DELAY_MS"] = str(self.start_delay_ms)
        env.pop("PYTHONPATH", None)
        log = open(self.tmp / "api.log", "ab")
        self.proc = subprocess.Popen(
            [self._python(), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=str(BACKEND),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        base = f"http://127.0.0.1:{self.port}/api"
        self.api = Api(base)
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                self.api.get("/健康")
                return self.api
            except (urllib.error.URLError, ConnectionError, AssertionError, OSError):
                if self.proc.poll() is not None:
                    break
                time.sleep(0.15)
        raise RuntimeError(f"API 未起：{self._log_tail()}")

    def kill_api(self):
        """强杀 API（模拟飞行中进程被杀）。"""
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.proc.wait(timeout=10)
        self.proc = None
        self.api = None

    def restart_api(self):
        self.kill_api()
        return self.start_api()

    def _log_tail(self):
        try:
            return (self.tmp / "api.log").read_text(encoding="utf-8")[-2000:]
        except FileNotFoundError:
            return "(无日志)"

    def close(self):
        self.kill_api()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def __enter__(self):
        self.start_api()
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- 证据文件

    def queue_files(self):
        d = self.tmp / "seat_wait_queue"
        return sorted(p.name for p in d.glob("*.json")) if d.exists() else []

    def reject_files(self):
        d = self.tmp / "seat_wait_reject"
        return sorted(p.name for p in d.glob("*.json")) if d.exists() else []


def wait_for(predicate, timeout=8.0, interval=0.1, what="条件"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError(f"等待超时：{what}")


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def assert_clean_seam(api: Api, where: str):
    seam = api.seam()
    check(seam["一致"], f"{where}：合缝撕裂 {seam['问题']}")
    return seam


def job_on_head(api: Api, head_id: str, status: str):
    return [j for j in api.get("/作业") if j["head_id"] == head_id and j["status"] == status]
