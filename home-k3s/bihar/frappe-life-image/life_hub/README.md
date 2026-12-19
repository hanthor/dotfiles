# life_hub

A Frappe app with no doctypes. It ships `skills/`, which Frappe's built-in MCP server (`/api/v2/mcp`,
`skills/list`) publishes to every connected agent. The skills' source is `roles/pi/files/skills/life-*`
in hanthor/dotfiles; `../build.sh` copies them in at image build time, so there is one copy to edit.
