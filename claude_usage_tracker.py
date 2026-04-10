#!/usr/bin/env python3
"""
Claude Usage Tracker for Linux
Monitors Claude Code (CLI) token usage from local session files.

Data source: ~/.claude/projects/**/*.jsonl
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
    from rich.columns import Columns
    from rich.text import Text
    from rich.live import Live
    from rich.layout import Layout
    from rich import box
    HAS_RICH = True
except ImportError:
    HAS_RICH = False

# ─────────────────────────────────────────────
# Pricing per million tokens (approximate, Claude 2025)
# ─────────────────────────────────────────────
MODEL_PRICING = {
    "claude-opus-4":     {"input": 15.0,  "output": 75.0,  "cache_read": 1.50, "cache_write": 18.75},
    "claude-opus-4-5":   {"input": 15.0,  "output": 75.0,  "cache_read": 1.50, "cache_write": 18.75},
    "claude-opus-4-6":   {"input": 15.0,  "output": 75.0,  "cache_read": 1.50, "cache_write": 18.75},
    "claude-sonnet-4":   {"input": 3.0,   "output": 15.0,  "cache_read": 0.30, "cache_write": 3.75},
    "claude-sonnet-4-5": {"input": 3.0,   "output": 15.0,  "cache_read": 0.30, "cache_write": 3.75},
    "claude-sonnet-4-6": {"input": 3.0,   "output": 15.0,  "cache_read": 0.30, "cache_write": 3.75},
    "claude-haiku-4":    {"input": 0.8,   "output": 4.0,   "cache_read": 0.08, "cache_write": 1.0},
    "claude-haiku-4-5":  {"input": 0.8,   "output": 4.0,   "cache_read": 0.08, "cache_write": 1.0},
    # Fallback
    "default":           {"input": 3.0,   "output": 15.0,  "cache_read": 0.30, "cache_write": 3.75},
}

PROJECTS_DIR = Path.home() / ".claude" / "projects"


def get_pricing(model: str) -> dict:
    if not model:
        return MODEL_PRICING["default"]
    for key in MODEL_PRICING:
        if key != "default" and model.startswith(key):
            return MODEL_PRICING[key]
    return MODEL_PRICING["default"]


def calc_cost(usage: dict, model: str) -> float:
    p = get_pricing(model)
    M = 1_000_000
    cost = (
        usage.get("input_tokens", 0) / M * p["input"]
        + usage.get("output_tokens", 0) / M * p["output"]
        + usage.get("cache_read_input_tokens", 0) / M * p["cache_read"]
        + usage.get("cache_creation_input_tokens", 0) / M * p["cache_write"]
    )
    return cost


def load_all_usage():
    """Parse all JSONL files and return list of usage records."""
    records = []

    pattern = str(PROJECTS_DIR / "**" / "*.jsonl")
    for filepath in glob.glob(pattern, recursive=True):
        project = Path(filepath).parent.name.replace("-home-", "~/").replace("-", "/", 1)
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

                    ts_raw = entry.get("timestamp")
                    if ts_raw:
                        try:
                            ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                        except ValueError:
                            ts = datetime.now(tz=timezone.utc)
                    else:
                        ts = datetime.now(tz=timezone.utc)

                    model = msg.get("model", "unknown")

                    records.append({
                        "timestamp": ts,
                        "model": model,
                        "project": project,
                        "session_id": session_id,
                        "input_tokens": usage.get("input_tokens", 0),
                        "output_tokens": usage.get("output_tokens", 0),
                        "cache_read": usage.get("cache_read_input_tokens", 0),
                        "cache_write": usage.get("cache_creation_input_tokens", 0),
                        "web_searches": usage.get("server_tool_use", {}).get("web_search_requests", 0),
                        "web_fetches": usage.get("server_tool_use", {}).get("web_fetch_requests", 0),
                    })
        except (IOError, PermissionError):
            continue

    records.sort(key=lambda r: r["timestamp"])
    return records


def aggregate(records, since: datetime = None):
    """Aggregate token usage from records, optionally filtered by time."""
    if since:
        records = [r for r in records if r["timestamp"] >= since]

    totals = defaultdict(lambda: {
        "input": 0, "output": 0, "cache_read": 0, "cache_write": 0,
        "cost": 0.0, "messages": 0, "web_searches": 0, "web_fetches": 0,
    })

    grand = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0,
             "cost": 0.0, "messages": 0, "web_searches": 0, "web_fetches": 0}

    for r in records:
        model = r["model"]
        usage_dict = {
            "input_tokens": r["input_tokens"],
            "output_tokens": r["output_tokens"],
            "cache_read_input_tokens": r["cache_read"],
            "cache_creation_input_tokens": r["cache_write"],
        }
        cost = calc_cost(usage_dict, model)

        totals[model]["input"] += r["input_tokens"]
        totals[model]["output"] += r["output_tokens"]
        totals[model]["cache_read"] += r["cache_read"]
        totals[model]["cache_write"] += r["cache_write"]
        totals[model]["cost"] += cost
        totals[model]["messages"] += 1
        totals[model]["web_searches"] += r["web_searches"]
        totals[model]["web_fetches"] += r["web_fetches"]

        grand["input"] += r["input_tokens"]
        grand["output"] += r["output_tokens"]
        grand["cache_read"] += r["cache_read"]
        grand["cache_write"] += r["cache_write"]
        grand["cost"] += cost
        grand["messages"] += 1
        grand["web_searches"] += r["web_searches"]
        grand["web_fetches"] += r["web_fetches"]

    return dict(totals), grand


def fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n/1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n/1_000:.1f}K"
    return str(n)


def fmt_cost(c: float) -> str:
    return f"${c:.4f}"


def progress_bar(value, max_value, width=20, color="green"):
    """Simple ASCII progress bar."""
    if max_value <= 0:
        pct = 0.0
    else:
        pct = min(1.0, value / max_value)
    filled = int(width * pct)
    bar = "█" * filled + "░" * (width - filled)
    return f"[{bar}] {pct*100:.1f}%"


def time_window_label(hours: int) -> str:
    now = datetime.now(tz=timezone.utc)
    since = now - timedelta(hours=hours)
    return since.strftime("%H:%M") + " → now"


# ─────────────────────────────────────────────
# Rich display
# ─────────────────────────────────────────────

def build_rich_display(records: list) -> str:
    console = Console()
    now = datetime.now(tz=timezone.utc)

    windows = {
        "5-Hour Session": now - timedelta(hours=5),
        "24 Hours": now - timedelta(hours=24),
        "7 Days": now - timedelta(days=7),
        "All Time": None,
    }

    output_panels = []

    for label, since in windows.items():
        _, grand = aggregate(records, since=since)
        by_model, _ = aggregate(records, since=since)

        t = Table(box=box.SIMPLE, show_header=True, header_style="bold cyan", expand=True)
        t.add_column("Model", style="dim", min_width=24)
        t.add_column("Input", justify="right")
        t.add_column("Output", justify="right")
        t.add_column("Cache R", justify="right")
        t.add_column("Cache W", justify="right")
        t.add_column("Cost (est.)", justify="right", style="yellow")
        t.add_column("Msgs", justify="right")

        for model, d in sorted(by_model.items()):
            t.add_row(
                model,
                fmt_tokens(d["input"]),
                fmt_tokens(d["output"]),
                fmt_tokens(d["cache_read"]),
                fmt_tokens(d["cache_write"]),
                fmt_cost(d["cost"]),
                str(d["messages"]),
            )

        if by_model:
            t.add_section()
            t.add_row(
                "[bold]TOTAL[/bold]",
                f"[bold]{fmt_tokens(grand['input'])}[/bold]",
                f"[bold]{fmt_tokens(grand['output'])}[/bold]",
                f"[bold]{fmt_tokens(grand['cache_read'])}[/bold]",
                f"[bold]{fmt_tokens(grand['cache_write'])}[/bold]",
                f"[bold]{fmt_cost(grand['cost'])}[/bold]",
                f"[bold]{grand['messages']}[/bold]",
            )
        else:
            t.add_row("[dim]No data[/dim]", "", "", "", "", "", "")

        since_str = "" if since is None else f"  [dim]({(now-since).total_seconds()/3600:.0f}h window)[/dim]"
        output_panels.append(Panel(t, title=f"[bold green]{label}[/bold green]{since_str}", border_style="green"))

    return output_panels


def build_daily_table(records: list):
    """Build a per-day breakdown table."""
    daily = defaultdict(lambda: {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "cost": 0.0, "messages": 0})
    for r in records:
        day = r["timestamp"].astimezone().strftime("%Y-%m-%d")
        usage_dict = {
            "input_tokens": r["input_tokens"],
            "output_tokens": r["output_tokens"],
            "cache_read_input_tokens": r["cache_read"],
            "cache_creation_input_tokens": r["cache_write"],
        }
        cost = calc_cost(usage_dict, r["model"])
        daily[day]["input"] += r["input_tokens"]
        daily[day]["output"] += r["output_tokens"]
        daily[day]["cache_read"] += r["cache_read"]
        daily[day]["cache_write"] += r["cache_write"]
        daily[day]["cost"] += cost
        daily[day]["messages"] += 1

    t = Table(title="Daily Usage (last 14 days)", box=box.ROUNDED, header_style="bold cyan")
    t.add_column("Date", style="dim")
    t.add_column("Input", justify="right")
    t.add_column("Output", justify="right")
    t.add_column("Cache R", justify="right")
    t.add_column("Cache W", justify="right")
    t.add_column("Est. Cost", justify="right", style="yellow")
    t.add_column("Msgs", justify="right")

    now = datetime.now(tz=timezone.utc)
    for i in range(13, -1, -1):
        day = (now - timedelta(days=i)).astimezone().strftime("%Y-%m-%d")
        d = daily.get(day)
        if d:
            t.add_row(
                day,
                fmt_tokens(d["input"]),
                fmt_tokens(d["output"]),
                fmt_tokens(d["cache_read"]),
                fmt_tokens(d["cache_write"]),
                fmt_cost(d["cost"]),
                str(d["messages"]),
            )
        else:
            t.add_row(f"[dim]{day}[/dim]", "[dim]—[/dim]", "[dim]—[/dim]", "[dim]—[/dim]", "[dim]—[/dim]", "[dim]—[/dim]", "[dim]0[/dim]")
    return t


def display_rich(records: list, show_daily: bool = False):
    console = Console()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    console.print()
    console.print(Panel(
        f"[bold white]Claude Usage Tracker[/bold white]  [dim]Linux Edition[/dim]\n"
        f"[dim]Updated: {now_str}[/dim]  [dim]Sessions: {len(set(r['session_id'] for r in records))}[/dim]",
        border_style="blue",
        expand=False,
    ))
    console.print()

    panels = build_rich_display(records)
    for p in panels:
        console.print(p)

    if show_daily:
        console.print()
        console.print(build_daily_table(records))

    console.print()
    console.print("[dim]Tip: Run with [bold]--watch 30[/bold] for auto-refresh, [bold]--daily[/bold] for per-day breakdown[/dim]")
    console.print()


# ─────────────────────────────────────────────
# Plain text fallback
# ─────────────────────────────────────────────

def display_plain(records: list):
    now = datetime.now(tz=timezone.utc)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n{'='*60}")
    print(f"  Claude Usage Tracker — {now_str}")
    print(f"{'='*60}")

    windows = [
        ("5-Hour Session", now - timedelta(hours=5)),
        ("24 Hours", now - timedelta(hours=24)),
        ("7 Days", now - timedelta(days=7)),
        ("All Time", None),
    ]

    for label, since in windows:
        _, grand = aggregate(records, since=since)
        print(f"\n{'─'*40}")
        print(f"  {label}")
        print(f"{'─'*40}")
        print(f"  Messages  : {grand['messages']}")
        print(f"  Input     : {fmt_tokens(grand['input'])}")
        print(f"  Output    : {fmt_tokens(grand['output'])}")
        print(f"  Cache R   : {fmt_tokens(grand['cache_read'])}")
        print(f"  Cache W   : {fmt_tokens(grand['cache_write'])}")
        print(f"  Est. Cost : {fmt_cost(grand['cost'])}")
    print()


# ─────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Claude Usage Tracker for Linux — monitors Claude Code token usage",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  claude_usage_tracker.py                  # one-shot summary
  claude_usage_tracker.py --daily          # include per-day table
  claude_usage_tracker.py --watch 30       # refresh every 30s
  claude_usage_tracker.py --plain          # plain text output
        """,
    )
    parser.add_argument("--watch", "-w", type=int, metavar="SECONDS",
                        help="Auto-refresh every N seconds")
    parser.add_argument("--daily", "-d", action="store_true",
                        help="Show daily breakdown (last 14 days)")
    parser.add_argument("--plain", "-p", action="store_true",
                        help="Plain text output (no rich formatting)")
    args = parser.parse_args()

    if not PROJECTS_DIR.exists():
        print(f"Error: Claude projects directory not found: {PROJECTS_DIR}")
        print("Make sure Claude Code CLI is installed and has been used at least once.")
        sys.exit(1)

    use_rich = HAS_RICH and not args.plain

    def run_once():
        records = load_all_usage()
        if use_rich:
            os.system("clear")
            display_rich(records, show_daily=args.daily)
        else:
            if args.watch:
                os.system("clear")
            display_plain(records)

    if args.watch:
        try:
            while True:
                run_once()
                if use_rich:
                    console = Console()
                    console.print(f"[dim]Next refresh in {args.watch}s — Ctrl+C to stop[/dim]")
                else:
                    print(f"Refreshing in {args.watch}s... (Ctrl+C to stop)")
                time.sleep(args.watch)
        except KeyboardInterrupt:
            print("\nBye!")
    else:
        run_once()


if __name__ == "__main__":
    main()
