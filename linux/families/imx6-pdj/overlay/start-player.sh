#!/bin/sh
# Stands in for the unit's rc scripts and the player's apl_start on the
# virtual machine: no NAND partitions, no USB gadget or hub, no sub-CPU
# set-up, no U-Boot settings.
#
# /dev/vda keeps /root/settings, the unit's settings partition, between runs;
# a blank one is formatted at the first boot. /dev/vdb, when there is one, is
# the USB stick image: one FAT16 partition.
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
mkdir -p /dev/pts /dev/shm
mount -t devpts devpts /dev/pts
mount -t tmpfs tmpfs /dev/shm
# The boot logo built into the unit's kernel, which it shows until the player
# draws; setup took it out of the update (or, without one, the player's
# loading screen). With no console on it, the display stays off until a mode
# is set, so the mode it has is set again first.
cat /sys/class/graphics/fb0/bits_per_pixel > /sys/class/graphics/fb0/bits_per_pixel
cat /usr/lib/cdj/bootlogo.fb > /dev/fb0
# The player reads a medium's file system type from /etc/mtab.
ln -sf /proc/mounts /etc/mtab
# The firmware's mke2fs fails to write an ext4 journal on this disk: ext2.
mount -t ext2 /dev/vda /root/settings 2>/dev/null ||
    { mke2fs -q /dev/vda && mount -t ext2 /dev/vda /root/settings; }
mkdir -p /run/cdj/jog @USB_MOUNT@
# The player picks its sound card and controls by the board revision.
sed 's/^Revision.*/Revision : @BOARD_REVISION@/' /proc/cpuinfo > /run/cdj/cpuinfo
# As apl_start does: no RT throttling for the audio threads.
sysctl -w kernel.sched_rt_runtime_us=-1 > /dev/null
# There is no udev to name the virtio-serial ports.
mkdir -p /dev/virtio-ports
for port in /sys/class/virtio-ports/*; do
    [ -f "$port/name" ] && ln -sf "/dev/${port##*/}" "/dev/virtio-ports/$(cat "$port/name")"
done
# The stick is announced as the unit's udev rules announce it, once the
# player is far enough into its start-up to take it: one "mount <path>" in
# the slot's mailbox, which is all the player's reader (read_sf_rbp) takes
# there. A "connect" written before it is not one of its words, and when the
# player reads late the two arrive as one message, "connectmount ...", so the
# stick is never mounted and USB shows 'NO USB'. Mounted as the unit mounts
# it, writable: the player opens its database read-write, and the image is a
# snapshot that QEMU throws away.
if [ -b /dev/vdb1 ] &&
    mount -t vfat -o flush,dmask=000,fmask=000,shortname=mixed,utf8,noatime /dev/vdb1 @USB_MOUNT@; then
    (until [ -p /run/cdj/udev_@USB_NAME@ ]; do sleep 1; done
     sleep 30; printf "mount @USB_MOUNT@" > /run/cdj/udev_@USB_NAME@
     echo "start-player: USB stick mounted at @USB_MOUNT@") &
fi
export HOME=/root LD_PRELOAD=/usr/lib/cdj/standin.so
# The mods' knobs (CDJ_<NAME>=<value>) come on the kernel command line, for
# the stand-in to read.
for arg in $(cat /proc/cmdline); do
    # shellcheck disable=SC2163  # $arg is the whole NAME=value
    case $arg in
        CDJ_*=*) export "$arg" ;;
    esac
done
set -- @PLAYER@
cd "${1%/*}" || exit 1
exec "$@"
