#!/bin/sh
# The interface the launcher adds with --net, brought up for the
# player's online features. net.ifnames=0 (the launcher adds it too) keeps it
# eth0, the name the player's own network code expects. Without the interface
# there is nothing to do, and the player must not wait for it: the launcher
# marks a run with the interface by net.ifnames=0 on the kernel command line.
# SLIRP serves DHCP; the player reads the link up from /var/net_eth0_state.dat,
# the file its own link monitor would write.
grep -qw net.ifnames=0 /proc/cmdline || exit 0
# On Pro DJ Link the unit's own link monitor owns eth0 (start-ethernet0).
grep -qw cdj.djlink /proc/cmdline && exit 0
iface=eth0
n=0
while [ ! -e /sys/class/net/$iface ] && [ $n -lt 15 ]; do sleep 1; n=$((n + 1)); done
[ -e /sys/class/net/$iface ] || exit 0
ip link set $iface up
udhcpc -i $iface -t 5 -n -q
if ip -f inet -o addr show "$iface" | grep -q inet; then
    echo -n up > /var/net_${iface}_state.dat
fi
