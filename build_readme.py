#!/usr/bin/env python3
"""Self-updating GitHub profile README builder (inspired by Simon Willison).

Updates dynamic sections wrapped in HTML comment markers inside README.md:
- <!-- blog starts --> / <!-- blog ends -->         (WordPress RSS: skedarcorp.com)
- <!-- devlog starts --> / <!-- devlog ends -->     (Astro RSS: gamedesigner.space)
- <!-- releases starts --> / <!-- releases ends --> (GitHub GraphQL releases)
"""

from __future__ import annotations

import email.utils
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).parent.resolve()
README_PATH = ROOT / "README.md"

GITHUB_USER = "Skedar"
BLOG_FEED_URL = "https://skedarcorp.com/feed/"
DEVLOG_FEED_URL = "https://gamedesigner.space/rss.xml"

MAX_BLOG_POSTS = 5
MAX_DEVLOG_POSTS = 5
MAX_RELEASES = 5

USER_AGENT = "Skedar-Profile-README-Builder/1.0 (+https://github.com/Skedar/Skedar)"


def replace_chunk(content: str, marker: str, chunk: str) -> str:
    """Replace content between <!-- {marker} starts --> and <!-- {marker} ends -->."""
    pattern = re.compile(
        rf"(<!-- {re.escape(marker)} starts -->).*?(<!-- {re.escape(marker)} ends -->)",
        re.DOTALL,
    )
    updated, count = pattern.subn(
        lambda m: f"{m.group(1)}\n{chunk.strip()}\n{m.group(2)}",
        content,
        count=1,
    )
    if count == 0:
        raise ValueError(f"Marker '{marker}' not found in README.md")
    return updated


def parse_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    raw = raw.strip()
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def fetch_rss_entries(url: str, limit: int = 5) -> list[dict[str, str]]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        xml_data = resp.read()

    root = ET.fromstring(xml_data)
    entries: list[tuple[datetime, dict[str, str]]] = []

    # RSS 2.0 (<channel><item>)
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_raw = item.findtext("pubDate") or item.findtext("{http://purl.org/dc/elements/1.1/}date")
        dt = parse_date(pub_raw) or datetime.min.replace(tzinfo=timezone.utc)
        if title and link:
            entries.append(
                (
                    dt,
                    {
                        "title": title,
                        "url": link,
                        "published": dt.strftime("%Y-%m-%d") if dt.year > 1 else "",
                    },
                )
            )

    # Atom fallback (<feed><entry>)
    if not entries:
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("atom:entry", ns):
            title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
            link_el = entry.find("atom:link", ns)
            link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
            pub_raw = entry.findtext("atom:published", namespaces=ns) or entry.findtext(
                "atom:updated", namespaces=ns
            )
            dt = parse_date(pub_raw) or datetime.min.replace(tzinfo=timezone.utc)
            if title and link:
                entries.append(
                    (
                        dt,
                        {
                            "title": title,
                            "url": link,
                            "published": dt.strftime("%Y-%m-%d") if dt.year > 1 else "",
                        },
                    )
                )

    entries.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in entries[:limit]]


def format_entries_markdown(entries: list[dict[str, str]], empty_msg: str) -> str:
    if not entries:
        return f"*{empty_msg}*"
    lines = []
    for entry in entries:
        date_suffix = f" - {entry['published']}" if entry["published"] else ""
        lines.append(f"[{entry['title']}]({entry['url']}){date_suffix}")
    return "\n\n".join(lines)


def fetch_github_releases(token: str, login: str, limit: int = 5) -> list[dict[str, str]]:
    query = """
    query($login: String!, $cursor: String) {
      user(login: $login) {
        repositories(
          first: 100
          privacy: PUBLIC
          isFork: false
          ownerAffiliations: OWNER
          after: $cursor
        ) {
          pageInfo {
            hasNextPage
            endCursor
          }
          nodes {
            name
            url
            releases(orderBy: {field: CREATED_AT, direction: DESC}, first: 3) {
              nodes {
                name
                tagName
                publishedAt
                url
                isDraft
              }
            }
          }
        }
      }
    }
    """

    releases: list[tuple[datetime, dict[str, str]]] = []
    cursor: str | None = None

    while True:
        payload = json.dumps(
            {"query": query, "variables": {"login": login, "cursor": cursor}}
        ).encode("utf-8")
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
            raise RuntimeError(f"GitHub GraphQL errors: {data['errors']}")

        repos_data = data["data"]["user"]["repositories"]
        for repo in repos_data["nodes"]:
            for rel in repo["releases"]["nodes"]:
                if rel.get("isDraft") or not rel.get("publishedAt"):
                    continue
                dt = parse_date(rel["publishedAt"])
                if dt is None:
                    continue
                tag = (rel.get("tagName") or "").strip()
                rel_name = (rel.get("name") or "").strip()
                label = f"{repo['name']} {tag}" if not rel_name or rel_name == tag else f"{repo['name']} — {rel_name}"
                releases.append(
                    (
                        dt,
                        {
                            "repo": repo["name"],
                            "repo_url": repo["url"],
                            "label": label,
                            "url": rel["url"],
                            "published": dt.strftime("%Y-%m-%d"),
                        },
                    )
                )

        if not repos_data["pageInfo"]["hasNextPage"]:
            break
        cursor = repos_data["pageInfo"]["endCursor"]

    releases.sort(key=lambda pair: pair[0], reverse=True)
    # Keep latest release per repo (matching Simon Willison's approach)
    seen_repos: set[str] = set()
    unique: list[dict[str, str]] = []
    for _, rel in releases:
        if rel["repo"] in seen_repos:
            continue
        seen_repos.add(rel["repo"])
        unique.append(rel)
        if len(unique) >= limit:
            break
    return unique


def format_releases_markdown(releases: list[dict[str, str]]) -> str:
    if not releases:
        return "*Nenhuma release publicada ainda.*"
    lines = [
        f"[{rel['label']}]({rel['url']}) - {rel['published']}"
        for rel in releases
    ]
    return "\n\n".join(lines)


def main() -> int:
    readme = README_PATH.read_text(encoding="utf-8")
    updated = readme

    # 1. WordPress Blog (skedarcorp.com)
    try:
        blog_entries = fetch_rss_entries(BLOG_FEED_URL, limit=MAX_BLOG_POSTS)
        blog_md = format_entries_markdown(blog_entries, "Nenhum post encontrado no blog.")
        updated = replace_chunk(updated, "blog", blog_md)
        print(f"Updated blog section ({len(blog_entries)} posts)")
    except Exception as exc:
        print(f"Warning: failed to update blog section: {exc}", file=sys.stderr)

    # 2. Astro Devlog (gamedesigner.space)
    try:
        devlog_entries = fetch_rss_entries(DEVLOG_FEED_URL, limit=MAX_DEVLOG_POSTS)
        devlog_md = format_entries_markdown(devlog_entries, "Nenhum post encontrado no devlog.")
        updated = replace_chunk(updated, "devlog", devlog_md)
        print(f"Updated devlog section ({len(devlog_entries)} posts)")
    except Exception as exc:
        print(f"Warning: failed to update devlog section: {exc}", file=sys.stderr)

    # 3. GitHub Releases
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("METRICS_TOKEN") or ""
    if token:
        try:
            releases = fetch_github_releases(token, GITHUB_USER, limit=MAX_RELEASES)
            releases_md = format_releases_markdown(releases)
            updated = replace_chunk(updated, "releases", releases_md)
            print(f"Updated releases section ({len(releases)} releases)")
        except Exception as exc:
            print(f"Warning: failed to update releases section: {exc}", file=sys.stderr)
    else:
        print("Warning: GITHUB_TOKEN not set; skipping releases section", file=sys.stderr)

    if updated != readme:
        README_PATH.write_text(updated, encoding="utf-8")
        print("README.md updated.")
    else:
        print("No changes to README.md.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
