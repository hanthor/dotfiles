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
  Examine the connected apps on `https://id.reilly.asia/account` every three months (the
  [tailnet page](#after-the-administrator-hardening) after the hardening).
- **Each sign-in makes its own grant**, so one app can have many entries there. Stalwart removes
  the idle ones only at a later sign-in. To disconnect an app, remove **every** entry with its name.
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
| `revocation_endpoint` (`/auth/revoke`), or removal of one entry on the account page | That one grant, with its access and refresh tokens, immediately | The app's other grants, the session in Frappe or Spindle |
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
passkey of the device) on the account page ([tailnet](#after-the-administrator-hardening) after the
hardening), end all sessions of the user in Frappe, and end the devices in Spindle.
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
  can choose any name. **Deny a known name that has the label**, with one exception:
- **Exception, only before the [registration block](stalwart-dcr.md): `Stalwart CLI`.** The browser
  sign-in of `stalwart-cli` registers a client, so its page always shows "Unverified application",
  and it asks for full access. On this page only [check 14](#revocation-of-a-live-token) uses it.
  Approve it only if you started the command yourself a moment ago, the page is the link that the
  command opened, and "You will be sent back to" shows `127.0.0.1` with a port. Deny it in all other
  cases, also when no host is shown (a device code). **After the block, always deny it:** no step
  needs that page.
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
  are not limited, and these limits protect only the public path. After the
  [client-IP rollout](stalwart-client-ip.md#rollout), only the kubelet probe is exempt, and each
  tailnet device has its own counter.
- **These limits are not the protection against password guessing.** That is
  `Security.authBanRate` (default: 100 failures in a day, then a ban of the IP). Keep it on.

A refused request gets HTTP 429 and logs `limit.too-many-requests`.

## After the administrator hardening

The [administrator hardening](stalwart-admin-hardening.md) and the
[registration block](stalwart-dcr.md) change how this page is used. This policy and the registration
block can be applied in either order. Only check 14 must come before the block, and before step 3 of
the hardening.

- **CLI, after the registration block:** no change. The commands in [Apply](#apply) use the user name
  and password, which need no client registration.
- **CLI, after TOTP is on** (step 1 of the hardening): the password alone no longer works. Use the
  [temporary API key](stalwart-admin-hardening.md#temporary-api-key) and do not set `STALWART_USER`.
- **Account page:** step 4 of the hardening stops `https://id.reilly.asia/account`. Use
  `https://bihar.manatee-basking.ts.net:8445/account` for every account.

## Apply

These commands work before and after the [registration block](stalwart-dcr.md). If TOTP is already on
for the administrator, use the API key as in
[After the administrator hardening](#after-the-administrator-hardening) and skip the `STALWART_USER`
line.

Use a tailnet machine with `stalwart-cli` 2.0.2 or later. Each command asks for the password: it is in
the Bitwarden item `id.reilly.asia (Stalwart admin)`. Do not put it on the command line. No browser
or consent page opens. If one does, `STALWART_USER` is not set: deny the page and set it.

The script `home-k3s/bihar/stalwart-token-policy/apply.py` does steps 1 to 3 below and the
`OAuthClient` corrections of the first manual step. Its values are in `policy.json` next to it.
`--dry-run` prints them and needs no credential, CLI or network. Without it, the script prints the
current values (keep that output for the rollback), sends only the fields that differ, reloads the
settings on every run, and reads them again. It stops if neither `STALWART_USER` nor
`STALWART_TOKEN` is set, so the CLI never opens a browser sign-in. It is safe to run again, and a
run after a failed reload loads the stored values. A client that is not registered is skipped. The
registry stores a set such as `grantTypes` as a map of its members, for example
`{"authorizationCode": true}`, and an empty set as `{}`. The rollback output shows them that way. Exit code 3 means that the server does not show a value, or that a
`redirectUris` host or `logo` is wrong: the script reports those and does not change them.

```bash
export STALWART_URL=https://bihar.manatee-basking.ts.net:8445
export STALWART_USER=admin@reilly.asia

home-k3s/bihar/stalwart-token-policy/apply.py --dry-run
home-k3s/bihar/stalwart-token-policy/apply.py
```

The script does not set Frappe's *Session Expiry*, end the Frappe sessions or do the [checks](#checks).
The status above stays "decided, not applied" until an operator has done those and written the results.

**Manual fallback**, the same changes by hand:

```bash
export STALWART_URL=https://bihar.manatee-basking.ts.net:8445
export STALWART_USER=admin@reilly.asia

# 1. Record the current values, for the rollback. Without --fields, query omits most of them.
stalwart-cli get OidcProvider --json --fields accessTokenExpiry,refreshTokenExpiry,idTokenExpiry,userCodeExpiry,authCodeExpiry,clientMetadataDocuments
stalwart-cli get Http --json --fields rateLimitAnonymous,rateLimitAuthenticated
stalwart-cli query OAuthClient --json --fields id,clientId,description,logo,scopes,grantTypes,redirectUris,postLogoutRedirectUris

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

Keep the output of step 1 until the checks are done. Then, by hand:

1. In the admin UI, correct the `OAuthClient` fields of `frappe-life` and `spindle`. Check 2 lists
   the values. `apply.py` already sets all of them except `redirectUris` and `logo`.
2. In Frappe, record *Session Expiry (idle timeout)* from System Settings, then set it to `24:00`.
3. End the Frappe sessions that are open. Each session keeps the limit it got at sign-in, so an old
   one can continue with the old limit. This signs out all Frappe users:

   ```bash
   kubectl --context karnataka-k3s -n life exec deploy/frappe -c backend -- \
     bench --site life execute frappe.sessions.clear_all_sessions
   ```

There is no CLI sign-out at the end: a user name and password make no OAuth grant, and the CLI stores
nothing. Only check 14 makes a grant, and it has its own sign-out. If you used the temporary API key,
delete it when the checks are done too.

**Do not change `encryptionKey` or `signatureKey` in this procedure.** A new encryption key signs
out all apps.

**Rollback:** set the recorded values again, without `id`: `stalwart-cli update OidcProvider --json
'…'`, the same for `Http`, and `stalwart-cli update OAuthClient <id> --json '…'` for each client.
Then reload. Set the recorded session expiry again in Frappe.

## Checks

Write the date and the result in the last column.

### Settings

| # | Do | Expect | Result |
|---|---|---|---|
| 1 | The two `stalwart-cli get` commands from [Apply](#apply), step 1 | The policy values. These are the stored values: check 4 shows that the reload loaded them. | |
| 2 | The `stalwart-cli query OAuthClient` command from Apply, step 1 | See [the client values](#client-values) | |
| 3 | `curl -s https://id.reilly.asia/.well-known/openid-configuration` | `id_token_signing_alg_values_supported` is `["ES256"]` | ES256 on 2026-12-24 |
| 4 | From a public address, run [the rate-limit command](#rate-limit-command) | About 60 × `200` and 70 × `429`. About 100 × `200` means that the old limit is still active. | |
| 5 | Immediately after check 4, in the same clock minute, sign in from a different public address | Works. The counters are separate. | |

#### Rate-limit command

Use a computer on a phone hotspot, with the tailnet off. Nothing else on that address must use
`id.reilly.asia` at the time.

```bash
sleep $((65 - $(date +%s) % 60)); date +%T
curl -s -o /dev/null -w '%{http_code}\n' 'https://id.reilly.asia/auth/jwks.json?n=[1-130]' | sort | uniq -c
date +%T
```

Stalwart counts in clock minutes, not from the first request. The `sleep` thus waits until just after
a full minute. The two times must be in the same minute: if they are not, the count can be as high as
120 × `200`, which shows nothing. Then do it again.

#### Client values

| Field | `frappe-life` | `spindle` |
|---|---|---|
| `description` | `Frappe life hub (bihar)` | `Matrix (reilly.asia)` |
| `grantTypes` | Only `authorizationCode` and `refreshToken` | The same |
| `scopes` | Empty | Empty |
| `redirectUris` | Only host `life.home.reilly.asia` | Only host `auth.reilly.asia` |
| `postLogoutRedirectUris` | Empty | Empty |
| `logo` | Empty, or a `data:image/` URI | The same |

If `spindle` is not registered yet, do its column with the [Spindle](#spindle) checks.

### Frappe

Use the owner's SSO account in the browser. The grant query runs as the admin, with the same
`STALWART_URL` and `STALWART_USER` as in [Apply](#apply). **Without
`--where accountId=…` it lists only the admin's own grants**, so first get the `id` of the
owner's SSO account and put it in `OWNER_ID`:

```bash
stalwart-cli query Account --json --fields id,emailAddress
OWNER_ID=…
```

The grant query:

```bash
stalwart-cli query OAuthGrant --where "accountId=${OWNER_ID:?}" --json \
  --fields id,accountId,clientId,clientName,createdAt,lastUsedAt
```

| # | Do | Expect | Result |
|---|---|---|---|
| 6 | In a private window, sign in to `https://life.home.reilly.asia` with Stalwart | The consent screen agrees with the table, if it shows | |
| 7 | The grant query | One or more grants with `clientId` `frappe-life` and the owner's `accountId`. The newest `createdAt` is the time of check 6. | |
| 8 | On `https://id.reilly.asia/account` ([tailnet page](#after-the-administrator-hardening) after the hardening), remove **every** `Frappe life hub (bihar)` entry, then do the grant query again. Check 7 must have passed: if not, an empty result shows nothing. | No `frappe-life` grant is left. Frappe is **still signed in**. | |
| 9 | Sign out in Frappe, then open `/app` | The Frappe sign-in page | |
| 10 | Sign in with Stalwart again | Stalwart asks for the passkey or password, **and** for consent (8 removed all the grants) | |
| 11 | Open `https://id.reilly.asia/auth/logout` | "You have been signed out". Frappe is still signed in. | |
| 12 | `kubectl --context karnataka-k3s -n life exec deploy/frappe -c backend -- bench --site life execute frappe.sessions.get_expiry_period` | `24:00:00`. `240:00:00` means that the setting is empty. | |
| 13 | With a sign-in made **after** the change (check 10), close all Frappe tabs but keep the private window open. After more than 24 hours, open `/app`. | The Frappe sign-in page | |

### Revocation of a live token

Frappe keeps no Stalwart token, so use the CLI, which does after a browser sign-in. Its grant belongs
to the admin account, so it is not on the owner's account page.

**Do this check before the [registration block](stalwart-dcr.md) and before step 3 of the
[administrator hardening](stalwart-admin-hardening.md).** It is the only step on this page that needs
client registration, which the block refuses. Step 3 refuses the administrator at both public pages that
the check uses. A password or an API key cannot replace the browser sign-in, because the check is about
an OAuth grant. If the block or step 3 is already applied, write "not possible" as the result.

Use a separate terminal, without `STALWART_USER`, so that the CLI signs in through the browser. The first
`logout` removes an older saved sign-in. Approve the consent page only under the conditions of the
`Stalwart CLI` exception in [Consent screen](#consent-screen).

```bash
export STALWART_URL=https://bihar.manatee-basking.ts.net:8445
unset STALWART_USER STALWART_PASSWORD STALWART_TOKEN
stalwart-cli logout
stalwart-cli get Http   # opens the browser sign-in; run it again for the check
```

After the check, run `stalwart-cli logout` in that terminal. If the CLI signed in again, that grant has
full access.

| # | Do | Expect | Result |
|---|---|---|---|
| 14 | **Only before the registration block.** Sign in with the commands above. Then sign in to `https://id.reilly.asia/account` as the admin and remove **every** `Stalwart CLI` entry. Run `stalwart-cli get Http` again less than 10 minutes after the CLI sign-in, before its access token expires. | The command fails or asks for a new sign-in | |

### Spindle

Do these after the Stalwart sign-in is on in Spindle
([#501](https://github.com/hanthor/dotfiles/issues/501)).

| # | Do | Expect | Result |
|---|---|---|---|
| 15 | Sign in to a Matrix client with Stalwart | Name, permissions and host agree with the table; no "Unverified application" | |
| 16 | On the Stalwart account page ([tailnet page](#after-the-administrator-hardening) after the hardening), remove **every** `Matrix (reilly.asia)` entry | The Matrix client stays signed in | |
| 17 | End that device on the Spindle account page | The Matrix client is signed out | |
| 18 | Sign in again | Stalwart asks for the passkey or password, **and** for consent (16 removed all the grants) | |

If check 8, 11 or 16 shows that the app *was* signed out, the app has a new logout function:
correct [Sessions and sign-out](#sessions-and-sign-out).

**Before `password_login = false` in Spindle:** Spindle then needs `auth_time` in the ID token to
delete a device or an account. Stalwart v1.3.1 does not send it. Keep password login on.

## Sources

- Stalwart: [tokens](https://stalw.art/docs/auth/oauth/tokens/),
  [endpoints](https://stalw.art/docs/auth/oauth/endpoints/),
  [OidcProvider](https://stalw.art/docs/ref/object/oidc-provider/),
  [HTTP settings](https://stalw.art/docs/server/http/settings)
- Spindle: [delegated-auth.md](https://github.com/tuna-os/spindle/blob/main/docs/delegated-auth.md)
