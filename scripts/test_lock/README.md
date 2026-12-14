# One test lock for every project on this machine

Owner: invincible-agent/lane/01. The source is `scripts/test_lock/` in invincible-agent. The
installed copy, the one everybody runs, is `~/.test-lock/lock.py`; its state is `~/.test-lock/state`
(or the directory in the environment variable `TEST_LOCK_DIR`). Nothing about it depends on a
repo checkout.

Install or update it with `python -I scripts/test_lock/install.py` (on Linux, `python3 -I ...`). It refuses while the lock
is held or anyone is in line, and prints a 12-hex hash of the installed `lock.py`.

Every lane of every project uses `lock.py` for every test run: pytest, vitest and dag-tools suites, single files
included. It waits in line, takes the lock, runs your command, stops it at 3 times your estimate,
and releases.

## Run

Any Python 3.10 or newer, on Windows or Linux with the same commands, flags, exit codes and log. Run it from your own worktree, and start it in the background: it can wait.

```bash
K=~/.test-lock/lock.py

# pytest
.venv/Scripts/python.exe -I $K run --lane invincible-agent/lane/74 --what "retry seal, first run" \
  --expect 3m -- .venv/Scripts/python.exe -m pytest -q tests/x.py > run.log 2>&1

# vitest
python -I $K run --lane cortex-ui/lane/cortex-60 --what "vitest: src/x" --expect 4m -- npx vitest run src/x > run.log 2>&1

# several steps: put them in a file
python -I $K run --lane dag-tools/fix/x --what "dag-tools suite" --expect 6m -- sh batch.sh > run.log 2>&1
```

- `--lane` is `<repo>/<branch>`.
- `--expect` is your honest estimate (`90s`, `4m`). The whole process tree is stopped at 3 times it.
- `--what` is one short line. One that reads like a log event (a lane name beside a verb) is refused.
- `--max-wait` is how long to stay in line (240 minutes unless you say).
- The command's output and its exit code come through unchanged.

| exit code | means |
| --- | --- |
| your command's own | it ran to its end |
| 75 | it did not run: withdrawn, or `--max-wait` passed (stderr says who holds the lock: report it, never remove it) |
| 124 | stopped at 3 times the estimate |
| 2 | bad arguments |
| 70 | it ran, but the lock could not be let go: report it to invincible-agent/lane/01; do not delete it |

`75` is not a pass and not a fail. A run report quotes the release line.

## Look, or leave the line

```bash
python -I $K status              # who holds it, who is in line
python -I $K withdraw TICKET     # yours only
```

To stop waiting, end your `lock.py` or withdraw its ticket. A process that is gone leaves the line
by itself. A holder that is gone has its run ended and its lock taken over, and the log says so.

## The log, one format

```
<UTC> <lane> waits     <ticket> expect=180s stop=540s ahead=1 what="..."
<UTC> <lane> take      <ticket> expect=180s stop=540s waited=358s pid=P exe=python.exe ppid=Q what="..."
<UTC> <lane> release   <ticket> rc=0 ran=150s pid=P exe=python.exe ppid=Q what="..."
<UTC> <lane> release   <ticket> rc=gone pid=P exe=python.exe ppid=Q holder_pid=D why="..."
<UTC> <lane> withdraws <ticket> why="..."
<UTC> <lane> vanished  <ticket> holder_pid=D seen_by=P what="..."
```

`pid exe ppid` name the process that took or removed the lock. A `vanished` line is the alarm: the
lock directory went while its holder still ran, and nothing in this tool removed it. Report it.

## How it excludes

The exclusion is a kernel lock held for the life of the run: `msvcrt.locking` on `pytest.lock.kernel` on
Windows, `flock` on `~/.test-lock/linux.lock` on Linux. It goes when the process goes, however it
ends. A second thing must also fail before anyone else runs: the owner record must not name a live
process. The `pytest.lock` mark alone was removed under live holders four times, so it excludes nothing by
itself now; its removal under a live holder is logged as `vanished`, once.

On Linux the state file `~/.test-lock/linux.lock` is shared with the bare `flock -w 14400 -E 75`
rule, so the two exclude each other. A bare `flock` is not in the line and may be served out of turn.
Nobody may delete that file.

While a holder runs on Windows, `pytest.lock\held` is open without delete sharing, so `rmdir` and `rm -rf` of
`pytest.lock` fail. Never use `mkdir pytest.lock; ...; rmdir pytest.lock` by hand: use `lock.py`.

Nothing has to read the log to wake: the tool waits on processes and on the directory. Do not add
lines to it by hand, and never remove `pytest.lock` yourself.

## Cutover

1. If you are in line under an older form, finish that run. `lock.py` can't see your place: it takes
   the lock when it is free, so an older waiter may be passed.
2. From your next run on, use `lock.py`. Then no lane keeps its own waiter.
3. Until every lane has moved, an older waiter reads both release forms: lane first, and lane 01's
   verb first. A `release` line of `lock.py` matches `<lane> release`.

Exclusion holds only between users of the SAME base directory. An old holder on its own base and this
tool do not exclude each other. So the cutover is one step: `install.py --retire <old lock.py>`. It
reads the old base (`IA_LOCK_DIR`, else `DEFAULT_DIR` in that file), holds the old `pytest.lock` as a
guard, refuses while the old lock is held or anyone live is in line there or at the new base,
installs, and swaps the old file for `forwarder.py` (the old file is kept as `.pre-forwarder`).
The guard is LEFT IN PLACE: an old-form run already started but not yet in line waits on it and
stops at the wait limit (exit 75) instead of running on the old base, which the new lock never
uses. A missing old base is made so the guard is always taken. A refused retire removes the guard
it took. Running `--retire` again on a file that is already the forwarder installs `lock.py` only.

## Limits

- It is first come, first served. It has no priorities.
- Anything your command starts ends with the run. Don't start a service from it that must stay up.

## Changing it

Only lane 01 changes these files (in `scripts/test_lock/`, then `install.py`). Run `test_lock.py` and
`mutants.py` under the real lock first. The Windows side is tested on the laptop; the Linux side only in CI
(the `test lock` workflow, `.github/workflows/test-lock.yml`), so a change to it is not known good until that is green. `forwarder.py` is what an old `sessions/lock/lock.py` becomes:
it passes its arguments and exit code to the installed copy.
