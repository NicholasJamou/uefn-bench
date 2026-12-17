# uefn-bench

**Experimental v0.1.1.** Back up your project and use a disposable test session. The bench edits Verse and saves editor packages.
If upgrading, read the [recovery and upgrade notes](CHANGELOG.md) first.

**A shared test bench for UEFN.** Checking a change in UEFN usually means: push, wait a minute or two, look, repeat, one person
or agent at a time. uefn-bench queues everyone's checks, puts them in **one push**, runs each in a fresh round after calling your save reset,
and hands back pass or fail, the reason, the log and pictures.

It's made for people who build islands with several AI agents at once (Claude Code, Cursor or anything that speaks MCP), and works
just as well alone from the command line.

On the project it was built for, checks in the live game took half of the integrating agent's working time, about 3 minutes each.
Restarting a round takes about 6 seconds, where a typical push took 94.

## What you need

- Windows with UEFN, and UEFN's own MCP server switched on (Editor Preferences > Model Context Protocol). Made with UEFN 44.
- Python 3.11 or newer, and git. Nothing else is installed.
- A test session running (Launch Session), and a test or two written in Verse.

## Set it up

```
pip install git+https://github.com/NicholasJamou/uefn-bench
uefn-bench init "C:/path/to/Fortnite Projects/MyIsland" my-bench
uefn-bench doctor my-bench/bench.json
uefn-bench serve my-bench/bench.json
```

`init` reads your project, finds your Verse tests and writes `my-bench/bench.json`. It never writes in your project. `doctor` tells you
what still needs fixing, and changes nothing.

To give your agents the bench, add it as an MCP server. For Claude Code:

```
claude mcp add --transport http uefn-bench http://127.0.0.1:8010/mcp
```

**While the bench is running, nothing else should push, build or save in that UEFN project.**

## Write a test

A test is an ordinary Verse device that starts with a guard, so it stays off in your real game:

```verse
my_test_device := class(creative_device):
    @editable Enabled:logic = false
    OnBegin<override>()<suspends>:void =
        if (not Enabled?):
            return
        # ...do things, and print what happened...
        Print("MYTEST end")
```

While testing, the bench places the device and swaps the guard for its own. `examples/bench_example.verse` is a complete one.
To photograph a screen, call `BenchPicture(GetPlayspace(), "name")`: the game holds it for up to 15 seconds until the picture is taken.

If your game saves progress, fill in `BenchResetSave` in `bench_project.verse` so that each check starts as a new player. Without it,
one check's cash and items leak into the next.

## Ask for a check

```json
{"name": "shop refunds", "agent": "economy", "branch": "my-branch",
 "steps": [{"pick": 1}, {"wait": "MYTEST end", "timeout": 60}, {"never": "FAIL"}]}
```

| Step | Does |
|---|---|
| `{"pick": 1}` | starts your Verse test number 1 |
| `{"press": "E", "seconds": 0.15}` | presses a key in the game |
| `{"wait": "regex", "timeout": 60}` | waits for the next log line that matches |
| `{"expect": "regex"}`, `{"never": "regex"}` | a line must match, or none may |
| `{"number": "hp (\\d+)", "want": 103, "within": 0.03}` | checks a number in the log |
| `{"picture": "name"}` | takes the game view now |
| `{"pictures_until": "regex", "timeout": 300}` | takes one at every `BenchPicture`, until that line |
| `{"sleep": 2}` | waits |

Agents use four tools: `bench_status`, `submit_check`, `get_result` and `hold`. From a shell: `uefn-bench status`, `submit check.json`,
`result ID 50`, `hold "why"` and `release`.

**Passed** and **failed** are about your game. **Error** means the check couldn't run. A pass on a picture check only means the pictures
were taken in time: look at them.

## Test several agents' branches together

Keep your Verse in git and add this to `bench.json`:

```json
"repo": "..", "base": "main", "sync": [{"from": "verse", "to": ""}]
```

`sync` says which repo folder goes to which folder in Content. Then name a `branch` in a check, or a list to test together.

- The bench tests the commit you submitted. It changes no branch and no working folder.
- Each branch is built alone first. If it doesn't compile, its owner gets the errors and nobody else waits.
- Branches that fit together share a push. One that doesn't gets its own, and `apart` says why.
- If a check fails in a mix, it runs again with only its own branch, so the answer says whether the fault is its own or a clash. It
  names the branches in the mix, not which one is to blame.

Only Verse is applied. `left_out` lists anything else in the branch, such as art, that was **not** tested. The project's Verse must
match the base branch, or branch checks are refused.

## Keeping your project safe

- When the queue is empty, the bench takes its parts out, pushes the clean build and compares every project file with how it was.
- If it's stopped halfway, it cleans up the next time it starts.
- It refuses to run when the editor has a different project open.
- It waits while a person is using Fortnite, and never starts a session from nothing unless `allow_start_session` is true.
- It replaces a session after 8 hours, because a push into an expiring server can jam UEFN.
- It resets the player's save in the test session, over and over.

**Before uploading**, run `uefn-bench hold "uploading"`. Wait for `uefn-bench status` to show your active hold and
`"test_parts_in_project": false` together. Review any changes reported in `last_clean` before uploading. A hold survives a restart.
Run `uefn-bench release` after uploading. A hold cannot cancel an editor call already in progress.

### Recover an interrupted run

Stop the server, open the correct project in UEFN with MCP enabled and run this from the same working directory.

```
uefn-bench recover my-bench/bench.json
```

This removes recorded test devices and restores project files without pushing or running queued jobs. Each device has
a unique ownership tag. Cleanup also checks its object path when the editor confirmed placement. Inspect the Outliner for
any untagged device left by an interruption during creation. Never delete a device solely because its label matches.

If a file was edited or deleted outside the bench, cleanup preserves the change and keeps the recovery record.
Copy your edits outside Content, then restore the affected files from `originals/` in the state directory.
For a bench-created file with no original, move the edited copy out of Content. Run recovery again and reapply your edits
to the clean files. The default state directory is `%LOCALAPPDATA%/uefn-bench/<name>`. Keep it until recovery succeeds.
Use one state directory per island, including project copies. A second server for the same project or state directory
is blocked even if you change ports.

The bench listens only on your own PC, but any program on it can send checks.
A dropped input can briefly start the wrong device. The bench resets the save before retrying a selection.
Keep tests free of irreversible side effects. The generated reset template does nothing until you implement it.

## Settings in bench.json

| Setting | Meaning |
|---|---|
| `tests[].set` | values for the device's `@editable` properties; write `{"actor": "Name In Outliner"}` to point at an actor |
| `tests[].replace` | `[["regex", "text"], ...]` changes to the test's Verse while testing |
| `ready` | a log line your game prints when a round has started, if it needs longer than the player does |
| `hide_log` | regex for log lines to leave out of results |
| `max_session_hours`, `quiet_seconds`, `linger_seconds` | when to renew a session (8), how long a person must be idle (120), how long to wait before cleaning up (45) |
| `uefn_mcp`, `state_dir` | UEFN's MCP address, and where results are kept |

Set `UEFN_BENCH_PORT` to use a port other than 8010.

## What has and hasn't been tried

An earlier build was used in the live editor on one island: up to three checks and two branches on a push, pictures, the upload
hold, clean-up and session renewal. Not yet tried live: another island, Verse at the top of Content or more than one folder deep,
branches that git can't merge, the example test and the template `init` writes. The last live run was also just before the code was
packaged for release. Version 0.1.1 has simulator coverage. Live Windows validation is pending. To run the suite from a checkout,
use `python -m pip install ".[test]"` then `python -m pytest`. **Keep a backup of your project, and please report what breaks.**

Known limits: one project, one Verse folder and one player per bench. A branch can't bring new devices or art. Tests mustn't make the
player jump or crouch, because the bench uses those to signal the game.

## Licence

MIT. Not made by, or connected with, Epic Games. Fortnite, UEFN and Verse belong to Epic Games.
