# Stalwart brand

The look of the sign-in, consent and account pages at `https://id.reilly.asia` (Stalwart, namespace
`identity`, on [bihar](bihar.md)). Issue: [#500](https://github.com/hanthor/dotfiles/issues/500).

**Status: recorded, not applied; no Enterprise licence by maintainer decision ([#500](https://github.com/hanthor/dotfiles/issues/500)).**
Stalwart keeps these settings in its registry, not in a manifest. A merge changes nothing on the
server: an operator runs the script below, and exit code 3 is the expected outcome.

> **The name, logo, favicon and colours need a Stalwart Enterprise licence, which the maintainer
> decided not to buy just for the brand.** Without one, Stalwart stores these fields but its pages
> ignore them. Only the footer text, the redirect and the client names take effect. The recorded name,
> logo and colours stay for an easy revisit if a licence is ever wanted.

## What is recorded

The files are in [`home-k3s/bihar/stalwart-brand/`](https://github.com/hanthor/dotfiles/tree/master/home-k3s/bihar/stalwart-brand).
Change `brand.json`, not the admin UI: the next run of the script overwrites the fields below.

| Setting | Registry field | Value | Licence |
|---|---|---|---|
| Name | `Branding.displayName` | `reilly.asia` | Enterprise |
| Logo | `Branding.logo` | `logo.svg`, for light and dark | Enterprise |
| Favicon | `Branding.icon` | `icon.png`, made from `logo.svg` | Enterprise |
| Accent | `Branding.accentColor`, `accentColorDark` | Fern | Enterprise |
| Footer | `Branding.footerText` | `reilly.asia` | None |
| Landing page | `Http.redirectRoot` | `/account` | None |
| Consent names | `OAuthClient.description` | `frappe-life`: `Frappe life hub (bihar)`; `spindle`: `Matrix (reilly.asia)` | None |

`/account` is also the Stalwart default, and `https://id.reilly.asia/` already went there on
2026-12-24. The script keeps it that way.

### Accents

Stalwart has one accent for each mode. `accent` in `brand.json` selects it from these four, which are
the accents of [Fern](https://github.com/hanthor/fern-matrix/blob/main/src/style.css). Fern is that
app's default. The logo stays green with each accent.

| Accent | Light | Dark |
|---|---|---|
| Fern | `#35664f` | `#92c5a5` |
| Ocean | `#2f5d62` | `#8fc1c9` |
| Clay | `#a34a24` | `#d8976f` |
| Ochre | `#7a6116` | `#d3b95c` |

## Apply

`--dry-run` prints the wanted values. It needs no credential, CLI or network:

```bash
home-k3s/bihar/stalwart-brand/apply.py --dry-run
```

To apply, use a tailnet machine with `stalwart-cli` 2.0.2 or later. Each command, including the ones
that `apply.py` runs, asks for the password: it is in the Bitwarden item
`id.reilly.asia (Stalwart admin)`. Do not put it on the command line. No browser or consent page opens.
If one does, `STALWART_USER` is not set: deny the page and set it.

These commands work before and after the [registration block](stalwart-dcr.md). If TOTP is already on
for the administrator, the password alone does not work: use the
[temporary API key](stalwart-admin-hardening.md#temporary-api-key), skip the `unset` and
`STALWART_USER` lines, and delete the key when you are done.

Record the current values first, for the rollback:

```bash
export STALWART_URL=https://bihar.manatee-basking.ts.net:8445
unset STALWART_TOKEN STALWART_PASSWORD
export STALWART_USER=admin@reilly.asia

stalwart-cli get Branding --json
stalwart-cli get Http --json --fields redirectRoot
stalwart-cli query OAuthClient --json --fields id,clientId,description

home-k3s/bihar/stalwart-brand/apply.py
```

- **No sign-out is needed.** A user name and password make no OAuth grant, and the CLI stores no
  credential. `apply.py` stops if neither `STALWART_USER` nor `STALWART_TOKEN` is set.
- **It is safe to run again.** It sends only the fields that differ, and reloads the settings only
  after a change. A client that is not registered is skipped: run it again after you add the client.
- **Exit code 3 is expected (no Enterprise licence).** It means that the values are stored, but the
  pages do not show the fields that it lists. Nothing has to be undone.
- **If the update of `Branding` is forbidden,** the administrator role came from an older Stalwart and
  does not have `sysBrandingGet` and `sysBrandingUpdate`. Add them:
  [default roles on upgraded servers](https://stalw.art/docs/auth/authorization/permissions#default-roles-on-upgraded-servers).
- **If only the reload fails,** run `stalwart-cli create Action/ReloadSettings --json '{}'`. A second
  run of the script finds no difference and does not reload.

**Rollback:** set the recorded values again with `stalwart-cli update Branding --json '…'` (without
`id`), the same for `Http` and for `OAuthClient <id>`, then reload.

## Checks

Browsers keep the brand for 5 minutes: use a new private window. Write the date and result in the cell.
After the [administrator hardening](stalwart-token-policy.md#after-the-administrator-hardening), the
account page is `https://bihar.manatee-basking.ts.net:8445/account`, not the public one.

| Do | Expect | Phone, light | Phone, dark | Desktop, light | Desktop, dark |
|---|---|---|---|---|---|
| Open `https://id.reilly.asia/` | It goes to the account page or its sign-in | | | | |
| Look at the sign-in page | Stalwart default name, logo and colours show; the footer says `reilly.asia`. The button text is easy to read. | | | | |
| Sign in and look at the account page | Stalwart default accent and logo; the footer says `reilly.asia`. Nothing is cut off. | | | | |
| Sign in to `https://life.home.reilly.asia` | The consent page says `Frappe life hub (bihar)`, without "Unverified application" | | | | |
| Sign in to a Matrix client, after `spindle` is registered | The consent page says `Matrix (reilly.asia)` | | | | |

This no-licence outcome is the expected path (the script exits 3). Optional revisit, only if an
Enterprise licence is ever added: run the script again and expect the recorded `reilly.asia` name,
logo, favicon and Fern accent instead of the Stalwart defaults.

Consent shows only when there is no grant. To see it again, remove the entry of the app on the account
page. The [token policy](stalwart-token-policy.md#consent-screen) covers the rest of that page.

## How this was tested

On 2026-12-24, against a local Stalwart v1.3.2 without a licence, not against bihar: the apply, a second
run with no changes, the redirect and exit code 3. The pages with the brand on them were not seen,
because that needs a licence.
