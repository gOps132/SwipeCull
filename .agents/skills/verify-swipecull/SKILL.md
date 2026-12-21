# verify-swipecull

Project-local verification for SwipeCull. It starts the Django app on a free local port with a throwaway SQLite database, drives the main user journeys in a real Chromium through Playwright, takes screenshots of each step, checks the database after each decision, and cleans up after itself.

Run it before claiming any change to swipe, review, undo, or finalize works.

## Quick start

```bash
.claude/skills/verify-swipecull/scripts/verify.sh --feature all
```

Run from the repo root. The `.claude/skills/...` path is a symlink to `.agents/skills/verify-swipecull/`; both paths run the same scripts. Exit code 0 means every check passed. Any other exit code means a check failed, and the evidence directory holds the screenshots and logs to read.

Other forms:

```bash
.claude/skills/verify-swipecull/scripts/verify.sh --feature review-undo
.claude/skills/verify-swipecull/scripts/verify.sh --feature all --port 8765
.claude/skills/verify-swipecull/scripts/mutate.sh --list
.claude/skills/verify-swipecull/scripts/mutate.sh undo-keeps-row --port 8765
```

### Result lines

`verify.sh` ends every run with exactly one line that tools can match on:

- `verify-result: pass feature=<f>`: the driver ran and every check passed.
- `verify-result: fail feature=<f> drive-rc=<n>`: the driver ran and a check failed. The `[FAIL] <f>: <step> -- ...` lines name the step.
- `verify-result: error feature=<f> stage=<s> rc=<n>`: something stopped the run before the checks finished. `<s>` is one of `venv`, `port`, `migrate`, `seed-user`, `runserver`, `doctor`, `drive`. A non-zero `rc` with this line is not a check result.

Before the driver starts, `verify.sh` prints `verify-run: feature=<f> run=<id> port=<n>`.

## Launch

`verify.sh` does the following, in order:

1. Creates an evidence directory at `.verify-evidence/<run-id>/` in the repo. It is gitignored and kept after the run.
2. Creates a scratch directory under `$TMPDIR` named `verify-swipecull.XXXXXX` and writes a marker file into it. Cleanup only ever removes directories that carry this marker.
3. Picks a free port, or uses `--port N`. If the requested port is busy, the run fails before it starts anything.
4. Sets the environment: `DATABASE_URL=sqlite:///<scratch>/db.sqlite3`, a random `SECRET_KEY`, `DEBUG=True`, `ALLOWED_HOSTS=127.0.0.1,localhost`, and **empty** `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`. No `.env` file is read, and no Google credentials are needed or used.
5. Runs `manage.py migrate`, creates a throwaway user (`verify-user`, random password) in the scratch database, and starts `manage.py runserver --noreload 127.0.0.1:<port>` in the background. Its PID and port go to `<scratch>/server.pid`.
6. Waits for `GET /login/` to return 200, then runs the doctor and the driver.

The Python interpreter is `$REPO/.venv/bin/python` unless `VERIFY_PYTHON` is set. Create the venv with Python 3.12 or newer, then `pip install -r requirements.txt playwright` into it. Run `python -m playwright install chromium` once to download the browser.

## Doctor

`scripts/doctor.sh [--scratch DIR --port N]` checks the environment and prints PASS or FAIL per line. It exits 1 if any check fails. It runs automatically inside `verify.sh`, and you can run it alone to diagnose a broken setup.

Checks: git work tree and branch, venv present, Python 3.12+, Django and the app's imports, Playwright import, `cdn.tailwindcss.com` answering within 15 seconds, Chromium launches, scratch directory is owned by the skill, scratch database exists, the verify user exists, the server PID is alive and is a `runserver` on the expected port, the port's listener is that PID, and `/login/` returns 200.

## Drive

`scripts/drive.py` is a Playwright sync driver. It runs one or more feature journeys and writes `results.json` to the evidence directory.

- **Network boundary.** Requests to `localhost` pass through. `cdn.tailwindcss.com` passes through so the layout renders. The fetch is bounded to 15 seconds; if the CDN does not answer, the request is aborted and the failure is recorded. Photo and font hosts are answered locally with stubs: `fonts.googleapis.com` gets empty CSS, and picsum.photos, images.unsplash.com, www.gstatic.com, and cdn.21st.dev get a generated solid PNG. Any request to a Google-owned host (`google.com`, `googleapis.com`, `gstatic.com`, `googleusercontent.com`) is aborted and recorded as a Google attempt. A Google attempt fails the run. Every other external host is aborted and recorded as blocked.
- **Demo source only.** Sessions are created with the demo source, which never calls Google Drive. The OAuth and Drive code paths are not exercised by this skill.
- **Steps.** Each step is recorded as PASS or FAIL with a screenshot. A failing step saves `FAIL-<n>.png` and stops that feature.
- **Database checks.** After decisions, the driver opens the SQLite file read-only and checks the `swipe_decision`, `media_file`, and `cull_session` rows.
- **Errors.** Uncaught page errors and local 5xx responses fail a feature's final step.

Keyboard and button decisions are awaited on the `POST .../decide/` response, and the driver waits for the next photo name before the next decision. The app ignores keys while a card animates, so pressing two keys back to back would drop one.

## Evidence

Each run writes to `.verify-evidence/<run-id>/`:

- `doctor.txt`: doctor output.
- `drive.log`: driver output.
- `results.json`: every step with its status and detail.
- `<feature>/*.png`: one screenshot per step, plus `FAIL-*.png` on failure.

Mutation runs write to `.verify-evidence/mutations/`: `<name>.diff` (the applied change), `<name>.log` (the verify output for that run), and `<name>.verdict` (the PROVEN, NOT-CAUGHT, or ERROR line that `mutate.sh` decided from the log).

Evidence survives cleanup. Delete old run directories by hand when you no longer need them.

## Cleanup

`scripts/cleanup.sh <scratch-dir> [pid-file]` runs from the `verify.sh` EXIT trap. It:

- Reads `pid port` from the pid file and sends TERM to that PID only when its command line matches `manage.py runserver*127.0.0.1:<port>`. It sends KILL after 5 seconds if the process is still alive.
- Removes the scratch directory only if it matches `$TMPDIR/verify-swipecull.*` and holds the marker file. Otherwise it refuses and prints why.

The skill never kills processes it did not start, and it never removes directories it did not create.

## Helpers

- `scripts/lib.sh` is sourced by the other scripts. It resolves `SCRIPTS_DIR`, `SKILL_DIR`, and `REPO_ROOT` with `cd ... && pwd -P`, so the scripts work from the real path or through the `.claude/skills` symlink. It also provides `port_in_use`, `free_port`, `is_owned_scratch`, and `die`.
- `scripts/mutate.sh <name> [--port N]` proves a check can fail. It applies one small, known-bad edit to `apps/home/views.py`, runs `verify.sh` on the matching feature, and restores the file with `git checkout -- <file>`. It refuses to run if the file has uncommitted changes, or if the target text does not occur exactly once. It restores the file on every exit path. Run `mutate.sh --list` for the names and the step each one must break.

A mutation is **proven** only when the log shows all of these:

1. `verify-result: fail feature=<f>`, and `feature: <f>` (the driver ran that feature).
2. A `[FAIL] <f>: <expected step> -- ...` line, where `<expected step>` is the step named in the mutation table.
3. No infrastructure failure: no `verify-result: error`, no `[FAIL] sign in`, no `[FAIL] cdn.tailwindcss.com`, no `[FAIL] no request reached a Google-owned host`, no `unexpected error`, and no `doctor failed`.

Exit codes: `0` proven. `1` the run passed, so the check did not fail. `2` harness ERROR: the mutation is not proven, and the message says why (for example, `verify stopped before the checks ran: verify-result: error ... stage=port`). A non-zero verify exit by itself never counts as a proof.

Mutations currently defined:

| name | must fail this step | feature |
| --- | --- | --- |
| `swipe-inverts-decision` | Keep button records IMG_0001 as kept and moves to IMG_0002 | swipe-keep-discard |
| `undo-keeps-row` | Undo button restores IMG_0002 and deletes its decision | review-undo |
| `finalize-keeps-files` | confirm deletes the 2 discarded files and the toast says so | delete-commit |

## Features

- [swipe-keep-discard](features/swipe-keep-discard.md)
- [review-undo](features/review-undo.md)
- [delete-commit](features/delete-commit.md)

Index: [features/README.md](features/README.md).

## Known limits

- Photos are generated solid PNGs, not real images. Layout and counters are checked, not picture content.
- Tailwind is loaded from its CDN, so the page needs network access to `cdn.tailwindcss.com`. The doctor fails fast if it does not answer within 15 seconds. The run does not fall back to an unstyled page, because the screenshots would be misleading.
- Only SQLite is exercised. The Postgres path in `dj_database_url` is not covered.
- Google Drive connection, OAuth, and the real Drive sync in finalize are not covered. Finalize is checked on the demo path, where it removes local rows only.

## Maintaining this skill

If the UI or routes change, the selectors and journeys here may go stale. Run `/maintain-verification-skill` to update them, or edit the feature files and `drive.py` directly and run `verify.sh --feature all` again.
