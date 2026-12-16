# Hive contributor and decider (karnataka)

| Unit | What it does |
|---|---|
| `hive-claude-contributor.service` | Claude Code (Sonnet 5.5) contributor relay for school, reef, bluefin and hivecommons |
| `hive-decider.timer` / `.service` | Hourly: Claude Opus makes the maintainer's pending hive decisions, including merges |

Recreate from scratch:

    mkdir -p ~/.config/hive-claude && chmod 700 ~/.config/hive-claude
    # oauth-token.env: CLAUDE_CODE_OAUTH_TOKEN=...  (claude setup-token)
    # gh-token.env:    GH_TOKEN=...                 (gh auth token)
    ./install.sh --register

Secrets stay out of git. Without `--register` the existing hub registration is kept.

Check: `podman logs --tail 20 hive-claude-contributor`,
`journalctl --user -u hive-decider -n 20`.

`./others.sh` (after `install.sh`) adds the `agy`, `muse`, `kiro` and `opencode`
contributors. The Punjab lane watchdog and CI sampler timers are not recreated.
`agy` is installed but not started: start it with
`systemctl --user start hive-agy-contributor` once its Gemini quota has reset.
