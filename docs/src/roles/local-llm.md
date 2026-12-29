# local-llm

**Unit:** `units/local-llm.sh` (mise task `unit:local-llm`)
**Tags:** `dotfiles`, `omp`, `local_llm`

Adds the provider `karnataka` (model `qwen`, Qwen4 35B-A3B on [Gufo](https://github.com/gufo-org/gufo)) to:

| Tool | File |
|---|---|
| omp | `~/.omp/agent/models.yml`, and `karnataka/*` in `enabledModels` |
| pi | `~/.pi/agent/models.json` |
| opencode | `~/.config/opencode/opencode.json` |

The endpoint is `http://karnataka.manatee-basking.ts.net:8737/v1`: tailnet only, no API key. The server is deployed from [tuna-os/cluster](https://github.com/tuna-os/cluster) `apps/gufo`.
