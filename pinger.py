"""
Ping worker.

Two ping methods:
- ICMP: shells out to Windows ping.exe (no admin required, unlike most Python
        ICMP libraries which need raw socket privileges).
- TCP:  measures how long a TCP connect() takes. Useful when the target blocks
        ICMP echo (common for game servers behind AWS).

The PingWorker runs as a daemon Thread. It buffers a few results before
writing to SQLite to keep DB chatter down.
"""
from __future__ import annotations

import re
import socket
import subprocess
import threading
import time
from datetime import datetime

import db

# Matches "time=12ms", "time=12.3 ms", "time<1ms" in Windows ping output.
_TIME_RE = re.compile(r"time[=<](\d+\.?\d*)\s*ms", re.IGNORECASE)

# Hide the ping.exe console window on Windows (avoids flashing black boxes).
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def icmp_ping(target: str, timeout_ms: int = 2000) -> float | None:
    """Single ICMP ping via Windows ping.exe. Returns latency in ms, or None."""
    try:
        result = subprocess.run(
            ["ping", "-n", "1", "-w", str(timeout_ms), target],
            capture_output=True,
            text=True,
            timeout=(timeout_ms / 1000) + 1,
            creationflags=_CREATE_NO_WINDOW,
        )
        if result.returncode != 0:
            return None
        match = _TIME_RE.search(result.stdout)
        return float(match.group(1)) if match else None
    except (subprocess.TimeoutExpired, OSError):
        return None


def tcp_ping(target: str, port: int, timeout_s: float = 2.0) -> float | None:
    """Time a TCP connect() handshake. Returns latency in ms, or None."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout_s)
    try:
        start = time.perf_counter()
        sock.connect((target, port))
        return (time.perf_counter() - start) * 1000
    except (socket.timeout, OSError):
        return None
    finally:
        sock.close()


class PingWorker(threading.Thread):
    """
    Background thread that pings on an interval and writes batches to SQLite.

    Usage:
        worker = PingWorker(session_id, "8.8.8.8", method="icmp", interval_s=1.0)
        worker.start()
        ...
        worker.stop()
        worker.join()
    """

    BUFFER_FLUSH_SIZE = 5  # write to DB every N samples

    def __init__(
        self,
        session_id: int,
        target: str,
        method: str = "icmp",
        port: int | None = None,
        interval_s: float = 1.0,
    ):
        super().__init__(daemon=True)
        self.session_id = session_id
        self.target = target
        self.method = method
        self.port = port
        self.interval_s = interval_s

        self._stop_event = threading.Event()
        self._buffer: list[tuple] = []
        self._lock = threading.Lock()

        # Exposed to the UI for live "last result" display
        self.last_latency: float | None = None
        self.last_status: str | None = None
        self.total_count: int = 0
        self.success_count: int = 0

    def run(self) -> None:
        while not self._stop_event.is_set():
            ts = datetime.now()

            if self.method == "icmp":
                latency = icmp_ping(self.target)
            elif self.method == "tcp":
                latency = tcp_ping(self.target, self.port or 443)
            else:
                latency = None

            status = "Success" if latency is not None else "Timeout"
            self.last_latency = latency
            self.last_status = status
            self.total_count += 1
            if latency is not None:
                self.success_count += 1

            with self._lock:
                self._buffer.append(
                    (self.session_id, ts.isoformat(), latency, status)
                )
                if len(self._buffer) >= self.BUFFER_FLUSH_SIZE:
                    self._flush_locked()

            # Sleep but wake immediately if stop() is called
            self._stop_event.wait(self.interval_s)

        # Final flush + mark session ended
        with self._lock:
            self._flush_locked()
        db.end_session(self.session_id)

    def _flush_locked(self) -> None:
        """Caller must hold self._lock."""
        if not self._buffer:
            return
        try:
            db.insert_pings(self._buffer)
            self._buffer.clear()
        except Exception as exc:  # noqa: BLE001  — log and keep going
            print(f"[pinger] DB write failed: {exc}")

    def stop(self) -> None:
        self._stop_event.set()
