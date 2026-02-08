#!/usr/bin/env python3
"""
System Health Diagnostic — fast triage for resource hogs.

Outputs JSON with system stats, runaway processes, stale sessions,
and orphaned processes. Designed to run in <2s.

Usage: system-health [--json]
"""

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta


def parse_size_to_mb(size_str):
    """Parse a size string like '6903G', '157M', '2518G', '45T' to MB."""
    m = re.match(r'([\d.]+)([KMGTP]?)', size_str.strip(), re.IGNORECASE)
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2).upper()
    if unit == "K":
        return val / 1024
    elif unit == "M":
        return val
    elif unit == "G":
        return val * 1024
    elif unit == "T":
        return val * 1024 * 1024
    elif unit == "P":
        return val * 1024 * 1024 * 1024
    return val / (1024 * 1024)  # assume bytes


def format_size(mb):
    """Format MB as a human-readable size string."""
    if mb >= 1024 * 1024:
        return f"{mb / (1024 * 1024):.1f}TB"
    elif mb >= 1024:
        return f"{mb / 1024:.1f}GB"
    elif mb >= 1:
        return f"{mb:.0f}MB"
    else:
        return f"{mb * 1024:.0f}KB"


def get_system_stats():
    """Get load, CPU, memory, and battery stats from a single top snapshot."""
    stats = {}
    try:
        result = subprocess.run(
            ["top", "-l", "1", "-n", "0", "-stats", "pid"],
            capture_output=True, text=True, timeout=5
        )
        for line in result.stdout.splitlines():
            if line.startswith("Load Avg:"):
                parts = line.replace("Load Avg:", "").strip().split(",")
                stats["load_1m"] = float(parts[0].strip())
                stats["load_5m"] = float(parts[1].strip())
                stats["load_15m"] = float(parts[2].strip())
            elif line.startswith("CPU usage:"):
                m = re.findall(r'([\d.]+)%\s+(\w+)', line)
                for val, label in m:
                    if label == "idle":
                        stats["cpu_idle_pct"] = float(val)
                    elif label == "user":
                        stats["cpu_user_pct"] = float(val)
                    elif label == "sys":
                        stats["cpu_sys_pct"] = float(val)
            elif line.startswith("PhysMem:"):
                m_used = re.search(r'(\d+)([MG])\s+used', line)
                m_free = re.search(r'(\d+)([MG])\s+unused', line)
                if m_used:
                    val = int(m_used.group(1))
                    stats["ram_used_mb"] = val * 1024 if m_used.group(2) == "G" else val
                if m_free:
                    val = int(m_free.group(1))
                    stats["ram_free_mb"] = val * 1024 if m_free.group(2) == "G" else val
            elif line.startswith("VM:"):
                # Parse: VM: 677T vsize, ..., 51239523(0) swapins, 60090632(0) swapouts.
                m_in = re.search(r'(\d+)\(\d+\)\s+swapins', line)
                m_out = re.search(r'(\d+)\(\d+\)\s+swapouts', line)
                if m_in:
                    stats["swap_ins"] = int(m_in.group(1))
                if m_out:
                    stats["swap_outs"] = int(m_out.group(1))
            elif line.startswith("Disks:"):
                # Parse: Disks: 295649172/6903G read, 94967567/2518G written.
                m_r = re.search(r'(\d+)/([\d.]+[KMGTP]?)\s+read', line, re.IGNORECASE)
                m_w = re.search(r'(\d+)/([\d.]+[KMGTP]?)\s+written', line, re.IGNORECASE)
                if m_r:
                    stats["disk_read_ops"] = int(m_r.group(1))
                    stats["disk_read_mb"] = round(parse_size_to_mb(m_r.group(2)))
                if m_w:
                    stats["disk_write_ops"] = int(m_w.group(1))
                    stats["disk_write_mb"] = round(parse_size_to_mb(m_w.group(2)))
            elif line.startswith("Networks:"):
                # Parse: Networks: packets: 685487446/866G in, 241020236/157G out.
                m_in = re.search(r'(\d+)/([\d.]+[KMGTP]?)\s+in', line, re.IGNORECASE)
                m_out = re.search(r'(\d+)/([\d.]+[KMGTP]?)\s+out', line, re.IGNORECASE)
                if m_in:
                    stats["net_packets_in"] = int(m_in.group(1))
                    stats["net_in_mb"] = round(parse_size_to_mb(m_in.group(2)))
                if m_out:
                    stats["net_packets_out"] = int(m_out.group(1))
                    stats["net_out_mb"] = round(parse_size_to_mb(m_out.group(2)))
            elif line.startswith("Processes:"):
                m = re.search(r'(\d+)\s+total', line)
                if m:
                    stats["process_count"] = int(m.group(1))
    except Exception:
        pass

    # CPU count
    try:
        result = subprocess.run(["sysctl", "-n", "hw.ncpu"],
                                capture_output=True, text=True, timeout=2)
        stats["cpu_count"] = int(result.stdout.strip())
    except Exception:
        stats["cpu_count"] = 0

    # Battery
    try:
        result = subprocess.run(["pmset", "-g", "batt"],
                                capture_output=True, text=True, timeout=2)
        output = result.stdout
        m = re.search(r'(\d+)%', output)
        if m:
            stats["battery_pct"] = int(m.group(1))
        stats["on_ac"] = "AC Power" in output
        if "charging" in output.lower():
            stats["battery_state"] = "charging"
        elif "discharging" in output.lower():
            stats["battery_state"] = "discharging"
        else:
            stats["battery_state"] = "charged"
    except Exception:
        pass

    # Thermal pressure
    try:
        result = subprocess.run(["pmset", "-g", "therm"],
                                capture_output=True, text=True, timeout=2)
        output = result.stdout.lower()
        if "trapping" in output:
            stats["thermal_pressure"] = "Trapping"
        elif "heavy" in output:
            stats["thermal_pressure"] = "Heavy"
        elif "moderate" in output:
            stats["thermal_pressure"] = "Moderate"
        elif "nominal" in output or "normal" in output:
            stats["thermal_pressure"] = "Normal"
        else:
            # Try to extract CPU_Speed_Limit as a signal
            m = re.search(r'cpu_speed_limit\s*=\s*(\d+)', output)
            if m:
                speed = int(m.group(1))
                if speed < 50:
                    stats["thermal_pressure"] = "Heavy"
                elif speed < 80:
                    stats["thermal_pressure"] = "Moderate"
                else:
                    stats["thermal_pressure"] = "Normal"
            else:
                stats["thermal_pressure"] = "Normal"
    except Exception:
        stats["thermal_pressure"] = "Normal"

    return stats


def get_processes():
    """Get all user processes with CPU, memory, start time, and command."""
    procs = []
    try:
        result = subprocess.run(
            ["ps", "aux", "-r"],
            capture_output=True, text=True, timeout=5
        )
        user = os.environ.get("USER", "")
        for line in result.stdout.splitlines()[1:]:  # skip header
            parts = line.split(None, 10)
            if len(parts) < 11:
                continue
            proc = {
                "user": parts[0],
                "pid": int(parts[1]),
                "cpu": float(parts[2]),
                "mem_pct": float(parts[3]),
                "rss_mb": int(parts[5]) / 1024,
                "tty": parts[6],
                "state": parts[7],
                "started": parts[8],
                "cputime": parts[9],
                "command": parts[10],
            }
            procs.append(proc)
    except Exception:
        pass
    return procs


def parse_cputime(t):
    """Parse ps TIME format (e.g., '60:23.45' or '1:02:03.45') to seconds."""
    try:
        parts = t.split(":")
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        elif len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
    except Exception:
        pass
    return 0


def parse_started(started_str):
    """Parse macOS ps STARTED field into a datetime.

    Handles 3 formats:
    - '10:30AM' or '2:15PM' — started today
    - 'Tue04PM' or 'Mon11AM' — started this week (day + hour + AM/PM)
    - 'Jan15' or 'Dec03' — started earlier this year (or last year if in future)
    """
    now = datetime.now()
    if not started_str or not started_str.strip():
        return None
    s = started_str.strip()
    try:
        # Format 1: HH:MMAM/PM (today)
        m = re.match(r'^(\d{1,2}):(\d{2})(AM|PM)$', s, re.IGNORECASE)
        if m:
            hour = int(m.group(1))
            minute = int(m.group(2))
            ampm = m.group(3).upper()
            if ampm == "PM" and hour != 12:
                hour += 12
            elif ampm == "AM" and hour == 12:
                hour = 0
            return now.replace(hour=hour, minute=minute, second=0, microsecond=0)

        # Format 2: DayHHAM/PM (this week, e.g., 'Tue04PM')
        m = re.match(r'^([A-Z][a-z]{2})(\d{2})(AM|PM)$', s, re.IGNORECASE)
        if m:
            day_name = m.group(1).capitalize()
            hour = int(m.group(2))
            ampm = m.group(3).upper()
            if ampm == "PM" and hour != 12:
                hour += 12
            elif ampm == "AM" and hour == 12:
                hour = 0
            days = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
            if day_name in days:
                target_wd = days[day_name]
                current_wd = now.weekday()
                delta = current_wd - target_wd
                if delta < 0:
                    delta += 7
                if delta == 0 and hour > now.hour:
                    delta = 7
                dt = now - timedelta(days=delta)
                return dt.replace(hour=hour, minute=0, second=0, microsecond=0)

        # Format 3: MonDD (e.g., 'Jan15', 'Dec03')
        m = re.match(r'^([A-Z][a-z]{2})(\d{2})$', s, re.IGNORECASE)
        if m:
            month_name = m.group(1).capitalize()
            day = int(m.group(2))
            months = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
                       "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}
            if month_name in months:
                month = months[month_name]
                year = now.year
                dt = datetime(year, month, day)
                if dt > now:
                    dt = datetime(year - 1, month, day)
                return dt
    except Exception:
        pass
    return None


def human_age(dt):
    """Convert a datetime to a human-readable age string like '2h ago'."""
    if dt is None:
        return "?"
    now = datetime.now()
    diff = now - dt
    secs = int(diff.total_seconds())
    if secs < 0:
        return "just now"
    if secs < 60:
        return f"{secs}s ago"
    if secs < 3600:
        return f"{secs // 60}m ago"
    if secs < 86400:
        return f"{secs // 3600}h ago"
    days = secs // 86400
    if days < 14:
        return f"{days}d ago"
    return f"{days // 7}w ago"


def age_seconds(dt):
    """Return seconds since dt, or -1 if unknown."""
    if dt is None:
        return -1
    return max(0, int((datetime.now() - dt).total_seconds()))


def classify_process(cmd):
    """Classify a process into a category."""
    if not cmd or not cmd.strip():
        return "other"
    cmd_lower = cmd.lower()
    parts = cmd_lower.strip().split("/")[-1].split()
    basename = parts[0] if parts else ""
    if "claude" in cmd_lower and (basename == "claude" or "/claude" in cmd_lower):
        return "claude-session"
    if "opencode" in cmd_lower:
        return "opencode-session"
    if "next-server" in cmd_lower or "next dev" in cmd_lower:
        return "nextjs-dev"
    if "node" in cmd_lower and "pnpm dev" in cmd_lower:
        return "dev-server"
    if "node" in cmd_lower and "vite" in cmd_lower:
        return "dev-server"
    if "project-status" in cmd_lower:
        return "project-status-hook"
    if "python" in cmd_lower and "hook" in cmd_lower:
        return "hook-script"
    if "node" in cmd_lower and "mcp-server" in cmd_lower:
        return "mcp-server"
    if "node" in cmd_lower:
        return "node"
    if "python" in cmd_lower:
        return "python"
    if "Chrome" in cmd:
        if "gpu-process" in cmd:
            return "chrome-gpu"
        if "renderer" in cmd:
            return "chrome-tab"
        if "Chrome.app" in cmd and "Helper" not in cmd:
            return "chrome-main"
        return "chrome-other"
    return "other"


def get_parent_pid(pid):
    """Get parent PID of a process."""
    try:
        result = subprocess.run(
            ["ps", "-o", "ppid=", "-p", str(pid)],
            capture_output=True, text=True, timeout=2
        )
        return int(result.stdout.strip())
    except Exception:
        return -1


def get_child_count(pid):
    """Count direct child processes of a PID."""
    try:
        result = subprocess.run(
            ["pgrep", "-cP", str(pid)],
            capture_output=True, text=True, timeout=2
        )
        return int(result.stdout.strip())
    except Exception:
        return 0


def extract_project_path(cmd):
    """Try to extract a project path from a command string."""
    # Look for /Users/.../Projects/... pattern
    m = re.search(r'(/Users/[^ ]*?/Projects/[^/ ]+)', cmd)
    if m:
        return m.group(1).split("/Projects/")[1]
    # Look for common project dir patterns
    m = re.search(r'/([^/]+)/node_modules/', cmd)
    if m:
        return m.group(1)
    return None


def analyze(procs, exclude_pids):
    """Analyze processes and return findings."""
    user = os.environ.get("USER", "")
    findings = []

    # Group by category
    categories = {}
    for p in procs:
        if p["user"] != user:
            continue
        cat = classify_process(p["command"])
        if cat not in categories:
            categories[cat] = []
        categories[cat].append(p)

    # 1. Runaway processes (>50% CPU, accumulated >5min CPU time)
    for p in procs:
        if p["user"] != user:
            continue
        if p["pid"] in exclude_pids:
            continue
        cputime_s = parse_cputime(p["cputime"])
        if p["cpu"] > 50 and cputime_s > 300:
            project = extract_project_path(p["command"]) or ""
            cat = classify_process(p["command"])
            ppid = get_parent_pid(p["pid"])
            dt = parse_started(p["started"])
            findings.append({
                "severity": "critical",
                "type": "runaway",
                "pid": p["pid"],
                "cpu": p["cpu"],
                "ram_mb": round(p["rss_mb"]),
                "cputime": p["cputime"],
                "started": p["started"],
                "age_human": human_age(dt),
                "category": cat,
                "project": project,
                "orphaned": ppid == 1,
                "command_short": p["command"][:120],
            })

    # 2. Stale Claude/opencode sessions
    for cat in ["claude-session", "opencode-session"]:
        sessions = categories.get(cat, [])
        stale = []
        has_very_old = False
        for s in sessions:
            if s["pid"] in exclude_pids:
                continue
            dt = parse_started(s["started"])
            age_s = age_seconds(dt)
            if age_s > 86400:  # >24h
                has_very_old = True
            children = get_child_count(s["pid"])
            stale.append({
                "pid": s["pid"],
                "cpu": s["cpu"],
                "ram_mb": round(s["rss_mb"]),
                "cputime": s["cputime"],
                "started": s["started"],
                "age_human": human_age(dt),
                "age_seconds": age_s,
                "children": children,
                "tty": s["tty"],
            })
        if stale:
            total_ram = sum(s["ram_mb"] for s in stale)
            severity = "medium"
            if total_ram > 500 or has_very_old:
                severity = "high"
            if total_ram > 1000 and has_very_old:
                severity = "critical"
            findings.append({
                "severity": severity,
                "type": "stale_sessions",
                "category": cat,
                "count": len(stale),
                "total_ram_mb": round(total_ram),
                "sessions": stale,
            })

    # 3. Orphaned processes (PPID=1, user-owned, not system)
    skip_orphan_cats = {"chrome-main", "chrome-gpu", "chrome-tab", "chrome-other", "other"}
    for p in procs:
        if p["user"] != user:
            continue
        if p["pid"] in exclude_pids:
            continue
        cat = classify_process(p["command"])
        if cat in skip_orphan_cats:
            continue
        # Already caught as runaway
        if any(f["type"] == "runaway" and f["pid"] == p["pid"] for f in findings):
            continue
        ppid = get_parent_pid(p["pid"])
        if ppid == 1 and p["cpu"] > 5:
            project = extract_project_path(p["command"]) or ""
            findings.append({
                "severity": "medium",
                "type": "orphaned",
                "pid": p["pid"],
                "cpu": p["cpu"],
                "ram_mb": round(p["rss_mb"]),
                "category": cat,
                "project": project,
                "command_short": p["command"][:120],
            })

    # 4. Runaway hook scripts (project-status, etc.)
    for cat in ["project-status-hook", "hook-script"]:
        hooks = categories.get(cat, [])
        runaway_hooks = [h for h in hooks if h["cpu"] > 20]
        if runaway_hooks:
            findings.append({
                "severity": "critical",
                "type": "runaway_hooks",
                "category": cat,
                "count": len(runaway_hooks),
                "total_cpu": round(sum(h["cpu"] for h in runaway_hooks)),
                "pids": [h["pid"] for h in runaway_hooks],
            })

    # 5. Node process sprawl
    node_procs = categories.get("node", []) + categories.get("mcp-server", [])
    if len(node_procs) > 50:
        total_ram = sum(p["rss_mb"] for p in node_procs)
        findings.append({
            "severity": "low",
            "type": "process_sprawl",
            "category": "node",
            "count": len(node_procs),
            "total_ram_mb": round(total_ram),
        })

    # 6. CPU-time anomalies (processes with >1hr accumulated CPU time)
    skip_cpu_cats = {"chrome-main", "chrome-gpu", "chrome-other", "other"}
    cpu_hogs = []
    for p in procs:
        if p["user"] != user:
            continue
        if p["pid"] in exclude_pids:
            continue
        cat = classify_process(p["command"])
        if cat in skip_cpu_cats:
            continue
        cputime_s = parse_cputime(p["cputime"])
        if cputime_s > 3600:  # >1hr
            hours = int(cputime_s // 3600)
            mins = int((cputime_s % 3600) // 60)
            cpu_hogs.append({
                "pid": p["pid"],
                "category": cat,
                "cpu": p["cpu"],
                "ram_mb": round(p["rss_mb"]),
                "cputime": p["cputime"],
                "cputime_human": f"{hours}h {mins}m",
                "command_short": p["command"][:80],
            })
    if cpu_hogs:
        cpu_hogs.sort(key=lambda x: parse_cputime(x["cputime"]), reverse=True)
        findings.append({
            "severity": "low",
            "type": "cpu_time_hog",
            "processes": cpu_hogs[:5],
            "count": len(cpu_hogs),
        })

    # Sort by severity
    severity_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    findings.sort(key=lambda f: severity_order.get(f["severity"], 99))

    return findings


SNAPSHOT_PATH = os.path.expanduser("~/.claude/cache/system-health-last.json")


def save_snapshot(stats, findings):
    """Save current stats and finding summaries for diffing on next run."""
    snapshot = {
        "timestamp": time.time(),
        "load_1m": stats.get("load_1m", 0),
        "ram_free_mb": stats.get("ram_free_mb", 0),
        "process_count": stats.get("process_count", 0),
        "cpu_idle_pct": stats.get("cpu_idle_pct", 0),
        "swap_ins": stats.get("swap_ins", 0),
        "swap_outs": stats.get("swap_outs", 0),
        "disk_read_mb": stats.get("disk_read_mb", 0),
        "disk_write_mb": stats.get("disk_write_mb", 0),
        "net_in_mb": stats.get("net_in_mb", 0),
        "net_out_mb": stats.get("net_out_mb", 0),
        "finding_count": len(findings),
        "finding_types": [f["type"] for f in findings],
        "finding_pids": [f.get("pid") for f in findings if f.get("pid")],
    }
    try:
        os.makedirs(os.path.dirname(SNAPSHOT_PATH), exist_ok=True)
        with open(SNAPSHOT_PATH, "w") as fh:
            json.dump(snapshot, fh)
    except Exception:
        pass


def load_last_snapshot():
    """Load previous snapshot, or None if missing/stale (>24h)."""
    try:
        with open(SNAPSHOT_PATH) as fh:
            snap = json.load(fh)
        age = time.time() - snap.get("timestamp", 0)
        if age > 86400:  # >24h, stale
            return None
        snap["_age_seconds"] = age
        return snap
    except Exception:
        return None


def format_diff(prev, stats, findings):
    """Format a diff section comparing current state to previous snapshot."""
    if prev is None:
        return ""
    age_s = prev.get("_age_seconds", 0)
    if age_s < 60:
        time_label = f"{int(age_s)}s ago"
    elif age_s < 3600:
        time_label = f"{int(age_s // 60)}m ago"
    else:
        time_label = f"{age_s / 3600:.1f}h ago"

    lines = [f"### Changes since last run ({time_label})", ""]

    # Load delta
    load_now = stats.get("load_1m", 0)
    load_prev = prev.get("load_1m", 0)
    load_d = load_now - load_prev
    sign = "+" if load_d >= 0 else ""
    lines.append(f"- Load: {load_prev:.1f} → {load_now:.1f} ({sign}{load_d:.1f})")

    # RAM delta
    ram_now = stats.get("ram_free_mb", 0)
    ram_prev = prev.get("ram_free_mb", 0)
    ram_d = ram_now - ram_prev
    if ram_d > 0:
        lines.append(f"- Free RAM: +{ram_d}MB freed")
    elif ram_d < 0:
        lines.append(f"- Free RAM: {ram_d}MB consumed")
    else:
        lines.append(f"- Free RAM: unchanged")

    # Process count delta
    proc_now = stats.get("process_count", 0)
    proc_prev = prev.get("process_count", 0)
    proc_d = proc_now - proc_prev
    sign = "+" if proc_d >= 0 else ""
    lines.append(f"- Processes: {proc_prev} → {proc_now} ({sign}{proc_d})")

    # Disk I/O delta (cumulative, so delta = activity since last run)
    disk_r_prev = prev.get("disk_read_mb", 0)
    disk_w_prev = prev.get("disk_write_mb", 0)
    disk_r_now = stats.get("disk_read_mb", 0)
    disk_w_now = stats.get("disk_write_mb", 0)
    disk_r_d = disk_r_now - disk_r_prev
    disk_w_d = disk_w_now - disk_w_prev
    if disk_r_d > 0 or disk_w_d > 0:
        lines.append(f"- Disk I/O: +{format_size(disk_r_d)} read, +{format_size(disk_w_d)} written")

    # Network I/O delta
    net_in_prev = prev.get("net_in_mb", 0)
    net_out_prev = prev.get("net_out_mb", 0)
    net_in_now = stats.get("net_in_mb", 0)
    net_out_now = stats.get("net_out_mb", 0)
    net_in_d = net_in_now - net_in_prev
    net_out_d = net_out_now - net_out_prev
    if net_in_d > 0 or net_out_d > 0:
        lines.append(f"- Network I/O: +{format_size(net_in_d)} in, +{format_size(net_out_d)} out")

    # Finding changes
    prev_types = set(prev.get("finding_types", []))
    curr_types = set(f["type"] for f in findings)
    resolved = prev_types - curr_types
    new_issues = curr_types - prev_types
    if resolved:
        lines.append(f"- Resolved: {', '.join(sorted(resolved))}")
    if new_issues:
        lines.append(f"- New issues: {', '.join(sorted(new_issues))}")
    if not resolved and not new_issues and prev_types:
        lines.append(f"- Issues unchanged: {', '.join(sorted(curr_types))}")

    lines.append("")
    return "\n".join(lines)


def format_text(stats, findings, prev_snapshot=None):
    """Format results as human-readable text."""
    lines = []

    # System summary
    idle = stats.get("cpu_idle_pct", 0)
    load = stats.get("load_1m", 0)
    cores = stats.get("cpu_count", 0)
    free_mb = stats.get("ram_free_mb", 0)
    batt = stats.get("battery_pct")
    batt_state = stats.get("battery_state", "")
    swap_ins = stats.get("swap_ins", 0)
    swap_outs = stats.get("swap_outs", 0)
    thermal = stats.get("thermal_pressure", "Normal")

    # Classify swap pressure
    swap_total = swap_ins + swap_outs
    if swap_total == 0:
        swap_label = "None"
    elif swap_total < 2_000_000:
        swap_label = "Low"
    elif swap_total < 20_000_000:
        swap_label = "Moderate"
    else:
        swap_label = "Heavy"

    # Health rating
    health = "HEALTHY"
    if idle <= 30 or thermal in ("Heavy", "Trapping"):
        health = "CRITICAL"
    elif idle <= 60 or free_mb < 500 or swap_label == "Heavy" or thermal == "Moderate":
        health = "DEGRADED"

    lines.append(f"## System Health: {health}")
    lines.append("")
    load_warn = " (HIGH)" if load > cores * 0.8 else ""
    ram_warn = " (LOW)" if free_mb < 500 else ""
    lines.append(f"| Metric | Value |")
    lines.append(f"|--------|-------|")
    lines.append(f"| Load avg | {load:.1f} / {cores} cores{load_warn} |")
    lines.append(f"| CPU idle | {idle:.0f}% |")
    lines.append(f"| Free RAM | {free_mb}MB{ram_warn} |")
    swap_warn = " (HIGH)" if swap_label in ("Heavy",) else ""
    lines.append(f"| Swap pressure | {swap_label}{swap_warn} |")
    if thermal != "Normal":
        lines.append(f"| Thermal | {thermal} |")
    # Disk I/O (cumulative since boot — deltas shown via snapshot diff)
    disk_read_mb = stats.get("disk_read_mb", 0)
    disk_write_mb = stats.get("disk_write_mb", 0)
    if disk_read_mb or disk_write_mb:
        lines.append(f"| Disk I/O | {format_size(disk_read_mb)} read / {format_size(disk_write_mb)} written |")
    # Network I/O (cumulative since boot)
    net_in_mb = stats.get("net_in_mb", 0)
    net_out_mb = stats.get("net_out_mb", 0)
    if net_in_mb or net_out_mb:
        lines.append(f"| Network I/O | {format_size(net_in_mb)} in / {format_size(net_out_mb)} out |")
    if batt is not None:
        lines.append(f"| Battery | {batt}% ({batt_state}) |")
    lines.append(f"| Processes | {stats.get('process_count', '?')} |")
    lines.append("")

    if not findings:
        lines.append("No issues found. System looks clean.")
        return "\n".join(lines)

    # Findings
    kill_pids = []
    severity_icons = {"critical": "CRITICAL", "high": "HIGH", "medium": "MEDIUM", "low": "LOW"}

    for f in findings:
        icon = severity_icons.get(f["severity"], "?")

        if f["type"] == "runaway":
            orphan_tag = " [ORPHANED]" if f.get("orphaned") else ""
            project_tag = f" ({f['project']})" if f.get("project") else ""
            lines.append(f"### {icon}: Runaway process{orphan_tag}")
            lines.append(f"- PID {f['pid']} | {f['category']}{project_tag}")
            age_str = f"{f['age_human']} ({f['started']})" if f.get("age_human") else f['started']
            lines.append(f"- CPU: {f['cpu']}% | RAM: {f['ram_mb']}MB | Running: {age_str} | CPU time: {f['cputime']}")
            lines.append(f"- `{f['command_short']}`")
            kill_pids.append(str(f["pid"]))

        elif f["type"] == "stale_sessions":
            label = f["category"].replace("-", " ").title()
            lines.append(f"### {icon}: {f['count']} stale {label}s ({f['total_ram_mb']}MB)")
            for s in f["sessions"]:
                tty_info = f" [{s['tty']}]" if s["tty"] != "??" else " [detached]"
                age_str = f"{s['age_human']} ({s['started']})" if s.get("age_human") else s['started']
                child_tag = f" (+ {s['children']} children)" if s.get("children", 0) > 0 else ""
                lines.append(f"- PID {s['pid']}{child_tag}{tty_info} | CPU: {s['cpu']}% | RAM: {s['ram_mb']}MB | Since: {age_str}")
                kill_pids.append(str(s["pid"]))

        elif f["type"] == "orphaned":
            project_tag = f" ({f['project']})" if f.get("project") else ""
            lines.append(f"### {icon}: Orphaned {f['category']}{project_tag}")
            lines.append(f"- PID {f['pid']} | CPU: {f['cpu']}% | RAM: {f['ram_mb']}MB")
            lines.append(f"- `{f['command_short']}`")
            kill_pids.append(str(f["pid"]))

        elif f["type"] == "runaway_hooks":
            lines.append(f"### {icon}: {f['count']} runaway {f['category']} processes ({f['total_cpu']}% CPU)")
            lines.append(f"- PIDs: {' '.join(str(p) for p in f['pids'])}")
            kill_pids.extend(str(p) for p in f["pids"])

        elif f["type"] == "process_sprawl":
            lines.append(f"### {icon}: {f['count']} {f['category']} processes ({f['total_ram_mb']}MB)")
            lines.append("- Likely from stale sessions; killing sessions should clean these up")

        elif f["type"] == "cpu_time_hog":
            shown = len(f["processes"])
            total = f["count"]
            extra = f" (showing top {shown} of {total})" if total > shown else ""
            lines.append(f"### INFO: Top CPU-time consumers{extra}")
            for p in f["processes"]:
                lines.append(f"- PID {p['pid']} | {p['category']} | {p['cputime_human']} CPU time | {p['cpu']}% now | {p['ram_mb']}MB")

        lines.append("")

    # Kill command
    if kill_pids:
        lines.append("---")
        lines.append(f"**Suggested cleanup:** `kill {' '.join(kill_pids)}`")
        lines.append("")

    # Snapshot diff
    diff_text = format_diff(prev_snapshot, stats, findings)
    if diff_text:
        lines.append(diff_text)

    return "\n".join(lines)


def find_ancestor_claude_pid():
    """Walk up the process tree to find the Claude process that invoked us."""
    exclude = set()
    pid = os.getpid()
    for _ in range(10):  # max 10 levels up
        ppid = get_parent_pid(pid)
        if ppid <= 1:
            break
        exclude.add(ppid)
        # Check if this is a claude process
        try:
            result = subprocess.run(
                ["ps", "-o", "comm=", "-p", str(ppid)],
                capture_output=True, text=True, timeout=2
            )
            if result.stdout.strip() == "claude":
                # Also grab all children of this claude process
                child_result = subprocess.run(
                    ["pgrep", "-P", str(ppid)],
                    capture_output=True, text=True, timeout=2
                )
                for line in child_result.stdout.strip().splitlines():
                    try:
                        exclude.add(int(line.strip()))
                    except ValueError:
                        pass
                break
        except Exception:
            pass
        pid = ppid
    exclude.add(os.getpid())
    return exclude


def main():
    exclude_pids = find_ancestor_claude_pid()

    use_json = "--json" in sys.argv

    stats = get_system_stats()
    procs = get_processes()
    findings = analyze(procs, exclude_pids)

    # Load previous snapshot for diffing
    prev_snapshot = load_last_snapshot()

    # Save current snapshot for next run
    save_snapshot(stats, findings)

    if use_json:
        result = {"stats": stats, "findings": findings}
        if prev_snapshot:
            result["prev_snapshot"] = prev_snapshot
        print(json.dumps(result, indent=2))
    else:
        print(format_text(stats, findings, prev_snapshot))


if __name__ == "__main__":
    main()
