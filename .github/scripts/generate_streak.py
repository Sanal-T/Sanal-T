"""Generate a Tokyo-Night themed GitHub contribution streak SVG card."""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone, tzinfo
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

REST_USER_URL = "https://api.github.com/users/{login}"
CONTRIB_HTML_URL = "https://github.com/users/{login}/contributions?from={year}-01-01&to={year}-12-31"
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


class ContributionsCalendarParser(HTMLParser):
    """Parse daily contribution counts from GitHub's profile contributions HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.id_to_date: dict[str, date] = {}
        self.id_to_text: dict[str, str] = {}
        self._active_tooltip_id: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "td" and "data-date" in attr_map and "id" in attr_map:
            cell_id = attr_map["id"]
            date_str = attr_map["data-date"]
            if cell_id and date_str:
                self.id_to_date[cell_id] = date.fromisoformat(date_str)
        elif tag == "tool-tip" and "for" in attr_map:
            self._active_tooltip_id = attr_map["for"]
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._active_tooltip_id is not None:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "tool-tip" and self._active_tooltip_id is not None:
            self.id_to_text[self._active_tooltip_id] = "".join(self._buf).strip()
            self._active_tooltip_id = None
            self._buf = []

    def days(self) -> dict[date, int]:
        """Return a mapping of date -> contribution count."""
        parsed: dict[date, int] = {}
        for cell_id, day_date in self.id_to_date.items():
            tip = self.id_to_text.get(cell_id, "")
            match = re.match(r"^(\d+)\s+contribution", tip)
            count = int(match.group(1)) if match else 0
            parsed[day_date] = max(parsed.get(day_date, 0), count)
        return parsed


def http_get_text(url: str, headers: dict[str, str] | None = None) -> str:
    """Perform an HTTP GET request and return decoded UTF-8 body."""
    req_headers = {"User-Agent": "Sanal-T-streak-generator"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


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


def fetch_created_date(login: str, tz: tzinfo, token: str | None) -> date:
    """Fetch account creation date in the configured timezone."""
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    user_data = json.loads(http_get_text(REST_USER_URL.format(login=login), headers))
    created_utc = datetime.fromisoformat(user_data["created_at"].replace("Z", "+00:00"))
    return created_utc.astimezone(tz).date()


def fetch_contribution_days_html(login: str, start_year: int, end_year: int) -> dict[date, int]:
    """Fetch daily contribution counts (including anonymized private counts) from GitHub HTML."""
    days: dict[date, int] = {}
    for year in range(start_year, end_year + 1):
        html = http_get_text(CONTRIB_HTML_URL.format(login=login, year=year))
        parser = ContributionsCalendarParser()
        parser.feed(html)
        for d, count in parser.days().items():
            days[d] = max(days.get(d, 0), count)
    return days


def fetch_contribution_days_graphql(login: str, token: str) -> tuple[date, dict[date, int]]:
    """Fallback: fetch public contribution counts via GraphQL."""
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


def resolve_timezone(tz_name: str) -> tzinfo:
    """Resolve an IANA timezone name with a safe fallback when system tzdata is missing."""
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        if tz_name in ("Asia/Kolkata", "Asia/Calcutta"):
            return timezone(timedelta(hours=5, minutes=30))
        return timezone.utc


def main() -> int:
    output_path = Path(sys.argv[1] if len(sys.argv) > 1 else "dist/cards/streak.svg")
    token = os.environ.get("GITHUB_TOKEN")
    login = os.environ.get("GITHUB_USERNAME") or os.environ.get("GITHUB_REPOSITORY_OWNER")
    tz_name = os.environ.get("TIME_ZONE", "Asia/Kolkata")

    if not login:
        raise SystemExit("GITHUB_USERNAME or GITHUB_REPOSITORY_OWNER is required")

    tz = resolve_timezone(tz_name)
    today = datetime.now(tz).date()
    created_date = fetch_created_date(login, tz, token)
    days = fetch_contribution_days_html(login, created_date.year, today.year)
    if not days and token:
        created_date, days = fetch_contribution_days_graphql(login, token)
    if not days:
        raise SystemExit("Failed to fetch contribution calendar data")

    stats = compute_streaks(days, today)
    stats["total_range"] = f"{fmt_date(created_date, today.year)} - Present"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_svg(stats), encoding="utf-8")
    print(f"Wrote {output_path}: total={stats['total']}, current={stats['current']}, longest={stats['longest']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
