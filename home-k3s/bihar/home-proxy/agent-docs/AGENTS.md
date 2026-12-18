# Agents on James's home services

Everything here is personal data belonging to James. It is reachable only from the tailnet.

## MCP servers

| Name | URL | What |
|---|---|---|
| `life` (cloud agents) | `https://mcp.reilly.asia/api/v2/mcp` | Frappe life hub: tasks, money, calendar, notes, contacts, wiki, files. Public endpoint for agents that run in a vendor's cloud (claude.ai, ChatGPT, Meta AI) |
| `life` (tailnet) | `https://life.home.reilly.asia/api/v2/mcp` | The same server, tailnet-only name for fleet machines |

Tailnet machines use the first URL. Cloud agents use the second: only the MCP endpoint and the OAuth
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
