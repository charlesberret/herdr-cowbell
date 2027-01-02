# Troubleshooting herdr-cowbell

Each entry gives a message, its cause with the source file that prints it, and the fix. `…` stands for text that varies.

## Before you start

**Find the message.** `herdr plugin action invoke` returns before the action finishes, so it does not show the action's error. Look for it in the `stderr` field of herdr's plugin log:

```bash
herdr plugin log list --plugin herdr-cowbell --limit 5
```

**Run `cowbell` commands.** Installing the plugin does not put `cowbell` on your PATH. This defines it for the current shell, from the plugin's own folder:

```bash
root=$(herdr plugin list --plugin herdr-cowbell --json | grep -o '"plugin_root": *"[^"]*"' | cut -d'"' -f4)
cowbell() { "$root/bin/cowbell" "$@"; }
cowbell doctor
```

Do this even if you installed `cowbell` separately: `doctor`, `keys` and `stop` exist only in the plugin's copy.

## Install

### `cowbell: no python >= 3.11 found (need tomllib)`

**Cause.** The launcher tries `/opt/homebrew/bin/python3`, `/usr/local/bin/python3`, then the first `python3` on your PATH, and none is 3.11 or newer (`bin/cowbell`). It does not look for names such as `python3.12`.

**Fix.** Run `brew install python`, or `uv python install 3.12 --default`. Without `--default`, uv adds only `python3.12`. Then check that `python3 --version` prints 3.11 or newer.

### `cowbell: python >= 3.11 required (tomllib)`

**Cause.** `vendor/cowbell.py` was run directly with an older Python (`vendor/cowbell.py`, `load_catalog`).

**Fix.** Run `bin/cowbell` instead, which picks the interpreter.

### `herdr-cowbell: vendor/cowbell.py has no __version__ (run scripts/vendor-core)`

**Cause.** The pinned core is damaged or was edited, so its version cannot be compared with the `cowbell` on your PATH (`herdr_cowbell.py`, `vendored_version`).

**Fix.** Uninstall and reinstall the plugin. In a development checkout, restore the file with `git checkout -- vendor/cowbell.py`.

### `cowbell: could not download …`

**Cause.** `install-font` could not fetch the icon font (`vendor/cowbell.py`, `cmd_font_install`).

**Fix.** Check your network connection and invoke `herdr-cowbell.install-font` again. The font is optional: without it, each agent is marked with a letter.

### `cowbell: refused …: sha256 …, expected …`

**Cause.** The downloaded font does not match the pinned checksum, so it was not installed (`vendor/cowbell.py`, `cmd_font_install`).

**Fix.** Try once more, in case the download was damaged. If it happens again, open an issue with the whole message.

### `cowbell: …/harnesses.toml: …`

**Cause.** The agent catalog cannot be read: a TOML syntax error, a value of the wrong type, or an empty file, which says `empty catalog` (`vendor/cowbell.py`, `load_catalog`).

**Fix.** Correct what the message names. To start again from the shipped catalog, move the file aside; the next run writes a new one.

### `cowbell: no catalog at …`

**Cause.** You have no catalog, and the plugin's own `harnesses.toml` is missing, so there was nothing to copy (`vendor/cowbell.py`, `load_catalog`).

**Fix.** Uninstall and reinstall the plugin.

## Open

### `cowbell: herdr unavailable: …`

**Cause.** The `herdr` program could not be run (`vendor/cowbell.py`, `herdr`).

**Fix.** Put `herdr` on your PATH, or set `HERDR_BIN_PATH` to its full path.

### `cowbell: herdr … timed out after 5s`

**Cause.** herdr did not answer within five seconds (`vendor/cowbell.py`, `herdr`). For the next 30 seconds the picker skips most herdr calls, with `skipped: marked down after a timeout`.

**Fix.** Wait 30 seconds and try again. If it repeats, check the server with `herdr status`.

### `cowbell: herdr … exited …` or `cowbell: herdr …: non-JSON output: …`

**Cause.** herdr failed without saying why, or printed something other than JSON (`vendor/cowbell.py`, `herdr`).

**Fix.** Run `cowbell doctor` to see whether your herdr is too old for the plugin.

### `cowbell: ` and any other text, when opening the picker

**Cause.** herdr refused to open the popup, and the text is its own error (`herdr_cowbell.py`, `cmd_open`).

**Fix.** Follow herdr's message. If it does not help, run `cowbell doctor`.

### `FAIL  server version unreachable >= …`

**Cause.** `cowbell doctor` could not read a server version from `herdr status` (`herdr_cowbell.py`, `cmd_doctor`). The `event`, `placement` and `ctx env` lines can fail for the same reason.

**Fix.** Start herdr and run `cowbell doctor` again before acting on any other line.

### `FAIL  server version …`, `FAIL  event …`, `FAIL  placement …` or `FAIL  ctx env …`

**Cause.** The server answered, but it is older than `min_herdr_version` in `herdr-plugin.toml`, or its API lacks something the plugin uses (`herdr_cowbell.py`, `cmd_doctor`).

**Fix.** Upgrade herdr, restart its server, and run `cowbell doctor` again.

### `FAIL  startup identity.stamp answered (a stamped glyph is live)`

**Cause.** Agents are running, but none carries cowbell's mark in herdr (`herdr_cowbell.py`, `cmd_doctor`).

**Fix.** Run `cowbell identity stamp`, then `cowbell doctor` again.

### `FAIL  startup identity.stamp: herdr api snapshot could not be read`

**Cause.** `herdr api snapshot` failed, or its output was not in the expected form (`herdr_cowbell.py`, `cmd_doctor`).

**Fix.** Start herdr if it is not running. Otherwise run `herdr api snapshot` to see its error.

## Adopt and stop

### `cowbell: no focused agent pane to adopt. Live …:`

**Cause.** The focused pane is not an agent, and more than one agent could be meant, or none is running (`vendor/cowbell.py`, `live_agent_to_adopt`).

**Fix.** Take a pane id from the list under the message and run `cowbell adopt --pane ID`.

### `cowbell: ambiguous sitting …`

**Cause.** Two or more running agents have the name you gave (`vendor/cowbell.py`, `live_agent_to_adopt`).

**Fix.** Find the `pane_id` you want in `herdr agent list`, then run `cowbell adopt --pane ID`.

### `cowbell: no live agent in pane …`

**Cause.** herdr reports no agent in that pane (`vendor/cowbell.py`, `live_agent_to_adopt`).

**Fix.** Check the id against `herdr agent list`. An agent that has stopped cannot be adopted.

### `cowbell: pane … hosts no recognized agent`

**Cause.** herdr lists the pane but has not identified the agent in it (`vendor/cowbell.py`, `cmd_adopt`).

**Fix.** Wait a few seconds and try again. If it repeats, herdr does not recognize that agent.

### `several running — cowbell adopt <name>` in the picker

**Cause.** You pressed `a`, several agents are running, and neither the cursor nor the focus is on one of them (`vendor/cowbell.py`, `adopt_picker_flash`).

**Fix.** Move to the agent's row under **Active** and press `a` again.

### `no running sitting here to adopt` in the picker

**Cause.** You pressed `a`, and no agent is running in this directory (`vendor/cowbell.py`, `adopt_picker_flash`).

**Fix.** Press `g` if the picker offers to widen, or open it from the agent's directory.

### `cowbell: stop needs a running Herdr server`

**Cause.** `cowbell stop` found no server listening (`herdr_cowbell.py`, `plugin_main`).

**Fix.** Start herdr and run it again.

### `cowbell: no roster entry …` or `cowbell: … is not live`

**Cause.** `cowbell stop` was given a name that is not on the roster, or one that is not running (`herdr_cowbell.py`, `cmd_stop`).

**Fix.** Run `cowbell list --all` to see the names.

## Keys

### `cowbell keys: unknown action … (install|uninstall|ensure)`

**Cause.** `cowbell keys` was given another word (`herdr_cowbell.py`, `cmd_keys`).

**Fix.** Use `cowbell keys install` or `cowbell keys uninstall`.

## Server reload

### `run: herdr server reload-config`

**Cause.** `config.toml` changed, and the running server has not read it yet (`herdr_cowbell.py`, `cmd_keys`).

**Fix.** Run that command. Until then, `prefix+c` does what it did before.

### `cowbell: wrote the binding; reload-config failed (…)`

**Cause.** The binding was restored in `config.toml`, but the server did not reload it (`herdr_cowbell.py`, `_reload_config_after_ensure`).

**Fix.** Run `herdr server reload-config`. If that fails too, its error says why.

### `reasserted prefix+c binding in … (backup: …)`

**Cause.** This is not an error. You ran `install-keys` earlier, the binding had gone from `config.toml`, and the plugin put it back when the server started (`herdr_cowbell.py`, `cmd_keys`).

**Fix.** None needed. To give `prefix+c` back to herdr, invoke `herdr-cowbell.uninstall-keys`.
