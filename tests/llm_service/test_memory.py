"""Read Linux counters from a controlled tree. Never allocate GiB in a test."""

import csv
import subprocess
import sys
from pathlib import Path

import pytest


def counters(proc: Path, pid: int, *, free: int = 3400, rss: int = 2110, pages: int = 0) -> None:
    child = proc / str(pid)
    child.mkdir(exist_ok=True, parents=True)
    (proc / "self").mkdir(exist_ok=True)
    (proc / "self/status").write_text("VmRSS:\t 25600 kB\n")
    (proc / "meminfo").write_text(f"MemAvailable: {free * 1024} kB\n")
    (proc / "vmstat").write_text(f"pswpin 0\npswpout {pages}\n")
    (child / "status").write_text(f"VmRSS: {rss * 1024} kB\nVmHWM: {rss * 1024} kB\n")
    (child / "stat").write_text(f"{pid} (llama-server) S 1 0 0 0 0 0 0 0 0 0\n")


def test_preflight_requires_a_system_reserve_and_visible_counters(tmp_path: Path) -> None:
    from local_llm.guard import MemoryGuard

    guard = MemoryGuard(tmp_path, "ruadapt4", proc=tmp_path / "proc")
    with pytest.raises(RuntimeError, match="MemAvailable"):
        guard.preflight()
    counters(tmp_path / "proc", 42, free=3010)
    with pytest.raises(RuntimeError, match="3168"):
        guard.preflight()
    counters(tmp_path / "proc", 42)
    guard.preflight()


def test_only_qwen35_4b_can_pass_the_observed_writing_peak(tmp_path: Path) -> None:
    from local_llm.guard import MemoryGuard

    proc = tmp_path / "proc"
    counters(proc, 47, free=3439)
    guard = MemoryGuard(tmp_path, "qwen35_4b", proc=proc)
    guard.preflight()
    # A 2399.4 MiB server and a 26.7 MiB runner on the second story.
    (proc / "47/status").write_text("VmRSS: 2456986 kB\nVmHWM: 2456986 kB\n")
    (proc / "self/status").write_text("VmRSS: 27341 kB\n")
    guard.sample(47, 0)
    for key in ("qwen35", "ruadapt4"):
        with pytest.raises(RuntimeError, match="2426.1 MiB exceeds 2400 MiB"):
            MemoryGuard(tmp_path, key, proc=proc).sample(47, 0)
    counters(proc, 47, rss=2536)
    with pytest.raises(RuntimeError, match="2560 MiB"):
        guard.sample(47, 2)


def test_qwen35_4b_keeps_the_full_system_reserve(tmp_path: Path) -> None:
    from local_llm.guard import MemoryGuard

    proc = tmp_path / "proc"
    guard = MemoryGuard(tmp_path, "qwen35_4b", proc=proc)
    counters(proc, 47, free=3327)
    with pytest.raises(RuntimeError, match="3328 MiB"):
        guard.preflight()
    counters(proc, 47, free=3328)
    guard.preflight()
    counters(proc, 47, free=767)
    with pytest.raises(RuntimeError, match="768 MiB"):
        guard.sample(47, 0)


def test_guard_stops_the_actual_child_during_load_and_records_the_peak(tmp_path: Path) -> None:
    from local_llm.guard import MemoryGuard

    guard = MemoryGuard(tmp_path, "ruadapt4", proc=tmp_path / "proc", interval=0.02)
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(4)"]) as job:
        counters(tmp_path / "proc", job.pid)
        guard.preflight()
        with pytest.raises(RuntimeError, match="2400"):
            with guard.watch(job):
                # Include the runner. The model alone is still below 2400 MiB.
                child = tmp_path / "proc" / str(job.pid)
                high = child / "new-status"
                high.write_text("VmRSS: 2437120 kB\nVmHWM: 2437120 kB\n")
                high.replace(child / "status")
                assert job.wait(2) != 0
    with (tmp_path / "memory.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    assert rows[-1]["model"] == "ruadapt4"
    assert float(rows[-1]["rss_mib"]) == 2380
    assert float(rows[-1]["total_mib"]) == 2405


def test_guard_only_counts_repeated_major_faults_after_startup(tmp_path: Path) -> None:
    from local_llm.guard import MemoryGuard

    proc = tmp_path / "proc"
    guard = MemoryGuard(tmp_path, "qwen35_4b", proc=proc)
    counters(proc, 47)
    for i in range(8):
        (proc / "47/stat").write_text(f"47 (server) S 1 0 0 0 0 0 0 0 {200 * i} 0\n")
        guard.sample(47, 2 * i)
    guard.ready = True
    with pytest.raises(RuntimeError, match="major faults"):
        for i in range(8, 14):
            (proc / "47/stat").write_text(f"47 (server) S 1 0 0 0 0 0 0 0 {200 * i} 0\n")
            guard.sample(47, 2 * i)


def test_short_memory_spike_is_visible_after_rss_has_fallen(tmp_path: Path) -> None:
    from local_llm.guard import MemoryGuard

    proc = tmp_path / "proc"
    guard = MemoryGuard(tmp_path, "qwen35_4b", proc=proc)
    counters(proc, 47, free=1600)
    (proc / "47/status").write_text("VmRSS: 1048576 kB\nVmHWM: 2621440 kB\n")
    with pytest.raises(RuntimeError, match="2560"):
        guard.sample(47, 0)
    with (tmp_path / "memory.csv").open() as handle:
        row = next(csv.DictReader(handle))
    assert float(row["rss_mib"]) == 1024
    assert float(row["peak_mib"]) == 2560
    assert float(row["available_mib"]) == 1600


def test_swap_burst_during_load_is_allowed_but_sustained_paging_stops_the_run(
    tmp_path: Path,
) -> None:
    from local_llm.guard import MemoryGuard

    proc = tmp_path / "proc"
    guard = MemoryGuard(tmp_path, "qwen35_4b", proc=proc)
    counters(proc, 47)
    guard.sample(47, 0)
    counters(proc, 47, pages=5000)
    guard.sample(47, 2)
    guard.sample(47, 4)
    guard.sample(47, 6)
    with pytest.raises(RuntimeError, match="swap"):
        for i in range(1, 10):
            counters(proc, 47, pages=5000 + 1024 * i)
            guard.sample(47, 6 + i * 2)
    assert (proc / "47/status").is_file()


def test_guard_detects_reserve_exhaustion_and_missing_runtime_counters(tmp_path: Path) -> None:
    from local_llm.guard import MemoryGuard

    proc = tmp_path / "proc"
    guard = MemoryGuard(tmp_path, "qwen35", proc=proc)
    counters(proc, 47, free=700)
    with pytest.raises(RuntimeError, match="MemAvailable"):
        guard.sample(47, 0)
    counters(proc, 47)
    (proc / "47/status").write_text("")
    with pytest.raises(RuntimeError, match="RSS"):
        guard.sample(47, 2)
