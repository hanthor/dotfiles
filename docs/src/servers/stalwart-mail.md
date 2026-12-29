# Stalwart: mail for reilly.asia

Decision record for [#503](https://github.com/hanthor/dotfiles/issues/503), 2026-12-24.
Status: **recommended, not applied**. A merge of this page changes no DNS record, listener or host.
The issue stays open until the steps in [Order of work](#order-of-work) are done.

**Recommendation:**

- **Inbound:** spindle takes port 25 and passes the bytes over the tailnet to Stalwart on bihar, with a
  PROXY v2 header. No second mail server.
- **Outbound:** everything goes through a smarthost. Start with SMTP2GO; Amazon SES is the second choice.
- **Reading and sending mail:** over the tailnet only. Port 25 is the only new public port.
- **Not before** the off-host backup in [#505](https://github.com/hanthor/dotfiles/issues/505) exists and a
  restore has worked. Today, losing bihar's disk would lose all mail.

## What is known

| Fact | Source |
|---|---|
| `reilly.asia` has **no MX and no SPF record**. `_dmarc` is `v=DMARC1; p=none`. There is no MTA-STS or TLS-RPT record. | Public DNS, 2026-12-24 |
| So no provider receives mail for this domain now. "Migration" means moving mail and logins from the owner's present address at some other domain. | Follows from the above |
| Oracle blocks **outbound** port 25 for tenancies made after 2021-06-23, unless it grants an exemption. The block does not cover inbound. | [Oracle release note](https://docs.oracle.com/en-us/iaas/releasenotes/changes/f7e95770-9844-43db-916c-6ccbaf2cfe24/) |
| spindle's address has no reverse DNS name, so mail sent directly from it would be distrusted anyway. | Public DNS, 2026-12-24 |

Statements marked *tested* below were tried on 2026-12-24 on a throwaway Stalwart v1.3.2 with
`stalwart-cli` v2.0.2 and a dummy smarthost. The live server was not touched. HAProxy, `tailscale serve`,
Caddy, real certificates and the real smarthosts were **not** tried.

## Inbound path

| Option | Verdict |
|---|---|
| **spindle relays port 25 to bihar** | **Chosen.** Same path as `id.reilly.asia`, no cost, and no mail is stored on spindle. Stalwart sees the sender's real address, which SPF and spam checks need. |
| Dedicated MX on another server | A second mail server to patch, secure and back up. It helps only when bihar is down, and senders already queue and retry then, usually for days. |
| Cloudflare Email Routing | Forwards to another mailbox or to a Worker. Its documentation offers no delivery to our own SMTP server. |
| Port 25 straight to the home connection | Exposes the home address, and it may change or be blocked. |
| Hosted mailbox instead of Stalwart | The least work and the best uptime. Take this if mail must keep working while bihar is off for days. |

If bihar or spindle is down, mail is late, not lost, as long as it returns within the senders' retry time.

```
sender ─▶ mx.reilly.asia:25 ─▶ spindle HAProxy ─ PROXY v2 ─▶ bihar `tailscale serve --tcp=2525` ─▶ listener smtp-proxy
```

spindle's Caddy image does not forward plain TCP, so use HAProxy:

```
defaults
  mode tcp
  timeout connect 10s
  timeout client 10m
  timeout server 10m

frontend smtp
  bind :25
  default_backend stalwart

backend stalwart
  server bihar 100.103.44.48:2525 send-proxy-v2
```

- Run it with `network_mode: host`. Docker's port publishing can hide the sender's address.
- Open TCP 25 in spindle's `iptables` INPUT chain **and** in the OCI security list.
- TLS stays between the sender and Stalwart. HAProxy never sees the content after STARTTLS.
- Add the container and the firewall rule to the [spindle kit](spindle-vps/README.md), not only to the host.

### The port in the PROXY header must be 25

Stalwart's default rules decide by `local_port`, and take it **from the PROXY header**, not from the socket
(*tested*, on a listener bound to 2525):

| Destination port in the header | Result |
|---|---|
| 25 | Local recipients are accepted without a login, and SPF, DKIM and DMARC are checked |
| 2525 | `503 5.5.1 You must authenticate first`: all inbound mail fails |

The HAProxy setup above should send 25. A forwarder that listens on another port would not.

## Listeners

The mail listeners were removed on 2026-12-17. Create only `smtp-proxy` and `submissions`, plus `imaps` if needed:

| Listener | Port | PROXY trust | Reached by |
|---|---|---|---|
| `smtp-proxy` | 2525 | The same networks as `http-proxy` | spindle only |
| `submissions` | 465, implicit TLS | See below | Tailnet |
| `imaps` | 993, implicit TLS | See below | Tailnet, only if a mail app needs IMAP |

Leave out 995 (POP3) and 4190 (ManageSieve). JMAP already works on the existing HTTP listeners.

```bash
# Look first, and copy overrideProxyTrustedNetworks from http-proxy.
stalwart-cli query NetworkListener --json
stalwart-cli get NetworkListener <http-proxy-id> --json

stalwart-cli create NetworkListener --json '{"name":"smtp-proxy","protocol":"smtp",
  "bind":{"[::]:2525":true},"overrideProxyTrustedNetworks":{"<network from http-proxy>":true}}'
stalwart-cli create NetworkListener --json '{"name":"submissions","protocol":"smtp",
  "bind":{"[::]:465":true},"implicitTls":true}'
```

- For the CLI sign-in, see the [administrator hardening](stalwart-admin-hardening.md#temporary-api-key).
- Listeners load only when Stalwart restarts. SSO is down for that moment.
- The Service and Deployment need the new ports, through the cluster's git repository. `tailscale serve` on
  bihar needs one TCP forward for each.
- **Trusted networks must send the header.** Without it, Stalwart drops the connection (*tested*). So one
  listener cannot serve both spindle and direct clients.
- **Without PROXY, all tailnet mail apps look like one address**, and Stalwart's bans are per address. One
  app with an old password could block the others. `tailscale serve` has a
  [`--proxy-protocol`](https://tailscale.com/kb/1242/tailscale-serve) option: use it for 465 and 993, with
  the same trusted networks, if bihar's version has it.

### Who can send a false header

Anything that reaches port 2525 can claim any sender address, and so pass SPF for a domain it does not own.
This is the [gap already found on port 8446](stalwart-dcr.md#close-the-loopback-gap), with the same two fixes:

- the NetworkPolicy there also covers 2525, because it lets pods reach only 8080;
- the tailnet access rule must let **only spindle** reach `100.103.44.48:2525`.

A false header does not make an open relay. With the address `127.0.0.1`, an outside recipient still got
`550 5.7.1 Relay not allowed`. The port 25 path also refuses `AUTH` (both *tested*).

## Outbound smarthost

| Option | Cost | For | Against |
|---|---|---|---|
| **SMTP2GO** | [Free to 1,000 a month](https://www.smtp2go.com/pricing/), each recipient counts | **Chosen.** Enough for one person. Personal mail is allowed. | A new account. [Its terms](https://www.smtp2go.com/terms/) forbid auto-forwarding other people's mail. |
| Amazon SES | [$0.10 per 1,000](https://aws.amazon.com/ses/pricing/) | The AWS account exists | [Replaces `Message-ID` and `Date`](https://docs.aws.amazon.com/ses/latest/dg/header-fields.html): replies then do not match the copy in Sent, and Stalwart's own signature breaks. Needs [production access](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html) and the owner's yes for AWS spending. |
| OCI Email Delivery | [3,000 a month free](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) | Same tenancy as spindle | [2 MB message limit](https://docs.oracle.com/en-us/iaas/Content/Email/Concepts/overview.htm) by default, and each From address needs approval. Good for system mail only. |
| Cloudflare Email Service | [Needs Workers Paid](https://developers.cloudflare.com/email-service/platform/pricing/) to mail anyone | DNS is already there | Beta, and a monthly fee |
| Direct from spindle or home | None | No third party | Port 25 is blocked on Oracle, and neither address has a mail reputation |

The smarthost can read all outgoing mail. That is true of every option except the last.

```bash
stalwart-cli create MtaRoute --json '{"@type":"Relay","name":"smarthost","host":"mail.smtp2go.com",
  "port":465,"protocol":"smtp","implicitTls":true,"auth":{"@type":"Basic","username":"<smtp user>",
  "secret":{"@type":"EnvironmentVariable","variableName":"RELAY_PASSWORD"}}}'
stalwart-cli update MtaOutboundStrategy --json "{\"route\":{\"match\":{\"0\":
  {\"if\":\"is_local_domain(rcpt_domain)\",\"then\":\"'local'\"}},\"else\":\"'smarthost'\"}}"
```

- The route expression was *tested*: local mail stayed local, and other mail reached the dummy smarthost
  with both DKIM signatures. The login and TLS part was not.
- Create the route first. If its name is wrong, Stalwart
  [falls back to direct delivery](https://stalw.art/docs/mta/outbound/strategy), which bypasses the smarthost.
- `RELAY_PASSWORD` comes from Bitwarden into a cluster Secret. Never put it in git.

**Matrix mail** (verification, password reset) should use its own SMTP2GO login directly from spindle, not
through Stalwart. Then a password reset still works when bihar is down. First check that the deployed Spindle
release can send mail; this page did not.

## DNS records

All are DNS-only (grey cloud) in Cloudflare. Stalwart prints a zone file (`stalwart-cli get Domain <id>`), but
**do not import it whole**. It assumes that Stalwart sends directly, starts DMARC at `reject`, and announces
services that we keep on the tailnet.

| Name | Type | Value | Note |
|---|---|---|---|
| `mx` | A | `92.5.82.232` | spindle |
| `@` | MX | `10 mx.reilly.asia.` | **Last.** This turns inbound mail on. |
| `@` | TXT | `v=spf1 ~all` | No server sends with this envelope domain: SMTP2GO uses its own subdomain. Change to `-all` with DMARC `reject`. |
| from SMTP2GO | CNAME | Return path and DKIM | Copy from its console. They make SPF and DKIM match `reilly.asia`. |
| `<selector>._domainkey` | TXT | From the zone file: one RSA key, one Ed25519 | Publish both. Stalwart signs with both. |
| `_dmarc` | TXT | `v=DMARC1; p=none; rua=mailto:postmaster@reilly.asia` | Replaces the present record |
| `mta-sts` | A | `92.5.82.232` | Needs a site in spindle's Caddy, see below |
| `_mta-sts` | TXT | `v=STSv1; id=<from the zone file>` | The id must change with each policy change |
| `_smtp._tls` | TXT | `v=TLSRPTv1; rua=mailto:postmaster@reilly.asia` | Reports of failed TLS |

- **Do not change Stalwart's default hostname** to `mx.reilly.asia`. Unless a public URL is set, the OIDC issuer
  comes from it, so SSO and passkeys would break. Set the mail exchanger instead. This changed the MX record and
  the MTA-STS policy, and the issuer stayed `https://id.reilly.asia` (*tested*):

  ```bash
  stalwart-cli update SystemSettings --json \
    '{"mailExchangers":{"0":{"hostname":"mx.reilly.asia","priority":10}}}'
  ```

- **Certificate:** Stalwart needs a valid one for `mx.reilly.asia` before MTA-STS can be `enforce`. Prefer ACME
  HTTP-01, with Caddy passing `http://mx.reilly.asia/.well-known/acme-challenge/*` to Stalwart. DNS-01 needs a
  Cloudflare token that can change the whole zone.
- **MTA-STS policy:** Stalwart serves `/.well-known/mta-sts.txt`, in mode `testing` by default (*tested*). Add
  `mta-sts.reilly.asia` to the Caddyfile with the upstream and `proxy_protocol v2` of `id.reilly.asia`, for that
  path only.
- **DKIM keys do not rotate by themselves** while DNS is manual: v1.3.1 keeps the active key. Rotate by hand once a
  year, and publish the new key before use.
- **Tightening:** after two weeks of clean DMARC reports, `p=quarantine`; after two more, `p=reject`. After two
  weeks of clean TLS reports, MTA-STS `enforce`.
- The apex web site and the Matrix `.well-known` files are not affected by an MX record.

## Addresses and aliases

- One mailbox, the owner's SSO account. Other names are aliases of it. An alias receives mail and can be used as
  the sender; a name that is not an alias is refused as sender (*tested*).
- Create `postmaster` and `abuse` as aliases before the MX record. Reports go to `postmaster`.
- Sub-addresses (`name+shop@reilly.asia`) are on by default. Use them for sign-ups instead of new aliases.
- **No catch-all:** it collects spam for every guessed name.
- **Do not forward aliases to outside mailboxes.** It breaks SPF, and SMTP2GO forbids it.
- Do not use the administrator account for mail. See the [hardening](stalwart-admin-hardening.md).

## Order of work

Each step can be undone on its own until step 6.

| # | Step | Who | Check |
|---|---|---|---|
| 1 | Confirm this design; name the present mail provider and the aliases | Owner | Answer in the issue |
| 2 | Off-host backup and a restore test ([#505](https://github.com/hanthor/dotfiles/issues/505)); upgrade to v1.3.2 or later | Operator | A restored copy opens |
| 3 | SMTP2GO account, sender domain, SMTP login in Bitwarden | Owner | Domain shows as verified |
| 4 | DNS except MX, MTA-STS and TLS-RPT; smarthost route; `submissions` listener | Operator | A message to Gmail shows SPF, DKIM and DMARC `pass`, and its `Message-ID` is unchanged |
| 5 | HAProxy, firewall, `smtp-proxy`, certificate, tailnet access rule | Operator | From outside: `openssl s_client -starttls smtp -connect mx.reilly.asia:25` shows the right certificate, an outside recipient gets `550`, and Stalwart's log shows the **real** client address |
| 6 | MX record, TTL 300 | Operator | Mail from two outside providers arrives |
| 7 | MTA-STS and TLS-RPT; Matrix mail | Operator | Policy opens over HTTPS; a Matrix reset mail arrives |

If the `Message-ID` changes in step 4, stop and choose the smarthost again.

**Undo:** remove the MX record. Senders then try the domain's A record, which is Cloudflare and does not take mail, so
new mail fails or waits at the sender. Mail already received stays in Stalwart. If MTA-STS is already `enforce`, set
the policy to `none` first and keep serving it until its `max_age` (7 days by default) has passed.

## Move from the present provider

1. Use the new address for a month with unimportant senders. Do not close anything.
2. Lower the risk of a lock-out: **accounts that can recover the infrastructure (Cloudflare, Oracle, Bitwarden,
   Tailscale, the domain registrar) keep an address outside `reilly.asia`**, permanently. Otherwise a broken bihar also
   blocks the mails needed to repair it.
3. Copy old mail over IMAP, for example with `imapsync`, first as a dry run. This needs the `imaps` listener. Compare
   the message count of each folder.
4. Forward from the old provider to the new address, then change logins one by one, the most used first.
5. Keep the old mailbox for at least a year. Every message that still arrives there is a login that was missed.

## Review this when

- More than 1,000 recipients a month, or the smarthost changes its free plan.
- Stalwart [moves to karnataka](identity-break-glass.md#if-bihar-is-gone-for-days): the HAProxy upstream and the
  access rule move with it.
- Mail must work without the tailnet: this needs public 465 and 993, and a new look at sign-in protection.
