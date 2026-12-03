#!/usr/bin/env python3
"""Generate an animated GitHub Contribution Graph Conway's Game of Life SVG.

Inspired by Edward Thomson's github4life (Quad-Life with decay):
- Seeds a 53x7 grid from your real GitHub contribution calendar (levels 0..4).
- Evolves using 4-color Conway's Game of Life with decay:
  * Alive cell (1..4) with 2 or 3 live neighbors survives.
  * Alive cell otherwise decays by 1 (4 -> 3 -> 2 -> 1 -> 0) instead of dying abruptly.
  * Dead cell (0) with exactly 3 live neighbors is born with the Quad-Life color rule
    (majority color among the 3 parents, or the 4th color if all 3 differ).
- Renders a crisp, zero-dependency, looping animated SVG with GitHub styling.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import urllib.request
from datetime import datetime

ROOT = pathlib.Path(__file__).parent.resolve()
OUTPUT_PATH = ROOT / "metrics" / "game-of-life.svg"

GITHUB_USER = "Skedar"
USER_AGENT = "Skedar-GameOfLife-Builder/1.0 (+https://github.com/Skedar/Skedar)"

# Palette matching GitHub contribution graph (translucent empty cell works on both light & dark)
PALETTE = [
    "rgba(139,148,158,0.16)",  # level 0 (dead/empty)
    "#9be9a8",                 # level 1
    "#40c463",                 # level 2
    "#30a14e",                 # level 3
    "#216e39",                 # level 4
]

LEVEL_MAP = {
    "NONE": 0,
    "FIRST_QUARTILE": 1,
    "SECOND_QUARTILE": 2,
    "THIRD_QUARTILE": 3,
    "FOURTH_QUARTILE": 4,
}

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

GENERATIONS = 48
INITIAL_HOLD_FRAMES = 6   # Pause ~2.1s on the real contribution graph before animating
FRAME_DURATION_S = 0.35   # Seconds per generation


def fetch_contributions_graphql(token: str, login: str) -> list[list[tuple[str, int]]]:
    query = """
    query($login: String!) {
      user(login: $login) {
        contributionsCollection {
          contributionCalendar {
            weeks {
              contributionDays {
                date
                contributionLevel
              }
            }
          }
        }
      }
    }
    """
    payload = json.dumps({"query": query, "variables": {"login": login}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    if data.get("errors"):
        raise RuntimeError(f"GraphQL errors: {data['errors']}")

    weeks_raw = data["data"]["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
    weeks: list[list[tuple[str, int]]] = []
    for week in weeks_raw:
        days: list[tuple[str, int]] = []
        for day in week["contributionDays"]:
            level = LEVEL_MAP.get(day["contributionLevel"], 0)
            days.append((day["date"], level))
        weeks.append(days)
    return weeks


def fetch_contributions_public(login: str) -> list[list[tuple[str, int]]]:
    """Fallback parser for GitHub's public contribution calendar HTML (no token required)."""
    url = f"https://github.com/users/{login}/contributions"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8", errors="replace")

    # Match contribution <td> cells carrying data-date and data-level
    cell_re = re.compile(
        r'data-date="(\d{4}-\d{2}-\d{2})"[^>]*data-level="([0-4])"|'
        r'data-level="([0-4])"[^>]*data-date="(\d{4}-\d{2}-\d{2})"'
    )
    by_date: dict[str, int] = {}
    for m in cell_re.finditer(html):
        if m.group(1):
            by_date[m.group(1)] = int(m.group(2))
        else:
            by_date[m.group(4)] = int(m.group(3))

    if not by_date:
        raise RuntimeError("Could not parse public contribution calendar HTML")

    sorted_dates = sorted(by_date.items())
    # Group into Sunday-start weeks matching GitHub calendar columns
    weeks: list[list[tuple[str, int]]] = []
    current_week: list[tuple[str, int]] = []
    for date_str, level in sorted_dates:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        # Python weekday(): Mon=0..Sun=6; GitHub weeks start on Sun
        if dt.weekday() == 6 and current_week:
            weeks.append(current_week)
            current_week = []
        current_week.append((date_str, level))
    if current_week:
        weeks.append(current_week)
    return weeks


def quad_life_step(grid: list[list[int]], mask: list[list[bool]]) -> list[list[int]]:
    """Advance one generation of 4-color Quad-Life with decay."""
    cols = len(grid)
    rows = 7
    nxt = [[0] * rows for _ in range(cols)]

    for x in range(cols):
        for y in range(rows):
            if not mask[x][y]:
                nxt[x][y] = 0
                continue

            live_neighbors: list[int] = []
            for dx in (-1, 0, 1):
                nx = x + dx
                if nx < 0 or nx >= cols:
                    continue
                for dy in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    ny = y + dy
                    if 0 <= ny < rows and mask[nx][ny] and grid[nx][ny] > 0:
                        live_neighbors.append(grid[nx][ny])

            state = grid[x][y]
            count = len(live_neighbors)

            if state > 0:
                if count in (2, 3):
                    nxt[x][y] = state
                else:
                    # Decay instead of instant death (ethomson Quad-Life variant)
                    nxt[x][y] = state - 1
            else:
                if count == 3:
                    # Quad-Life color birth rule:
                    # majority color if >=2 match, else the 4th unused color
                    a, b, c = live_neighbors
                    if a == b or a == c:
                        nxt[x][y] = a
                    elif b == c:
                        nxt[x][y] = b
                    else:
                        nxt[x][y] = 10 - (a + b + c)  # 1+2+3+4 = 10
                else:
                    nxt[x][y] = 0

    return nxt


def simulate(weeks: list[list[tuple[str, int]]]) -> tuple[list[list[list[int]]], list[list[bool]], list[tuple[int, str]]]:
    cols = len(weeks)
    rows = 7
    grid = [[0] * rows for _ in range(cols)]
    mask = [[False] * rows for _ in range(cols)]
    month_labels: list[tuple[int, str]] = []
    last_month = -1

    for x, week in enumerate(weeks):
        for y, (date_str, level) in enumerate(week[:rows]):
            grid[x][y] = level
            mask[x][y] = True
            if y == 0:
                dt = datetime.strptime(date_str, "%Y-%m-%d")
                if dt.month != last_month and (x > 0 or dt.day <= 14):
                    month_labels.append((x, MONTHS[dt.month - 1]))
                    last_month = dt.month

    frames: list[list[list[int]]] = [grid]
    cur = grid
    for _ in range(GENERATIONS - 1):
        nxt = quad_life_step(cur, mask)
        frames.append(nxt)
        cur = nxt
        # Stop early if board reaches total extinction, keeping a brief pause
        if all(cell == 0 for col in cur for cell in col):
            break

    # Prepend hold frames on generation 0 so visitors clearly see the real graph first
    timeline = [frames[0]] * INITIAL_HOLD_FRAMES + frames
    return timeline, mask, month_labels


def render_svg(
    timeline: list[list[list[int]]],
    mask: list[list[bool]],
    month_labels: list[tuple[int, str]],
) -> str:
    cols = len(timeline[0])
    rows = 7
    total_frames = len(timeline)
    duration_s = round(total_frames * FRAME_DURATION_S, 2)

    cell = 11
    gap = 3
    step = cell + gap
    pad_left = 30
    pad_top = 22
    pad_right = 10
    pad_bottom = 10

    width = pad_left + cols * step - gap + pad_right
    height = pad_top + rows * step - gap + pad_bottom

    # Deduplicate identical cell animations by their state-change signature
    sig_to_class: dict[tuple[tuple[int, int], ...], str] = {}
    keyframes_css: list[str] = []
    rects: list[str] = []

    for x in range(cols):
        for y in range(rows):
            if not mask[x][y]:
                continue
            states = [timeline[f][x][y] for f in range(total_frames)]
            px = pad_left + x * step
            py = pad_top + y * step

            if len(set(states)) == 1:
                fill = PALETTE[states[0]]
                rects.append(f'<rect x="{px}" y="{py}" width="{cell}" height="{cell}" rx="2" fill="{fill}"/>')
                continue

            # Record only frames where state changes
            changes: list[tuple[int, int]] = [(0, states[0])]
            for f in range(1, total_frames):
                if states[f] != states[f - 1]:
                    changes.append((f, states[f]))
            sig = tuple(changes)

            cls = sig_to_class.get(sig)
            if cls is None:
                cls = f"a{len(sig_to_class)}"
                sig_to_class[sig] = cls
                stops = [f"{(f / total_frames) * 100:.2f}%{{fill:{PALETTE[lvl]}}}" for f, lvl in changes]
                stops.append(f"100%{{fill:{PALETTE[states[0]]}}}")
                keyframes_css.append(
                    f"@keyframes k{cls}{{{''.join(stops)}}}"
                    f".{cls}{{animation:k{cls} {duration_s}s steps(1,end) infinite}}"
                )

            rects.append(
                f'<rect class="{cls}" x="{px}" y="{py}" width="{cell}" height="{cell}" rx="2" fill="{PALETTE[states[0]]}"/>'
            )

    # Month and weekday labels
    labels: list[str] = []
    for x, month in month_labels:
        lx = pad_left + x * step
        labels.append(f'<text x="{lx}" y="13">{month}</text>')

    for row_idx, day_name in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        ly = pad_top + row_idx * step + 9
        labels.append(f'<text x="2" y="{ly}">{day_name}</text>')

    css = (
        "text{font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif;"
        "font-size:10px;fill:#7d8590}"
        + "".join(keyframes_css)
    )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        f'role="img" aria-label="GitHub Contributions Game of Life for {GITHUB_USER}">\n'
        f"<style>{css}</style>\n"
        f'<g class="labels">{"".join(labels)}</g>\n'
        f'<g class="grid">{"".join(rects)}</g>\n'
        f"</svg>\n"
    )


def generate_game_of_life(output_path: pathlib.Path = OUTPUT_PATH) -> tuple[int, int]:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("METRICS_TOKEN") or ""
    if token:
        weeks = fetch_contributions_graphql(token, GITHUB_USER)
    else:
        weeks = fetch_contributions_public(GITHUB_USER)

    timeline, mask, month_labels = simulate(weeks)
    svg = render_svg(timeline, mask, month_labels)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(svg, encoding="utf-8")
    return len(timeline), len(svg)


def main() -> int:
    frames, size = generate_game_of_life()
    print(f"Generated {OUTPUT_PATH.relative_to(ROOT)} ({frames} frames, {size / 1024:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
