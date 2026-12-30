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
# image in the first of the profile's USB slots (MODEL_USB), /dev/vdc the one
# in the second: one FAT16 partition each.
mountpoint -q /mnt || mount -t ext4 /dev/vda /mnt 2>/dev/null ||
    { mkfs.ext4 -q /dev/vda && mount -t ext4 /dev/vda /mnt; } || echo "start-player: /dev/vda does not mount"
mkdir -p /mnt/settings /run/cdj
mountpoint -q /home/root/settings || mount --bind /mnt/settings /home/root/settings
# The update's cabinet, when start was given it (CDJ_CABINET), where the unit
# keeps it: its encryption/ holds the Pro DJ Link certificates.
[ -d /usr/lib/cdj/cabinet ] && cp -a /usr/lib/cdj/cabinet /home/root/settings/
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
xrandr -s @SCREEN@
# The stick is in the mailbox as the unit's udev rules leave it once they have
# mounted it. The player reads its mailbox when its start-up is done, and
# takes the stick from it then.
set -- @USB_SLOTS@
for disk in vdb vdc; do
    [ $# -ge 2 ] || break
    mkdir -p "$2"
    if [ -b /dev/${disk}1 ] && { mountpoint -q "$2" || mount -t vfat /dev/${disk}1 "$2"; }; then
        echo "mount $2 vfat protect:0" > "/run/cdj/udev_$1"
        echo "start-player: USB stick mounted at $2"
    fi
    shift 2
done
# What the Wi-Fi monitor would have written (wifi-state.tbl), so the player does
# not wait for it.
while read -r file content; do
    case $file in /*) echo "$content" > "$file" ;; esac
done < /usr/lib/cdj/wifi-state.tbl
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
# With libraries of the mods beside it, the script that guards them starts it.
[ ! -x @PLAYER@.start ] || exec @PLAYER@.start
exec @PLAYER@
