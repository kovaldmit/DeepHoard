"""Temperature, load and memory of the NVIDIA card, for the page and agents. Only looks: nothing here changes how a book
is read. Every sensor may be missing (laptops and containers hide some), and then it is None, never 0."""
from __future__ import annotations

import collections
import math
import os
import shutil
import subprocess
import threading
import time

FIELDS = ("temperature.gpu", "utilization.gpu", "memory.used", "memory.total", "power.draw")
HOT = ("clocks_throttle_reasons.sw_thermal_slowdown", "clocks_throttle_reasons.hw_thermal_slowdown")
KEYS = ("temp", "load", "used", "total", "power")


def number(text: str) -> float | None:
    """"[N/A]", "[Not Supported]" and the like are no number."""
    try:
        v = float(text)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def parse(line: str, hot: bool) -> dict:
    """One line of nvidia-smi; the name is last, it may hold a comma. `hot`: the two slowdown fields were asked for."""
    n = len(KEYS) + (len(HOT) if hot else 0)
    parts = [p.strip() for p in line.split(",", n)]
    if len(parts) != n + 1:
        raise ValueError(line)
    said = [p.lower() for p in parts[len(KEYS):n] if p.lower() in ("active", "not active")]
    return {**{k: number(p) for k, p in zip(KEYS, parts)}, "hot": "active" in said if said else None, "name": parts[n]}


def read(run=subprocess.run) -> dict | None:
    """The sensors of the card the search uses (the first of CUDA_VISIBLE_DEVICES, as in engine.py); None: no answer.
    An older driver does not know the slowdown fields and refuses the whole question: then it is asked without them."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    vis = os.environ.get("CUDA_VISIBLE_DEVICES", "").split(",")[0].strip()
    for hot in (True, False):
        cmd = [exe, "--query-gpu=" + ",".join((*FIELDS, *(HOT if hot else ()), "name")), "--format=csv,noheader,nounits"]
        try:
            out = run(cmd + (["-i", vis] if vis.isdigit() else []), capture_output=True, text=True, timeout=10,
                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if out.returncode == 0:
                return parse(out.stdout.strip().splitlines()[0], hot)
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            return None
    return None


def hour(samples: list[tuple[float, dict]]) -> dict:
    """What the kept samples say together: the highest temperature and memory, the mean load."""
    of = lambda k: [s[k] for _, s in samples if s.get(k) is not None]  # noqa: E731
    temp, load, used = of("temp"), of("load"), of("used")
    return {"temp_max": max(temp, default=None), "load_avg": round(sum(load) / len(load)) if load else None,
            "used_max": max(used, default=None), "hot": any(of("hot")),
            "minutes": round((samples[-1][0] - samples[0][0]) / 60) if samples else 0}


class Monitor:
    EVERY = 10.0                             # seconds between two looks
    KEPT = 3600.0                            # seconds a sample is kept

    def __init__(self, ask=read, clock=time.time):
        self.ask, self.clock, self.lock = ask, clock, threading.Lock()
        self.samples: collections.deque = collections.deque()
        self.last: dict | None = None
        self.at = 0.0

    def look(self) -> dict | None:
        """The sensors now; a look not older than EVERY is given again, so many open pages cost one question."""
        with self.lock:
            t = self.clock()
            if not 0 <= t - self.at < self.EVERY - 1:
                self.last, self.at = self.ask(), t
                if self.last:
                    self.samples.append((t, self.last))
            while self.samples and not 0 <= t - self.samples[0][0] <= self.KEPT:
                self.samples.popleft()
            return self.last

    def state(self, cpu: bool) -> dict:
        """cpu: the search is set to run on the processor. state: ok / none (a card without sensors) / cpu."""
        now = self.look()
        with self.lock:
            past = hour(list(self.samples))
        return {"state": "ok" if now else "cpu" if cpu else "none", "cpu": cpu, "now": now, "hour": past}

    def watch(self, busy) -> None:
        """Looks on while something is searched, also with no page open. An idle laptop card is left asleep."""
        while True:
            try:
                if busy():
                    self.look()
            except Exception:  # noqa: BLE001  a sensor must not end the thread
                pass
            time.sleep(self.EVERY)
