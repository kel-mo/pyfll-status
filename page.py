#!/usr/bin/python3
"""page.py LOGS PREVIOUS NIGHTLY SITE: turn pyfll's audit logs into a status page.

LOGS holds one <arch>.log per architecture, PREVIOUS is the status.json of
the last page, NIGHTLY the results of the nightly test images (both may be
missing), SITE is where index.html and status.json go.
"""

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from html import escape

ARCHES = ["amd64", "arm64"]
# a nightly older than this says nothing about today
STALE = timedelta(hours=36)

LINE = re.compile(r"^(\S+ \S+),\d+ (\w+)\s+- (.*)$")
START = re.compile(r"^(\S+) - auditing package selection\.\.\.$")
VERDICT = re.compile(r"^  (ok  |FAIL) (\S+): (.*)$")


def read_log(path):
    """Return ({profile: {ok, text, why}}, when, [why there are no answers])."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return {}, None, ["The audit left no log."]
    profiles, errors, current, when = {}, {}, None, None
    for line in lines:
        m = LINE.match(line)
        if not m:
            continue
        stamp, level, text = m.groups()
        start, verdict = START.match(text), VERDICT.match(text)
        if start:
            current = start.group(1)
        elif verdict:
            state, name, summary = verdict.groups()
            ok = state == "ok  "
            why = [] if ok else errors.get(name, [])
            profiles[name] = {"ok": ok, "text": summary, "why": why}
            when = stamp.replace(" ", "T") + "+00:00"
        elif (
            level in ("ERROR", "CRITICAL")
            and not profiles
            and " - analysing " not in text
        ):
            # "<profile>.audit - <reason>", or a reason alone
            reason = re.sub(r"^\S+\.audit - ", "", text)
            errors.setdefault(current, []).append(reason)
    if profiles:
        return profiles, when, []
    return {}, None, lines[-15:] or ["The audit left an empty log."]


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def last_reds(previous):
    """Return {(profile, arch): since} of the last page, as far as it reads."""
    reds = {}
    try:
        for name, results in previous["profiles"].items():
            for arch, result in results.items():
                if "since" in result:
                    datetime.fromisoformat(result["since"])
                    reds[name, arch] = result["since"]
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return reds


def read_nightly(data):
    """Return {night, images: [{image, arch, profiles, failed, since}]}, or None."""
    try:
        night = datetime.fromisoformat(data["night"]).astimezone(timezone.utc).isoformat()
        images = []
        for i in data["images"]:
            image = {key: str(i[key]) for key in ("image", "arch")}
            image |= {key: [str(v) for v in i[key]] for key in ("profiles", "failed")}
            if image["failed"]:
                since = datetime.fromisoformat(i.get("since", night))
                image["since"] = since.isoformat()
            images.append(image)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None
    return {"night": night, "images": images} if images else None


def last_nightly(nightly, previous):
    """The new results with the dates of old reds, else those of the last page."""
    old = read_nightly(previous.get("nightly") if isinstance(previous, dict) else None)
    new = read_nightly(nightly)
    if not new:
        return old
    since = {i["image"]: i["since"] for i in old["images"] if i["failed"]} if old else {}
    for i in new["images"]:
        if i["failed"]:
            i["since"] = since.get(i["image"], i["since"])
    return new


def by_profile(nightly):
    """Return {profile: {arch: [image, ...]}} of the test images."""
    out = {}
    for i in nightly["images"] if nightly else []:
        for name in i["profiles"]:
            out.setdefault(name, {}).setdefault(i["arch"], []).append(i)
    return out


def collect(logs, reds):
    """Join the results into the data behind the page."""
    read = {arch: read_log(os.path.join(logs, f"{arch}.log")) for arch in ARCHES}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    # the oldest answer on the page
    updated = min((when for _, when, _ in read.values() if when), default=now)
    status = {"updated": updated, "arches": {}, "profiles": {}}
    for arch, (profiles, when, failure) in read.items():
        status["arches"][arch] = {"failure": failure}
        for name, result in profiles.items():
            if not result["ok"]:
                result["since"] = reds.get((name, arch), when)
            status["profiles"].setdefault(name, {})[arch] = result
        # one without answers keeps its reds' dates for the next page
        if failure:
            for (name, red_arch), since in reds.items():
                if red_arch == arch:
                    status["profiles"].setdefault(name, {})[arch] = {"since": since}
    return status


def day(stamp):
    return datetime.fromisoformat(stamp).strftime("%-d %b")


def cell(result):
    if not result or "ok" not in result:
        return '<td class="none">not checked</td>'
    if result["ok"]:
        return f'<td class="ok" title="{escape(result["text"])}"><b>✓</b> ok</td>'
    return f'<td class="red"><b>✗</b> since {day(result["since"])}</td>'


def nightly_cell(images, stale):
    if not images:
        return '<td class="none">not built</td>'
    if stale:
        return f'<td class="none">not tested since {day(stale)}</td>'
    title = escape(", ".join(i["image"] for i in images))
    reds = [i["since"] for i in images if i["failed"]]
    if reds:
        return f'<td class="red" title="{title}"><b>✗</b> since {day(min(reds))}</td>'
    return f'<td class="ok" title="{title}"><b>✓</b> ok</td>'


def details(status, tests):
    """One block per profile that is red somewhere, equal reasons joined."""
    out = []
    for arch, info in status["arches"].items():
        if info["failure"]:
            out.append(
                f"<h3>{arch}: not checked</h3>"
                f"<pre>{escape(chr(10).join(info['failure']))}</pre>"
            )
    for name in sorted(status["profiles"].keys() | tests.keys()):
        reasons = {}
        for arch in ARCHES:
            result = status["profiles"].get(name, {}).get(arch, {})
            if result.get("ok") is False:
                why = "\n".join(result["why"]) or result["text"]
                reasons.setdefault(("can't be installed", why), []).append(arch)
            failed = [
                f"{i['image']}: {why}"
                for i in tests.get(name, {}).get(arch, [])
                for why in i["failed"]
            ]
            if failed:
                reasons["test images", "\n".join(failed)] = [arch]
        if reasons:
            out.append(f'<h3 id="{escape(name)}">{escape(name)}</h3>')
        for (what, why), where in reasons.items():
            out.append(f"<p>{' and '.join(where)} {what}</p><pre>{escape(why)}</pre>")
    return "<h2>What is wrong</h2>\n" + "\n".join(out) if out else ""


def headline(status, tests):
    """How many profiles are fine, for each architecture."""
    out = []
    for arch in ARCHES:
        results = [p.get(arch, {}).get("ok") for p in status["profiles"].values()]
        results = [ok for ok in results if ok is not None]
        good = f"{sum(results)} of {len(results)}" if results else "not checked"
        out.append(f"<li><b>{good}</b> install on {arch}</li>")
    for arch in ARCHES:
        results = [not any(i["failed"] for i in t[arch]) for t in tests.values() if arch in t]
        if results:
            out.append(f"<li><b>{sum(results)} of {len(results)}</b> boot on {arch}</li>")
    return "\n".join(out)


def page(status):
    updated = datetime.fromisoformat(status["updated"])
    nightly = status["nightly"]
    tests = by_profile(nightly)
    arches = "".join(f'<th scope="col">{arch}</th>' for arch in ARCHES)
    groups = f'<th colspan="{len(ARCHES)}" scope="colgroup">Can be installed</th>'
    booted = stale = ""
    if tests:
        arches += arches
        groups += f'<th colspan="{len(ARCHES)}" scope="colgroup">Built and booted</th>'
        night = datetime.fromisoformat(nightly["night"])
        booted = night.strftime(" Test images built and booted %-d %B %Y, %H:%M UTC.")
        if datetime.now(timezone.utc) - night > STALE:
            stale = nightly["night"]
    current = {} if stale else tests
    rows = []
    for name in sorted(status["profiles"].keys() | tests.keys()):
        results, images = status["profiles"].get(name, {}), tests.get(name, {})
        red = any(r.get("ok") is False for r in results.values()) or any(
            i["failed"] for i in sum(current.get(name, {}).values(), [])
        )
        label = f'<a href="#{escape(name)}">{escape(name)}</a>' if red else escape(name)
        cells = "".join(cell(results.get(arch)) for arch in ARCHES)
        if tests:
            cells += "".join(nightly_cell(images.get(arch), stale) for arch in ARCHES)
        rows.append(f'<tr><th scope="row">{label}</th>{cells}</tr>')
    run = "{}/{}/actions/runs/{}".format(
        *(os.environ.get(f"GITHUB_{v}", "") for v in ("SERVER_URL", "REPOSITORY", "RUN_ID"))
    )
    return TEMPLATE.format(
        updated=updated.strftime("%-d %B %Y, %H:%M UTC"),
        booted=booted,
        headline=headline(status, current),
        groups=groups,
        arches=arches,
        rows="\n".join(rows),
        details=details(status, current),
        run=escape(run),
    )


TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>pyfll profile status</title>
<style>
:root {{ color-scheme: light dark; --bg: #ffffff; --ink: #191919; --soft: #5f5f5f;
  --line: #dedede; --ok: #0aac23; --red: #dc3c3d; --ok-bg: #e9f7eb; --red-bg: #fbdcdc; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #191919; --ink: #efefef;
  --soft: #a8a8a8; --line: #3a3a3a; --ok-bg: #1b3020; --red-bg: #552325; }} }}
body {{ background: var(--bg); color: var(--ink); font: 16px/1.5 system-ui, sans-serif;
  max-width: 52rem; margin: 2rem auto; padding: 0 1rem; }}
h1 {{ margin-bottom: 0; }} h1 + p {{ margin-top: .25rem; color: var(--soft); }}
ul {{ padding: 0; list-style: none; display: flex; flex-wrap: wrap; gap: .5rem 2.5rem; }}
li b {{ font-size: 1.6rem; display: block; line-height: 1.2; }}
.wide {{ overflow-x: auto; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ text-align: left; padding: .35rem .75rem; border-bottom: 1px solid var(--line);
  white-space: nowrap; }}
th {{ font-weight: 600; }} tbody th {{ font-weight: 400; }}
td.ok {{ background: var(--ok-bg); }} td.ok b {{ color: var(--ok); }}
td.red {{ background: var(--red-bg); font-weight: 600; }}
td.red b {{ color: var(--red); }} td.none {{ color: var(--soft); }}
a {{ color: inherit; }}
pre {{ border: 1px solid var(--line); border-radius: 4px; padding: .75rem;
  white-space: pre-wrap; overflow-wrap: anywhere; font-size: .85rem; }}
footer {{ color: var(--soft); margin: 2rem 0; }}
</style>
<h1>pyfll profile status</h1>
<p>Packages checked {updated}.{booted}</p>
<ul>
{headline}
</ul>
<div class="wide"><table>
<thead>
<tr><th rowspan="2" scope="col">Profile</th>{groups}</tr>
<tr>{arches}</tr>
</thead>
<tbody>
{rows}
</tbody>
</table></div>
{details}
<footer>
<p>"Can be installed" asks whether apt finds every package of a profile in the Debian and
aptosid archives today. "Built and booted" is about nightly test images, which also use
the development packages of <a href="https://github.com/kel-mo/apt">kel-mo/apt</a>; not
every profile has one.</p>
<p><a href="{run}">Logs of this run</a>, <a href="status.json">status.json</a>,
<a href="https://github.com/fullstory/pyfll">pyfll</a></p>
</footer>
</html>
"""


def main(logs, previous, nightly, site):
    previous = load(previous)
    status = collect(logs, last_reds(previous))
    status["nightly"] = last_nightly(load(nightly), previous)
    os.makedirs(site, exist_ok=True)
    with open(os.path.join(site, "status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, indent=1, sort_keys=True)
    with open(os.path.join(site, "index.html"), "w", encoding="utf-8") as f:
        f.write(page(status))


if __name__ == "__main__":
    main(*sys.argv[1:5])
