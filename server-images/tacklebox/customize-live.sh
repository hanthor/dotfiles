#!/usr/bin/env bash
# Tacklebox live_customize entrypoint: runs as root inside a container of one
# node image, with this directory mounted read-only. It changes the live root
# only; the embedded payload is the separate, unmodified node image.
set -euo pipefail
umask 022
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
sha256sum --check --quiet --strict inputs.sha256
# inputs.sha256 leaves out payload/ and cannot list symlinks. cp would copy a
# dangling link without an error, and the media would have nothing to install.
links=$(find . -type l)
if [[ -n $links || ! -f payload/index.json ]]; then
    printf 'Refusing the staged payload: index.json is missing or there are symlinks:\n%s\n' "$links" >&2
    exit 1
fi
install -m 0755 fisherman bootc-installer-tui /usr/bin/
# cp without --archive: files must belong to root, not to the build user.
cp -R rootfs/. /
install -D -m 0644 media-input.json /etc/bootc-installer/media-input.json
install -D -m 0644 source.txt /usr/share/home-k8s/installer-source.txt
cp -R payload /usr/share/home-k8s/payload

# Tacklebox's baseline ran before this script. It sets up a desktop live
# session: undo that, the installer runs on the root text console.
if getent passwd liveuser >/dev/null; then userdel --remove liveuser; fi
rm -f /etc/systemd/system/display-manager.service
systemctl mask gdm.service
systemctl set-default multi-user.target
if compgen -G '/var/lib/flatpak/app/*' >/dev/null; then
    echo 'Flatpaks were installed into the server live root' >&2
    exit 1
fi

# As in ../installer/configure.sh: K3s never starts on live media, and both
# consoles offer the installer. The mask links are Utah's.
systemctl mask k3s@server.service k3s@agent.service
systemctl unmask getty@tty1.service
for unit in /etc/systemd/system/serial-getty@ttyS0.service \
    /usr/lib/systemd/system/serial-getty@ttyS0.service; do
    if [ "$(readlink "$unit" 2>/dev/null)" = /dev/null ]; then rm -f "$unit"; fi
done
systemctl enable getty@tty1.service serial-getty@ttyS0.service
# The node images ship an empty /var. Tacklebox's dracut run needs scratch space.
install -d -m 1777 /var/tmp
install -d -m 0700 /var/roothome
