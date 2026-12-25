# home-proxy (bihar)

Caddy + Tailscale sidecar serving *.home.reilly.asia and the agent discovery
docs (llms.txt, AGENTS.md, .well-known/mcp.json) from the `agent-docs`
ConfigMap in namespace `home-proxy`.

Source of truth for the docs is `agent-docs/` here. Apply after editing:

    kubectl -n home-proxy create cm agent-docs \
      --from-file=agent-docs/AGENTS.md \
      --from-file=agent-docs/llms.txt \
      --from-file=agent-docs/mcp.json \
      --dry-run=client -o yaml | kubectl apply -f -
    kubectl -n home-proxy rollout restart deploy/home-proxy

Secrets (Cloudflare token, Tailscale authkey) live only as Kubernetes secrets
in the namespace, never in this repo. Cloud agents must be pointed at the
public MCP endpoint https://mcp.reilly.asia/api/v2/mcp; the
life.home.reilly.asia name is tailnet-only.
