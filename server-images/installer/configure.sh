#!/usr/bin/bash
set -euo pipefail
# Hummingbird's dracut-live requires fuse, parted and ntfs-3g from signed Fedora.
# The repository stays disabled by default, and these tools never enter the payload.
dnf5 -y --enablerepo=fedora-storage --setopt=install_weak_deps=False \
    install dracut-live systemd-boot-unsigned
# These masks belong to live media only, never to the embedded server payload.
systemctl mask k3s@server.service k3s@agent.service
# Keep the physical console and serial console available on live media. The
# payload already enables a normal serial getty; root autologin is live-only.
# utah:stable masks the ttyS0 serial getty in /etc and /usr; remove only the
# /dev/null mask links.
systemctl unmask getty@tty1.service
for mask in /etc/systemd/system/serial-getty@ttyS0.service \
    /usr/lib/systemd/system/serial-getty@ttyS0.service; do
    if [ "$(readlink "$mask" 2>/dev/null)" = /dev/null ]; then rm -f "$mask"; fi
done
systemctl enable getty@tty1.service serial-getty@ttyS0.service
mkdir -p /var/roothome
# The bootc payload clears /var and utah:stable ships no /var/tmp; dracut
# requires a writable build scratch area.
install -d -m 1777 /var/tmp
kernel=$(basename /usr/lib/modules/*)
dracut --force --reproducible --no-hostonly --add dmsquash-live     --omit 'tpm2-tss pcsc'     --add-drivers 'squashfs overlay loop iso9660 sr_mod cdrom'     "/usr/lib/modules/$kernel/initramfs.img" "$kernel" 2>&1 | tee /tmp/dracut-installer.log
if grep -q 'dracut\[E\]: FAILED' /tmp/dracut-installer.log; then
    echo 'Live initramfs construction failed' >&2
    exit 1
fi
dnf5 clean all
rm -rf /var/cache/dnf /var/cache/libdnf5
rm -f /tmp/configure-installer.sh /tmp/dracut-installer.log
