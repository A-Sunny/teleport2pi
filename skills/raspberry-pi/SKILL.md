---
name: raspberry-pi
description: Raspberry Pi OS administration, systemd services, GPIO, hardware, and performance tuning.
tags:
  - raspberry-pi
  - linux
  - systemd
  - hardware
  - arm
---

# Raspberry Pi Skill

## Purpose

Guidance for working with Raspberry Pi hardware, Raspberry Pi OS, and common Pi services.

## Useful Commands

```bash
# System info
run_command("uname -a")
run_command("cat /proc/cpuinfo | grep Model")
run_command("vcgencmd measure_temp")     # CPU temperature
run_command("free -h")                   # Memory usage
run_command("df -h")                     # Disk usage

# Service management (read-only — writes require confirmation)
run_command("systemctl status teleport2pi")
run_command("systemctl status ollama")

# Ollama
run_command("ollama list")
run_command("ollama ps")
```

## Performance Notes

- Raspberry Pi 5 (8GB) can comfortably run 7B quantized models.
- For best performance: use Q4_K_M or Q5_K_M quantized models.
- Store models on SSD (not microSD) for faster load times.
- Monitor temperature — Pi 5 throttles above 80°C.

## Common Paths

- Install dir: `~/teleport2pi/`
- Config: `~/teleport2pi/config/config.py`
- Logs: `~/teleport2pi/logs/teleport2pi.log`
- Memory data: `~/teleport2pi/data/memory.json`
- Service file: `/etc/systemd/system/teleport2pi.service`

## Rules

- Do not run `sudo` commands through the shell tool without user confirmation.
- Check `systemctl status` before attempting a restart.
- Check disk space (`df -h`) before pulling large models.
