# Stalwart token, session and consent policy

Policy for the identity provider at `https://id.reilly.asia` (Stalwart, namespace `identity`,
on [bihar](bihar.md)). Issue: [#510](https://github.com/hanthor/dotfiles/issues/510).

**Status, 2026-12-24: decided, not applied.** The settings are in Stalwart's registry, not in a
manifest, so a merge of this page changes nothing on the server. An operator applies them with
[Apply](#apply) and then does the [checks](#checks).

The behaviour below comes from the source of Stalwart v1.3.1, Frappe `version-16` and Spindle
`main` (`73ec4fd`), and from the public metadata of the live server. Read it again after a major
upgrade of one of them.

## Lifetimes

All fields are on the `OidcProvider` singleton (admin UI: Settings › Authentication › OIDC
Provider). Values are in milliseconds.

| Token | Field | Default | Policy | Why |
|---|---|---|---|---|
| Access token | `accessTokenExpiry` | 1 h | **15 min** (`900000`) | Limits the use of a stolen token. The server minimum is 10 min. |
| Refresh token | `refreshTokenExpiry` | 30 d | **14 d** (`1209600000`) | An idle limit: each refresh starts it again. An app that is not used for two weeks is signed out. The minimum is 1 d. |
| ID token | `idTokenExpiry` | 15 min | **5 min** (`300000`) | Clients read it once, at the callback. |
| Device grant | `userCodeExpiry` | 30 min | **10 min** (`600000`) | Applies to the user code and the device code. Less time for a phished code. |
| Authorization code | `authCodeExpiry` | 10 min | **10 min** (`600000`) | Already the server minimum. It also limits an open consent page and an approved device code. |

- **Rotation needs no setting.** Each refresh returns a new refresh token. If an old one is used
  again, Stalwart deletes the grant and logs "Superseded refresh token reused". The last token can
  be retried for 60 seconds, for lost responses.
- **There is no absolute limit.** A grant that is refreshed at least every 14 days does not end.
  Examine the connected apps on `https://id.reilly.asia/account` every three months.
- **Keep `signatureAlgorithm` asymmetric.** The live server signs with `ES256`. The Stalwart
  default is `hs256`, which Spindle refuses.
- **Side effect:** the OAuth profile for public clients expects at least 1 h and 30 d. If a
  calendar or contacts app asks for sign-in too often, put those two defaults back.

The device grant is also a property of each client. `OAuthClient.grantTypes` of `frappe-life` and
`spindle` must contain only `authorizationCode` and `refreshToken` (the default), not `deviceCode`.
Clients that register themselves can always use the device grant.

## Sessions and sign-out

**Stalwart keeps no browser session.** It sets no sign-in cookie, and each authorization asks for
the passkey or password again. Thus these are separate things, and none of them ends the others:

| Action | Ends | Does not end |
|---|---|---|
| `end_session_endpoint` (`/auth/logout`) | Nothing. It shows "You have been signed out" or redirects | Grants, tokens, app sessions |
| `revocation_endpoint` (`/auth/revoke`), or removal of the app on the account page | The grant, with its access and refresh tokens, immediately | The session in Frappe or Spindle |
| Password change in Stalwart | All grants of the account | The session in Frappe or Spindle |
| Sign-out in Frappe | That Frappe session | The Stalwart grant, other Frappe sessions |
| Sign-out in Spindle | That browser session or Matrix device | The Stalwart grant, other devices |

Frappe and Spindle use Stalwart only at sign-in. They call neither endpoint, and Stalwart has no
back-channel logout to call them. **The session length is therefore a setting of each app:**

- **Frappe:** System Settings › *Session Expiry (idle timeout)* = `24:00`. If it is empty, Frappe
  uses `240:00`, ten days.
- **Spindle:** Matrix devices stay signed in by design. Control them on the Spindle account page.
- The grant that stays after a Frappe sign-out gives no access to Frappe. Its effect is that
  consent is not asked again.

**Lost device or stolen account:** do all three steps. Change the Stalwart password (and remove the
passkey of the device), end all sessions of the user in Frappe, and end the devices in Spindle.
Agents that use Frappe's MCP server have tokens from Frappe, not from Stalwart: remove those in
Frappe's *OAuth Bearer Token* list.

`OAuthClient.postLogoutRedirectUris` stays empty until an app sends its users to
`end_session_endpoint`.

## Consent screen

| Element | Source | Must show |
|---|---|---|
| Name | `OAuthClient.description` | `Frappe life hub (bihar)`; for `spindle`, `Matrix (reilly.asia)` |
| Logo | `OAuthClient.logo`, only a `data:image/` URI | Optional. Without it there is no image from the client. |
| "Unverified application" | Automatic | **Must not show** for `frappe-life` and `spindle` |
| Permissions | Requested scopes, limited by `OAuthClient.scopes` | Only "See your account name and email address" (`openid`) |
| "You will be sent back to …" | `OAuthClient.redirectUris` | `life.home.reilly.asia`; `auth.reilly.asia` |

- **There is no "first-party" label.** The signs of our own client are the name, the redirect host
  and the *absence* of "Unverified application". An app that registers itself has that label, and
  can choose any name. **Deny a known name that has the label.**
- Leave `OAuthClient.scopes` empty for both clients. `openid` is always allowed, and an empty list
  refuses mail, calendar, settings and full access.
- Stalwart asks for consent at the first sign-in, and again when no grant of the last 14 days
  exists (`refreshTokenExpiry`). This cannot be turned off for these clients. The device flow
  always asks.
- Keep `OidcProvider.clientMetadataDocuments` at `disabled`, so that a web URL cannot be a client.

On 2026-12-24 the public client information for `frappe-life` agreed with this table. `spindle`
was not examined.

## Rate limits

Both fields are on the `Http` singleton (admin UI: Settings › Network › HTTP).

| Field | Counted by | Default | Policy |
|---|---|---|---|
| `rateLimitAnonymous` | Client IP (IPv6: the /64) | 100/min | **60/min** |
| `rateLimitAuthenticated` | Account, all devices together | 1000/min | **300/min** |

- **Anonymous:** before real client IPs, all public users shared one counter, so a low limit could
  lock out everyone. Now each address has its own. One sign-in is approximately 10 requests
  (page data, passkey, consent, and the token and userinfo calls of the app). A waiting device
  sends 12 each minute. 60 is sufficient for some of these behind one home address.
- **Authenticated:** 5 requests each second for one person is more than the account page and
  calendar sync need.
- **Exempt:** `AllowedIp` entries. `10.42.0.0/16` is one, so the tailnet paths and the pod probes
  are not limited. These limits protect only the public path.
- **These limits are not the protection against password guessing.** That is
  `Security.authBanRate` (default: 100 failures in a day, then a ban of the IP). Keep it on.

A refused request gets HTTP 429 and logs `limit.too-many-requests`.

## Apply

From a tailnet machine with `stalwart-cli`. It opens a browser sign-in; use the item
`id.reilly.asia (Stalwart admin)`. Do not put the password on the command line.

```bash
export STALWART_URL=https://bihar.manatee-basking.ts.net:8445

# 1. Record the current values, for the rollback.
stalwart-cli get OidcProvider
stalwart-cli get Http
stalwart-cli query OAuthClient --json

# 2. Set the policy.
stalwart-cli update OidcProvider --json '{
  "accessTokenExpiry": 900000,
  "refreshTokenExpiry": 1209600000,
  "idTokenExpiry": 300000,
  "userCodeExpiry": 600000,
  "authCodeExpiry": 600000,
  "clientMetadataDocuments": "disabled"
}'
stalwart-cli update Http --json '{
  "rateLimitAnonymous": {"count": 60, "period": 60000},
  "rateLimitAuthenticated": {"count": 300, "period": 60000}
}'

# 3. Load it. A reload with an error changes nothing.
stalwart-cli create Action/ReloadSettings
```

Then correct the `OAuthClient` fields from [Consent screen](#consent-screen) in the admin UI, and
set the Frappe session expiry.

**Do not change `encryptionKey` or `signatureKey` in this procedure.** A new encryption key signs
out all apps.

**Rollback:** set the recorded values again and reload. The defaults are in the tables above.

## Checks

Write the date and the result in the last column.

### Settings

| # | Do | Expect | Result |
|---|---|---|---|
| 1 | `stalwart-cli get OidcProvider`, `stalwart-cli get Http` | The policy values | |
| 2 | `curl -s https://id.reilly.asia/.well-known/openid-configuration` | `id_token_signing_alg_values_supported` is `["ES256"]` | ES256 on 2026-12-24 |
| 3 | From a public address (a phone hotspot, tailnet off), send 130 requests in one minute: `for i in $(seq 130); do curl -s -o /dev/null -w '%{http_code}\n' https://id.reilly.asia/auth/jwks.json; done \| sort \| uniq -c` | `200`, then `429` | |
| 4 | During check 3, sign in from a different public address | Works. The counters are separate. | |

### Frappe

| # | Do | Expect | Result |
|---|---|---|---|
| 5 | In a private window, sign in to `https://life.home.reilly.asia` with Stalwart | The consent screen agrees with the table, if it shows | |
| 6 | `stalwart-cli query OAuthGrant --json` | A grant with `clientId` `frappe-life` | |
| 7 | Remove the app on `https://id.reilly.asia/account`, then do 6 again | The grant is gone. Frappe is **still signed in**. | |
| 8 | Sign out in Frappe, then open `/app` | The Frappe sign-in page | |
| 9 | Sign in with Stalwart again | Stalwart asks for the passkey or password, **and** for consent (7 removed the grant) | |
| 10 | Open `https://id.reilly.asia/auth/logout` | "You have been signed out". Frappe is still signed in. | |

### Revocation of a live token

Frappe keeps no Stalwart token, so use the CLI, which does.

| # | Do | Expect | Result |
|---|---|---|---|
| 11 | Sign in with `stalwart-cli`, then remove its grant on the account page | The next command fails or asks for a new sign-in. It does not work until the access token expires. | |

### Spindle

Do these after the Stalwart sign-in is on in Spindle
([#501](https://github.com/hanthor/dotfiles/issues/501)).

| # | Do | Expect | Result |
|---|---|---|---|
| 12 | Sign in to a Matrix client with Stalwart | Name, permissions and host agree with the table; no "Unverified application" | |
| 13 | Remove the `spindle` grant on the Stalwart account page | The Matrix client stays signed in | |
| 14 | End that device on the Spindle account page | The Matrix client is signed out | |
| 15 | Sign in again | Stalwart asks for the passkey or password | |

If a check in 7, 10 or 13 shows that the app *was* signed out, the app has a new logout function:
correct [Sessions and sign-out](#sessions-and-sign-out).

**Before `password_login = false` in Spindle:** Spindle then needs `auth_time` in the ID token to
delete a device or an account. Stalwart v1.3.1 does not send it. Keep password login on.

## Sources

- Stalwart: [tokens](https://stalw.art/docs/auth/oauth/tokens/),
  [endpoints](https://stalw.art/docs/auth/oauth/endpoints/),
  [OidcProvider](https://stalw.art/docs/ref/object/oidc-provider/),
  [HTTP settings](https://stalw.art/docs/server/http/settings)
- Spindle: [delegated-auth.md](https://github.com/tuna-os/spindle/blob/main/docs/delegated-auth.md)
