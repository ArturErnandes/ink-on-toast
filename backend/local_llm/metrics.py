"""Best-effort Linux telemetry and progress while the engine is busy."""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread

log = logging.getLogger("llm.monitor")


def _read(path: Path, field: str = "") -> int | None:
    try:
        with path.open(encoding="ascii", errors="replace") as f:
            for line in f:
                if not field or line.startswith(field + " ") or line.startswith(field + "\t"):
                    return int(line[len(field) :].split()[0])
    except (OSError, ValueError, IndexError):
        pass
    return None


@dataclass
class Measurements:
    peak_rss_mib: int | None = None
    min_available_mib: int | None = None
    max_temp_c: float | None = None
    swap_pages: int | None = None
    container_peak_mib: int | None = None
    _last_swap: int | None = None

    def begin_pass(self) -> None:
        # The OS counter includes unrelated work between the probe and a later run.
        self._last_swap = None

    def sample(self, pid: int | None, *, root: Path = Path("/")) -> None:
        proc = root / "proc"
        if pid is not None:
            rss = _read(proc / str(pid) / "status", "VmHWM:")
            if rss is not None:
                self.peak_rss_mib = max(self.peak_rss_mib or 0, rss // 1024)
        available = _read(proc / "meminfo", "MemAvailable:")
        if available is not None:
            mib = available // 1024
            if self.min_available_mib is None or mib < self.min_available_mib:
                self.min_available_mib = mib
        temp = _read(root / "sys/class/thermal/thermal_zone0/temp")
        if temp is not None:
            self.max_temp_c = max(self.max_temp_c or 0, temp / 1000)
        swapped = _read(proc / "vmstat", "pswpout")
        if swapped is not None:
            change = 0 if self._last_swap is None else max(0, swapped - self._last_swap)
            self.swap_pages = (self.swap_pages or 0) + change
            self._last_swap = swapped
        peak = _read(root / "sys/fs/cgroup/memory.peak")
        if peak is not None:
            self.container_peak_mib = max(self.container_peak_mib or 0, peak // 2**20)

    @contextmanager
    def watch(self, phase: str, pid: int | None = None) -> Iterator[None]:
        start = time.monotonic()
        done = Event()

        def tick() -> None:
            next_log = start + 30
            while not done.wait(2):
                self.sample(pid)
                now = time.monotonic()
                if now >= next_log:
                    log.info(
                        "%s · %.0fs elapsed · peak RSS %s MiB · peak temp %s °C",
                        phase,
                        now - start,
                        self.peak_rss_mib or "n/a",
                        self.max_temp_c or "n/a",
                    )
                    next_log = now + 30

        self.sample(pid)
        worker = Thread(target=tick, daemon=True)
        worker.start()
        try:
            yield
        finally:
            done.set()
            worker.join()
            self.sample(pid)
