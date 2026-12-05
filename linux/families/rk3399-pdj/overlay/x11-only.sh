#!/bin/sh
# X once the virtual GPU's DRM device is there.
n=0
while [ ! -e /dev/dri/card0 ] && [ $n -lt 30 ]; do sleep 1; n=$((n + 1)); done
[ -e /dev/dri/card0 ] || echo "x11-only: no /dev/dri/card0 after $n s"
exec X :0
