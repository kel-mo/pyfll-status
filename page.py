#!/usr/bin/python3
"""page.py LOGS PREVIOUS NIGHTLY INSTALLER SITE: turn pyfll's audit logs into a status page.

LOGS holds one <arch>.log per architecture, PREVIOUS is the status.json of
the last page, NIGHTLY the results of the nightly test images, INSTALLER what
GitHub says about the installer image (all three may be missing), SITE is where
index.html and status.json go.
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
# the ways take turns, so each keeps its last result for this long
WAY_STALE = timedelta(days=14)
WAYS = {
    "Booting": {
        "usb": "USB stick",
        "persist": "USB stick, persist",
        "persist-encrypted": "USB stick, persist on LUKS",
        "http": "HTTP boot",
        "fromiso": "fromiso",
        "toram": "toram",
        "bios": "BIOS",
    },
    "Installing": {
        "ext4": "ext4",
        "btrfs": "btrfs",
        "encrypted": "LUKS",
        "tpm2": "LUKS, TPM2 and PIN",
        "download": "Downloaded desktop",
    },
}

LINE = re.compile(r"^(\S+ \S+),\d+ (\w+)\s+- (.*)$")
START = re.compile(r"^(\S+) - auditing package selection\.\.\.$")
VERDICT = re.compile(r"^  (ok  |FAIL) (\S+): (.*)$")
MARKS = {"ok": "<b>✓</b> ", "some": "<b>!</b> ", "red": "<b>✗</b> ", "none": ""}
# pyfll's count of what it left out, the only difference between variants
COUNT = re.compile(r"\n\(\d+ downstream .*\)$")
# smaller variants share the row of the profile they are named after
VARIANT = re.compile(r"-(lite|stripped)$")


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


def last_ways(nightly, previous):
    """Return {way: {arch: {night, since if red}}}, the new results over the old."""
    ways = {}
    try:
        for way, results in previous["ways"].items():
            for arch, old in results.items():
                stamps = {
                    k: datetime.fromisoformat(v).astimezone(timezone.utc).isoformat()
                    for k, v in old.items()
                }
                ways.setdefault(way, {})[arch] = {"night": stamps["night"]} | stamps
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        ways = {}
    try:
        night = datetime.fromisoformat(nightly["night"]).astimezone(timezone.utc).isoformat()
        for w in nightly["ways"]:
            result = {"night": night}
            if w["failed"]:
                old = ways.get(str(w["way"]), {}).get(str(w["arch"]), {})
                result["since"] = old.get("since", night)
            ways.setdefault(str(w["way"]), {})[str(w["arch"])] = result
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        pass
    return ways


def last_installer(installer, previous):
    """Return {url, published, run, failed}, else that of the last page, or None.

    A failed run can leave nothing to download: published is None then.
    """
    for data in (installer, previous.get("installer") if isinstance(previous, dict) else None):
        try:
            published = None
            if data["published"] or not data["failed"]:
                published = datetime.fromisoformat(data["published"])
                published = published.astimezone(timezone.utc).isoformat()
            return {
                "url": str(data["url"]),
                "published": published,
                "run": str(data["run"]),
                "failed": bool(data["failed"]),
            }
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            pass
    return None


def judge_installer(installer):
    """Return (the headline's item, the block under "What is wrong")."""
    if not installer:
        return "", ""
    old, when, download = False, "none", "there is no download"
    if installer["published"]:
        published = datetime.fromisoformat(installer["published"])
        old = datetime.now(timezone.utc) - published > STALE
        when = day(installer["published"])
        download = f"the download is from {published:%-d %B %Y, %H:%M} UTC"
    state, mark = ("red", "✗") if old or installer["failed"] else ("ok", "✓")
    item = (
        f'\n<li><b><span class="{state}">{mark}</span> {when}</b> '
        f'<a href="{escape(installer["url"])}">installer image</a></li>'
    )
    if state == "ok":
        return item, ""
    why = "run</a> failed" if installer["failed"] else "known run</a> was too long ago"
    return item, (
        f'<h3>installer image</h3><p><a href="{escape(installer["run"])}">The last {why}, '
        f"{download}.</p>"
    )


def way_rows(ways):
    """The second table's rows; the first group's heading is the table's own."""
    out = []
    for group, labels in WAYS.items():
        if out:
            out.append(f'<tr><th scope="rowgroup" colspan="{len(ARCHES) + 1}">{group}</th></tr>')
        for way, label in labels.items():
            cells = ""
            for arch in ARCHES:
                result = ways.get(way, {}).get(arch)
                state, text = "none", "–"
                if result:
                    night = datetime.fromisoformat(result["night"])
                    if datetime.now(timezone.utc) - night > WAY_STALE:
                        text = day(result["night"])
                    elif "since" in result:
                        state, text = "red", day(result["since"])
                    else:
                        state, text = "ok", ""
                cells += f'<td class="{state}">{MARKS[state]}{text}</td>'
            out.append(f'<tr><th scope="row">{label}</th>{cells}</tr>')
    return "\n".join(out)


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


def families(status, tests):
    """Return {row: [profile, ...]}, the variant the test images use first."""
    out = {}
    for name in sorted(status["profiles"].keys() | tests.keys()):
        out.setdefault(VARIANT.sub("", name), []).append(name)
    for names in out.values():
        names.sort(key=lambda name: not name.endswith("-lite"))
    return out


def judge(names, arch, status, tests):
    """Return (ok, some, red or none, text) for a row on one architecture."""
    audits = {name: status["profiles"].get(name, {}).get(arch, {}) for name in names}
    missing = {name: a["since"] for name, a in audits.items() if a.get("ok") is False}
    images = [i for name in names for i in tests.get(name, {}).get(arch, [])]
    broken = [i["since"] for i in images if i["failed"]]
    if broken:
        return "red", day(min(broken))
    if not any("ok" in a for a in audits.values()):
        return "none", "not checked"
    if names[0] in missing and not images:
        return "red", day(missing[names[0]])
    if missing:
        return "some", day(min(missing.values()))
    return "ok", "boots" if images else "buildable"


def details(status, tests, rows, installer):
    """One block per row that is not all green, equal reasons joined."""
    out = [installer] if installer else []
    for arch, info in status["arches"].items():
        if info["failure"]:
            out.append(
                f"<h3>{arch}: not checked</h3>"
                f"<pre>{escape(chr(10).join(info['failure']))}</pre>"
            )
    for row, names in rows.items():
        reasons = {}
        for arch in ARCHES:
            for name in names:
                result = status["profiles"].get(name, {}).get(arch, {})
                if result.get("ok") is False:
                    why = COUNT.sub("", "\n".join(result["why"])) or result["text"]
                    where = reasons.setdefault(("can't be built", why), {})
                    where.setdefault(name, []).append(arch)
            failed = [
                f"{i['image']}: {why}"
                for name in names
                for i in tests.get(name, {}).get(arch, [])
                for why in i["failed"]
            ]
            if failed:
                where = reasons.setdefault(("failed", "\n".join(failed)), {})
                where.setdefault("test image", []).append(arch)
        if reasons:
            out.append(f'<h3 id="{escape(row)}">{escape(row)}</h3>')
        for (what, why), where in reasons.items():
            same = {}
            for name, arches in where.items():
                same.setdefault(" and ".join(arches), []).append(name)
            lines = [f"{', '.join(who)} {what} on {on}" for on, who in same.items()]
            out.append(f"<p>{escape('; '.join(lines))}</p><pre>{escape(why)}</pre>")
    return "<h2>What is wrong</h2>\n" + "\n".join(out) if out else ""


def page(status):
    updated = datetime.fromisoformat(status["updated"])
    tests = by_profile(status["nightly"])
    booted = ""
    if tests:
        night = datetime.fromisoformat(status["nightly"]["night"])
        booted = night.strftime(" Test images built and booted %-d %B %Y, %H:%M UTC.")
        if datetime.now(timezone.utc) - night > STALE:
            tests = {}
            booted = night.strftime(" The last test images, from %-d %B %Y, are too old to count.")
    variants = families(status, tests)
    good = dict.fromkeys(ARCHES, 0)
    rows = []
    for row, names in variants.items():
        results = [judge(names, arch, status, tests) for arch in ARCHES]
        cells = ""
        for arch, (state, text) in zip(ARCHES, results):
            good[arch] += state == "ok"
            cells += f'<td class="{state}">{MARKS[state]}{text}</td>'
        label = escape(row)
        if any(state in ("red", "some") for state, _ in results):
            label = f'<a href="#{label}">{label}</a>'
        others = ", ".join(name.removeprefix(row) for name in sorted(names) if name != row)
        if others and row in names:
            label += f" <small>{escape(others)}</small>"
        rows.append(f'<tr><th scope="row">{label}</th>{cells}</tr>')
    run = "{}/{}/actions/runs/{}".format(
        *(os.environ.get(f"GITHUB_{v}", "") for v in ("SERVER_URL", "REPOSITORY", "RUN_ID"))
    )
    item, wrong = judge_installer(status["installer"])
    arches = "".join(f'<th scope="col">{arch}</th>' for arch in ARCHES)
    return TEMPLATE.format(
        updated=updated.strftime("%-d %B %Y, %H:%M UTC"),
        booted=booted,
        headline="\n".join(
            f"<li><b>{n} of {len(rows)}</b> fine on {arch}</li>" for arch, n in good.items()
        )
        + item,
        arches=arches,
        rows="\n".join(rows),
        ways=WAYS_TABLE.format(arches=arches, rows=way_rows(status["ways"]))
        if status["ways"]
        else "",
        details=details(status, tests, variants, wrong),
        run=escape(run),
    )


WAYS_TABLE = """<h2>Boots and installs tested</h2>
<div class="wide"><table class="ways">
<thead>
<tr><th scope="col">Booting</th>{arches}</tr>
</thead>
<tbody>
{rows}
</tbody>
</table></div>"""

TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>pyfll profile status</title>
<style>
:root {{ color-scheme: light dark; --bg: #ffffff; --ink: #191919; --soft: #5f5f5f;
  --line: #dedede; --ok: #0aac23; --red: #dc3c3d; --some: #b26a00;
  --ok-bg: #e9f7eb; --red-bg: #fbdcdc; --some-bg: #fff0d6; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #191919; --ink: #efefef;
  --soft: #a8a8a8; --line: #3a3a3a; --ok-bg: #1b3020; --red-bg: #552325;
  --some: #ffb74d; --some-bg: #44320f; }} }}
body {{ background: var(--bg); color: var(--ink); font: 16px/1.5 system-ui, sans-serif;
  max-width: 52rem; margin: 2rem auto; padding: 0 1rem; }}
h1 {{ margin-bottom: 0; }} h1 + p {{ margin-top: .25rem; color: var(--soft); }}
ul {{ padding: 0; list-style: none; display: flex; flex-wrap: wrap; gap: .5rem 2.5rem; }}
li b {{ font-size: 1.6rem; display: block; line-height: 1.2; }}
li .ok {{ color: var(--ok); }} li .red {{ color: var(--red); }}
.wide {{ overflow-x: auto; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ text-align: left; padding: .35rem .75rem; border-bottom: 1px solid var(--line);
  white-space: nowrap; }}
th {{ font-weight: 600; }} tbody th[scope=row] {{ font-weight: 400; }}
.ways th[scope=row] {{ white-space: normal; }}
td.ok {{ background: var(--ok-bg); }} td.ok b {{ color: var(--ok); }}
td.red {{ background: var(--red-bg); font-weight: 600; }}
td.red b {{ color: var(--red); }} td.none, small {{ color: var(--soft); }}
td.some {{ background: var(--some-bg); font-weight: 600; }} td.some b {{ color: var(--some); }}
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
<tr><th scope="col">Profile</th>{arches}</tr>
</thead>
<tbody>
{rows}
</tbody>
</table></div>
{ways}
{details}
<footer>
<p><b>✓ boots</b>: the nightly test image boots, and every variant can be built from
today's Debian and aptosid archives. <b>✓ buildable</b>: every variant can be built, there
is no test image. <b>!</b>: the test image or -lite is fine, but not every variant can be
built since that day. <b>✗</b>: broken since that day.</p>
<p>Boots and installs take turns. <b>✓</b>: passed last time; an install counts once the
new system has booted. A date alone: not tested since. <b>–</b>: not tested. More about
<a href="https://github.com/fullstory/fll-live-boot#boot-parameters-cheatcodes">toram and
persist</a> and <a href="https://github.com/fullstory/grub2-fll-fromiso">fromiso</a>.</p>
<p>Installer image: the day the newest one was published, nobody has booted it before
you. <b>✗</b>: the last run failed or was too long ago.</p>
<p>Test images also use the development packages of
<a href="https://github.com/kel-mo/apt">kel-mo/apt</a>.</p>
<p><a href="{run}">Logs of this run</a>, <a href="status.json">status.json</a>,
<a href="https://github.com/fullstory/pyfll">pyfll</a></p>
</footer>
</html>
"""


def main(logs, previous, nightly, installer, site):
    previous = load(previous)
    status = collect(logs, last_reds(previous))
    nightly = load(nightly)
    status["nightly"] = last_nightly(nightly, previous)
    status["ways"] = last_ways(nightly, previous)
    status["installer"] = last_installer(load(installer), previous)
    os.makedirs(site, exist_ok=True)
    with open(os.path.join(site, "status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, indent=1, sort_keys=True)
    with open(os.path.join(site, "index.html"), "w", encoding="utf-8") as f:
        f.write(page(status))


if __name__ == "__main__":
    main(*sys.argv[1:6])
