#!/bin/sh
# Stands in for the player's own start script on the virtual machine: no
# fw_printenv, no sub-CPU set-up, no panel to rotate. It runs again each time
# systemd restarts the player, so whatever is already mounted stays. Each
# stage is reported on the console, so a start-up that stops names where.
#
# /dev/vda is the unit's eMMC data partition, where the player keeps its
# track caches; a blank one is formatted at the first boot. The unit keeps
# its settings on a partition of their own, empty when new; here they are a
# folder of the data partition. /dev/vdb, when there is one, is the USB stick
# image: one FAT16 partition.
mountpoint -q /mnt || mount -t ext4 /dev/vda /mnt 2>/dev/null ||
    { mkfs.ext4 -q /dev/vda && mount -t ext4 /dev/vda /mnt; } || echo "start-player: /dev/vda does not mount"
mkdir -p /mnt/settings /run/cdj @USB_MOUNT@
mountpoint -q /home/root/settings || mount --bind /mnt/settings /home/root/settings
# As the unit's script does: no RT throttling for the audio threads.
sysctl -w kernel.sched_rt_runtime_us=-1 > /dev/null
echo "start-player: waiting for X"
n=0
while [ ! -S /tmp/.X11-unix/X0 ] && [ $n -lt 120 ]; do sleep 1; n=$((n + 1)); done
if [ -S /tmp/.X11-unix/X0 ]; then
    echo "start-player: X is up after $n s"
else
    echo "start-player: no X after $n s, starting the player anyway"
fi
# X comes up in the panel's mode from xorg-panel.conf; switch to it in case a
# host window's size was preferred.
export DISPLAY=:0
xrandr -s 1280x800
# The stick is in the mailbox as the unit's udev rules leave it once they have
# mounted it. The player reads its mailbox when its start-up is done, and
# takes the stick from it then.
if [ -b /dev/vdb1 ] && { mountpoint -q @USB_MOUNT@ || mount -t vfat /dev/vdb1 @USB_MOUNT@; }; then
    echo "mount @USB_MOUNT@ vfat protect:0" > /run/cdj/udev_@USB_NAME@
    echo "start-player: USB stick mounted at @USB_MOUNT@"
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
echo "start-player: starting @PLAYER@"
# The player's window takes some fifty seconds to appear; until then the
# stand-in keeps the loading screen on X. Only the player may see this: a
# command run under the stand-in with it would leave the screen's process
# holding that command's output, and $(cat ...) above would never return.
export STANDIN_LOADING=/usr/lib/cdj/bootlogo.fb
exec @PLAYER@
