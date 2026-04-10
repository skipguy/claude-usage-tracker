#!/usr/bin/env python3
"""
Claude Usage Tracker for Linux
"""

import json
import os
import sys
import time
import argparse
from pathlib import Path
from datetime import datetime, timezone, timedelta
from collections import defaultdict
import glob

try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    from rich.text import Text
    from rich.live import Live
    from rich.columns import Columns
    from rich import box
    HAS_RICH = True
except ImportError:
    HAS_RICH = False
    print("Missing dependency: pip install rich")
    sys.exit(1)

# ── Pricing (USD / million tokens) ──────────────────────────
PRICING = {
    "claude-opus":   {"input": 15.0,  "output": 75.0,  "cr": 1.50,  "cw": 18.75},
    "claude-sonnet": {"input": 3.0,   "output": 15.0,  "cr": 0.30,  "cw": 3.75},
    "claude-haiku":  {"input": 0.8,   "output": 4.0,   "cr": 0.08,  "cw": 1.0},
    "default":       {"input": 3.0,   "output": 15.0,  "cr": 0.30,  "cw": 3.75},
}

# Estimated Pro 5-hour output token limit (used for progress bar)
# Claude Pro is roughly ~45K output tokens per 5h window — adjust if needed
PRO_5H_OUTPUT_LIMIT = 45_000

PROJECTS_DIR = Path.home() / ".claude" / "projects"
console = Console()


def get_pricing(model: str) -> dict:
    for key in PRICING:
        if key != "default" and model.startswith(key):
            return PRICING[key]
    return PRICING["default"]


def calc_cost(r: dict) -> float:
    p = get_pricing(r["model"])
    M = 1_000_000
    return (
        r["input"] / M * p["input"]
        + r["output"] / M * p["output"]
        + r["cr"] / M * p["cr"]
        + r["cw"] / M * p["cw"]
    )


def load_records():
    records = []
    seen = set()
    for filepath in glob.glob(str(PROJECTS_DIR / "**" / "*.jsonl"), recursive=True):
        session_id = Path(filepath).stem
        try:
            with open(filepath, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    msg = entry.get("message", {})
                    usage = msg.get("usage")
                    if not usage or not isinstance(usage, dict):
                        continue
                    # dedup by message id
                    msg_id = msg.get("id", "")
                    if msg_id and msg_id in seen:
                        continue
                    if msg_id:
                        seen.add(msg_id)

                    ts_raw = entry.get("timestamp", "")
                    try:
                        ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                    except (ValueError, AttributeError):
                        ts = datetime.now(tz=timezone.utc)

                    records.append({
                        "ts": ts,
                        "model": msg.get("model", "unknown"),
                        "session": session_id,
                        "input": usage.get("input_tokens", 0),
                        "output": usage.get("output_tokens", 0),
                        "cr": usage.get("cache_read_input_tokens", 0),
                        "cw": usage.get("cache_creation_input_tokens", 0),
                    })
        except (IOError, PermissionError):
            continue
    records.sort(key=lambda r: r["ts"])
    return records


def window(records, hours=None, days=None):
    if hours is None and days is None:
        return records
    now = datetime.now(tz=timezone.utc)
    cutoff = now - timedelta(hours=hours or days * 24)
    return [r for r in records if r["ts"] >= cutoff]


def totals(records):
    t = {"input": 0, "output": 0, "cr": 0, "cw": 0, "cost": 0.0, "msgs": 0}
    for r in records:
        t["input"] += r["input"]
        t["output"] += r["output"]
        t["cr"] += r["cr"]
        t["cw"] += r["cw"]
        t["cost"] += calc_cost(r)
        t["msgs"] += 1
    return t


def fmt(n):
    if n >= 1_000_000:
        return f"{n/1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n/1_000:.1f}K"
    return str(n)


def pct_bar(value, maximum, width=24):
    """Colored progress bar with percentage."""
    if maximum <= 0:
        ratio = 0.0
    else:
        ratio = min(1.0, value / maximum)
    pct = ratio * 100
    filled = int(width * ratio)
    empty = width - filled

    if pct < 50:
        color = "green"
    elif pct < 80:
        color = "yellow"
    else:
        color = "red"

    bar = Text()
    bar.append("█" * filled, style=color)
    bar.append("░" * empty, style="grey50")
    bar.append(f"  {pct:.0f}%", style=f"bold {color}")
    return bar


def make_window_panel(label, recs, limit=None, show_bar=False):
    t = totals(recs)
    sessions = len(set(r["session"] for r in recs))

    grid = Table.grid(padding=(0, 2))
    grid.add_column(justify="right", style="dim", min_width=10)
    grid.add_column()

    grid.add_row("output", Text(fmt(t["output"]), style="bold white"))
    grid.add_row("input", Text(fmt(t["input"]), style="white"))
    grid.add_row("cache rd", Text(fmt(t["cr"]), style="cyan"))
    grid.add_row("cache wr", Text(fmt(t["cw"]), style="blue"))
    grid.add_row("cost", Text(f"${t['cost']:.3f}", style="bold yellow"))
    grid.add_row("messages", Text(str(t["msgs"]), style="white"))

    if show_bar and limit:
        bar = pct_bar(t["output"], limit)
        grid.add_row("limit ~", bar)

    color = "green"
    if t["cost"] > 5:
        color = "red"
    elif t["cost"] > 2:
        color = "yellow"

    return Panel(
        grid,
        title=f"[bold]{label}[/bold]",
        border_style=color,
        expand=True,
    )


def make_daily_panel(records):
    now = datetime.now(tz=timezone.utc)

    # bucket by local date
    by_day = defaultdict(lambda: {"output": 0, "cost": 0.0, "msgs": 0})
    max_output = 1
    for r in records:
        day = r["ts"].astimezone().strftime("%m-%d")
        by_day[day]["output"] += r["output"]
        by_day[day]["cost"] += calc_cost(r)
        by_day[day]["msgs"] += 1
        if by_day[day]["output"] > max_output:
            max_output = by_day[day]["output"]

    t = Table(box=box.SIMPLE, expand=True, header_style="bold dim")
    t.add_column("Date", style="dim", min_width=6)
    t.add_column("Output", justify="right", min_width=7)
    t.add_column("Bar", min_width=20)
    t.add_column("Cost", justify="right", style="yellow", min_width=7)
    t.add_column("Msgs", justify="right", style="dim", min_width=4)

    for i in range(13, -1, -1):
        day = (now - timedelta(days=i)).astimezone().strftime("%m-%d")
        d = by_day.get(day)
        is_today = (i == 0)
        if d:
            bar = pct_bar(d["output"], max_output, width=18)
            t.add_row(
                f"[bold]{day}[/bold]" if is_today else day,
                fmt(d["output"]),
                bar,
                f"${d['cost']:.2f}",
                str(d["msgs"]),
            )
        else:
            t.add_row(
                f"[bold]{day}[/bold]" if is_today else f"[dim]{day}[/dim]",
                "[dim]—[/dim]", Text("░" * 18, style="grey23"),
                "[dim]—[/dim]", "[dim]0[/dim]",
            )

    return Panel(t, title="[bold]Last 14 Days[/bold]", border_style="blue")


def make_header(records):
    now = datetime.now().strftime("%Y-%m-%d  %H:%M:%S")
    sessions = len(set(r["session"] for r in records))
    models = list(set(r["model"] for r in records))
    model_str = ", ".join(sorted(models)) if models else "—"

    txt = Text()
    txt.append("  Claude Usage Tracker", style="bold white")
    txt.append("  ·  ", style="dim")
    txt.append(now, style="dim")
    txt.append("  ·  ", style="dim")
    txt.append(f"{sessions} sessions", style="cyan")
    txt.append("  ·  ", style="dim")
    txt.append(model_str, style="dim")

    return Panel(txt, border_style="white", box=box.HORIZONTALS)


def render(records, daily=False):
    console.clear()

    console.print(make_header(records))
    console.print()

    # Top row: 4 time windows
    w5h  = window(records, hours=5)
    w24h = window(records, hours=24)
    w7d  = window(records, days=7)

    p5h  = make_window_panel("5-Hour Session", w5h,  limit=PRO_5H_OUTPUT_LIMIT, show_bar=True)
    p24h = make_window_panel("24 Hours",       w24h)
    p7d  = make_window_panel("7 Days",         w7d)
    pall = make_window_panel("All Time",       records)

    console.print(Columns([p5h, p24h, p7d, pall], equal=True, expand=True))

    if daily:
        console.print()
        console.print(make_daily_panel(records))

    console.print()
    console.print(
        "  [dim]--daily[/dim] for breakdown  ·  "
        "[dim]--watch N[/dim] for live refresh  ·  "
        "[dim]Ctrl+C[/dim] to exit",
        style="dim"
    )


def main():
    parser = argparse.ArgumentParser(
        description="Claude Usage Tracker for Linux",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--watch", "-w", type=int, metavar="SEC",
                        help="Auto-refresh every N seconds")
    parser.add_argument("--daily", "-d", action="store_true",
                        help="Show daily breakdown")
    args = parser.parse_args()

    if not PROJECTS_DIR.exists():
        console.print("[red]~/.claude/projects/ not found — is Claude Code installed?[/red]")
        sys.exit(1)

    if args.watch:
        try:
            while True:
                records = load_records()
                render(records, daily=args.daily)
                console.print(f"  [dim]Refreshing in {args.watch}s…[/dim]")
                time.sleep(args.watch)
        except KeyboardInterrupt:
            console.print("\n[dim]bye[/dim]")
    else:
        render(load_records(), daily=args.daily)


if __name__ == "__main__":
    main()
