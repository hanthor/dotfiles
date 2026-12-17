---
name: life-hub
description: James's personal life hub — Frappe (ERPNext, Gameplan, CRM, Drive, Wiki, Insights) at life.home.reilly.asia, reached through its built-in MCP server, with Stalwart SSO. Use when asked to look up or change anything personal that lives there (tasks, money, notes, contacts, calendar, files), or to find which tailnet service holds what. For tasks see life-tasks; for money see life-finances.
---

# Life hub

One Frappe site, `life`, on bihar's k3s, tailnet-only. The owner is `james@reilly.asia`. Sign-in goes through
Stalwart at `https://id.reilly.asia` (passkeys or password).

| What | Where | Frappe doctype / app |
|---|---|---|
| Tasks, projects | `https://life.home.reilly.asia/g` | Gameplan: `GP Task`, `GP Project`, `GP Team` (skill **life-tasks**) |
| Money: accounts, transactions, budgets | `/app/accounting` | ERPNext: `Account`, `Journal Entry`, `Budget`, `Bank Transaction` (skill **life-finances**) |
| Calendar | `/app/event` | `Event` |
| Quick notes | `/app/note` | `Note` |
| Long-form notes, how-tos | `/wiki` | Wiki (the server ships the `frappe-wiki-skill`) |
| People | `/crm` or `/app/contact` | `Contact` (CRM adds deals/leads, rarely needed here) |
| Files | `/drive` | Drive |
| Dashboards | `/insights` | Insights (the server ships `frappe-insights`) |
| Home page | `/app/life` | Workspace "Life": links to every tailnet service |

Other tailnet services, linked from the Life workspace: chat (Fern, Matrix) at `chat.home.reilly.asia`, VMs at
`vms.home.reilly.asia`, SSO account at `id.reilly.asia/account`. Infrastructure source:
`hanthor/dotfiles` `home-k3s/bihar/`, runbook `docs/src/servers/life-hub.md`.

## Connecting

MCP endpoint: `https://life.home.reilly.asia/api/v2/mcp` (streamable HTTP, protocol `2025-11-25`). It uses
OAuth 2.1 with dynamic client registration. The client opens a browser, James signs in through Stalwart and
approves the scope `mcp`. Claude Code: `claude mcp add --transport http --scope user life https://life.home.reilly.asia/api/v2/mcp`, then `/mcp` → authenticate.
The endpoint is tailnet-only: the machine must be on the tailnet.

Tools (all act as the signed-in user and respect permissions): `search_doctypes`, `get_doctype_schema`,
`list_documents`, `get_document`, `count_documents`, `create_document`, `update_document`, `delete_document`,
`search_methods`, `get_method_schema`, `call_method`, `call_document_method`. The server also serves skills
(`skills/list`) from its apps.

Argument shapes: `create_document {"doctype", "data": {...}}`, `update_document {"doctype", "name", "data"}`,
`delete_document {"doctype", "name"}`, `call_document_method {"doctype", "name", "method", "args"}`,
`list_documents {"doctype", "filters", "fields", "order_by", "start", "limit"}`. **`limit` defaults to 20**;
check `has_next_page` and page with `start`, or pass a larger `limit`.

## Working rules

- **Check the schema first.** Before creating or updating a doctype you have not used in this session, call
  `get_doctype_schema`. Field names change between versions; do not guess them.
- **Confirm before deleting, cancelling or submitting money documents.** Reads, new tasks, notes and events
  need no confirmation.
- **Dates:** `YYYY-MM-DD`; datetimes `YYYY-MM-DD HH:MM:SS` in the site time zone (System Settings).
- **Rich text** fields (`Text Editor`) take HTML; plain text works but loses line breaks. Use `<p>` per paragraph.
- **Links** are by `name` (the document ID), not the title. Look the name up with `list_documents` first.
- **Never** copy secrets, account numbers or document contents to places outside the hub (issues, public repos,
  chat logs) unless asked.
- When something fails with a permission error, report it; do not retry as another user.
- **Done means James can see it.** After writes, read the records back and check the fields that make them show
  up in the app he uses (tasks: `project`, `team`, `assigned_to`; money: `docstatus` 1). Report what you checked.
- **Batch work:** more than ~5 creates or edits, say the plan in one line first; after, report counts, not
  each record, and give the link to where they appear.
- **Aggregates** in `list_documents` `fields` use dict syntax (`{"SUM": "debit", "as": "d"}`,
  `{"COUNT": "*", "as": "n"}`); SQL strings are rejected. Group with `group_by` where the tool allows it.
- **Prefer names over guesses:** many doctypes name records with integers (Gameplan) or series
  (`ACC-JV-2026-00001`); find them with `list_documents` and a `like` filter on the title.
