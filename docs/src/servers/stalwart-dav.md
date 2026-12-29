# Stalwart: calendars and contacts

Runbook and decision record for [#502](https://github.com/hanthor/dotfiles/issues/502), 2026-12-24:
use the calendars (CalDAV) and contacts (CardDAV) of the Stalwart at `https://id.reilly.asia` on the
phone and the desktops.

**Status: not applied.** Stalwart already serves both. The Worker, DNS, phone and desktop steps are for
the owner. The [recommendation](#what-moves-and-what-stays) on Fastmail and Google is for the owner to confirm.

**In short:**

1. Add [two redirects](#worker-redirects) to the `reilly-asia` Worker, and [four DNS records](#dns-records).
2. Connect devices with an [app password for each](#app-passwords). No client that exists today can
   use OAuth with this server.
3. [Import a copy](#import) and try it. Move for real only when Stalwart has backups
   ([#505](https://github.com/hanthor/dotfiles/issues/505)).

**What was checked.** Server behaviour: the Stalwart v1.3.1 source, a throwaway local v1.3.1, and unauthenticated
requests to the live server. The Worker code: `wrangler dev`. Client behaviour: read in the source of
DAVx5, GNOME Online Accounts (GOA) and evolution-data-server (EDS), December 2026. **No phone or desktop was
connected**, and nothing was signed in to or changed on the live server.

## Discovery

| | Calendars | Contacts |
|---|---|---|
| Address | `https://id.reilly.asia/dav/cal` | `https://id.reilly.asia/dav/card` |
| `id.reilly.asia/.well-known/…` | `caldav`: 307 to `/dav/cal`, works today | `carddav`: 307 to `/dav/card`, works today |
| `reilly.asia/.well-known/…` | **Missing.** `GET` gives the homepage, `PROPFIND` gives 405 | The same |

So a client that is given `id.reilly.asia` works now. The two parts below make `reilly.asia` and
`james@reilly.asia` work too.

| | Worker redirects | DNS records (SRV and TXT) |
|---|---|---|
| Used by | Clients that ask the domain itself, and any client that finds no SRV record | DAVx5 and GOA, which look here first |
| Needs | A deploy of the homepage's Worker | Four records, no code |
| Weak point | Some clients refuse a redirect to another host. The planned tuna-desktop discovery is one. | Not every client reads SRV |

**Decision: do both.** They name the same server and do not conflict. The Worker comes first, because it
helps the most clients.

### Worker redirects

Add this to the `reilly-asia` Worker. It must run before anything else in `fetch`, for every method:
clients send `PROPFIND` and `OPTIONS` here, not only `GET`.

```js
const DAV_REDIRECTS = {
  "/.well-known/caldav": "https://id.reilly.asia/dav/cal",
  "/.well-known/carddav": "https://id.reilly.asia/dav/card",
};

function davRedirect(request) {
  const path = new URL(request.url).pathname.replace(/\/$/, "");
  const location = DAV_REDIRECTS[path];
  if (!location) return null;
  return new Response(null, {
    status: 308,
    headers: { Location: location, "Cache-Control": "max-age=3600" },
  });
}

export default {
  async fetch(request, env) {
    const redirect = davRedirect(request);
    if (redirect) return redirect;
    // … the existing code of the Worker, for example:
    return env.ASSETS.fetch(request);
  },
};
```

- **308, not 301.** Both are permanent, but 308 also says that the method must not change.
- **If the Worker has static assets with the single-page fallback**, a browser that opens the address still
  gets the homepage, because the assets answer first. Send these paths to the code in the Wrangler
  configuration. Keep the other `assets` settings, and any paths that are already in the list:

  ```jsonc
  "assets": {
    "run_worker_first": ["/.well-known/caldav*", "/.well-known/carddav*"]
  }
  ```

- Leave `/.well-known/matrix/client` as it is. Matrix clients need it.

**Undo:** deploy the previous version of the Worker. Clients can keep a redirect for an hour.

### DNS records

In the Cloudflare zone `reilly.asia`:

```text
_caldavs._tcp.reilly.asia.   3600 IN SRV 0 1 443 id.reilly.asia.
_caldavs._tcp.reilly.asia.   3600 IN TXT "path=/dav/cal"
_carddavs._tcp.reilly.asia.  3600 IN SRV 0 1 443 id.reilly.asia.
_carddavs._tcp.reilly.asia.  3600 IN TXT "path=/dav/card"
```

Do not add `_caldav` or `_carddav`, without the `s`: those mean plain HTTP. **Undo:** delete the four records.

### Autoconfig: not now

Stalwart can also serve the two mail autoconfiguration documents, which list calendars and contacts:
`/.well-known/autoconfig/mail/config-v1.1.xml` (Thunderbird style) and
`/.well-known/user-agent-configuration.json` (PACC). By default both also advertise IMAP and SMTP on
`id.reilly.asia`, and `reilly.asia` has no mail yet. Publish them with the mail work,
[#503](https://github.com/hanthor/dotfiles/issues/503).

## Check the discovery

Any computer can run these. The redirects:

```bash
for p in caldav carddav; do for m in GET PROPFIND; do
  curl -s -o /dev/null -w "%{http_code} %header{location}  $m $p\n" -X $m "https://reilly.asia/.well-known/$p"
done; done
```

| | Status | `Location` |
|---|---|---|
| `caldav`, both methods | 308 | `https://id.reilly.asia/dav/cal` |
| `carddav`, both methods | 308 | `https://id.reilly.asia/dav/card` |
| Before the change | 200 for `GET`, 405 for `PROPFIND` | None |

`%header{…}` needs curl 7.84 or later. The whole path, without signing in:

```bash
curl -s -o /dev/null -w '%{http_code} %{url_effective}\n' -L -X PROPFIND https://reilly.asia/.well-known/caldav
curl -s -o /dev/null -w '%{http_code}\n' https://reilly.asia/.well-known/matrix/client
```

Expect `401 https://id.reilly.asia/dav/cal` (Stalwart asks for a sign-in; no `Location`), then `200`.

The DNS records. Each answer has status 200, no `Location`, and the text in the comment:

```bash
q() { curl -s -H 'accept: application/dns-json' "https://cloudflare-dns.com/dns-query?name=$1._tcp.reilly.asia&type=$2"; echo; }
q _caldavs SRV    # 0 1 443 id.reilly.asia.
q _carddavs SRV   # 0 1 443 id.reilly.asia.
q _caldavs TXT    # path=/dav/cal
q _carddavs TXT   # path=/dav/card
```

## App passwords

Use one app password for each device, so that a lost phone can be cut off alone. An app password is
needed as soon as the account has an authenticator code: the normal password then gets `402` from CalDAV.

Limit it to calendars and contacts. One without limits also opens mail and the account's other data, and it
skips the second factor. An account can have five app passwords unless its quota says otherwise.

1. Sign in as `james@reilly.asia` on the account page, `https://bihar.manatee-basking.ts.net:8445/account`.
   The tailnet page works before and after the [administrator hardening](stalwart-admin-hardening.md),
   but needs its [step 0](stalwart-admin-hardening.md#0-prepare-operator).
2. Add an API key under **Account › Credentials › API Keys**, with an expiry of tomorrow. It must be a key of
   `james`, not of the administrator: a new app password belongs to the account that creates it.
3. On a tailnet computer with `stalwart-cli` and `jq`:

   ```bash
   export STALWART_URL=https://bihar.manatee-basking.ts.net:8445
   unset STALWART_USER STALWART_PASSWORD
   read -rs STALWART_TOKEN && export STALWART_TOKEN

   dav_password() {  # usage: dav_password NAME EXPIRY [permission to leave out]
     stalwart-cli describe Permission |
       grep -oE '^ *(authenticate|calendarSchedulingSend|dav[A-Za-z]+)\b' | tr -d ' ' |
       grep -v -e '^davFile' -e "^${3:-none}\$" | sort -u |
       jq -Rnc --arg name "$1" --arg expiry "$2" '{description: $name, expiresAt: $expiry,
         permissions: {"@type": "Replace", permissions: ([inputs | {(.): true}] | add)}}' |
       stalwart-cli create AppPassword --file /dev/stdin
   }

   dav_password "Phone (DAVx5)" 2027-12-31T00:00:00Z
   dav_password "Desktop NAME (GOA)" 2027-12-31T00:00:00Z
   dav_password "Import" 2027-01-31T00:00:00Z calendarSchedulingSend
   ```

4. Each secret (`app_…`) is shown once. Put it directly in the device, or in Bitwarden.
5. Delete the API key on the account page, and run `unset STALWART_TOKEN`.

**Check** each one. curl asks for the password, so it stays out of the shell history:

```bash
for p in cal card; do
  curl -s -o /dev/null -w "%{http_code} $p\n" -u james@reilly.asia -X PROPFIND -H 'Depth: 0' "https://id.reilly.asia/dav/$p"
done
```

Expect `207` twice, with no `Location`. `401` is a wrong password. `402` means that the normal password was used.

**Do this check before you use the password in GNOME**, which does not notice a wrong one
([below](#gnome-online-accounts)). A device that keeps trying a wrong password can also get its address
[banned](stalwart-token-policy.md#rate-limits), which stops every sign-in from that network.

**Undo:** delete the app password on the account page. The device loses access.

## Clients

| Client | Sign-in | Why |
|---|---|---|
| DAVx5 (Android) | **App password** | It has OAuth only for Google and Fastmail |
| GNOME Online Accounts, "Calendar, Contacts and Files" | **App password** | Its form takes only a user name and password |
| tuna-desktop OAuth provider | **OAuth**, when it exists | [Not built yet](#tuna-desktop-oauth-provider) |
| iPhone, if it is ever needed | App password | Its CalDAV and CardDAV accounts take a password. Not checked. |

Stalwart itself is ready for OAuth. In the local test, a token with only the calendar and contacts scopes
could read and write calendars, and got 403 for files. Only the clients are missing.

### DAVx5

- [ ] Add account › **Login with email address**: `james@reilly.asia` and the phone's app password. This
      needs the Worker or the DNS records. Without them, use **Login with URL and user name**, with
      `https://id.reilly.asia` and `james@reilly.asia`.
- [ ] Use `james@reilly.asia` as the account name. Android writes it as the organizer of new events.
- [ ] Select the calendars and the address book, and allow the battery exception that DAVx5 asks for.
- [ ] Make an event and a contact on the phone, then see both on the desktop.

### GNOME Online Accounts

- [ ] [Check the app password](#app-passwords) with curl first. GOA tests an account only with an `OPTIONS`
      request, and Stalwart answers that without a sign-in. **GOA therefore accepts a wrong password**, and
      the calendar stays empty later.
- [ ] Settings › Online Accounts › **Calendar, Contacts and Files**. Server address `id.reilly.asia`, user
      name `james@reilly.asia`, and the desktop's app password.
- [ ] Turn **Files** off for the account. The app password does not allow it.
- [ ] Open GNOME Calendar and Contacts. Make one event and one contact, and see them on the phone.
- [ ] Repeat on each desktop, with its own app password.

### tuna-desktop OAuth provider

The provider of
[accounts-sso.md phase 1b](https://github.com/tuna-os/tuna-desktop/blob/main/docs/design/accounts-sso.md#phase-1b-one-sign-in-for-a-server-new-3-to-4-weeks)
cannot be tried yet: its discovery and its OAuth mail provider still "remain" there. What this server and
the current sources already say about it:

- **EDS needs a patch.** The design asks whether EDS sets up calendars for a provider type that it does not know.
  It does not: `gnome_online_accounts_get_backend_name()` has a fixed list, and any other type gets no
  backend. The new type must be mapped to `webdav`, like `owncloud`.
- **It needs the DNS records.** Its discovery follows no redirect to another host, so the Worker alone is
  not enough.
- **It needs a fixed client ID** when [client registration is refused](stalwart-dcr.md). The client
  `tuna-accounts` [is described there](stalwart-dcr.md#pre-registered-clients-when-they-are-needed).
- **After 14 idle days it must sign in again**, under the [token policy](stalwart-token-policy.md#lifetimes).

When it is built, check with it, on a test account first:

- [ ] The sign-in page shows "Tuna Accounts", without "Unverified application", and asks only for mail,
      calendars and contacts.
- [ ] The calendars and contacts appear in GNOME Calendar and Contacts, and changes go both ways.
- [ ] They still sync after an hour. This proves the token refresh.
- [ ] Removing the account removes its entry from the connected apps on the account page.

The calendar address must accept its token (`$TOKEN`, from GOA's `GetAccessToken`): expect `207`, no `Location`.

```bash
curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $TOKEN" -X PROPFIND -H 'Depth: 0' https://id.reilly.asia/dav/cal
```

Then replace the app password of each desktop with it, and delete that password.

## What moves and what stays

**Recommended default, for the owner to confirm.** It was made without seeing which calendars exist.

| Data | Recommendation | Why |
|---|---|---|
| Personal calendars without guests | **Move to Stalwart** | Nothing else depends on them |
| Contacts | **Move to Stalwart** | One list for phone and desktops. The cost: Fastmail's address completion uses its own copy, which becomes old. |
| Calendars with invitations | **Stay**, until mail works ([#503](https://github.com/hanthor/dotfiles/issues/503)) | Invitations and answers travel by mail, and `reilly.asia` has none |
| Calendars shared with others, or owned by others | **Stay** at Google or Fastmail | Everybody else would need an account here |
| Holidays and other subscriptions | **Do not import** | Subscribe to them in the client |
| Mail | **Stays** at its provider | Not part of this. See #503. |

The phone and the desktops can show Google, Fastmail and Stalwart side by side, so this needs no single
switch day. Google and Fastmail accounts can keep the OAuth sign-in that DAVx5 has for both and GOA has for Google.

**Do not make Stalwart the only copy before [#505](https://github.com/hanthor/dotfiles/issues/505) is done**, with a
restore that was tried. If bihar is off, devices show what they synced last, and changes wait.

## Import

Import into new collections, not into the default ones. Then a bad import is undone with one command.

1. **Export.** Keep these files.
   - Google Calendar, on a computer: Settings › Import & export › Export. It gives a zip with one `.ics` for
     each calendar. Google Contacts: Export › vCard.
   - Fastmail: Settings › Calendars › Export for each calendar, and the vCard export for contacts.
2. **Prepare**, on a tailnet computer. The tailnet address has no
   [request limit](stalwart-token-policy.md#rate-limits), and an import sends one request for each item. Use the
   **Import** app password. It cannot send mail: with an unlimited one, Stalwart **mails an invitation to
   the guests** of each future meeting that you organize.

   ```bash
   export DAV=https://bihar.manatee-basking.ts.net:8445/dav WHO=james%40reilly.asia
   read -rs DAV_PASSWORD && export DAV_PASSWORD
   dav() { curl -s -o /dev/null -w '%{http_code}\n' -K <(printf 'user = "james@reilly.asia:%s"\n' "$DAV_PASSWORD") "$@"; }

   dav -X MKCALENDAR "$DAV/cal/$WHO/personal/"   # 201
   dav -X MKCOL -H 'Content-Type: application/xml' "$DAV/card/$WHO/people/" -d '<mkcol xmlns="DAV:"
     xmlns:C="urn:ietf:params:xml:ns:carddav"><set><prop><resourcetype><collection/><C:addressbook/></resourcetype>
     <displayname>People</displayname></prop></set></mkcol>'   # 201
   ```

3. **Load** with [vdirsyncer](https://vdirsyncer.pimutils.org/) (tested with 0.21.0). A plain upload of the file fails with
   412, because CalDAV wants one event in each file. Put **copies** of the exports in `~/dav-import` as
   `calendar.ics` and `contacts.vcf`, with this file as `~/dav-import/config`:

   ```ini
   [general]
   status_path = "~/dav-import/status/"

   [pair calendar]
   a = "calendar_file"
   b = "calendar_dav"
   collections = null

   [storage calendar_file]
   type = "singlefile"
   path = "~/dav-import/calendar.ics"

   [storage calendar_dav]
   type = "caldav"
   url = "https://bihar.manatee-basking.ts.net:8445/dav/cal/james%40reilly.asia/personal/"
   username = "james@reilly.asia"
   password.fetch = ["command", "printenv", "DAV_PASSWORD"]

   [pair contacts]
   a = "contacts_file"
   b = "contacts_dav"
   collections = null

   [storage contacts_file]
   type = "singlefile"
   path = "~/dav-import/contacts.vcf"

   [storage contacts_dav]
   type = "carddav"
   url = "https://bihar.manatee-basking.ts.net:8445/dav/card/james%40reilly.asia/people/"
   username = "james@reilly.asia"
   password.fetch = ["command", "printenv", "DAV_PASSWORD"]
   ```

   ```bash
   vdirsyncer -c ~/dav-import/config discover
   vdirsyncer -c ~/dav-import/config sync
   ```

   vdirsyncer syncs both ways, so run it once and then stop. A second run also copies later changes and deletions.
   For another calendar, use a new collection name and an empty `~/dav-import`.
4. **Compare the numbers.** The two lines of each pair must be equal:

   ```bash
   count() { curl -s -K <(printf 'user = "james@reilly.asia:%s"\n' "$DAV_PASSWORD") -X PROPFIND -H 'Depth: 1' "$1" | grep -oE "\.$2</D:href>" | wc -l; }
   grep '^UID' ~/dav-import/calendar.ics | sort -u | wc -l; count "$DAV/cal/$WHO/personal/" ics
   grep -c '^BEGIN:VCARD' ~/dav-import/contacts.vcf;        count "$DAV/card/$WHO/people/" vcf
   ```

   Also look at one repeating event, one all-day event and one contact with a photo.
5. **Clean up.** Delete the Import app password on the account page, `~/dav-import`, and run `unset DAV_PASSWORD`.

**Undo:** `dav -X DELETE "$DAV/cal/$WHO/personal/"`, and the same for `card/…/people/`. Expect `204`.
This deletes the collection and everything in it.

## Cutover

1. **Trial, two weeks.** Connect the phone and one desktop, and import a copy. The old provider stays the real one.
2. **Decide**, when #505 is done and the trial had no lost or double items. Delete the trial collections, export again
   and import again, so that nothing from the two weeks is missing.
3. **Switch.** Make the Stalwart calendar and address book the default for new items on each device, and hide the old
   ones. Do not delete them.
4. **After three months** without a problem, delete the old copies, or keep them as an archive.

**To go back**, make the old provider the default again and copy the newer items by hand.
