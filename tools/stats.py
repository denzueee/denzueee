"""Build assets/stats.svg and assets/languages.svg from the GitHub API, through the gh CLI.

    python tools/stats.py

It reads the contribution counts of the last year and the languages of every repository the account
committed to, then writes two static SVG cards, so the profile does not depend on a third-party
stats service. The GitHub Action in .github/workflows/stats.yml runs it every day.

Locally it needs `gh auth login` as the account whose profile this is. In the Action it reads
STATS_USER, and GH_TOKEN: the repository's own token sees public repositories only, so a token
with read access to the private ones (the STATS_TOKEN secret) adds them to the numbers. A classic
token with the `repo` and `read:org` scopes covers every repository the account can reach.

STATS_EMAILS, a comma-separated list kept in a secret and not in this file, adds the commits made
under an older git identity to the repositories that are counted.
"""

import json
import os
import subprocess
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OTHER = {"Dockerfile", "Makefile", "Shell", "PLpgSQL", "HTML", "Batchfile"}
SHADES = ["#111111", "#3b3b3b", "#626262", "#858585", "#a5a5a5", "#c2c2c2", "#dadada"]  # black and white only


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def login() -> str:
    return os.environ.get("STATS_USER") or gh("api", "user", "--jq", ".login").strip()


def contributions(user: str) -> dict:
    """Every year since the account was made, summed, plus the profile numbers."""
    created = json.loads(
        gh("api", "graphql", "-f", "query=query($u: String!) { user(login: $u) { createdAt } }", "-F", f"u={user}")
    )["data"]["user"]["createdAt"]
    first = int(created[:4])
    totals: Counter = Counter()
    last_year: dict = {}
    year_query = (
        "query($u: String!, $from: DateTime!, $to: DateTime!) { user(login: $u) { "
        "contributionsCollection(from: $from, to: $to) { totalCommitContributions "
        "totalIssueContributions totalPullRequestContributions totalPullRequestReviewContributions "
        "restrictedContributionsCount contributionCalendar { totalContributions } } } }"
    )
    now = datetime.now(timezone.utc)
    for year in range(first, now.year + 1):
        end = datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)  # the whole year, so today counts
        data = json.loads(
            gh("api", "graphql", "-f", f"query={year_query}", "-F", f"u={user}",
               "-F", f"from={year}-01-01T00:00:00Z", "-F", f"to={end:%Y-%m-%dT%H:%M:%SZ}")
        )["data"]["user"]["contributionsCollection"]
        for key in ("totalCommitContributions", "totalIssueContributions", "totalPullRequestContributions",
                    "totalPullRequestReviewContributions", "restrictedContributionsCount"):
            totals[key] += data[key]
        totals["all"] += data["contributionCalendar"]["totalContributions"]
        last_year = data
    profile = json.loads(
        gh("api", "graphql", "-f",
           "query=query($u: String!) { user(login: $u) { followers { totalCount } "
           "repositories(first: 100, ownerAffiliations: OWNER) { totalCount nodes { stargazerCount } } "
           "repositoriesContributedTo(first: 1, includeUserRepositories: true, "
           "contributionTypes: [COMMIT, PULL_REQUEST, ISSUE, PULL_REQUEST_REVIEW]) { totalCount } } }",
           "-F", f"u={user}")
    )["data"]["user"]
    totals["stars"] = sum(node["stargazerCount"] for node in profile["repositories"]["nodes"])
    totals["followers"] = profile["followers"]["totalCount"]
    totals["contributed"] = profile["repositoriesContributedTo"]["totalCount"]
    totals["since"] = first
    totals["last_year"] = last_year["contributionCalendar"]["totalContributions"] if first == now.year else 0
    return dict(totals)


def repositories(user: str) -> list[str]:
    own = [f"{user}/{row['name']}" for row in json.loads(gh("repo", "list", user, "--limit", "100", "--json", "name"))]
    searches = [f"--author={user}"]
    searches += [f"--author-email={email.strip()}" for email in os.environ.get("STATS_EMAILS", "").split(",") if email.strip()]
    found = []
    for search in searches:
        try:
            found += json.loads(gh("search", "commits", search, "--limit", "1000", "--json", "repository"))
        except subprocess.CalledProcessError:
            pass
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
    "<style>.t{font:600 15px system-ui,sans-serif;fill:#000}.k{font:13px system-ui,sans-serif;fill:#555}"
    ".v{font:600 20px system-ui,sans-serif;fill:#000}.card{fill:#fff;stroke:#d0d0d0}"
    + "".join(f".s{i}{{fill:{shade}}}" for i, shade in enumerate(SHADES))
    + "@media (prefers-color-scheme:dark){.t,.v{fill:#f2f2f2}.k{fill:#a8a8a8}.card{fill:#000;stroke:#3a3a3a}"
    + "".join(f".s{i}{{fill:{shade}}}" for i, shade in enumerate(reversed(SHADES)))
    + "}</style>"
)


def stats_card(user: str, data: dict) -> str:
    rows = [
        (data["all"], f"Contributions since {data['since']}"),
        (data["restrictedContributionsCount"], "Of them in private repositories"),
        (data["totalCommitContributions"], "Commits"),
        (data["totalPullRequestContributions"], "Pull requests"),
        (data["totalPullRequestReviewContributions"], "Code reviews"),
        (data["totalIssueContributions"], "Issues"),
        (data["contributed"], "Repositories contributed to"),
        (data["stars"], "Stars earned"),
    ]
    body = "".join(
        f'<text x="24" y="{66 + i * 30}" class="v">{value}</text>'
        f'<text x="100" y="{66 + i * 30}" class="k">{escape(label)}</text>'
        for i, (value, label) in enumerate(rows)
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="420" height="{66 + len(rows) * 30}" viewBox="0 0 420 {66 + len(rows) * 30}" role="img" '
        f'aria-label="GitHub activity of {user}">{STYLE}<rect class="card" x=".5" y=".5" width="419" height="{65 + len(rows) * 30}" rx="10"/>'
        f'<text x="24" y="32" class="t">GitHub Activity of {escape(user)}, {date.today():%B %Y}</text>{body}</svg>'
    )


def languages_card(ranked: list[tuple[str, float]]) -> str:
    bars, labels, x = [], [], 24.0
    for i, (name, share) in enumerate(ranked):
        width = 372 * share / sum(value for _, value in ranked)
        bars.append(f'<rect x="{x:.1f}" y="48" width="{width:.1f}" height="10" class="s{i % len(SHADES)}"/>')
        x += width
        col, row = i % 2, i // 2
        labels.append(
            f'<circle cx="{32 + col * 190}" cy="{100 + row * 40}" r="5" class="s{i % len(SHADES)}"/>'
            f'<text x="{44 + col * 190}" y="{105 + row * 40}" class="k">{escape(name)} {share / sum(v for _, v in ranked):.0%}</text>'
        )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="420" height="306" viewBox="0 0 420 306" role="img" '
        f'aria-label="Top languages">{STYLE}<rect class="card" x=".5" y=".5" width="419" height="305" rx="10"/>'
        f'<text x="24" y="32" class="t">Top Languages</text><clipPath id="c"><rect x="24" y="48" width="372" height="10" rx="5"/></clipPath>'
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
