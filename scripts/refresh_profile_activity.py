"""Refresh only the shared, themed Activity and Streak SVGs with public GitHub data."""
import json
import os
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets" / "expressive"
DAY = timedelta(days=1)
SKIP = {"Inno Setup", "Batchfile", "PowerShell", "VBScript", "Shell", "Makefile", "Dockerfile"}
ET = "{http://www.w3.org/2000/svg}"
PALETTES = {
    "light": (
        ["#ece6ee", "#b2a9c5", "#9187af", "#776b9d", "#63568f"],
        "#48454e", "#ffffff", "#cac4cf", "#63568f",
    ),
    "dark": (
        ["#322f37", "#726b89", "#988dba", "#b6a8e1", "#cdbdff"],
        "#cac4cf", "#332759", "#49454f", "#cdbdff",
    ),
}


def get(url, api=False):
    headers = {"User-Agent": "Le672/profile-activity-refresh"}
    if api:
        headers["Accept"] = "application/vnd.github+json"
        if token := os.getenv("GITHUB_TOKEN"):
            headers["Authorization"] = f"Bearer {token}"
    with urlopen(Request(url, headers=headers), timeout=20) as response:
        return response.read().decode("utf-8")


class ContributionCalendar(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cells = {}
        self.labels = {}
        self.tooltip = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "td" and "ContributionCalendar-day" in a.get("class", "").split():
            level = int(a["data-level"])
            if not 0 <= level <= 4:
                raise ValueError("invalid contribution level")
            self.cells[a["id"]] = date.fromisoformat(a["data-date"]), level
        if tag == "tool-tip":
            self.tooltip = a.get("for")
            self.labels[self.tooltip] = ""

    def handle_data(self, data):
        if self.tooltip:
            self.labels[self.tooltip] += data

    def handle_endtag(self, tag):
        if tag == "tool-tip":
            self.tooltip = None


def parse_calendar(page, today):
    parser = ContributionCalendar()
    parser.feed(page)
    result = {}
    for ident, (day, level) in parser.cells.items():
        if day > today:
            continue
        label = parser.labels.get(ident, "").strip()
        match = re.match(r"(No|[0-9,]+) contributions? on ", label)
        if not match or day in result:
            raise ValueError("incomplete or duplicate contribution data")
        count = 0 if match[1] == "No" else int(match[1].replace(",", ""))
        if (count == 0) != (level == 0):
            raise ValueError("contribution count disagrees with calendar level")
        result[day] = count, level
    required = {today - i * DAY for i in range(365)}
    if not required <= result.keys():
        raise ValueError("GitHub contribution calendar did not cover the last 365 days")
    return {day: result[day] for day in required}


def streak(days, today):
    longest = run = 0
    for day in sorted(days):
        run = run + 1 if days[day][0] else 0
        longest = max(run, longest)
    last = today if days[today][0] else today - DAY
    current = 0
    while days.get(last, (0, 0))[0]:
        last -= DAY
        current += 1
    return current, longest


def svg_text(svg, x, y, value, numeric=False):
    predicate = r"[0-9,]+" if numeric else r"GitHub activity · \d{4}-\d{2}-\d{2}"
    pattern = fr'(<text x="{x}" y="{y}" [^>]*>){predicate}(</text>)'
    out, matches = re.subn(pattern, lambda m: m[1] + str(value) + m[2], svg)
    if matches != 1:
        raise ValueError(f"unexpected SVG text template at ({x}, {y})")
    return out


def calendar_svg(days, today, theme):
    levels, muted, contrast, dashed, ring = PALETTES[theme]
    sunday = today - DAY * ((today.weekday() + 1) % 7)
    result = []
    for i in range(21):
        day = sunday + (i - 14) * DAY
        x, y, delay = 432 + (i % 7) * (386 / 7), 136 + i // 7 * 52, .20 + .025 * i
        animated = f'class="pop" style="animation-delay:{delay:.3f}s"'
        if day > today:
            result.append(f'<rect {animated} x="{x + .75:.1f}" y="{y + .75}" width="47.6" height="44.5" rx="14" fill="none" stroke="{dashed}" stroke-width="1.5" stroke-dasharray="4 4"/>')
            continue
        count, level = days[day]
        color = contrast if level >= 3 else muted
        highlight = f'<rect x="{x - 3:.1f}" y="{y - 3}" width="55.1" height="52" rx="17" fill="none" stroke="{ring}" stroke-width="2"/>' if day == today else ""
        result.append(f'<g {animated}><title>{day}: {count} contributions</title><rect x="{x:.1f}" y="{y}" width="49.1" height="46" rx="14" fill="{levels[level]}"/>{highlight}<text x="{x + 24.55:.1f}" y="{y + 28:.1f}" fill="{color}" text-anchor="middle" style="font-size:14px;font-weight:600;">{day.day}</text></g>')
    return "".join(result)


def languages_svg(svg, values, theme):
    xml = ElementTree.fromstring(svg)
    old = xml.find(f"./{ET}g[@class='grow']")
    if old is None:
        raise ValueError("language chart template missing")
    colors = [rect.attrib["fill"] for rect in old]
    if len(colors) < 7:
        color_sets = {
            "light": ["#63568f", "#7d5261", "#615b71", "#a69cbf", "#b49aa6", "#a59faf", "#79757f"],
            "dark": ["#cdbdff", "#efb8c8", "#cbc0da", "#776b9d", "#88606d", "#817a90", "#a59faa"],
        }
        colors = color_sets[theme]
    if not values:
        raise ValueError("no public repository language bytes")
    head, anchor, tail = svg.partition('<g class="grow" style="animation-delay:.4s;">')
    if not anchor:
        head, anchor, tail = svg.partition('<g class="grow" style="animation-delay:.4s">')
    if not anchor or not tail.endswith("</svg>"):
        raise ValueError("language markup template changed")
    denom = sum(size for _, size in values)
    bar, legend = [], []
    x = 28
    available = 784 - (len(values) - 1) * 4
    widths = [8 + (available - 8 * len(values)) * size / denom for _, size in values]
    lx, ly = 33, 367
    for i, ((name, size), width) in enumerate(zip(values, widths, strict=True)):
        color = colors[i]
        label = f"{name} {100 * size / denom:.1f}%"
        est = 32 + len(label) * 7.3
        if lx + est > 812:
            lx, ly = 33, ly + 26
        bar.append(f'<rect x="{x:.1f}" y="334" width="{width:.1f}" height="14" rx="7" fill="{color}"/>')
        legend.append(f'<g class="fade" style="animation-delay:{.60 + i * .06:.2f}s"><circle cx="{lx:.1f}" cy="{ly}" r="5" fill="{color}"/><text x="{lx + 10:.1f}" y="{ly + 5:.1f}" fill="{PALETTES[theme][1]}" text-anchor="start" style="font-size:14px;font-weight:500;">{escape(label)}</text></g>')
        x += width + 4
        lx += est
    return head + anchor + "".join(bar) + "</g>" + "".join(legend) + "</svg>"


def render(today, days, stats, languages):
    outputs = {}
    for theme in PALETTES:
        stats_path = ASSETS / f"stats-{theme}.svg"
        streak_path = ASSETS / f"streak-{theme}.svg"
        activity = re.sub(r"GitHub activity · \d{4}-\d{2}-\d{2}", f"GitHub activity · {today}", stats_path.read_text(encoding="utf-8").rstrip())
        for (x, y), value in zip([("90.0", "132.0"), ("286.0", "132.0"), ("90.0", "238.0"), ("286.0", "238.0")], stats, strict=True):
            activity = svg_text(activity, x, y, f"{value:,}", numeric=True)
        activity, matches = re.subn(r'(?=<(?:g|rect) class="pop" style="animation-delay:0\.200s")(?:(?!<text[^>]*>Languages across my repositories</text>).)*?(?=<text[^>]*>Languages across my repositories</text>)', lambda _:calendar_svg(days, today, theme), activity, count=1)
        if matches != 1:
            raise ValueError("calendar markup template changed")
        outputs[stats_path] = languages_svg(activity, languages, theme)
        runs = streak_path.read_text(encoding="utf-8").rstrip()
        for x, count in zip(["128.0", "526.0"], streak(days, today), strict=True):
            runs = svg_text(runs, x, "142.0", count, numeric=True)
            position = float(x) + 24.15 * len(str(count)) + 6
            # Unit is immediately after its number; move only that following element.
            runs, n = re.subn(rf'(x="{x}" y="142.0" [^>]*>{count}</text><text x=")[0-9.]+(?=" y="142.0")', lambda m: m[1] + f"{position:.1f}", runs)
            if n != 1:
                raise ValueError("streak markup template changed")
        outputs[streak_path] = runs
    for output in outputs.values():
        root = ElementTree.fromstring(output)
        if root.tag != ET + "svg" or "@keyframes" not in output:
            raise ValueError("invalid or non-animated SVG")
    return outputs


def main():
    login = json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))["login"]
    safe_login = quote(login, safe="")
    today = datetime.now(timezone.utc).date()
    calendar = parse_calendar(get(f"https://github.com/users/{safe_login}/contributions"), today)
    api = f"https://api.github.com/users/{safe_login}"
    user = json.loads(get(api, api=True))
    if user.get("login", "").lower() != login.lower():
        raise ValueError("unexpected account")
    repos = []
    for page in range(1, 31):
        batch = json.loads(get(f"{api}/repos?type=owner&per_page=100&page={page}", api=True))
        if not isinstance(batch, list):
            raise ValueError("invalid repository API output")
        repos.extend(batch)
        if len(batch) < 100:
            break
    if len({repo["id"] for repo in repos}) != user["public_repos"] or any(repo["private"] for repo in repos):
        raise ValueError("public repository coverage differs from GitHub profile")
    own = [repo for repo in repos if not repo["fork"]]
    languages = Counter()
    for repo in own:
        name = quote(repo["name"], safe="")
        counts = json.loads(get(f"https://api.github.com/repos/{safe_login}/{name}/languages", api=True))
        if not isinstance(counts, dict) or any(not isinstance(v, int) or v < 0 for v in counts.values()):
            raise ValueError("invalid language data")
        languages.update({k: v for k, v in counts.items() if k not in SKIP and v})
    stats = (sum(repo["stargazers_count"] for repo in own), sum(count for count, _ in calendar.values()), len(repos), user["followers"])
    outputs = render(today, calendar, stats, languages.most_common(7))
    for path, svg in outputs.items():
        path.write_text(svg, encoding="utf-8", newline="\n")
    print(f"Generated {len(outputs)} validated profile cards for {today}.")


if __name__ == "__main__":
    main()
