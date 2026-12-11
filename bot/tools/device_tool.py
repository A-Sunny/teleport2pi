"""
TelePort2PI — Device Status Tool
Provides: device_status

Read-only host snapshot for the machine running the bot (typically a
Raspberry Pi): CPU model/load/temp, memory, disk, uptime, OS, network
addresses, and TelePort2PI process memory. No writes, no shell — pure
stdlib file reads (/proc, /sys) with graceful degradation on platforms
without them (e.g. macOS dev machines).

Registered SAFE (no confirmation) and always on when agent mode is on.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import socket
import time
from typing import Optional

logger = logging.getLogger(__name__)


def _read_text(path: str) -> Optional[str]:
    try:
        with open(path, "r") as f:
            return f.read()
    except OSError:
        return None


def _fmt_bytes(n: Optional[float]) -> str:
    if n is None:
        return "n/a"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} PB"


def _fmt_uptime(seconds: Optional[float]) -> str:
    if seconds is None:
        return "n/a"
    seconds = int(seconds)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    parts.append(f"{seconds}s")
    return " ".join(parts)


def _parse_meminfo() -> dict:
    """Parse /proc/meminfo into {key: kilobytes} (Linux)."""
    info: dict[str, int] = {}
    raw = _read_text("/proc/meminfo")
    if not raw:
        return info
    for line in raw.splitlines():
        if ":" not in line:
            continue
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts:
            try:
                info[key.strip()] = int(parts[0])
            except ValueError:
                pass
    return info


def _cpu_count() -> int:
    try:
        return len(os.sched_getaffinity(0))  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return os.cpu_count() or 0


def _load_average() -> Optional[tuple[float, float, float]]:
    try:
        return os.getloadavg()  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return None


def _cpu_percent() -> Optional[float]:
    """Busy fraction since boot from /proc/stat (0-100), Linux only."""
    raw = _read_text("/proc/stat")
    if not raw:
        return None
    for line in raw.splitlines():
        if line.startswith("cpu "):
            parts = [int(x) for x in line.split()[1:9]]
            if len(parts) < 8:
                return None
            user, nice, system, idle, iowait, irq, softirq, _steal = parts
            total = user + nice + system + idle + iowait + irq + softirq
            busy = total - idle - iowait
            if total <= 0:
                return None
            return 100.0 * busy / total
    return None


def _cpu_temp_c() -> Optional[float]:
    """SoC temperature in °C (Raspberry Pi), else None."""
    raw = _read_text("/sys/class/thermal/thermal_zone0/temp")
    if raw:
        try:
            return int(raw.strip()) / 1000.0
        except ValueError:
            pass
    return None


def _cpu_model() -> str:
    raw = _read_text("/proc/cpuinfo") or ""
    for line in raw.splitlines():
        if line.lower().startswith(("model name", "hardware")):
            value = line.split(":", 1)[-1].strip()
            if value:
                return value
    machine = platform.machine()
    return machine or "unknown"


def _network_addresses() -> dict:
    """Best-effort {hostname, ipv4 addresses} without external deps."""
    result: dict = {"hostname": socket.gethostname() or "unknown", "ipv4": []}
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
        seen = set()
        for info in infos:
            ip = info[4][0]
            if ip and ip not in seen and not ip.startswith("127."):
                seen.add(ip)
                result["ipv4"].append(ip)
    except (socket.gaierror, UnicodeError, OSError):
        pass
    return result


def make_device_tools() -> dict:
    """Return device_status handler."""

    def device_status() -> dict:
        """Snapshot of host CPU, memory, disk, uptime, OS and network."""
        try:
            lines: list[str] = []

            # ── System ──────────────────────────────────────────────
            system_name = platform.system()
            release = platform.release()
            machine = platform.machine()
            lines.append(f"System: {system_name} {release} ({machine})")
            try:
                lines.append(f"Python: {platform.python_version()}")
            except Exception:
                pass

            # ── CPU ─────────────────────────────────────────────────
            count = _cpu_count()
            model = _cpu_model()
            header = "CPU"
            if count:
                header += f" ({count} cores)"
            header += f": {model}"
            lines.append(header)

            load = _load_average()
            if load is not None:
                lines.append(
                    f"Load average: {load[0]:.2f} (1m), {load[1]:.2f} (5m), {load[2]:.2f} (15m)"
                )
            busy = _cpu_percent()
            if busy is not None:
                lines.append(f"CPU busy since boot: {busy:.1f}%")
            temp = _cpu_temp_c()
            if temp is not None:
                lines.append(f"CPU temperature: {temp:.1f} °C")
            lines.append(f"Uptime: {_fmt_uptime(time.monotonic())}")

            # ── Memory ──────────────────────────────────────────────
            mem = _parse_meminfo()
            if mem:
                total_kb = mem.get("MemTotal")
                avail_kb = mem.get("MemAvailable")
                used_kb = None
                if total_kb is not None and avail_kb is not None:
                    total_b, avail_b = total_kb * 1024, avail_kb * 1024
                    used_b = total_b - avail_b
                    used_kb = used_b // 1024
                    pct = 100.0 * used_b / total_b if total_b else 0.0
                    lines.append(
                        f"Memory: {_fmt_bytes(used_b)} used / {_fmt_bytes(total_b)} "
                        f"total ({pct:.1f}% used), {_fmt_bytes(avail_b)} available"
                    )
                swap_total = mem.get("SwapTotal", 0)
                swap_free = mem.get("SwapFree", 0)
                if swap_total:
                    lines.append(
                        f"Swap: {_fmt_bytes((swap_total - swap_free) * 1024)} used / "
                        f"{_fmt_bytes(swap_total * 1024)} total"
                    )
            else:
                # Non-Linux fallback (macOS dev machines)
                try:
                    import subprocess

                    out = subprocess.run(
                        ["sysctl", "-n", "hw.memsize", "hw.ncpu"],
                        capture_output=True, text=True, timeout=5,
                    )
                    vals = out.stdout.split()
                    if vals and vals[0].isdigit():
                        lines.append(f"Memory total: {_fmt_bytes(int(vals[0]))}")
                except Exception:
                    pass

            # ── Disk ────────────────────────────────────────────────
            try:
                usage = shutil.disk_usage(os.path.abspath(os.path.dirname(__file__)))
                lines.append(
                    f"Disk ({os.path.dirname(os.path.abspath(__file__))}): "
                    f"{_fmt_bytes(usage.used)} used / {_fmt_bytes(usage.total)} total, "
                    f"{_fmt_bytes(usage.free)} free"
                )
            except OSError:
                pass

            # ── Network ─────────────────────────────────────────────
            net = _network_addresses()
            lines.append(f"Hostname: {net['hostname']}")
            if net["ipv4"]:
                lines.append(f"IPv4: {', '.join(net['ipv4'])}")

            # ── This process ────────────────────────────────────────
            try:
                status = _read_text("/proc/self/status") or ""
                for line in status.splitlines():
                    if line.startswith("VmRSS:"):
                        kb = int(line.split()[1])
                        lines.append(f"Bot process RSS: {_fmt_bytes(kb * 1024)}")
                        break
            except (OSError, ValueError, IndexError):
                pass

            return {"success": True, "output": "\n".join(lines)}
        except Exception as e:
            logger.exception("device_status failed")
            return {"success": False, "error": f"device_status failed: {e}"}

    return {"device_status": device_status}


def register_device_tools(registry) -> None:
    """Register device_status into the given ToolRegistry."""
    from .registry import Tool, PermissionLevel

    handlers = make_device_tools()

    registry.register(Tool(
        name="device_status",
        description=(
            "Show a snapshot of the host device running this bot: CPU model, "
            "cores, load average and temperature (Raspberry Pi), memory and swap "
            "usage, disk space, system uptime, hostname and IP addresses. "
            "Use when the user asks about system/device health, CPU/RAM/temperature, "
            "or how much space/memory is left. Read-only; takes no arguments."
        ),
        parameters={"type": "object", "properties": {}, "required": []},
        handler=handlers["device_status"],
        permission=PermissionLevel.SAFE,
        category="System",
    ))
