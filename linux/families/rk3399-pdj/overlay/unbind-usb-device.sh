#!/bin/sh
# USB STOP. The firmware's own script looks up the stick's USB port through
# udev to tell the player which slot let go; the stick here is a virtio disk
# with no USB parent, so that lookup fails and the player is never told.
# Its one argument after the options is the mount path, which names the slot
# in MODEL_USB.
for path; do :; done
umount -l "$path"
set -- @USB_SLOTS@
while [ $# -ge 2 ] && [ "$2" != "$path" ]; do shift 2; done
[ $# -ge 2 ] && printf "umount %s" "$path" > "/run/cdj/udev_$1"
