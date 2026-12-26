# pyfll-status

Can apt install every package of every [pyfll](https://github.com/fullstory/pyfll)
profile today? <https://kel-mo.github.io/pyfll-status/> answers that once a day,
for amd64 and arm64, from the Debian and aptosid archives.

It runs `fll --audit --profiles all` in one minimal chroot per architecture.
Nothing is installed or built, so green does not promise that an image builds
or boots.

- `.github/workflows/status.yml` runs the audits and publishes the page.
- `fll.conf` is the chroot.
- `page.py` turns the logs into `index.html` and `status.json`. The last
  `status.json` is where it finds how long something has been red.

To try the page on your own log, name it after its architecture:

    mkdir logs && cp audit.log logs/amd64.log
    ./page.py logs none site

This is a trial. If it proves useful, it moves to fullstory.
