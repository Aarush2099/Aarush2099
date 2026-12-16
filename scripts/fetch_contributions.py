#!/usr/bin/env python3
"""Fetch GitHub contribution data and write the profile-card data file.

Prefers the GitHub GraphQL contributionsCollection (the same last-year
window GitHub shows on the profile). Falls back to the public HTML
calendar if no token is available.

In GitHub Actions, GITHUB_TOKEN is enough for the public calendar. It
cannot see private contributions that are hidden on the profile
(restrictedContributionsCount). If that count is ever non-zero, store a
classic PAT with `read:user` as the PROFILE_CONTRIBUTIONS_TOKEN secret
so the workflow can query as the user.
"""

import datetime
import json
import os
import re
import subprocess
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
from bs4 import BeautifulSoup

USER = os.environ.get("GH_PROFILE_USER", "Aarush2099")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_PATH = os.path.join(ROOT, "data", "contributions.json")

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      startedAt
      endedAt
      restrictedContributionsCount
      contributionCalendar {
        totalContributions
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


def _auth_token():
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return token
    try:
        result = subprocess.run(
            ["gh", "auth", "token"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _days_from_calendar(calendar):
    days = []
    for week in calendar.get("weeks", []):
        for day in week.get("contributionDays", []):
            date = day.get("date")
            if not date:
                continue
            days.append({"date": date, "count": int(day.get("contributionCount") or 0)})
    days.sort(key=lambda day: day["date"])
    return days


def fetch_days_graphql():
    token = _auth_token()
    payload = {"query": GRAPHQL_QUERY, "variables": {"login": USER}}
    data = None
    if token:
        response = requests.post(
            "https://api.github.com/graphql",
            json=payload,
            headers={
                "Authorization": "bearer {}".format(token),
                "User-Agent": "profile-art/1.0",
                "Time-Zone": "Asia/Kolkata",
            },
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
    else:
        try:
            result = subprocess.run(
                [
                    "gh",
                    "api",
                    "graphql",
                    "-f",
                    "query={}".format(GRAPHQL_QUERY),
                    "-f",
                    "login={}".format(USER),
                    "-H",
                    "Time-Zone: Asia/Kolkata",
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0:
            return None
        data = json.loads(result.stdout)

    if not data or data.get("errors"):
        raise RuntimeError("GraphQL contribution query failed: {}".format(data))
    collection = data["data"]["user"]["contributionsCollection"]
    calendar = collection["contributionCalendar"]
    days = _days_from_calendar(calendar)
    if not days:
        raise RuntimeError("No contribution calendar days returned by GraphQL")
    return {
        "days": days,
        "restricted": int(collection.get("restrictedContributionsCount") or 0),
        "source": "graphql",
    }


def fetch_days_html():
    print("Note: the public HTML fallback uses UTC days.")
    url = "https://github.com/users/{}/contributions".format(USER)
    response = requests.get(
        url,
        headers={"User-Agent": "profile-art/1.0"},
        timeout=30,
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    tooltips = {
        tooltip.get("for"): tooltip.get_text(" ", strip=True)
        for tooltip in soup.select("tool-tip")
    }

    days = []
    for cell in soup.select("td.ContributionCalendar-day"):
        day_date = cell.get("data-date")
        if not day_date:
            continue
        tooltip = tooltips.get(cell.get("id"), "")
        first_word = tooltip.split()[0].replace(",", "") if tooltip else ""
        count = int(first_word) if re.fullmatch(r"\d+", first_word) else 0
        days.append({"date": day_date, "count": count})

    if not days:
        raise RuntimeError("No contribution calendar days found in GitHub HTML")
    days.sort(key=lambda day: day["date"])
    # Keep the full last-year calendar GitHub returns (52–53 weeks), not a
    # sliced 365-day window that drops the first day of a 366-day year.
    return {"days": days, "restricted": None, "source": "html"}


def fetch_days():
    try:
        fetched = fetch_days_graphql()
    except Exception as error:
        print("GraphQL fetch failed ({}); falling back to public HTML.".format(error))
        return fetch_days_html()
    if not fetched:
        print("GraphQL fetch returned no data; falling back to public HTML.")
        return fetch_days_html()
    return fetched


def streaks(days, today):
    counts = {day["date"]: day["count"] for day in days}
    yesterday = today - datetime.timedelta(days=1)
    streak_date = today if counts.get(today.isoformat(), 0) > 0 else yesterday
    current = 0
    while counts.get(streak_date.isoformat(), 0) > 0:
        current += 1
        streak_date -= datetime.timedelta(days=1)

    longest = run = 0
    for day in days:
        run = run + 1 if day["count"] > 0 else 0
        longest = max(longest, run)
    return current, longest


def build_data(days, today, source="graphql", restricted=None):
    if not days:
        raise ValueError("At least one contribution day is required")
    total = sum(day["count"] for day in days)
    active_days = sum(day["count"] > 0 for day in days)
    current, longest = streaks(days, today)
    best = max(days, key=lambda day: (day["count"], day["date"]))

    month_totals = {}
    for day in days:
        key = day["date"][:7]
        month_totals[key] = month_totals.get(key, 0) + day["count"]
    monthly = [
        {"month": month, "total": count}
        for month, count in sorted(month_totals.items())[-12:]
    ]
    card_months = [
        {
            "label": datetime.date.fromisoformat(item["month"] + "-01").strftime("%b"),
            "count": item["total"],
        }
        for item in monthly
    ]

    payload = {
        "username": USER,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "source": source,
        "range": {"start": days[0]["date"], "end": days[-1]["date"]},
        "total_contributions": total,
        "total": total,
        "restricted_contributions_count": restricted,
        "active_days": active_days,
        "current_streak": {"length": current},
        "longest_streak": {"length": longest},
        "streak": current,
        "best_day": best,
        "busiest": best,
        "monthly": monthly,
        "months": card_months,
        "days": days,
    }
    return payload


def main():
    fetched = fetch_days()
    try:
        today = datetime.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    except ZoneInfoNotFoundError:
        ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
        today = datetime.datetime.now(ist).date()
    data = build_data(
        fetched["days"],
        today,
        source=fetched["source"],
        restricted=fetched["restricted"],
    )
    if os.path.exists(OUTPUT_PATH):
        with open(OUTPUT_PATH, encoding="utf-8") as existing_file:
            existing = json.load(existing_file)
        previous = dict(existing)
        current = dict(data)
        previous.pop("generated_at", None)
        current.pop("generated_at", None)
        if previous == current:
            print("Unchanged: {}".format(os.path.normpath(OUTPUT_PATH)))
            return

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as output:
        json.dump(data, output, indent=2)
        output.write("\n")
    print(
        "Wrote {}: {} contributions, {} day current streak (source={}, restricted={})".format(
            os.path.normpath(OUTPUT_PATH),
            data["total_contributions"],
            data["current_streak"]["length"],
            data["source"],
            data["restricted_contributions_count"],
        )
    )
    if data["restricted_contributions_count"]:
        print(
            "Note: {} private contributions are hidden on the public profile. "
            "Add a read:user PAT as PROFILE_CONTRIBUTIONS_TOKEN so the daily "
            "workflow can include them.".format(data["restricted_contributions_count"])
        )


if __name__ == "__main__":
    main()
