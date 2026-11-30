"""Generate a Tokyo-Night themed GitHub contribution streak SVG card."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

GRAPHQL_URL = "https://api.github.com/graphql"

YEARS_QUERY = """
query($login: String!) {
  user(login: $login) {
    createdAt
    contributionsCollection {
      contributionYears
    }
  }
}
"""

CALENDAR_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      contributionCalendar {
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
  }
}
"""


def graphql_request(query: str, variables: dict, token: str) -> dict:
    """Execute a GitHub GraphQL request and return the parsed data object."""
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "Sanal-T-streak-generator",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    if "errors" in body:
        raise RuntimeError(f"GraphQL error: {body['errors']}")
    return body["data"]


def fetch_contribution_days(login: str, token: str) -> tuple[date, dict[date, int]]:
    """Fetch all daily contribution counts for a user across all active years."""
    meta = graphql_request(YEARS_QUERY, {"login": login}, token)["user"]
    created_date = datetime.fromisoformat(meta["createdAt"].replace("Z", "+00:00")).date()
    years = sorted(set(meta["contributionsCollection"]["contributionYears"]))

    days: dict[date, int] = {}
    for year in years:
        data = graphql_request(
            CALENDAR_QUERY,
            {
                "login": login,
                "from": f"{year}-01-01T00:00:00Z",
                "to": f"{year}-12-31T23:59:59Z",
            },
            token,
        )
        weeks = data["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
        for week in weeks:
            for day in week["contributionDays"]:
                d = date.fromisoformat(day["date"])
                count = int(day["contributionCount"])
                days[d] = max(days.get(d, 0), count)

    return created_date, days


def fmt_date(d: date, current_year: int) -> str:
    """Format a date concisely as 'Mon D' or 'Mon D, YYYY'."""
    if d.year == current_year:
        return d.strftime("%b %d").replace(" 0", " ")
    return d.strftime("%b %d, %Y").replace(" 0", " ")


def fmt_range(start: date | None, end: date | None, current_year: int) -> str:
    """Format a streak date range."""
    if not start or not end:
        return "No contributions yet"
    if start == end:
        return fmt_date(start, current_year)
    return f"{fmt_date(start, current_year)} - {fmt_date(end, current_year)}"


def compute_streaks(days: dict[date, int], today: date) -> dict:
    """Compute total contributions, current streak, and longest streak."""
    total = sum(count for d, count in days.items() if d <= today)

    # Longest streak across all recorded dates up to today.
    longest_len = 0
    longest_start: date | None = None
    longest_end: date | None = None
    run_len = 0
    run_start: date | None = None
    prev_day: date | None = None

    for d in sorted(k for k in days if k <= today):
        if days[d] > 0:
            if prev_day and (d - prev_day).days == 1 and run_len > 0:
                run_len += 1
            else:
                run_len = 1
                run_start = d
            if run_len >= longest_len:
                longest_len = run_len
                longest_start = run_start
                longest_end = d
        else:
            run_len = 0
            run_start = None
        prev_day = d

    # Current streak: anchor on today if >0, else yesterday so morning resets don't zero out an active streak.
    cursor = today if days.get(today, 0) > 0 else today - timedelta(days=1)
    current_len = 0
    current_end: date | None = None
    current_start: date | None = None
    while days.get(cursor, 0) > 0:
        if current_end is None:
            current_end = cursor
        current_start = cursor
        current_len += 1
        cursor -= timedelta(days=1)

    return {
        "total": total,
        "current": current_len,
        "current_range": fmt_date(today, today.year) if current_len == 0 else fmt_range(current_start, current_end, today.year),
        "longest": longest_len,
        "longest_range": fmt_range(longest_start, longest_end, today.year),
    }


def render_svg(stats: dict) -> str:
    """Render a Tokyo-Night themed streak stats SVG."""
    total_range = stats["total_range"]
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="495" height="195" viewBox="0 0 495 195" role="img" aria-label="GitHub Streak Stats">
  <style>
    .bg {{ fill: #1a1b27; stroke: #292e42; stroke-width: 1; }}
    .divider {{ stroke: #292e42; stroke-width: 1; }}
    .value {{ font: 700 28px 'Segoe UI', Ubuntu, Sans-Serif; fill: #c0caf5; }}
    .streak-value {{ font: 700 28px 'Segoe UI', Ubuntu, Sans-Serif; fill: #7aa2f7; }}
    .label {{ font: 600 13px 'Segoe UI', Ubuntu, Sans-Serif; fill: #a9b1d6; }}
    .streak-label {{ font: 600 13px 'Segoe UI', Ubuntu, Sans-Serif; fill: #7aa2f7; }}
    .sub {{ font: 400 11px 'Segoe UI', Ubuntu, Sans-Serif; fill: #787c99; }}
    .ring-bg {{ fill: none; stroke: #292e42; stroke-width: 5; }}
    .ring-fg {{ fill: none; stroke: #7aa2f7; stroke-width: 5; stroke-linecap: round; }}
    .flame {{ fill: #7aa2f7; }}
  </style>

  <rect class="bg" x="0.5" y="0.5" width="494" height="194" rx="6" />

  <!-- Dividers -->
  <line class="divider" x1="165" y1="28" x2="165" y2="170" />
  <line class="divider" x1="330" y1="28" x2="330" y2="170" />

  <!-- Left: Total Contributions -->
  <text class="value" x="82.5" y="78" text-anchor="middle">{stats['total']:,}</text>
  <text class="label" x="82.5" y="108" text-anchor="middle">Total Contributions</text>
  <text class="sub" x="82.5" y="132" text-anchor="middle">{total_range}</text>

  <!-- Center: Current Streak -->
  <circle class="ring-bg" cx="247.5" cy="70" r="38" />
  <circle class="ring-fg" cx="247.5" cy="70" r="38" stroke-dasharray="205 240" transform="rotate(-65 247.5 70)" />
  <rect x="236" y="21" width="23" height="22" fill="#1a1b27" rx="4" />
  <path class="flame" d="M247.5 23c1.8 3.2 4.5 5.2 4.5 8.5a4.5 4.5 0 1 1-9 0c0-1.9.9-3.6 2-5-.1 1.3.5 2.2 1.3 2.5-.2-1.8.4-4 1.2-6z" />
  <text class="streak-value" x="247.5" y="80" text-anchor="middle">{stats['current']}</text>
  <text class="streak-label" x="247.5" y="136" text-anchor="middle">Current Streak</text>
  <text class="sub" x="247.5" y="158" text-anchor="middle">{stats['current_range']}</text>

  <!-- Right: Longest Streak -->
  <text class="value" x="412.5" y="78" text-anchor="middle">{stats['longest']}</text>
  <text class="label" x="412.5" y="108" text-anchor="middle">Longest Streak</text>
  <text class="sub" x="412.5" y="132" text-anchor="middle">{stats['longest_range']}</text>
</svg>
"""


def main() -> int:
    output_path = Path(sys.argv[1] if len(sys.argv) > 1 else "dist/cards/streak.svg")
    token = os.environ.get("GITHUB_TOKEN")
    login = os.environ.get("GITHUB_USERNAME") or os.environ.get("GITHUB_REPOSITORY_OWNER")
    tz_name = os.environ.get("TIME_ZONE", "Asia/Kolkata")

    if not token:
        raise SystemExit("GITHUB_TOKEN is required")
    if not login:
        raise SystemExit("GITHUB_USERNAME or GITHUB_REPOSITORY_OWNER is required")

    today = datetime.now(ZoneInfo(tz_name)).date()
    created_date, days = fetch_contribution_days(login, token)
    stats = compute_streaks(days, today)
    stats["total_range"] = f"{fmt_date(created_date, today.year)} - Present"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_svg(stats), encoding="utf-8")
    print(f"Wrote {output_path}: total={stats['total']}, current={stats['current']}, longest={stats['longest']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
