# Goa

Home server for the hanthor fleet.

## Hardware

- Arch: aarch64 (ARM Cortex-A76)
- Board: [Raspberry Pi 5](https://www.raspberrypi.com/products/raspberry-pi-5/)
- Tailscale: `goa` (MagicDNS)

## OS

Debian GNU/Linux 13 (trixie), kernel 6.18.29

## Role

- Applies its own configuration with `just apply`, like every other host; there is no control node
- Primary pi-coding-agent development host
- Inventory + health check hub (`just inventory`, `just doctor`)

## Notes

- [Homebrew](https://brew.sh/) at `/home/linuxbrew/.linuxbrew` (ARM — some bottles unavailable)
- System packages via `apt`, userland tools via `brew`
- Hosts the dotfiles git repo at `~/.local/share/dotfiles`
- Pi agent config at `~/.pi/agent/`
