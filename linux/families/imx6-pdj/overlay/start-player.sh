#!/bin/sh
# Stands in for the unit's rc scripts and the player's apl_start on the
# virtual machine: no NAND partitions, no USB gadget or hub, no sub-CPU
# set-up, no U-Boot settings.
#
# /dev/vda is the unit's own storage the profile names (MODEL_STORAGE), kept
# between runs and formatted at the first boot: the settings partition at
# /root/settings, or the DJS-1000's eMMC at /mnt/emmc, vfat as its
# usb_gadget.sh mounts it, where the player keeps its internal samples.
# /dev/vdb, when there is one, is the USB stick image in the first of the
# profile's USB slots (MODEL_USB), /dev/vdc the one in the second: one FAT16
# partition each.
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
# shellcheck disable=SC2194  # filled in from the profile
case @STORAGE_FS@ in
    vfat) options=rw,dmask=000,fmask=000,shortname=mixed,utf8,noatime format="mkfs.vfat -F 32" ;;
    *) options=rw format="mke2fs -q" ;;
esac
mkdir -p @STORAGE_MOUNT@
mount -t @STORAGE_FS@ -o $options /dev/vda @STORAGE_MOUNT@ 2>/dev/null ||
    { $format /dev/vda && mount -t @STORAGE_FS@ -o $options /dev/vda @STORAGE_MOUNT@; }
# The folders apl_start makes for a player that keeps settings in /root/data
# and its browse links in /root/pdj (MODEL_DIRS).
# shellcheck disable=SC2043  # @DIRS@ is a list
for dir in @DIRS@; do mkdir -p "$dir"; done
mkdir -p /run/cdj/jog
# The player picks its sound card and controls by the board revision.
sed 's/^Revision.*/Revision : @BOARD_REVISION@/' /proc/cpuinfo > /run/cdj/cpuinfo
# As apl_start does: no RT throttling for the audio threads.
sysctl -w kernel.sched_rt_runtime_us=-1 > /dev/null
# As the unit's rc.d/init.d/network does, with or without a network: parts of
# the player talk to each other through 127.0.0.1. With the loopback down its
# database listener cannot reach the database daemon, tries again three times
# a second and leaves a socket open each time, until the player has no file
# descriptors left after five minutes; and its portmapper, mountd and NFS
# server end with "Transport Regist Fail", so that the other players on the
# Pro DJ Link segment cannot read its USB sticks.
ifconfig lo 127.0.0.1 up
# On the Pro DJ Link segment: the player only asks the card for its link
# (ETHTOOL_GLINK) and the switch for its ports, then takes its address with
# udhcpc or AutoIP; it never brings the interface up itself.
if grep -qw cdj.djlink /proc/cmdline; then
    ifconfig eth0 up
fi
# There is no udev to name the virtio-serial ports.
mkdir -p /dev/virtio-ports
for port in /sys/class/virtio-ports/*; do
    [ -f "$port/name" ] && ln -sf "/dev/${port##*/}" "/dev/virtio-ports/$(cat "$port/name")"
done
# The stick is announced as the unit's udev rules announce it, as soon as
# the player has opened the slot's mailbox: one "mount <path>" in it, which
# is all the player's reader (read_sf_rbp) takes there. A "connect" written
# before it is not one of its words, and when the player reads late the two
# arrive as one message, "connectmount ...", so the stick is never mounted
# and USB shows 'NO USB'. Mounted as the unit mounts it, writable: the
# player opens its database read-write, and the image is a snapshot that
# QEMU throws away.
set -- @USB_SLOTS@
for disk in vdb vdc; do
    [ $# -ge 2 ] || break
    mkdir -p "$2"
    if [ -b /dev/${disk}1 ] &&
        mount -t vfat -o flush,dmask=000,fmask=000,shortname=mixed,utf8,noatime /dev/${disk}1 "$2"; then
        (until [ -p "/run/cdj/udev_$1" ]; do sleep 1; done
         printf "mount %s" "$2" > "/run/cdj/udev_$1"
         echo "start-player: USB stick mounted at $2") &
    fi
    shift 2
done
# A player that draws through X (the DJS-1000) has fslgnome among the rc
# services of its rc.conf, which starts X with the unit's own startx: so does
# this.
if grep -q '^cfg_services=.*fslgnome' /etc/rc.d/rc.conf; then
    startx &
    until [ -S /tmp/.X11-unix/X0 ]; do sleep 1; done
    export DISPLAY=:0
fi
export HOME=/root LD_PRELOAD=/usr/lib/cdj/standin.so
# The mods' knobs (CDJ_<NAME>=<value>) come on the kernel command line, for
# the stand-in to read.
for arg in $(cat /proc/cmdline); do
    # shellcheck disable=SC2163  # $arg is the whole NAME=value
    case $arg in
        CDJ_*=*)
            export "$arg"
            # A mod's own library goes in front of the stand-in. This loader skips one that is
            # missing but dies of one that was cut short, so it first goes in front of something
            # that may die.
            library=/usr/lib/cdj/mods/${arg%%=*}.so
            if [ "${arg#*=}" != 0 ] && [ -f "$library" ] && LD_PRELOAD="$library" /bin/true; then
                LD_PRELOAD="$library $LD_PRELOAD"
            fi
            ;;
    esac
done
set -- @PLAYER@
cd "${1%/*}" || exit 1
# Until the player's window is up the stand-in keeps the loading screen on X.
# Only the player may see this: a command run under the stand-in with it
# would leave the screen's process holding that command's output.
[ -n "$DISPLAY" ] && export STANDIN_LOADING=/usr/lib/cdj/bootlogo.fb
"$@"
code=$?
# Its last picture stays on the screen, so without this a player that died looks like one that hangs.
if [ $code -gt 128 ]; then
    echo "start-player: the player died of signal $((code - 128)); start it again"
else
    echo "start-player: the player ended by itself (exit code $code); start it again"
fi
