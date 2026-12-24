# Stalwart: open client registration

Decision record for [#509](https://github.com/hanthor/dotfiles/issues/509), 2026-12-24.
Status: **recommended, not applied**. Applying it is an operator step on the live server.

**Decision:** refuse `/auth/register` on Stalwart's public listener, keep client-ID metadata
documents disabled, and pre-register the few clients we need. One setting does it, and one undoes it.

## What is really exposed

Read from the Stalwart v1.3.1 source and tested on a throwaway instance of the `v1.3.1` image's
binary. The live server was not probed, apart from reading its public discovery document.

| Concern in the issue | Stalwart v1.3.1 |
|---|---|
| Arbitrary redirect URI | No. An anonymous client may use only `http://127.0.0.1/…`, `http://[::1]/…` or a private scheme with a dot in it. An `https` redirect gets 400. |
| Registry growth | No. The client ID (`swc1.…`) is the encrypted metadata itself. Nothing is stored. |
| Metadata documents | `clientMetadataDocuments` is `Disabled` by default. Discovery always says they are supported, whatever the setting. Confirm the live value [below](#apply). |
| Arbitrary client name | **Yes.** The consent page marks the client "Unverified application", but shows the name it chose. |
| Phishing | **Yes, through the device grant**, which needs no redirect. |

The attack: register "TunaOS sign-in" with the scope `urn:stalwart:oauth:scope:full`, start a device
sign-in, and send the owner the `https://id.reilly.asia/device/?code=…` link. The link is genuine. If the
owner approves, the attacker holds a token and a refresh token with the owner's full access. In the test,
that token could use the admin API. The device page has no redirect host to show.

## Which clients need registration

| Client | Needs it? | Instead |
|---|---|---|
| Frappe (`frappe-life`), Spindle (`spindle`) | No | Already registered, with a secret |
| Agents using the life hub's MCP server | No | They register with Frappe, not with Stalwart |
| tuna-auth, one client per machine | No | Its broker reads a fixed `client_id` from its configuration. Its registration request is not wired in, and v1.3.1 refuses it anyway (no `redirect_uris`: 400). |
| GOA OAuth mail provider | By design, yes; [not built yet](https://github.com/tuna-os/tuna-desktop/blob/main/docs/design/accounts-sso.md) | One shared public client, `tuna-accounts`. The provider needs a way to be given a client ID. |

So nothing in use today should break. The cost comes later: GOA cannot add an account on this server until it
accepts a client ID, and a shared client loses the per-machine name on the consent page. Other people's
Stalwart servers are not affected.

## Options

| Option | Verdict |
|---|---|
| **Refuse registration on the public listener** | **Chosen.** Stops new anonymous clients, needs no new software. |
| Initial access token | Not available for public clients in v1.3.1. Clients with a secret already need a signed-in account with permission to create clients. |
| Loopback and private-scheme redirects only | Already enforced, and does not stop the device grant. |
| Expire unused clients | Nothing is stored to expire. `expiresAt` exists only on pre-registered clients. |
| Full redirect host on the consent page | Already shown for the browser flow. The device flow has none. |
| Rate limit | Already there: 100 anonymous requests a minute per IP by default, shared by all endpoints. One registration is enough for the attack. |
| Alert on new clients | Useful as a second layer. Stalwart logs `auth.client-registration` with the client's IP, and a `WebHook` can send it. After the block, only the tailnet can cause it. |
| Block it in spindle's Caddy | Works too, but the rule would be on another host, away from Stalwart's settings. |

## Apply

Needs [`stalwart-cli`](https://github.com/stalwartlabs/cli) (tested with v2.0.2), a tailnet machine, and the
Bitwarden item `id.reilly.asia (Stalwart admin)`. The CLI asks for the password.

```bash
export STALWART_URL=https://bihar.manatee-basking.ts.net:8445
export STALWART_USER=<admin user name>

# 1. Look first. The commands below assume: listener "http-proxy" exists, "Allowed endpoints" is
#    a plain 200, and "Client ID Metadata Documents" is Disabled.
stalwart-cli query NetworkListener
stalwart-cli get Http
stalwart-cli get OidcProvider

# 2. Refuse registration on the public listener.
cat > /tmp/dcr-block.json <<'JSON'
{"allowedEndpoints": {
  "match": {"0": {
    "if": "listener == 'http-proxy' && starts_with(path, '/auth/register')",
    "then": "403"}},
  "else": "200"}}
JSON
stalwart-cli update Http --file /tmp/dcr-block.json

# 3. Only if step 1 did not show Disabled.
stalwart-cli update OidcProvider --json '{"clientMetadataDocuments":"disabled"}'

# 4. Without this, the saved settings do not take effect.
stalwart-cli create Action --json '{"@type":"ReloadSettings"}'
```

- If "Allowed endpoints" already has rules, add this one to them; the update replaces the whole value.
- Keep `starts_with`. `/auth/register/` and `/auth/register/x` also register a client, so an exact match
  can be bypassed.
- The rule does not apply to loopback clients (Stalwart's lockout protection), so do not test it through
  `kubectl port-forward`.

## Check

Run it from anywhere. Expect `403` three times, then `200`. Before the change, the first three give `201`.

```bash
for p in /auth/register /auth/register/ /auth/register/x; do
  curl -s -o /dev/null -w "%{http_code} $p\n" -H 'Content-Type: application/json' \
    -d '{"client_name":"dcr-check","redirect_uris":["http://127.0.0.1/cb"]}' "https://id.reilly.asia$p"
done
curl -s -o /dev/null -w '%{http_code} discovery\n' https://id.reilly.asia/.well-known/openid-configuration
```

Then sign in to Frappe once.

## Undo

```bash
stalwart-cli update Http --json '{"allowedEndpoints":{"match":{},"else":"200"}}'
stalwart-cli create Action --json '{"@type":"ReloadSettings"}'
```

## What the block leaves open

- **Client IDs issued before the block keep working**, including for the device attack. They never expire.
  The only way to cancel them is to replace `OidcProvider.encryptionKey` and reload. That key also encrypts
  every OAuth token, so everyone must sign in again; pre-registered clients stay. Do it once after the
  block, at a quiet moment. It cannot be undone without the old key.
- **The tailnet can still register**, at `https://id.home.reilly.asia/auth/register`. Those client IDs also
  work on the public issuer.
- **Until both are done, and as a habit:** never approve a device code you did not start yourself.

## Pre-registered clients, when they are needed

Create these when tuna-auth or the GOA provider is ready to use them, not before. Neither can ask for `full`.

```bash
# tuna-auth: device sign-in, identity only.
stalwart-cli create OAuthClient --json '{"clientId":"tuna-login","description":"Tuna login",
  "redirectUris":{},"grantTypes":{"deviceCode":true,"refreshToken":true},"scopes":{}}'

# GOA: browser sign-in. Any port on loopback matches; the path must match exactly.
stalwart-cli create OAuthClient --json '{"clientId":"tuna-accounts","description":"Tuna Accounts",
  "redirectUris":{"http://127.0.0.1/callback":true,"http://[::1]/callback":true},
  "grantTypes":{"authorizationCode":true,"refreshToken":true},
  "scopes":{"mail":true,"calendars":true,"contacts":true}}'
```

These are public clients: anyone can use the name `tuna-login` to start a device sign-in, and it shows as
verified. The most they can get is the owner's identity, not mail or admin access.

## Review this when

- Stalwart is upgraded: run the [check](#check) again.
- Stalwart gains an initial access token for public clients, or a switch for anonymous registration.
- The GOA mail provider is ready.
