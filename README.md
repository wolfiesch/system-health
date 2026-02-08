# system-health

Fast macOS system diagnostic for developers. Finds runaway processes, stale coding sessions, orphaned daemons, and resource hogs in under 2 seconds.

Built for developers who run AI coding assistants (Claude Code, OpenCode), multiple dev servers, and dozens of Node processes simultaneously -- and need to quickly figure out what's eating their RAM.

```
$ system-health

## System Health: DEGRADED

| Metric | Value |
|--------|-------|
| Load avg | 5.5 / 14 cores |
| CPU idle | 66% |
| Free RAM | 121MB (LOW) |
| Swap pressure | Heavy (HIGH) |
| Disk I/O | 6.8TB read / 2.5TB written |
| Network I/O | 866.0GB in / 158.0GB out |
| Battery | 100% (charged) |
| Processes | 1347 |

### CRITICAL: Runaway process [ORPHANED]
- PID 92296 | other
- CPU: 82.4% | RAM: 21MB | Running: 1d ago (Fri07AM) | CPU time: 178:31.83

### HIGH: 14 stale Claude Sessions (1772MB)
- PID 93897 [s027] | CPU: 8.3% | RAM: 490MB | Since: 47m ago (10:35PM)
- PID 46687 [s009] | CPU: 0.0% | RAM: 108MB | Since: 6h ago (4:36PM)
...

### Changes since last run (41m ago)
- Load: 5.1 -> 5.5 (+0.4)
- Free RAM: -102MB consumed
- Processes: 1420 -> 1347 (-73)
- Disk I/O: +42.0GB read, +5.0GB written
- Resolved: runaway
```

## Features

### System Metrics (single `top` snapshot -- no extra cost)
- **CPU**: Load average vs core count, idle/user/sys percentages
- **Memory**: Free RAM with LOW threshold warnings
- **Swap pressure**: Cumulative swap-in/out classified as None/Low/Moderate/Heavy
- **Disk I/O**: Cumulative read/write totals since boot
- **Network I/O**: Cumulative bytes in/out since boot
- **Thermal**: CPU thermal pressure from `pmset` (Normal/Moderate/Heavy/Trapping)
- **Battery**: Charge level and AC/charging state

### Process Analysis
- **Runaway detection**: Processes using >50% CPU with >5min accumulated CPU time
- **Stale session detection**: Claude Code and OpenCode sessions with human-readable ages
- **Orphan detection**: Processes whose parent has died (PPID=1), indicating leaked daemons
- **Hook script monitoring**: Catches runaway pre-commit hooks and project-status scripts
- **Node process sprawl**: Alerts when >50 Node processes accumulate (common with dev servers)
- **CPU-time anomalies**: Flags top 5 processes with >1hr accumulated CPU time

### Smart Context
- **Human-readable ages**: "2h ago", "3d ago" instead of raw timestamps -- parses all 3 macOS `ps` STARTED formats
- **Child process counts**: Shows "(+ 47 children)" per session for informed kill decisions
- **Project path extraction**: Links processes back to their project directory
- **Self-exclusion**: Automatically excludes the current Claude session from findings

### Snapshot Diffing
Each run saves a lightweight snapshot to `~/.claude/cache/system-health-last.json`. On subsequent runs within 24h, it shows deltas:
- Load / free RAM / process count changes with +/- formatting
- Disk and network I/O activity since last run
- Issues that were resolved vs newly appeared

This makes the **kill-and-verify workflow** natural: run -> kill processes -> re-run to confirm resources freed.

### Health Rating
Three-tier rating based on composite signals:

| Rating | Condition |
|--------|-----------|
| **HEALTHY** | CPU idle >60%, free RAM >500MB, swap not heavy, thermal normal |
| **DEGRADED** | CPU idle 30-60%, OR free RAM <500MB, OR heavy swap, OR moderate thermal |
| **CRITICAL** | CPU idle <30%, OR heavy/trapping thermal |

## Installation

```bash
# Copy the script somewhere in your PATH
curl -o ~/.local/bin/system-health \
  https://raw.githubusercontent.com/wolfiesch/system-health/main/system-health.py
chmod +x ~/.local/bin/system-health
```

Or clone and symlink:

```bash
git clone https://github.com/wolfiesch/system-health.git
ln -s "$(pwd)/system-health/system-health.py" ~/.local/bin/system-health
```

### Requirements
- **macOS** (uses `top`, `ps`, `pmset`, `sysctl`, `pgrep` -- all built-in)
- **Python 3.7+** (standard library only, no pip dependencies)

### Claude Code Integration

Add as a slash command for instant access:

```bash
mkdir -p ~/.claude/commands
cat > ~/.claude/commands/system-health.md << 'EOF'
---
description: Diagnose system resource usage
---
Run `~/.local/bin/system-health` and present the results.
If there are findings, ask which ones to kill.
**NEVER auto-kill** -- wait for explicit confirmation.
After killing, re-run to show the improvement via snapshot diff.
EOF
```

Then use `/system-health` from any Claude Code session.

## Usage

```bash
# Human-readable output (markdown-formatted)
system-health

# Machine-readable JSON (for scripts or further analysis)
system-health --json

# Pipe JSON to jq for specific fields
system-health --json | jq '.stats.ram_free_mb'

# Kill-and-verify workflow
system-health                    # see what's wrong
kill 12345 67890                 # kill the offenders
system-health                    # verify: "Changes since last run (5s ago)"
```

## JSON Schema

```jsonc
{
  "stats": {
    "load_1m": 5.5,
    "load_5m": 4.2,
    "load_15m": 3.8,
    "cpu_idle_pct": 66.0,
    "cpu_user_pct": 28.0,
    "cpu_sys_pct": 6.0,
    "cpu_count": 14,
    "ram_used_mb": 30000,
    "ram_free_mb": 121,
    "swap_ins": 52434706,
    "swap_outs": 61299042,
    "disk_read_mb": 7068672,      // cumulative since boot
    "disk_write_mb": 2578432,
    "disk_read_ops": 295649172,
    "disk_write_ops": 94967567,
    "net_in_mb": 886784,
    "net_out_mb": 160768,
    "net_packets_in": 685487446,
    "net_packets_out": 241020236,
    "thermal_pressure": "Normal",  // Normal|Moderate|Heavy|Trapping
    "battery_pct": 100,
    "battery_state": "charged",    // charging|discharging|charged
    "on_ac": true,
    "process_count": 1347
  },
  "findings": [
    {
      "severity": "critical",       // critical|high|medium|low
      "type": "runaway",            // runaway|stale_sessions|orphaned|runaway_hooks|process_sprawl|cpu_time_hog
      "pid": 92296,
      "cpu": 82.4,
      "ram_mb": 21,
      "cputime": "178:31.83",
      "started": "Fri07AM",
      "age_human": "1d ago",
      "category": "other",
      "orphaned": true,
      "command_short": "/System/Library/..."
    }
  ],
  "prev_snapshot": { ... }          // included when a previous run exists within 24h
}
```

## Process Categories

The classifier recognizes these categories to provide meaningful labels and filter out noise:

| Category | Matches |
|----------|---------|
| `claude-session` | Claude Code CLI processes |
| `opencode-session` | OpenCode CLI processes |
| `nextjs-dev` | Next.js dev servers |
| `dev-server` | Vite, pnpm dev servers |
| `mcp-server` | MCP (Model Context Protocol) servers |
| `node` | Other Node.js processes |
| `python` | Python processes |
| `chrome-main` | Chrome browser main process |
| `chrome-tab` | Chrome renderer (tab) processes |
| `chrome-gpu` | Chrome GPU process |
| `project-status-hook` | Project status hook scripts |
| `hook-script` | Other hook scripts (pre-commit, etc.) |
| `other` | System processes, unclassified |

Categories like `chrome-main`, `chrome-gpu`, and `other` are excluded from orphan detection and CPU-time anomaly alerts to reduce false positives.

## How It Works

```
top -l 1               ps aux -r             pmset -g therm
    |                      |                      |
    v                      v                      v
get_system_stats()    get_processes()         (thermal)
    |                      |                      |
    +----------+-----------+                      |
               |                                  |
               v                                  |
          analyze()  <----------------------------+
               |
               v
     +------------------+
     | format_text()    |  or  format as JSON
     | format_diff()    |
     +------------------+
               |
               v
         save_snapshot()
```

1. **Single `top` snapshot** extracts load, CPU, memory, swap, disk I/O, and network I/O from one invocation
2. **`ps aux -r`** gets all processes sorted by CPU usage
3. **`pmset -g therm`** checks thermal throttling state
4. **`analyze()`** classifies processes and detects 6 types of issues
5. **Snapshot diff** compares against the previous run's cached data
6. **Output** is markdown-formatted text or structured JSON

Total runtime: **~1.8 seconds** on a 14-core MacBook Pro with 1400+ processes.

## Severity Levels

| Level | Meaning | Examples |
|-------|---------|---------|
| **critical** | Immediate action needed | Runaway process (>50% CPU, >5min), runaway hooks, very old sessions using >1GB |
| **high** | Significant resource waste | Stale sessions using >500MB, or sessions >24h old |
| **medium** | Worth investigating | Orphaned dev processes, moderate session accumulation |
| **low** | Informational | Node process sprawl, CPU-time anomalies |

## Customization

The snapshot cache path defaults to `~/.claude/cache/system-health-last.json`. To change it, modify the `SNAPSHOT_PATH` constant at the top of the analysis section.

To add custom process categories, extend the `classify_process()` function with new pattern matches.

## License

MIT
