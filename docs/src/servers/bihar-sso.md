# Single sign-on for the other services

Decision record for [#504](https://github.com/hanthor/dotfiles/issues/504), 2026-12-24.
Status: **recommended, not applied.** A merge of this page changes nothing on the servers.

Stalwart (`https://id.reilly.asia`, on [bihar](bihar.md)) is the identity provider. Frappe already uses
it. This page selects the method for each of the other services.

**Decision:** use the service's own OpenID Connect (OIDC) login where it is free and gives the service a
real user. Put forward-auth, Caddy `forward_auth` with oauth2-proxy, in front of the services that have none.

| Service | Runs today? | Pick |
|---|---|---|
| Corral (`vms.home.reilly.asia`) | Yes, on karnataka | **Native OIDC**, through Corral's own gateway `corral-auth` |
| RaveBSD books (`books.home.reilly.asia`) | Yes, on karnataka | **Forward-auth** |
| Grafana | No | **Native OIDC**, when it is deployed again |
| Forgejo | No | **Native OIDC**, when it is deployed again |
| n8n | No | **Forward-auth**, when it is deployed again |

Grafana, Forgejo and n8n ran on the retired Talos cluster. Do not create their clients before the services
exist.

## The two methods

| | Native OIDC | Forward-auth |
|---|---|---|
| The service knows who the user is | Yes: roles, history, ownership | No, unless it trusts a header from the proxy |
| Command-line tools, API tokens and webhooks | Continue to work | Stopped at the proxy, unless their paths are exempt |
| A request that does not go through the proxy | Still needs a login | **Is not checked** |
| Work for each service | Settings in the service | One small oauth2-proxy and one Caddy block |

Not selected:

- **`forward_auth` directly to Stalwart.** Caddy only asks another server "is this request signed in?".
  Stalwart v1.3.1 has no endpoint that answers this, and keeps no browser session. oauth2-proxy does both.
- **A Caddy login plugin.** It puts the session code in the process that holds the Cloudflare token.
- **One oauth2-proxy for all of `*.home.reilly.asia`.** Its cookie would go to every service there, and one
  client would stand for many services. The issue asks for one client for each service.

## What Stalwart gives a client

Read from the v1.3.1 source and the public discovery document. This decides the settings below.

- **Every Stalwart account can sign in to every client.** A client has no list of permitted users, and there
  is no `groups` claim. **Each service must itself refuse everyone except the owner.**
- `openid` is sufficient. The ID token has `sub`, `name`, `preferred_username`, `email` and
  `email_verified`. A request for `profile` or `email` is ignored, not refused.
- `email_verified` is always true, and `email` is the account name.
- PKCE with `S256` is supported. Use it where the service can.
- There is no back-channel logout. The session length is a setting of each service. See the
  [token policy](stalwart-token-policy.md#sessions-and-sign-out).

## Each service

### Corral: native OIDC

`corral-web` has no login of its own: it trusts the `Tailscale-User-Login` header from the proxy before it.
Behind `home-proxy` that header cannot name the person, because the connection to karnataka comes from the
cluster, not from the person's device. Corral can delete VMs, so it must know the person.

`corral-auth` is an OIDC gateway in the Corral repository. It uses PKCE, removes identity headers that
the client sent, sends the signed-in user to `corral-web`, and ends a session after 8 hours. oauth2-proxy
does not send the headers that Corral reads.

The route becomes `home-proxy` → `corral-auth` → `corral-web`. Do these together:

1. Build an image for `corral-auth`. The Corral image does not contain it. Use Corral commit `9edb3d3`
   (2026-12-23) or later for both programs, because it hardens these checks.
2. Set `CORRAL_AUTH_REQUIRED=true` and `CORRAL_ADMINS=<owner's SSO email>` on `corral-web`. Without
   `CORRAL_ADMINS`, **every** signed-in account is an administrator; with it, the others can only read. If
   something collects `/metrics`, it then needs `CORRAL_METRICS_TOKEN`.
3. Give `corral-auth` a file for `--revocation-store`, so that a sign-out stays valid after a restart.
4. **Close the other ways in:** the `corral` tailnet node, `tailscale serve` port 443 on karnataka, and the
   pod network (a NetworkPolicy that admits only `corral-auth`). A caller on one of them can still get in
   without Stalwart.

### Books: forward-auth

RaveBSD is not known to have an OIDC login, and one reader needs no roles. Run oauth2-proxy as a third
container in the `home-proxy` pod, on loopback, so that nothing else can reach it:

| oauth2-proxy option | Value | Why |
|---|---|---|
| `--http-address` | `127.0.0.1:4180` | Only Caddy in the same pod reaches it |
| `--provider`, `--oidc-issuer-url` | `oidc`, `https://id.reilly.asia` | |
| `--client-id`, `--redirect-url` | From the [client record](#client-record) | |
| `--scope` | `openid` | The least scope |
| `--code-challenge-method` | `S256` | PKCE is off by default |
| `--authenticated-emails-file` | A file with only the owner's address | Refuses other accounts. Do not also set `--email-domain`. |
| `--reverse-proxy`, `--trusted-proxy-ip` | `true`, `127.0.0.1` | The default trusts forwarded headers from everyone |
| `--cookie-expire` | `24h` | The same as Frappe. The default is 7 days. |
| `--cookie-domain` | Do not set | The cookie then stays on this host |
| `--skip-provider-button` | `true` | No extra page |

The client secret and the cookie secret come from a Kubernetes Secret, never from this repository.

The `@books` block in the Caddyfile becomes:

```caddyfile
@books host books.home.reilly.asia
handle @books {
	handle /oauth2/* {
		reverse_proxy 127.0.0.1:4180 {
			header_up X-Real-IP {remote_host}
			header_up X-Forwarded-Uri {uri}
		}
	}
	handle {
		forward_auth 127.0.0.1:4180 {
			uri /oauth2/auth
			header_up X-Real-IP {remote_host}
			@unauthenticated status 401
			handle_response @unauthenticated {
				redir * /oauth2/sign_in?rd={scheme}://{host}{uri}
			}
		}
		reverse_proxy https://100.66.158.127:8444 {
			import karnataka
		}
	}
}
```

If oauth2-proxy is down, Caddy refuses the request.

**The gate is only at this name.** `karnataka.manatee-basking.ts.net:8444` stays open to the tailnet until an
access rule lets only bihar reach it. The `front-door` page links to that address: change the link to
`https://books.home.reilly.asia` first.

### Grafana: native OIDC

Use `[auth.generic_oauth]`, which is in the free edition, with `scopes = openid` and `use_pkce = true`.
Permit only the owner:

```ini
role_attribute_path = email == '<owner>' && 'Admin'
role_attribute_strict = true
```

Both are necessary: without `role_attribute_strict`, any other account gets the default role. Keep the local
`admin` login for emergencies.

### Forgejo: native OIDC

Git, `podman login` and the runners use Forgejo tokens, which forward-auth would stop. Add an OpenID Connect
source with the name `stalwart`; the name is part of the redirect URI. Set
`[service] DISABLE_REGISTRATION = true` and `[oauth2_client] ENABLE_AUTO_REGISTRATION = false`, then link the
owner's existing account by hand. Keep its password for emergencies.

### n8n: forward-auth

n8n has OIDC only with an Enterprise licence. Use the oauth2-proxy settings of Books, in a separate
instance with its own client and port. n8n's own login stays, so there are two sign-ins. If a webhook is
necessary, exempt only its exact path with `--skip-auth-route`, and check the caller in the workflow.

If a paid licence is ever there for another reason, change to native OIDC.

## Hosts that stay without a gate

| Host | Why |
|---|---|
| `life.home.reilly.asia` | Frappe has its own OIDC login. A gate would stop the MCP clients. |
| `id.home.reilly.asia` | It is the identity provider: a gate would need itself to open. |
| `chat.home.reilly.asia` | Fern is a static page, and the login is that of the Matrix server. That becomes Stalwart with [#501](https://github.com/hanthor/dotfiles/issues/501); the work on Fern is in `hanthor/fern-matrix`. |
| `home.reilly.asia` | Agent documents that contain no secrets. Agents read them before they sign in. |

## Client record

One client for each service, with these exact values. For all of them, `scopes` is **empty** (only `openid`
is then possible), `grantTypes` is only `authorizationCode` and `refreshToken`, and each has its own secret.
Add a row here in the same pull request that deploys a service.

| `clientId` | Service | Redirect URI | State |
|---|---|---|---|
| `frappe-life` | Frappe life hub | `https://life.home.reilly.asia/api/method/frappe.integrations.oauth2_logins.custom/stalwart` | In use |
| `spindle` | Matrix | Host `auth.reilly.asia`; record the exact URI with [#501](https://github.com/hanthor/dotfiles/issues/501) | Not confirmed |
| `corral` | Corral | `https://vms.home.reilly.asia/auth/callback` | To create |
| `books` | RaveBSD | `https://books.home.reilly.asia/oauth2/callback` | To create |
| `grafana` | Grafana | `https://<host>/login/generic_oauth` | Only when deployed |
| `forgejo` | Forgejo | `https://<host>/user/oauth2/stalwart/callback` | Only when deployed |
| `n8n` | n8n | `https://<host>/oauth2/callback` | Only when deployed |

The clients that are not web services (`tuna-login`, `tuna-accounts`) are in the
[registration decision](stalwart-dcr.md#pre-registered-clients-when-they-are-needed).

## Order of work

1. **Books.** It has less power than Corral, so it is the safer first test.
2. **Corral.** It has the most power, but needs an image first.
3. The others, each with its deployment.

For each one, create the client, put its secret in Bitwarden and in the cluster, and change the route through
the cluster's git repository. Then check four things:

- A private window goes to Stalwart, and the owner gets in.
- **A second Stalwart account is refused** (Corral: read-only).
- Every direct address of the service is closed.
- The session ends at its limit.

**When Stalwart is down**, no new sign-in is possible, but open sessions continue. Corral then needs
`kubectl` and `virtctl`, which do not use Stalwart. Corral runs on karnataka and Stalwart on bihar, so add
it to [Identity break-glass](identity-break-glass.md) when it changes.

**Undo:** restore the old Caddy block and the direct address, then delete the client in Stalwart.

## Sources

- Stalwart v1.3.1 source: `crates/http/src/auth/oauth`, `crates/registry/src/schema/structs.rs`
- Corral: [`cmd/corral-auth`](https://github.com/tuna-os/corral/tree/main/cmd/corral-auth),
  [deployment modes](https://github.com/tuna-os/corral/blob/main/docs/deployment-modes.md)
- The `home-proxy` Caddyfile: `home-k3s/bihar/home-proxy/home-proxy.yaml` on branch `feat/bihar-life-stack`.
  The live copy was not examined.
- oauth2-proxy: [Caddy](https://oauth2-proxy.github.io/oauth2-proxy/configuration/integrations/caddy),
  [options](https://oauth2-proxy.github.io/oauth2-proxy/configuration/overview)
- Grafana: [generic OAuth](https://grafana.com/docs/grafana/latest/setup-grafana/configure-access/configure-authentication/generic-oauth/)
- n8n: [OIDC setup](https://docs.n8n.io/user-management/oidc/setup/)
