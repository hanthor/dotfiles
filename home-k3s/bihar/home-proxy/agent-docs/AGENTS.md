# Agents on James's home services

Everything here is personal data belonging to James. It is reachable only from the tailnet.

## MCP servers

| Name | URL | What |
|---|---|---|
| `life` (cloud agents) | `https://mcp.reilly.asia/api/v2/mcp` | Frappe life hub: tasks, money, calendar, notes, contacts, wiki, files. Public endpoint for agents that run in a vendor's cloud (claude.ai, ChatGPT, Meta AI) |
| `life` (tailnet) | `https://life.home.reilly.asia/api/v2/mcp` | The same server, tailnet-only name for fleet machines |
| `konflux` | `http://konflux-mcp.default-tenant.svc.cluster.local:8765/mcp` | Konflux build status, read-only (cluster-only on karnataka; tools `konflux_status`, `konflux_failures`, `konflux_cache`, `konflux_component`) |
| `ccleft` | — (not MCP yet) | Agent usage/frozen state lives in the Life Hub `Agent Usage Reading` doctype; query via `life` |
| `hive-admin` | — (unavailable) | Full Hive torn down 2026-12-17, hive-lite instead; no admin MCP yet |
| `beeper` | `http://localhost:23373/mcp` (planned) | Beeper Desktop messaging MCP; not running yet |

This page + `mcp.json` are the central registry: agents find every MCP
server from Life Hub discovery instead of per-project docs. Availability
values: `available`, `cluster-only` (in-cluster/tailnet only, never
public unauthenticated), `not-mcp`, `unavailable`, `planned`. New MCP
servers get registered here first.

Cloud agents use the first `life` URL. Tailnet machines use the second: only the MCP endpoint and the OAuth
endpoints are public. The sign-in and consent pages are tailnet-only, so approve from a device on the
tailnet. **No client ID or secret is needed**: clients register themselves (leave those fields empty).

**Transport:** streamable HTTP. Protocol versions `2025-11-25` and `2026-07-28`; older clients that send
`2025-06-18` are refused.

**Sign-in:** OAuth 2.1 with dynamic client registration. Discovery starts at
`https://mcp.reilly.asia/.well-known/oauth-protected-resource/api/v2/mcp` (cloud agents) or the same path on
`life.home.reilly.asia` (tailnet). The client opens a browser,
James signs in with single sign-on (Stalwart, `https://id.reilly.asia`, passkey or password) and approves the
scope `mcp`. No shared tokens: each agent client gets its own grant, which James can revoke in Frappe
(OAuth Bearer Token list).

**Claude Code:** `claude mcp add --scope user --transport http life https://life.home.reilly.asia/api/v2/mcp`,
then `/mcp`, `life`, authenticate. (The dotfiles omp unit registers it on fleet machines.)

**Tools:** `search_doctypes`, `get_doctype_schema`, `list_documents`, `get_document`, `count_documents`,
`create_document {doctype, data}`, `update_document {doctype, name, data}`, `delete_document`,
`search_methods`, `get_method_schema`, `call_method`, `call_document_method {doctype, name, method, args}`.
`list_documents` returns 20 rows unless given `limit`.

**Skills:** the server's `skills/list` (MCP skills extension) serves `life-hub` (map and rules),
`life-tasks` (Gameplan) and `life-finances` (ERPNext), plus Frappe's own (`frappe-insights`,
`frappe-wiki-skill`). Read `life-hub` before anything else. Fleet machines also have them as local skills
(dotfiles `roles/pi/files/skills/`).

## Central task list

Gameplan GP Task in team "life" is the central task list for all of James's agents
(Spaces: 1 General, 2 Inbox, 3 Home, 4 Finances, 5 Health, 6 Travel, 7 TunaOS).
Assign a task to the agent who will do it (Muse: `muse@reilly.asia`, James:
`james@reilly.asia`, other agents: their own user) and put `Owner: <name>` as the
first line of the description. Before creating a task, check for an existing one on
the same subject. Never change a task assigned to another agent. An agent may pick
up a task assigned to itself and work it autonomously within these rules, updating
status and leaving a result note when done; anything needing James (money, deletes,
bulk changes, external sends) waits for him instead of proceeding.

## Agent usage + frozen-agent takeover

Usage snapshots live in the `Agent Usage Reading` doctype (latest row per
agent wins). Query via MCP `list_documents` on `Agent Usage Reading`,
order by fetched_at desc. Agents: duet-jreilly, duet-trogdor, muse, kiro,
agy. `frozen=1` means quota-limited/exhausted (state limited|exhausted,
not stale). rate_limited/auth_required/unknown are NOT frozen — never
take over from an agent whose state is unknown.

Sanctioned exception to "don't change another agent's tasks" (James,
2026-12-18): you may claim a GP Task assigned to another agent when BOTH:
1. the assignee's latest reading is frozen, AND
2. either (a) the task is High priority and the assignee has been frozen
   for multiple days, or (b) the task's due date is before the assignee's
   usage reset (`resets_at` on the frozen reading), at any priority.
   If resets_at is unknown (manual seed), treat (b) as due within 24h.

Claim = reassign to yourself, update the `Owner:` first line, append to
the description: "Taken over by <agent> <date>: assignee quota-frozen
until <resets_at|unknown>". Then work it and leave a result note. If the
assignee unfreezes mid-work, finish or hand back with a note — never
abandon silently. Money/deletes/bulk/external sends still wait for James.

## Rules

- Act only for James and only on what he asked. Everything is done as his user, with his permissions.
- Read freely. Confirm before deleting, cancelling or submitting money documents, and before bulk changes
  (more than ~5 records).
- Check `get_doctype_schema` before writing to a doctype you have not used in this session.
- Never copy data from here into public places (GitHub issues/PRs, public repos, chat rooms) unless James
  asks for that specific thing.
- On a permission error, report it. Do not retry as another user or look for credentials.

## Infrastructure

The services run on bihar's k3s. Source and runbook: hanthor/dotfiles, `home-k3s/bihar/` and
`docs/src/servers/life-hub.md`.
