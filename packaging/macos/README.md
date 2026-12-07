# Varimo.app

Menu-bar wrapper around `variant-launch`. The launcher stays the source of truth;
this only owns the process lifetime so nothing is orphaned on quit.

- `build.sh` compiles and ad-hoc signs `Varimo.app` beside this file.
- The app expects the repo to stay put: it resolves the repo from its own path and
  runs `.venv/bin/python`. Moving the `.app` alone will not work yet.
- Quit sends SIGTERM to the launcher, which shuts the API and web server down as a
  process group. The port guard stops a second copy fighting for port 8000.
- Ad-hoc signing runs locally without a Gatekeeper prompt. Public distribution
  needs a Developer ID identity and notarisation; `codesign --force --sign -` is a
  placeholder for that step.
