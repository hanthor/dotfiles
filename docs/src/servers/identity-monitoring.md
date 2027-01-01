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
- `/healthz/live` and `/healthz/ready` answer 200;
- the Life Hub answers `/api/method/ping` with `{"message": "pong"}`. The Life Hub
  (`https://life.home.reilly.asia`) is tailnet-only, so the check must run on the
  tailnet, as it does on karnataka;
- the TLS certificates of the issuer and the Life Hub do not expire within
  14 days. A host that gives no certificate is not reported again here: the probes
  above already report it as unreachable. A certificate that `openssl` cannot read
  is a failure. The URLs may have a port (an empty port is 443), a path or a
  bracketed IPv6 host. An IP address is sent without SNI. A `user:password@` in a
  URL is used for the probes but left out of every failure message and alert.

A failed run exits 1. It sends an alert at the first failure, then at most every
6 hours while the failure lasts. The time of the last alert is in
`~/.local/state/check-identity/alerted`; a successful run removes it and sends
nothing. If no alert path accepts an alert, the next run tries again.

| Variable | Purpose |
|---|---|
| `NTFY_TOPIC`, `NTFY_SERVER` | The fleet's ntfy path. Without a topic, the script reads `~/.config/notify-failure.env`, which a secret-enabled apply writes (see [systemd](../roles/systemd.md)). |
| `DISCORD_WEBHOOK_URL` | Optional Discord webhook. It is a secret: keep it in Bitwarden, not in git. |
| `IDENTITY_HEALTH_URL` | Other base URL for the health probes. Set it empty to skip them. |
| `IDENTITY_ISSUER` | Other issuer to check. |
| `LIFE_HUB_URL` | Other base URL of the Life Hub (default `https://life.home.reilly.asia`). Set it empty to skip the probe and its certificate check. |
| `IDENTITY_CERT_WARN_DAYS` | Alert when a certificate expires within this many days (default 14). `0` or empty skips the certificate check. A value that is not a whole number (such as `7d`) is a failure, and a leading zero is decimal (`08` is 8). The check needs `openssl` and `timeout` on the `PATH`; if one is missing, the run fails and says so. |

## Timer

[karnataka](karnataka.md) runs the check, so it also works when bihar is down.
`identity_check: true` in `host_vars/karnataka.yml` makes
`units/system-services.sh` install the script as `~/.local/bin/check-identity`,
enable the user `identity-check.timer` (every 15 minutes, with up to 1 minute of
random delay) and enable user linger. Laptops do not get the timer.

The service has no `OnFailure=notify-failure@%n.service`: the script sends its
own alert, over ntfy. The service does not set `DISCORD_WEBHOOK_URL`. A
secret-enabled apply must have written `~/.config/notify-failure.env`; without
it a failure is only in the journal
(`journalctl --user -u identity-check.service`). Setting the variable back to
false does not remove an installed timer: run
`systemctl --user disable --now identity-check.timer`.

## Still to add

- **Frappe sign-in** ([#506](https://github.com/hanthor/dotfiles/issues/506)): a
  full SSO login. It will need its own dedicated test account once the check is
  written.
- **Metrics scrape** of Stalwart in the cluster. The manifests belong in the
  repositories that Flux applies (see [Home k3s cluster](home-k3s.md)), not here.
- **Alert rules**, sent to the same path:
  - a spike in sign-in failures;
  - auto-ban events;
  - certificate and route failures at spindle that the synthetic check cannot see
    from outside (it already finds a present failure and warns before a
    certificate expires).
