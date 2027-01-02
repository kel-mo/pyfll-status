# pyfll-status

<https://kel-mo.github.io/pyfll-status/> answers two questions about every
[pyfll](https://github.com/fullstory/pyfll) profile, for amd64 and arm64:

- **Can it be built?** `fll --audit --profiles all` asks apt, in one minimal
  chroot per architecture, whether every package is in the Debian and aptosid
  archives today. Nothing is installed or built.
- **Was it built, and did it boot?** Nightly test images answer that for the
  profiles that have one. They are built elsewhere and also use the development
  packages of [kel-mo/apt](https://github.com/kel-mo/apt).

A second table shows how the test images were booted and installed. Not every
way runs every night, so each keeps its last result, for two weeks.

At the top is also the day the newest
[installer image](https://github.com/kel-mo/minimal-installer-nightly) was
published. It is red when the last run failed or was too long ago.

The `-lite` and `-stripped` variants share the row of their profile. The row is
red when the variant in the test images is broken, or `-lite` where there is no
image, and amber when that is fine but not every variant can be built.

- `.github/workflows/status.yml` runs the audits and publishes the page.
- `fll.conf` is the chroot.
- `page.py` turns the logs into `index.html` and `status.json`. The last
  `status.json` is where it finds how long something has been red.

The test images' results come in as the workflow's `nightly` input:

    {"night": "2026-12-26T18:59:16+00:00",
     "images": [{"image": "kodi", "arch": "amd64",
                 "profiles": ["kde-lite", "kodi-flatpak"],
                 "failed": ["toram boot failed"]}],
     "ways": [{"way": "toram", "arch": "amd64", "failed": true}]}

`WAYS` in `page.py` names the ways the page shows.

A run without them, such as the daily one, keeps the last ones with their date.

To try the page on your own log, name it after its architecture:

    mkdir logs && cp audit.log logs/amd64.log
    ./page.py logs none none none site

This is a trial. If it proves useful, it moves to fullstory.
