---
name: life-tasks
description: Manage James's to-dos and projects in Gameplan on the life hub (Frappe MCP at life.home.reilly.asia) — capture tasks, plan the day/week, review what is due or overdue, close things out. Use when asked to add/list/update/complete a task, to-do, reminder-style item or personal project. Read life-hub first for connection and rules.
---

# Tasks (Gameplan)

All personal tasks live in **Gameplan** (`GP Task`), so they show at `https://life.home.reilly.asia/g/my-tasks`.
Do not use Frappe's `ToDo` doctype for this: ToDo means "this document is assigned to you" and is created by
assignments, not by hand.

## Structure

- Team **Life** (`GP Team`, name `life`) holds personal projects. Gameplan names projects and tasks with
  **integers**: pass `project` and task `name` as numbers (`2`), not strings.
- Projects (`GP Project`, `team` = Life): one per area or effort, e.g. Inbox, Home, Finances, Health, Travel.
  **Inbox** is the default for anything without an obvious project. Create a new project only when asked or
  when several related tasks clearly belong together; say that you did.
- Task fields: `title` (required, imperative: "Renew passport"), `description` (HTML), `status`
  (`Backlog` | `Todo` | `In Progress` | `Done` | `Canceled`), `priority` (`Urgent` | `High` | `Medium` | `Low`),
  `start_date`, `due_date` (`YYYY-MM-DD`), `project`, `team`, `assigned_to` (`james@reilly.asia`).

**Every task needs `project`, `team` and `assigned_to`.** Gameplan shows a task only through them: one
without a project appears on no project page, and one without `assigned_to` is missing from My Tasks. An agent
once created 20 tasks with none of these and James saw nothing. When unsure of the project, use Inbox; never
leave it empty.

## Conventions (GTD)

| Kind | `status` | Title | Dates |
|---|---|---|---|
| Next action | `Todo` | imperative verb first: "Book dentist" | `due_date` only if real |
| Doing now | `In Progress` | | |
| Waiting for someone | `Backlog` | `Waiting: <what> (<who>)` | `due_date` = when to chase |
| Someday / maybe | `Backlog` | `Someday: <idea>` | none |
| Done / dropped | `Done` + `is_completed` 1 / `Canceled` | | |

A multi-step outcome ("move house") gets its own `GP Project` (`team` `life`, `is_private` 1, `members`
`[{"user": "james@reilly.asia"}]`) with tasks under it. Put the next action in it as a task, not just the
outcome.

## Recipes

**Capture:** `create_document` `GP Task` with `title`, `project` (Inbox `2` unless another fits), `team`
`life`, `assigned_to` `james@reilly.asia`, `status` `Todo`, and `due_date`/`priority` only if the request
implies them ("by Friday", "urgent"). Resolve relative dates against today. Several at once: create each, then
**read back** with `list_documents` filtered by the new names and check `project`/`assigned_to` are set. Reply
with the title, project and due date, and the link `https://life.home.reilly.asia/g/my-tasks`.

**What's on my plate:** `list_documents` `GP Task` with filters
`{"assigned_to": "james@reilly.asia", "status": ["not in", ["Done", "Canceled"]]}`, fields
`["name","title","status","priority","due_date","project"]`, order `due_date asc`. Group as Overdue
(`due_date` < today), Today, This week, Later, No date. Keep it short.

**Complete:** `update_document` with `{"status": "Done", "is_completed": 1}`. Setting `status` alone leaves
`is_completed` 0, so do both. Find the task by title with a `like` filter; if more than one matches, ask which.

**Plan / review:** list open tasks, then propose (do not apply) re-dating and priorities; apply after James agrees.

**Weekly review:** (1) Inbox tasks: propose a project, a next action, or Someday for each. (2) Overdue: re-date,
do or drop. (3) `Waiting:` items past their date: suggest a nudge. (4) `In Progress` untouched for 2+ weeks
(`modified`): ask. (5) Projects with no open `Todo`: ask for the next action. Present it as one short list.

**Repair:** tasks missing `project` or `assigned_to` (`["is", "not set"]`) are invisible; file them in Inbox and
assign to James without asking.

**Discussions** (`GP Discussion`) are for longer threads inside a project; use only when asked.

## Notes

- Archived projects (`archived_at` set) are hidden; do not file tasks there.
- Bulk changes (more than ~5 tasks): show the list first, then apply.
- Calendar commitments with a time belong in `Event`, not tasks (see life-hub).
