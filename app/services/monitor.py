"""Live system & container memory/CPU/disk monitoring."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import psutil

from ..config import CONTAINER_MEM_LIMIT_GB, DATA_DIR


def _read_cgroup_memory() -> tuple[int | None, int | None]:
    """Read container memory usage and limit from cgroup v2 or v1."""
    # cgroup v2
    cur_v2 = Path("/sys/fs/cgroup/memory.current")
    max_v2 = Path("/sys/fs/cgroup/memory.max")
    if cur_v2.exists():
        try:
            used = int(cur_v2.read_text().strip())
            limit_raw = max_v2.read_text().strip() if max_v2.exists() else "max"
            limit = None if limit_raw == "max" else int(limit_raw)
            return used, limit
        except Exception:
            pass

    # cgroup v1 fallback
    cur_v1 = Path("/sys/fs/cgroup/memory/memory.usage_in_bytes")
    max_v1 = Path("/sys/fs/cgroup/memory/memory.limit_in_bytes")
    if cur_v1.exists():
        try:
            used = int(cur_v1.read_text().strip())
            limit = int(max_v1.read_text().strip()) if max_v1.exists() else None
            if limit and limit > (1 << 50):
                limit = None
            return used, limit
        except Exception:
            pass

    return None, None


def get_system_stats() -> dict[str, Any]:
    vm = psutil.virtual_memory()
    swap = psutil.swap_memory()
    cpu_pct = psutil.cpu_percent(interval=None)
    disk = shutil.disk_usage(str(DATA_DIR if DATA_DIR.exists() else Path("/")))

    cg_used, cg_limit = _read_cgroup_memory()
    proc = psutil.Process()
    proc_rss = proc.memory_info().rss
    for child in proc.children(recursive=True):
        try:
            proc_rss += child.memory_info().rss
        except Exception:
            pass

    container_used = cg_used if cg_used is not None else proc_rss
    container_limit = (
        cg_limit if cg_limit is not None else int(CONTAINER_MEM_LIMIT_GB * (1024**3))
    )

    gb = 1024**3
    return {
        "cpu_percent": round(cpu_pct, 1),
        "cpu_count": psutil.cpu_count(logical=True) or 1,
        "container_mem_used_gb": round(container_used / gb, 2),
        "container_mem_limit_gb": round(container_limit / gb, 2),
        "container_mem_percent": round(
            min(100.0, (container_used / max(1, container_limit)) * 100.0), 1
        ),
        "host_mem_used_gb": round(vm.used / gb, 2),
        "host_mem_total_gb": round(vm.total / gb, 2),
        "host_mem_available_gb": round(vm.available / gb, 2),
        "host_mem_percent": round(vm.percent, 1),
        "swap_total_gb": round(swap.total / gb, 2),
        "swap_used_gb": round(swap.used / gb, 2),
        "disk_free_gb": round(disk.free / gb, 1),
        "disk_total_gb": round(disk.total / gb, 1),
        "disk_used_percent": round((disk.used / max(1, disk.total)) * 100.0, 1),
    }
