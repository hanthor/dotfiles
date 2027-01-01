# Dotfiles Fleet Handbook

[Introduction](index.md)

# Core Concepts

- [Architecture](architecture.md)
- [Units](units.md)
  - [What replaced Ansible](ansible-migration.md)
- [Tailnet hygiene](tailnet.md)
- [Inventory & Groups](inventory.md)
- [Secrets with Bitwarden](bitwarden.md)
- [Onboarding a New Machine](onboarding.md)
- [QR Secret Onboarding](qr-onboarding.md)
- [Operational Runbook](runbook.md)
- [Operational Readiness](operational-readiness.md)
- [Bots, Agents & Guardrails](automation.md)
- [Utility Scripts](scripts.md)

# Fleet Reference

- [Fleet status](fleet.md)
- [Network](network.md)
  - [Gateway](network/gateway/README.md)
  - [KVM](network/kvm/README.md)
- [Desktops]()
  - [Dilli](desktop/dilli/README.md)
  - [Himachal](desktop/himachal/README.md)
  - [Kanpur](desktop/kanpur/README.md)
  - [Kerala](desktop/kerala/README.md)
- [Servers]()
  - [Bihar](servers/bihar.md)
    - [Upgrade Stalwart](servers/stalwart-upgrade.md)
    - [Stalwart client IPs and auto-ban](servers/stalwart-client-ip.md)
    - [Stalwart backup and restore](servers/stalwart-backup.md)
    - [Stalwart administrator hardening](servers/stalwart-admin-hardening.md)
    - [Stalwart token policy](servers/stalwart-token-policy.md)
    - [Stalwart brand](servers/stalwart-brand.md)
    - [Stalwart passkeys](servers/stalwart-passkeys.md)
    - [Single sign-on for the other services](servers/bihar-sso.md)
  - [Karnataka](servers/karnataka.md)
  - [Home k3s cluster](servers/home-k3s.md)
  - [Stalwart: open client registration](servers/stalwart-dcr.md)
  - [Stalwart: mail for reilly.asia](servers/stalwart-mail.md)
  - [Stalwart: calendars and contacts](servers/stalwart-dav.md)
  - [Identity monitoring (Stalwart)](servers/identity-monitoring.md)
  - [Identity break-glass](servers/identity-break-glass.md)
  - [Hives hosting & failover (off)](servers/hives.md)
  - [Spindle VPS (matrix.reilly.asia)](servers/spindle-vps/README.md)
    - [Upgrade to main (draft)](servers/spindle-vps/upgrade-to-main.md)
    - [2026-11 media and sync incident](servers/spindle-vps/incident-2026-11-17-media.md)
  - [Punjab (retired)](servers/punjab/README.md)
  - [Goa](servers/goa/README.md)
  - [Home Kubernetes Images (not deployed)](servers/home-k8s-images.md)

# TunaOS Infrastructure

- [TunaOS AWS Account & IaC](servers/aws/README.md)
  - [Hive Agent Fleet (off)](cluster/hive.md)

# Roles Reference

## System

- [sshd](roles/sshd.md)
- [sudo](roles/sudo.md)
- [apk_packages](roles/apk_packages.md)
- [server_hardening](roles/server_hardening.md)
- [fleet_facts & osquery](roles/fleet_facts.md)
- [retired_services](roles/retired_services.md)

## Packages

- [homebrew](roles/homebrew.md)
- [flatpak](roles/flatpak.md)
- [termux_packages](roles/termux_packages.md)

## Dotfiles

- [shell_fonts (unit)](roles/shell_fonts.md)
- [shell_dotfiles (chezmoi)](roles/shell_dotfiles.md)
- [shell_atuin (chezmoi + unit)](roles/shell_atuin.md)
- [shell_ai (unit)](roles/shell_ai.md)
- [omp (unit)](roles/omp.md)
- [local-llm (unit)](roles/local-llm.md)
- [git (chezmoi)](roles/git.md)
- [neovim (chezmoi)](roles/neovim.md)

## Secrets & Auth

- [bitwarden](roles/bitwarden.md)
- [ssh_keys](roles/ssh_keys.md)
- [ssh_mesh](roles/ssh_mesh.md)
- [github (unit)](roles/github.md)
- [tailscale](roles/tailscale.md)
- [kube (unit)](roles/kube.md)
- [forgejo_registry (unit)](roles/forgejo_registry.md)

## Desktop

- [gnome](roles/gnome.md)
- [zen_browser](roles/zen_browser.md)
- [browser_fxa](roles/browser_fxa.md)
- [bluefin_common](roles/bluefin_common.md)
- [pipewire_audio](roles/pipewire_audio.md)

## Services

- [syncthing](roles/syncthing.md)
- [systemd](roles/systemd.md)
- [proxy (Caddy)](roles/proxy.md)
- [tailscale_cert](roles/tailscale_cert.md)
- [bst_dashboard](roles/bst_dashboard.md)

## Removed / migrated

- [appflowy](roles/appflowy.md)
- [authentik](roles/authentik.md)
- [n8n](roles/n8n.md)

# Archive

- [Home Talos cluster (replaced by k3s)](archive/talos-k8s.md)
  - [Cluster handbook](archive/talos-home-cluster/cluster.md)
  - [Bihar on Talos](archive/talos-home-cluster/bihar/README.md)
  - [Karnataka on Talos](archive/talos-home-cluster/karnataka/README.md)
- [AWS Talos cluster (terminated 2026-10-25)](servers/aws-k8s/cluster.md)
  - [Shutdown, 2026-10-25](servers/aws-k8s/shutdown-2026-10-25.md)
- [Matrix VPS (retired)](archive/vps/matrix/README.md)
- [Telengana VPS (retired)](archive/vps/telengana/README.md)
