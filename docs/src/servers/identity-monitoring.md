# Identity monitoring (Stalwart)

Stalwart is the identity provider at `https://id.reilly.asia`. It runs in the
`identity` namespace on [bihar](bihar.md). Public requests reach it through Caddy on
[spindle](spindle-vps/README.md).

## Synthetic check

[`scripts/check-identity.sh`](https://github.com/hanthor/dotfiles/blob/master/scripts/check-identity.sh)
uses the public route, so it also finds DNS, certificate and proxy faults at spindle.
It fails unless:

- `/.well-known/openid-configuration` is valid JSON, its `issuer` is
  `https://id.reilly.asia`, and the authorization, token, userinfo and JWKS endpoints
  are below that issuer;
- `/healthz/live` and `/healthz/ready` answer 200.

Each failed run sends one alert and exits 1. A successful run sends nothing.

| Variable | Purpose |
|---|---|
| `NTFY_TOPIC`, `NTFY_SERVER` | The fleet's ntfy path. Without a topic, the script reads `~/.config/notify-failure.env`, which a secret-enabled apply writes (see [systemd](../roles/systemd.md)). |
| `DISCORD_WEBHOOK_URL` | Optional Discord webhook. It is a secret: keep it in Bitwarden, not in git. |
| `IDENTITY_HEALTH_URL` | Other base URL for the health probes. Set it empty to skip them. |
| `IDENTITY_ISSUER` | Other issuer to check. |

**No timer runs this script yet.** When you add one, do not give its service
`OnFailure=notify-failure@%n.service`: the script sends its own alert. The script keeps
no state, so an outage causes one alert for each run.

## Still to add

- **Timer** for the script, on bihar or karnataka. On karnataka the check also works
  when bihar is down.
- **Frappe sign-in:** a full SSO login with a dedicated test account.
- **Metrics scrape** of Stalwart in the cluster. The manifests belong in the
  repositories that Flux applies (see [Home k3s cluster](home-k3s.md)), not here.
- **Alert rules**, sent to the same path:
  - a spike in sign-in failures;
  - auto-ban events;
  - certificate or route failures at spindle. The synthetic check finds a failure
    that is present, but does not warn before a certificate expires.
