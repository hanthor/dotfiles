# beeper-mcp — Beeper's MCP server on the tailnet

Beeper Server (Beeper's official headless client) runs in a pod on karnataka and
serves the Beeper Desktop API, including MCP at `/v0/mcp` (Streamable HTTP,
bearer auth). It is a separate Beeper *device* on James's account; the iMessage
bridge VM (`corral-vms/messages`) is not involved.

**Tailnet URL:** `https://karnataka.manatee-basking.ts.net:23373/v0/mcp` (tailnet only)

> **The token can send messages as James.** It is the full Beeper session token
> (scope `read write`): it can read, send, edit and delete messages in every
> connected network, and it is a Matrix access token that also works against
> Beeper's servers directly. Keep it in `~/.config/beeper-mcp/token` (0600),
> never in git, chat or logs.

## Layout

| Piece | Where |
|---|---|
| Image | `localhost/beeper-mcp:<server>-cli<cli>`, built from `Containerfile`, imported into k3s on karnataka, never pushed |
| Workload | `beeper-mcp.yaml`: namespace `beeper-mcp`, Deployment (1 replica, Recreate, pinned to karnataka), PVC `beeper-data` (5Gi, all server state at `/data`), Service `beeper-mcp` (ClusterIP, 23373) |
| NetworkPolicy | only karnataka's host (cni0 `10.42.0.1`, `100.66.158.127`) may reach 23373; other pods cannot |
| Tailnet | `sudo tailscale serve --bg --https=23373 --set-path /v0/mcp http://<ClusterIP>:23373/v0/mcp` on karnataka. Only `/v0/mcp` is published; every other API path (setup, OAuth, `/v1/*`) answers 404 on the tailnet |
| Token | `~/.config/beeper-mcp/token` on karnataka (0600) |

The server listens on `0.0.0.0:23373` in the pod. Everything except `/v1/info`
and `/oauth/*` requires a bearer token. Before sign-in, the setup endpoints
accept Beeper's public placeholder token. That is why the NetworkPolicy exists and
why nothing is served on the tailnet until sign-in is done.

## Connect an MCP client

Claude Code (any tailnet machine that has the token):

```sh
claude mcp add --transport http beeper https://karnataka.manatee-basking.ts.net:23373/v0/mcp \
  -H "Authorization: Bearer $(cat ~/.config/beeper-mcp/token)"
```

Copy the token file over SSH (`scp karnataka:.config/beeper-mcp/token ...`, then
`chmod 600`); do not paste it. OAuth discovery is not published, so clients
must use the bearer header.

Tools: read `search`, `get_accounts`, `get_chat`, `search_chats`, `list_messages`,
`search_messages`, `search_contacts`, `download_attachment`; write `send_message`,
`edit_message`, `delete_message`, `react`, `start_chat`, `archive_chat`,
`set_chat_reminder`, `clear_chat_reminder`, `upload_file`, `focus_app`. Put
an approval rule on the write tools (especially `send_message`) in the client.

## Why the token is not a scoped API token

Beeper Desktop mints scoped tokens (`read` or `read write`) through an
"Approve connection" dialog. Beeper Server queues the same OAuth request
(`/oauth/register` → `/oauth/authorize/callback`) but has no UI or API to
approve it. It times out after 2 minutes (`The token verification request has
timed out`). So the only usable credential is the session token that sign-in
returns. If Beeper adds headless approval, switch to a scoped token.

## Sign in (first time, or after the PVC is reset)

`beeper setup` needs a TTY and `beeper auth email start` is broken in CLI 0.6.6
(`client.app.login.start undefined`), so drive the server's setup API from
karnataka (the NetworkPolicy admits the host). With `B=http://$(kubectl -n
beeper-mcp get svc beeper-mcp -o jsonpath='{.spec.clusterIP}'):23373` and
`-H 'Authorization: Bearer setup-login-public-client'`:

1. `POST $B/v1/app/setup/start` returns `setupRequestID`.
2. `POST $B/v1/app/setup/email` with `{"setupRequestID", "email"}`; Beeper emails a 6-digit code.
3. `POST $B/v1/app/setup/response` with `{"setupRequestID", "response": "<code>"}`
   returns `matrix.accessToken`. Write it straight to `~/.config/beeper-mcp/token`
   (0600). It is returned only once.
4. `POST $B/v1/app/setup/verification/recovery-key` with `{"recoveryKey"}`, using
   the new token as the bearer.
5. `GET $B/v1/app/setup` with that token should report `ready` (`needs-first-sync`
   while it catches up).

`units/beeper-login/beeper_login.py` does steps 1–4 from Bitwarden + IMAP:
`BEEPER_API=$B` plus the env that `units/beeper-login.sh` fills. It does not save
the token, so add that before you use it here.

## Revoke or rotate the token

The token *is* the device session, so rotating means signing that device out
and in again:

1. Sign the device out: in any Beeper client, Settings → Devices (sessions), sign
   out the Beeper Server session. Or `kubectl -n beeper-mcp exec deploy/beeper-mcp --
   curl -s -X POST -H "Authorization: Bearer $(cat token)" .../_matrix/client/v3/logout`.
2. Wipe server state: `kubectl -n beeper-mcp scale deploy/beeper-mcp --replicas=0`,
   delete and re-apply the PVC, scale back to 1.
3. Sign in again (above) and write the new token to `~/.config/beeper-mcp/token`.
4. Re-add the token in every MCP client.

To take it off the tailnet immediately: `sudo tailscale serve --https=23373 off`.

## Updating

1. Server: `curl -s 'https://api.beeper.com/desktop/update-feed.json?bundleID=com.automattic.beeper.server&platform=linux&channel=stable&arch=x64'`
   gives `version` and `sha512` (base64; convert with `base64 -d | xxd -p | tr -d '\n'`).
2. CLI: `gh release view -R beeper/cli --json tagName,assets` gives the
   `beeper-cli-<v>-linux-x64.tar.gz` sha256 digest.
3. Update the `ARG`s in `Containerfile`, then:
   ```sh
   tag=localhost/beeper-mcp:<server>-cli<cli>
   podman build -t $tag -f Containerfile .
   podman save $tag | sudo k3s ctr images import -
   ```
4. Change `image:` in `beeper-mcp.yaml`, then `kubectl apply -f beeper-mcp.yaml`.
   State on the PVC survives, so no new sign-in is needed.
5. Check: `curl -s http://<ClusterIP>:23373/v1/info` shows the new version.
