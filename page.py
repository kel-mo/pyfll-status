#!/usr/bin/python3
"""page.py LOGS PREVIOUS SITE: turn pyfll's audit logs into a status page.

LOGS holds one <arch>.log per architecture, PREVIOUS is the status.json of
the last page (it may be missing), SITE is where index.html and status.json go.
"""

import json
import os
import re
import sys
from datetime import datetime, timezone
from html import escape

ARCHES = ["amd64", "arm64"]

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


def last_reds(path):
    """Return {(profile, arch): since} of the last page, as far as it reads."""
    reds = {}
    try:
        with open(path, encoding="utf-8") as f:
            for name, results in json.load(f)["profiles"].items():
                for arch, result in results.items():
                    if "since" in result:
                        datetime.fromisoformat(result["since"])
                        reds[name, arch] = result["since"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return reds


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


def details(status):
    """One block per profile that is red somewhere, equal reasons joined."""
    out = []
    for arch, info in status["arches"].items():
        if info["failure"]:
            out.append(
                f"<h3>{arch}: not checked</h3>"
                f"<pre>{escape(chr(10).join(info['failure']))}</pre>"
            )
    for name, results in sorted(status["profiles"].items()):
        reasons = {}
        for arch in ARCHES:
            result = results.get(arch, {})
            if result.get("ok") is False:
                why = "\n".join(result["why"]) or result["text"]
                reasons.setdefault(why, []).append(arch)
        if reasons:
            out.append(f'<h3 id="{escape(name)}">{escape(name)}</h3>')
        for why, where in reasons.items():
            out.append(f"<p>{' and '.join(where)}</p><pre>{escape(why)}</pre>")
    return "<h2>What is wrong</h2>\n" + "\n".join(out) if out else ""


def headline(status):
    """How many profiles are fine, for each architecture."""
    out = []
    for arch in ARCHES:
        results = [p.get(arch, {}).get("ok") for p in status["profiles"].values()]
        results = [ok for ok in results if ok is not None]
        good = f"{sum(results)} of {len(results)}" if results else "not checked"
        out.append(f"<li><b>{good}</b> {arch}</li>")
    return "\n".join(out)


def page(status):
    updated = datetime.fromisoformat(status["updated"])
    arches = "".join(f'<th scope="col">{arch}</th>' for arch in ARCHES)
    rows = []
    for name, results in sorted(status["profiles"].items()):
        red = any(r.get("ok") is False for r in results.values())
        label = f'<a href="#{escape(name)}">{escape(name)}</a>' if red else escape(name)
        cells = "".join(cell(results.get(arch)) for arch in ARCHES)
        rows.append(f'<tr><th scope="row">{label}</th>{cells}</tr>')
    run = "{}/{}/actions/runs/{}".format(
        *(os.environ.get(f"GITHUB_{v}", "") for v in ("SERVER_URL", "REPOSITORY", "RUN_ID"))
    )
    return TEMPLATE.format(
        updated=updated.strftime("%-d %B %Y, %H:%M UTC"),
        headline=headline(status),
        arches=arches,
        rows="\n".join(rows),
        details=details(status),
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
  max-width: 44rem; margin: 2rem auto; padding: 0 1rem; }}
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
<p>Can apt install every package of every profile today, from the Debian and aptosid
archives? Checked {updated}.</p>
<ul>
{headline}
</ul>
<div class="wide"><table>
<thead><tr><th scope="col">Profile</th>{arches}</tr></thead>
<tbody>
{rows}
</tbody>
</table></div>
{details}
<footer>
<p>Green means apt can install the packages, not that the image builds or boots.</p>
<p><a href="{run}">Logs of this run</a>, <a href="status.json">status.json</a>,
<a href="https://github.com/fullstory/pyfll">pyfll</a></p>
</footer>
</html>
"""


def main(logs, previous, site):
    status = collect(logs, last_reds(previous))
    os.makedirs(site, exist_ok=True)
    with open(os.path.join(site, "status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, indent=1, sort_keys=True)
    with open(os.path.join(site, "index.html"), "w", encoding="utf-8") as f:
        f.write(page(status))


if __name__ == "__main__":
    main(*sys.argv[1:4])
