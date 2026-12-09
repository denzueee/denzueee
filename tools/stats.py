"""Build assets/stats.svg and assets/languages.svg from the GitHub API, through the gh CLI.

    python tools/stats.py

It reads the contribution counts of the last year and the languages of every repository the account
committed to, then writes two static SVG cards, so the profile does not depend on a third-party
stats service. The GitHub Action in .github/workflows/stats.yml runs it every day.

Locally it needs `gh auth login` as the account whose profile this is. In the Action it reads
STATS_USER, and GH_TOKEN: the repository's own token sees public repositories only, so a token
with read access to the private ones (the STATS_TOKEN secret) adds them to the numbers.
"""

import json
import os
import subprocess
from collections import Counter, defaultdict
from datetime import date
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OTHER = {"Dockerfile", "Makefile", "Shell", "PLpgSQL", "HTML", "Batchfile"}
COLORS = ["#3178c6", "#dea584", "#3572a5", "#844fba", "#f1e05a", "#563d7c", "#8b949e"]


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def login() -> str:
    return os.environ.get("STATS_USER") or gh("api", "user", "--jq", ".login").strip()


def contributions(user: str) -> dict:
    query = (
        "query($user: String!) { user(login: $user) { contributionsCollection { "
        "totalCommitContributions restrictedContributionsCount "
        "totalPullRequestContributions totalRepositoriesWithContributedCommits "
        "contributionCalendar { totalContributions } } } }"
    )
    data = json.loads(gh("api", "graphql", "-f", f"query={query}", "-F", f"user={user}"))
    return data["data"]["user"]["contributionsCollection"]


def repositories(user: str) -> list[str]:
    own = [f"{user}/{row['name']}" for row in json.loads(gh("repo", "list", user, "--limit", "100", "--json", "name"))]
    try:
        found = json.loads(
            gh("search", "commits", f"--author={user}", "--limit", "200", "--json", "repository")
        )
    except subprocess.CalledProcessError:
        found = []
    return sorted({*own, *(row["repository"]["fullName"] for row in found)})


def languages(repos: list[str]) -> list[tuple[str, float]]:
    """The mean share of each language over the repositories, so one huge repository of data
    files does not drown the rest."""
    share: dict[str, float] = defaultdict(float)
    counted = 0
    for repo in repos:
        try:
            bytes_by_language = json.loads(gh("api", f"repos/{repo}/languages"))
        except subprocess.CalledProcessError:
            continue
        total = sum(bytes_by_language.values())
        if not total:
            continue
        counted += 1
        for name, size in bytes_by_language.items():
            share["Other" if name in OTHER else name] += size / total
    ranked = Counter({name: value / counted for name, value in share.items()}).most_common()
    top, rest = ranked[:6], sum(value for _, value in ranked[6:])
    top = [(name, value) for name, value in top if name != "Other"]
    other = dict(ranked).get("Other", 0) + rest
    return [*top, ("Other", other)] if other else top


STYLE = (
    "<style>.t{font:600 15px system-ui,sans-serif;fill:#1b1f23}.k{font:13px system-ui,sans-serif;fill:#5b6570}"
    ".v{font:600 22px system-ui,sans-serif;fill:#1b1f23}.card{fill:#fff;stroke:#e3e6e8}"
    "@media (prefers-color-scheme:dark){.t,.v{fill:#e8ecee}.k{fill:#9aa6af}.card{fill:#0d1117;stroke:#30363d}}</style>"
)


def stats_card(user: str, data: dict) -> str:
    private = data["restrictedContributionsCount"]
    rows = [
        (data["contributionCalendar"]["totalContributions"], "contributions in the last year"),
        (private, "of them in private repositories"),
        (data["totalCommitContributions"], "public commits"),
        (data["totalRepositoriesWithContributedCommits"], "repositories committed to (public)"),
    ]
    body = "".join(
        f'<text x="24" y="{66 + i * 40}" class="v">{value}</text>'
        f'<text x="90" y="{66 + i * 40}" class="k">{escape(label)}</text>'
        for i, (value, label) in enumerate(rows)
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="420" height="220" viewBox="0 0 420 220" role="img" '
        f'aria-label="GitHub activity of {user}">{STYLE}<rect class="card" x=".5" y=".5" width="419" height="219" rx="10"/>'
        f'<text x="24" y="32" class="t">{escape(user)} on GitHub, {date.today():%B %Y}</text>{body}</svg>'
    )


def languages_card(ranked: list[tuple[str, float]]) -> str:
    bars, labels, x = [], [], 24.0
    for i, (name, share) in enumerate(ranked):
        width = 372 * share / sum(value for _, value in ranked)
        bars.append(f'<rect x="{x:.1f}" y="48" width="{width:.1f}" height="10" fill="{COLORS[i % len(COLORS)]}"/>')
        x += width
        col, row = i % 2, i // 2
        labels.append(
            f'<circle cx="{32 + col * 190}" cy="{90 + row * 28}" r="5" fill="{COLORS[i % len(COLORS)]}"/>'
            f'<text x="{44 + col * 190}" y="{95 + row * 28}" class="k">{escape(name)} {share / sum(v for _, v in ranked):.0%}</text>'
        )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="420" height="220" viewBox="0 0 420 220" role="img" '
        f'aria-label="Top languages">{STYLE}<rect class="card" x=".5" y=".5" width="419" height="219" rx="10"/>'
        f'<text x="24" y="32" class="t">Top languages</text><clipPath id="c"><rect x="24" y="48" width="372" height="10" rx="5"/></clipPath>'
        f'<g clip-path="url(#c)">{"".join(bars)}</g>{"".join(labels)}</svg>'
    )


def main() -> None:
    user = login()
    (ROOT / "assets").mkdir(exist_ok=True)
    (ROOT / "assets" / "stats.svg").write_text(stats_card(user, contributions(user)), encoding="utf-8", newline="\n")
    (ROOT / "assets" / "languages.svg").write_text(languages_card(languages(repositories(user))), encoding="utf-8", newline="\n")
    print("wrote assets/stats.svg and assets/languages.svg")


if __name__ == "__main__":
    main()
