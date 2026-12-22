"""In-container watchdog for the 4 GB Pi, independent of SSH and memory cgroups."""

import csv
import logging
import os
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread

log = logging.getLogger("llm.memory")
DEFAULT_BUDGET = 2400
QWEN35_4B_BUDGET = 2560
RESERVE = 768
PAGE_KIB = os.sysconf("SC_PAGE_SIZE") // 1024
COLUMNS = (
    "unix",
    "model",
    "rss_mib",
    "total_mib",
    "swap_kib_s",
    "faults_s",
    "peak_mib",
    "available_mib",
)


def _counters(path: Path, *names: str) -> tuple[int, ...]:
    """Read related counters from one procfs snapshot, including RSS and its peak."""
    values: dict[str, int] = {}
    try:
        with path.open(encoding="ascii", errors="replace") as stream:
            for line in stream:
                fields = line.split()
                if fields and fields[0] in names:
                    values[fields[0]] = int(fields[1])
                    if len(values) == len(names):
                        return tuple(values[name] for name in names)
    except (OSError, ValueError, IndexError):
        pass
    missing = ", ".join(name for name in names if name not in values)
    raise RuntimeError(f"Memory guard cannot read {missing} in {path.name}")


class MemoryGuard:
    """One instance per server lifetime. Only the child of this runner may be stopped."""

    def __init__(
        self, folder: Path, model: str, *, proc: Path = Path("/proc"), interval: float = 2
    ) -> None:
        self.path = folder / "memory.csv"
        self.model = model
        self.budget = QWEN35_4B_BUDGET if model == "qwen35_4b" else DEFAULT_BUDGET
        self.proc = proc
        self.interval = interval
        self.ready = False
        self.peak_mib = 0
        self._previous: tuple[float, int, int, int] | None = None
        self._swap_seconds = self._fault_seconds = 0.0

    def preflight(self) -> None:
        available = _counters(self.proc / "meminfo", "MemAvailable:")[0] // 1024
        required = self.budget + RESERVE
        if available < required:
            raise RuntimeError(
                f"MemAvailable {available} MiB, need {required} MiB before loading. "
                "Retry after other heavy work finishes."
            )
        if self.path.is_symlink():
            raise RuntimeError("Refusing a symlink for memory.csv")
        log.info(
            "%s · memory guard · available %d MiB · budget %d MiB · reserve %d MiB",
            self.model,
            available,
            self.budget,
            RESERVE,
        )

    def sample(self, pid: int, now: float) -> None:
        child = self.proc / str(pid)
        rss, peak = _counters(child / "status", "VmRSS:", "VmHWM:")
        (runner,) = _counters(self.proc / "self/status", "VmRSS:")
        (available,) = _counters(self.proc / "meminfo", "MemAvailable:")
        incoming, outgoing = _counters(self.proc / "vmstat", "pswpin", "pswpout")
        # Field 12, after a parenthesised command that may itself contain spaces.
        try:
            faults = int((child / "stat").read_text().rsplit(")", 1)[1].split()[9])
        except (IndexError, ValueError, OSError) as exc:
            raise RuntimeError("Memory guard cannot read major faults") from exc
        swap_rate = fault_rate = 0.0
        if self._previous is not None:
            then, old_in, old_out, old_faults = self._previous
            dt = max(now - then, 0.001)
            swap_rate = max(0, incoming + outgoing - old_in - old_out) * PAGE_KIB / dt
            fault_rate = max(0, faults - old_faults) / dt
            # A burst while loading a memory-mapped file is expected. Watch for
            # continuous paging and repeated disk faults during generation.
            self._swap_seconds = self._swap_seconds + dt if swap_rate >= 1024 else 0
            self._fault_seconds = self._fault_seconds + dt if self.ready and fault_rate >= 64 else 0
        self._previous = now, incoming, outgoing, faults
        self.peak_mib = max(self.peak_mib, (peak + 1023) // 1024)
        with self.path.open("a", encoding="ascii", newline="") as stream:
            writer = csv.writer(stream)
            if stream.tell() == 0:
                writer.writerow(COLUMNS)
            writer.writerow(
                (
                    round(time.time(), 3),
                    self.model,
                    round(rss / 1024, 1),
                    round((rss + runner) / 1024, 1),
                    round(swap_rate, 1),
                    round(fault_rate, 1),
                    round(peak / 1024, 1),
                    round(available / 1024, 1),
                )
            )
        if max(rss, peak) + runner > self.budget * 1024:
            raise RuntimeError(
                f"Server peak + runner RSS {(max(rss, peak) + runner) / 1024:.1f} MiB "
                f"exceeds {self.budget} MiB."
            )
        if available < RESERVE * 1024:
            raise RuntimeError(f"MemAvailable below {RESERVE} MiB.")
        if self._swap_seconds >= 10:
            raise RuntimeError("Sustained swap activity (at least 1 MiB/s for 10s).")
        if self._fault_seconds >= 10:
            raise RuntimeError("Sustained major faults during generation (64/s for 10s).")

    @contextmanager
    def watch(self, job: subprocess.Popen[bytes]) -> Iterator[None]:
        stop = Event()
        errors: list[str] = []

        def observe() -> None:
            while not stop.is_set() and job.poll() is None:
                try:
                    self.sample(job.pid, time.monotonic())
                except (RuntimeError, OSError) as exc:
                    if job.poll() is not None:
                        return
                    errors.append(str(exc))
                    log.error("%s · memory guard stopped inference · %s", self.model, exc)
                    job.terminate()
                    try:
                        job.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        job.kill()
                    return
                stop.wait(self.interval)

        worker = Thread(target=observe, daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            worker.join()
            if errors:
                raise RuntimeError(f"{self.model} · memory guard · {errors[0]}")
