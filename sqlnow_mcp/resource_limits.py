from __future__ import annotations

import platform
import subprocess
from pathlib import Path


def system_ram_bytes() -> int:
    if Path("/proc/meminfo").exists():
        with Path("/proc/meminfo").open(encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return kb * 1024
    if platform.system() == "Darwin":
        output = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip()
        return int(output)
    raise RuntimeError("Unable to determine system RAM for percentage memory_limit")


def resolve_memory_limit(value: str) -> str:
    text = value.strip()
    if text.endswith("%"):
        pct = float(text[:-1].strip())
        if pct <= 0:
            raise ValueError(f"Invalid memory_limit percentage: {value!r}")
        total = system_ram_bytes()
        return format_bytes(int(total * (pct / 100.0)))
    return text


def format_bytes(num_bytes: int) -> str:
    gib = num_bytes / (1024**3)
    if gib >= 1:
        return f"{gib:.1f}GiB"
    mib = num_bytes / (1024**2)
    return f"{mib:.0f}MiB"
