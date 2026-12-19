# Configures the "life" Frappe site after install: Stalwart SSO, the owner's user, and the Home workspace
# (the landing page). Idempotent. Run inside the frappe pod from the sites directory:
#   kubectl --context bihar -n life exec -i deploy/frappe -c backend -- \
#     /home/frappe/frappe-bench/env/bin/python - < frappe-life-configure.py
# OIDC_SECRET comes from Secret/oidc-stalwart through the backend container env.
import json
import os

import frappe

HUB = "https://life.home.reilly.asia"
IDP = "https://id.reilly.asia"
OWNER = "james@reilly.asia"

os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="life", sites_path=".")
frappe.connect()
frappe.set_user("Administrator")

# --- SSO: Stalwart as a custom OAuth provider ------------------------------------------------------
key = frappe.get_doc("Social Login Key", "stalwart") if frappe.db.exists("Social Login Key", "stalwart") \
    else frappe.new_doc("Social Login Key")
key.update({
    "provider_name": "Stalwart",
    "social_login_provider": "Custom",
    "enable_social_login": 1,
    "client_id": "frappe-life",
    "client_secret": os.environ["OIDC_SECRET"],
    "base_url": IDP,
    "custom_base_url": 0,
    "authorize_url": f"{IDP}/login",
    "access_token_url": f"{IDP}/auth/token",
    "api_endpoint": f"{IDP}/auth/userinfo",
    "redirect_url": "/api/method/frappe.integrations.oauth2_logins.custom/stalwart",
    "auth_url_data": json.dumps({"response_type": "code", "scope": "openid"}),
    "user_id_property": "sub",
    "sign_ups": "Deny",
    "icon": "/assets/frappe/images/frappe-favicon.svg",
})
key.save()

# --- The owner: a full desk user, signed in through Stalwart ---------------------------------------
if not frappe.db.exists("User", OWNER):
    frappe.get_doc({
        "doctype": "User", "email": OWNER, "first_name": "James", "last_name": "Reilly",
        "send_welcome_email": 0, "user_type": "System User",
    }).insert()
owner = frappe.get_doc("User", OWNER)
skip = {"Guest", "All", "Administrator", "Desk User", "Customer", "Supplier", "Employee Self Service"}
roles = [r for r in frappe.get_all("Role", filters={"disabled": 0, "desk_access": 1}, pluck="name") if r not in skip]
owner.add_roles(*roles)

# --- Life: the landing page (ERPNext owns the standard "Home" workspace) --------------------------------------------------------------------------
SHORTCUTS = [
    # (label, url, color)
    ("Chat (Fern)", "https://chat.home.reilly.asia/", "Green"),
    ("Accounting", f"{HUB}/app/accounting", "Blue"),
    ("Budgets", f"{HUB}/app/budget", "Blue"),
    ("Bank Reconciliation", f"{HUB}/app/bank-reconciliation-tool", "Blue"),
    ("Dashboards (Insights)", f"{HUB}/insights", "Purple"),
    ("Tasks & Notes (Gameplan)", f"{HUB}/g", "Orange"),
    ("Wiki", f"{HUB}/wiki", "Orange"),
    ("People (CRM)", f"{HUB}/crm", "Pink"),
    ("Files (Drive)", f"{HUB}/drive", "Cyan"),
    ("Corral (VMs)", "https://vms.home.reilly.asia/", "Grey"),
    ("Books (RaveBSD)", "https://books.home.reilly.asia/", "Grey"),
    ("Hive: School", "https://school.tunaos.org/", "Grey"),
    ("Hive: Reef", "https://reef.tunaos.org/", "Grey"),
    ("Hive: Hub", "https://hub.tunaos.org/", "Grey"),
    ("Hive: hanthor", "https://hive.reilly.asia/", "Grey"),
    ("Account & passkeys (Stalwart)", f"{IDP}/account", "Grey"),
    ("Identity admin (Stalwart)", "https://id.home.reilly.asia/admin", "Grey"),
]
ws = frappe.get_doc("Workspace", "Life") if frappe.db.exists("Workspace", "Life") else frappe.new_doc("Workspace")
ws.update({"label": "Life", "title": "Life", "module": "Desk", "public": 1, "is_hidden": 0, "sequence_id": -1, "icon": "home"})
ws.set("shortcuts", [{"type": "URL", "label": l, "url": u, "color": c} for l, u, c in SHORTCUTS])
blocks = [{"id": "h1", "type": "header", "data": {"text": "<span class=\"h4\"><b>Life</b></span>", "col": 12}}]
blocks += [{"id": f"s{i}", "type": "shortcut", "data": {"shortcut_name": l, "col": 3}} for i, (l, _, _) in enumerate(SHORTCUTS)]
ws.content = json.dumps(blocks)
if ws.is_new():
    ws.insert()
else:
    ws.save()

# Land on Home after login.
owner.reload()
owner.default_workspace = "Life"
owner.save()

# --- Gameplan: the Life team and its Inbox project (skills/life-tasks files tasks here) ---------------
team_name = frappe.db.get_value("GP Team", {"title": "Life"})
if not team_name:
    team = frappe.get_doc({"doctype": "GP Team", "title": "Life", "is_private": 1, "members": [{"user": OWNER}]})
    team.insert()
    team_name = team.name
for title in ("Inbox", "Home", "Finances", "Health", "Travel"):
    if not frappe.db.exists("GP Project", {"title": title, "team": team_name}):
        frappe.get_doc({"doctype": "GP Project", "title": title, "team": team_name, "is_private": 1,
                        "members": [{"user": OWNER}]}).insert()

frappe.db.commit()
print("configured: social login key", key.name, "| owner", OWNER, "with", len(roles), "roles | workspace Life",
      "| gameplan team", team_name)
