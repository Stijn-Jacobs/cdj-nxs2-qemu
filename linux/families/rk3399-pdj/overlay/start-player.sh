#!/bin/sh
# Stands in for the player's own start script on the virtual machine: no
# fw_printenv, no sub-CPU set-up, no panel to rotate.
#
# /dev/vda is the unit's eMMC data partition, where the player keeps its
# track caches; a blank one is formatted at the first boot. /dev/vdb, when
# there is one, is the USB stick image: one FAT16 partition.
mount -t ext4 /dev/vda /mnt 2>/dev/null || { mkfs.ext4 -q /dev/vda && mount -t ext4 /dev/vda /mnt; }
mkdir -p /run/cdj @USB_MOUNT@
# As the unit's script does: no RT throttling for the audio threads.
sysctl -w kernel.sched_rt_runtime_us=-1 > /dev/null
n=0
while [ ! -S /tmp/.X11-unix/X0 ] && [ $n -lt 120 ]; do sleep 1; n=$((n + 1)); done
# X comes up in the panel's mode from xorg-panel.conf; switch to it in case a
# host window's size was preferred.
export DISPLAY=:0
xrandr -s 1280x800
# The stick is announced as the unit's udev rules announce it, once the
# player is far enough into its start-up to take it.
if [ -b /dev/vdb1 ] && mount -t vfat /dev/vdb1 @USB_MOUNT@; then
    (sleep 30; echo "connect," > /run/cdj/udev_@USB_NAME@
     sleep 3; echo "mount @USB_MOUNT@ vfat protect:0" > /run/cdj/udev_@USB_NAME@) &
fi
export HOME=/home/root LD_PRELOAD=/usr/lib/cdj/standin.so
# The mods' knobs (CDJ_<NAME>=<value>) come on the kernel command line, for
# the stand-in to read.
for arg in $(cat /proc/cmdline); do
    # shellcheck disable=SC2163  # $arg is the whole NAME=value
    case $arg in
        CDJ_*=*) export "$arg" ;;
    esac
done
cd "$(dirname @PLAYER@)" || exit 1
exec @PLAYER@
