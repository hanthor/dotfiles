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

The Punjab VM also ran `agy`, `muse`, `kiro` and `opencode` contributors, a lane
watchdog and CI sampler timers. They are not recreated here.
