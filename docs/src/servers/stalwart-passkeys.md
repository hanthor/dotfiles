# Stalwart: passkeys for daily sign-in

Decision record and runbook for [#499](https://github.com/hanthor/dotfiles/issues/499), 2026-12-24.
Status: **decided, not applied.** Only the owner can register the passkeys, on their own devices.

**Decision:** sign in every day with a passkey, and keep the password only in Bitwarden, as break-glass.
This page is about the owner's normal account, the Bitwarden item `id.reilly.asia (Stalwart SSO)`. For the
administrator, see [Stalwart administrator hardening](stalwart-admin-hardening.md#2-register-the-passkey-operator).

> **Do not change the hostname `id.reilly.asia`.** It is the RP ID (WebAuthn relying party ID) of every
> passkey. Stalwart takes it from its public URL, and a passkey works only for the RP ID it was made with.
> A new issuer hostname makes **every passkey useless**, for all accounts, and each one must be registered
> again with the password. Moving Stalwart to another host is safe if the name and the data stay the same.

The behaviour below comes from the Stalwart v1.3.1 source and change log. Nothing was tried on the live
server or with a real passkey.

## The password's role

| Option | Verdict |
|---|---|
| **Keep it in Bitwarden only, without TOTP** | **Chosen.** |
| Add TOTP to it | Not now. It helps if the password leaks, but the code would be in the same Bitwarden item, and it is one more thing to lose. It can be added later. |
| Remove it | **No.** Stalwart asks for the current password to register a passkey, and refuses accounts that have none. After a lost device, the owner could not add the replacement. |

- **Stalwart does not enforce "passkey-only".** The sign-in page continues to accept the password, so it
  must be long, random and used nowhere else. If it is not, change it before you start. A change
  disconnects all connected apps.
- Do not save the password in a browser, and do not type it for daily sign-in.
- A passkey is not a second factor: a passkey sign-in never asks for a TOTP code, also when TOTP is on.
- **Bitwarden must open without the lost device**, and without Stalwart. Make sure that you can sign in to
  it from a new device, with its second factor or recovery code.

## Register the passkeys (owner)

**Do this before step 4 of the [administrator hardening](stalwart-admin-hardening.md#4-close-the-admin-paths-on-the-public-listener-operator).**
That step closes the public account page, and a passkey cannot be registered on the tailnet URL. If the step
is already applied, [lift its rule](stalwart-admin-hardening.md#undo-and-rescue) for a moment.

Register three passkeys, so that the loss of one device leaves two:

| Passkey | Where to register it | Where to save it |
|---|---|---|
| `phone` | The phone's browser | The phone |
| `laptop` | The laptop's browser | The laptop, if it can store passkeys |
| `security-key` | Any computer | The roaming key. It needs a PIN or a fingerprint, because Stalwart requires user verification. |

For each one:

1. Open `https://id.reilly.asia/account` and sign in. The first time, use the password from Bitwarden.
2. Go to **Account › Credentials › Passkeys** and add one, with the name from the table.
3. Enter the current password and select **Create passkey**. Look at where the browser offers to save it:
   the Bitwarden extension can catch the request. A passkey in Bitwarden is lost together with the
   password if Bitwarden is lost, so at least the security key must be separate.
4. **Save** the form. Until then the passkey is not on the account.

If the laptop cannot store passkeys, use a second security key for it. Keep the backup key away from
the phone and the laptop.

**Check:** the page lists three passkeys.

## Check the sign-in (owner)

Use a private window each time, and select **Sign in with a passkey**. Do not use the password.
Write the date and the result in the last column.

| # | Do | Expect | Result |
|---|---|---|---|
| 1 | Sign in to `https://id.reilly.asia/account` with the phone | Signed in, with no password | |
| 2 | The same with the laptop | The same | |
| 3 | The same with the security key, on a computer that holds no other passkey | The same | |
| 4 | On the tailnet, open `https://life.home.reilly.asia` and sign in with Stalwart | The Frappe desk opens. This is also the check of the OAuth browser flow (authorization code). | |
| 5 | [The device flow](#device-flow) | The terminal prints `access_token` | |
| 6 | Sign in once with the password from Bitwarden | Works. This shows that the break-glass password is correct. | |

The issue also names `https://bihar.manatee-basking.ts.net:8444` for Frappe. Use `life.home.reilly.asia`
for check 4: it is the only redirect host in the [client record](bihar-sso.md#client-record).

### Device flow

tuna-auth will use this flow with the client `tuna-login`. **That client does not exist yet**, so this check
waits until it is [created](stalwart-dcr.md#pre-registered-clients-when-they-are-needed).

```bash
curl -s https://id.reilly.asia/auth/device -d client_id=tuna-login -d scope=openid | tee /tmp/device.json | jq
```

Open `verification_uri_complete` from the output, and approve it with a passkey. Then:

```bash
curl -s https://id.reilly.asia/auth/token -d client_id=tuna-login \
  -d grant_type=urn:ietf:params:oauth:grant-type:device_code \
  -d device_code="$(jq -r .device_code /tmp/device.json)" | jq 'keys'
rm /tmp/device.json
```

The second command prints only the names of the fields, not the tokens. Then remove the `Tuna login` entry
from the connected apps on the account page. Never approve a device code that you did not start yourself.

## When a device is lost

1. Sign in at `https://id.reilly.asia/account` with another passkey, or with the password.
2. Remove the passkey of the lost device. This also disconnects all connected apps, but it does not end the
   sessions in Frappe or Matrix: do the
   [lost device steps](stalwart-token-policy.md#sessions-and-sign-out) for those.
3. Register a passkey on the replacement. This needs the password.

**After step 4 of the administrator hardening**, the public account page is closed. Use
`https://bihar.manatee-basking.ts.net:8445/account`, where passkeys do not work: sign in with the password.
To register the replacement, lift the rule as [above](#register-the-passkeys-owner).

If the passkeys and the password are all lost, the administrator can set a new password for the account. If
Stalwart itself is down, see [Identity break-glass](identity-break-glass.md).

## Done when

- Checks 1 to 6 pass.
- Daily sign-in uses no password.
- The loss of any one device leaves two passkeys, and the password in Bitwarden.

## Sources

- Stalwart: [passkeys](https://stalw.art/docs/auth/authentication/passkeys/),
  [Passkey object](https://stalw.art/docs/ref/object/passkey/)
- Stalwart v1.3.1 source: `crates/common/src/auth/passkey`, `crates/jmap/src/registry/mapping/passkey.rs`
- [Token policy](stalwart-token-policy.md), [Secrets with Bitwarden](../bitwarden.md)
