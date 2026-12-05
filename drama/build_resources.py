"""Bound CUDA build concurrency by visible CPUs and remaining container RAM."""

import os
from pathlib import Path

GIB = 1024**3


def read_number(path):
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def available_memory(proc=Path("/proc"), cgroup=Path("/sys/fs/cgroup")):
    limits = []
    try:
        for line in (proc / "meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                limits.append(int(line.split()[1]) * 1024)
                break
    except (OSError, ValueError):
        pass
    for limit_path, used_path, stat_path, cache_key in (
        ("memory.max", "memory.current", "memory.stat", "inactive_file"),
        (
            "memory/memory.limit_in_bytes",
            "memory/memory.usage_in_bytes",
            "memory/memory.stat",
            "total_inactive_file",
        ),
    ):
        limit, used = read_number(cgroup / limit_path), read_number(cgroup / used_path)
        if limit is not None and used is not None:
            reclaimable = 0
            try:
                stats = dict(line.split() for line in (cgroup / stat_path).read_text().splitlines())
                reclaimable = max(0, int(stats.get(cache_key, 0)))
            except (OSError, ValueError):
                pass
            # Model-download page cache can be reclaimed; do not mistake it for compiler RAM.
            limits.append(max(0, limit - max(0, used - reclaimable)))
    return min(limits) if limits else None


def available_cpus(cgroup=Path("/sys/fs/cgroup")):
    cpus = (
        len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    )
    quota, period = None, None
    try:
        values = (cgroup / "cpu.max").read_text().split()
        if len(values) == 2 and values[0] != "max":
            quota, period = map(int, values)
    except (OSError, ValueError):
        pass
    if quota is None:
        quota = read_number(cgroup / "cpu/cpu.cfs_quota_us")
        period = read_number(cgroup / "cpu/cpu.cfs_period_us")
    if quota is not None and period and quota > 0:
        cpus = min(cpus, max(1, quota // period))
    return max(1, cpus)


def choose_jobs(cpus, memory):
    # Estimate 3 GiB per compiler plus 1 GiB headroom; explicit user overrides remain available.
    ram_jobs = max(1, (memory - GIB) // (3 * GIB)) if memory is not None else 2
    return max(1, min(8, cpus, ram_jobs))


if __name__ == "__main__":
    print(choose_jobs(available_cpus(), available_memory()))
