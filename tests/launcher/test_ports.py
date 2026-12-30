# SPDX-License-Identifier: GPL-2.0-or-later
"""Two programs never get one port, whoever started them, and a start whose
program does not come up says so and stops. The ports held are held by the
test itself; nothing here runs a player."""
import os
import socket
import subprocess
import sys
import threading
import types

import pytest

import cdj_monsock
import cdj_panelsock
import cdj_ports
from launcher import boot_deck, chain, deck, host, live, rig

RUN = os.path.dirname(os.path.abspath(cdj_ports.__file__))
MON = "/tmp/cdj-%s-%s-mon.sock"
BOARDS = ("gui", "main")

# A start in a process of its own: claims the monitors of its decks, says
# their ports, and lives until its input ends.
START = """
import sys
sys.path.insert(0, %r)
import cdj_monsock, cdj_ports
cdj_monsock._excluded = %r
try:
    print(*[cdj_monsock.spec("/tmp/cdj-%%s-%%s-mon.sock" %% (t, b)).split(":")[2].split(",")[0]
            for t in sys.argv[1:] for b in ("gui", "main")], flush=True)
except cdj_ports.NameTaken as e:
    print("taken", e, flush=True)
sys.stdin.read()
"""


@pytest.fixture(autouse=True)
def tcp(monkeypatch):
    monkeypatch.setenv("CDJ_MONSOCK_TCP", "1")
    monkeypatch.setattr(cdj_monsock, "_excluded", [])
    monkeypatch.setattr(cdj_monsock, "_known", set())
    monkeypatch.setattr(host, "windows_reserved_ranges", lambda proto: [])


@pytest.fixture
def starts():
    running = []

    def begin(*tags, blocks=()):
        p = subprocess.Popen([sys.executable, "-c", START % (RUN, list(blocks))] + list(tags), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
        running.append(p)
        return p
    yield begin
    for p in running:
        if p.poll() is None:
            p.kill()
        p.communicate()


def told(p):
    return p.stdout.readline().split()


def usual(tag, board):
    return cdj_panelsock.port_for(MON % (tag, board))


def test_a_name_keeps_its_usual_port_when_that_is_free(starts):
    # One whose ports are: Windows reserves other blocks after each restart.
    tag = next(t for t in ("aa%d" % n for n in range(1, 200)) if not any(cdj_ports.in_use(usual(t, b)) for b in BOARDS))
    assert [int(p) for p in told(starts(tag))] == [usual(tag, b) for b in BOARDS]


@pytest.mark.parametrize("decks", [2, 4])
def test_names_in_the_blocks_windows_reserves_get_ports_of_their_own(starts, decks):
    """All of them stepped to the first port after the block, and met there."""
    tags = ["bx%d" % n for n in range(1, decks + 1)]
    wanted = [usual(t, b) for t in tags for b in BOARDS]
    block = [(min(wanted), max(wanted))]
    p = starts(*tags, blocks=block)
    ports = [int(x) for x in told(p)]
    assert len(set(ports)) == 2 * decks and not any(lo <= x <= hi for x in ports for lo, hi in block)
    assert [cdj_monsock.tcp_port(MON % (t, b)) for t in tags for b in BOARDS] == ports      # a tool finds each


def test_starts_at_the_same_moment_share_no_port(starts):
    """Four starts of two decks whose names all want one port."""
    tags = [["s%d1" % n, "s%d2" % n] for n in range(4)]
    every = [usual(t, b) for pair in tags for t in pair for b in BOARDS]
    begun = [starts(*pair, blocks=[(min(every), max(every))]) for pair in tags]
    ports = [x for p in begun for x in told(p)]
    assert len(set(ports)) == 16


def test_a_port_another_program_has_is_left_to_it_and_the_tools_look_elsewhere(starts):
    with socket.create_server(("127.0.0.1", usual("held1", "gui"))):
        gui, _main = [int(x) for x in told(starts("held1"))]
        assert gui != usual("held1", "gui") and cdj_monsock.tcp_port(MON % ("held1", "gui")) == gui


def test_a_second_start_under_one_name_is_refused_until_the_first_has_ended(starts):
    first = starts("twice1")
    assert told(first)[0].isdigit()
    second = starts("twice1")
    assert told(second)[0] == "taken"
    lay = types.SimpleNamespace(run=RUN, tmp="/tmp")
    with pytest.raises(SystemExit, match="twice1 is running already"):
        boot_deck.claim_names(lay, {}, ["twice1"])
    first.kill()                            # not even its end is needed: the system drops its locks
    first.wait()
    boot_deck.claim_names(lay, {}, ["twice1"])


def test_a_program_of_the_start_uses_the_names_it_claimed(monkeypatch):
    env = {}
    boot_deck.claim_names(types.SimpleNamespace(run=RUN, tmp="/tmp"), env, ["own1"])
    child = subprocess.run([sys.executable, "-c", START % (RUN, []), "own1"], env=dict(os.environ, **env),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True)
    assert [int(p) for p in child.stdout.split()] == [cdj_monsock.tcp_port(MON % ("own1", b)) for b in BOARDS]


def test_two_launchers_pick_different_ports_before_anything_has_opened_them():
    pick = "import sys; sys.path.insert(0, %r); import cdj_ports; print(cdj_ports.pick(42150), flush=True); sys.stdin.read()" % RUN
    held = [subprocess.Popen([sys.executable, "-c", pick], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            for _ in range(3)]
    ports = {p.stdout.readline().strip() for p in held} | {str(host.pick_tcp_port(42150))}
    for p in held:
        p.communicate()
    assert len(ports) == 4


def test_ports_of_a_block_are_free_together_and_one_not_kept_is_given_again():
    base = host.pick_tcp_port(43210, keep=False)
    assert host.pick_tcp_port(43210, keep=False) == base
    with socket.create_server(("127.0.0.1", base + 1)):
        assert host.pick_port_block(base, 2) >= base + 2
    udp = deck.free_udp_block(41000, 2)
    assert deck.free_udp_block(41000, 2) <= udp - 2


def test_a_start_without_a_free_port_says_so(monkeypatch):
    monkeypatch.setattr(cdj_ports, "in_use", lambda port, kind="tcp": True)
    monkeypatch.setattr(host.cdj_ports, "pick", lambda *a, **k: None)
    with pytest.raises(SystemExit, match="no free TCP port"):
        host.pick_tcp_port(42150)


def monitor(name):
    """A QEMU's monitor, as far as saying its name goes: its port."""
    listener = socket.create_server(("127.0.0.1", 0))

    def serve():
        while True:
            try:
                c, _ = listener.accept()
            except OSError:
                return
            with c:
                c.sendall(b"QEMU 9.2 monitor - type 'help' for more information\r\n(qemu) ")
                try:
                    while c.recv(100):
                        c.sendall(b"info name\x1b[K\r\n" + name.encode() + b"\r\n(qemu) ")
                except OSError:
                    pass
    threading.Thread(target=serve, daemon=True).start()
    return listener


@pytest.mark.parametrize("says, answers", [("cdj-me1-gui-mon", True), ("cdj-you1-gui-mon", False), ("", True)])
def test_a_tool_refuses_the_monitor_of_another_deck(monkeypatch, says, answers):
    with monitor(says) as m:
        monkeypatch.setattr(cdj_monsock, "first_port", lambda name: m.getsockname()[1])
        if answers:
            cdj_monsock.connect(MON % ("me1", "gui")).close()
        else:
            with pytest.raises(cdj_ports.OtherDeck, match="monitor of cdj-you1-gui-mon, not of cdj-me1-gui-mon"):
                cdj_monsock.connect(MON % ("me1", "gui"))
            assert not cdj_monsock.is_up(MON % ("me1", "gui"))


def test_a_key_for_a_deck_that_is_off_reaches_no_other_deck():
    name = "/tmp/cdj-panel-keys-off1.sock"
    assert cdj_ports.reserve(cdj_panelsock.port_for(name), "udp")       # some other player's now
    with pytest.raises(OSError, match="off1 is not running"):
        cdj_panelsock.press(name, 0x14, 1)


def test_the_relay_and_main_are_given_the_same_state_port():
    """MAIN gets both names with their ports; the relay finds them by the name alone."""
    names = ["cdj-panel-%s-st1" % what for what in ("keys", "state")]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
        other.bind(("127.0.0.1", cdj_panelsock.port_for(names[1])))
        boot_deck.claim_names(types.SimpleNamespace(run=RUN, tmp="/tmp"), {}, ["st1"])
        port = cdj_ports.lookup(names[1], "udp")
        assert port != cdj_panelsock.port_for(names[1])
        assert cdj_panelsock.addr_for("/x/%s.sock" % names[1])[1] == port
        assert cdj_panelsock.port_for("C:/x/%s.sock:%d" % (names[1], port)) == port


def test_a_second_rig_under_one_name_is_refused_and_leaves_the_first_its_logs(monkeypatch, tmp_path, starts):
    told(starts("rig1"))
    log = tmp_path / "bridge-main-rig1.log"
    log.write_text("the first one's")
    monkeypatch.setattr(rig, "Layout", lambda: types.SimpleNamespace(run=RUN, tmp=str(tmp_path)))
    monkeypatch.setenv("NDECKS", "1")
    with pytest.raises(SystemExit, match="rig1 is running already"):
        rig.main(["rig"])
    assert log.read_text() == "the first one's"


def dead_deck(tmp_path, code="print('Failed to find an available port'); raise SystemExit(1)"):
    d = boot_deck.Deck.__new__(boot_deck.Deck)
    d.tag, d.closed, d.failed, d.vnc_port_file = "dead1", False, False, None
    d.gui_respawns, d.gui_log, d.gui_env = 0, str(tmp_path / "gui.log"), dict(os.environ)
    d.gui_argv = [sys.executable, "-c", code]
    d.main = types.SimpleNamespace(poll=lambda: None)
    return d


def test_a_display_that_does_not_come_up_stops_the_start_and_says_why(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("LAUNCHER_STOP_FILE", str(tmp_path / "stop"))
    monkeypatch.setattr(boot_deck.time, "sleep", lambda s: None)
    d = dead_deck(tmp_path)
    d._spawn_gui()
    for _ in range(d.GUI_RESPAWNS + 1):
        d.gui.wait()
        d.watch_gui()
    assert not d.running() and d.failed and chain.stop_requested()
    assert "its display program ended at once (exit code 1): Failed to find an available port" in chain.stop_reason()
    assert "The start is stopped" in capsys.readouterr().err


def test_a_display_that_ends_later_leaves_the_deck_playing(monkeypatch, tmp_path):
    monkeypatch.setenv("LAUNCHER_STOP_FILE", str(tmp_path / "stop"))
    d = dead_deck(tmp_path)
    d._spawn_gui()
    d.gui.wait()
    d.gui_started -= d.GUI_EARLY_S + 1
    d.watch_gui()
    assert d.running() and not d.failed and not chain.stop_requested()


def test_a_relay_that_ends_stops_the_start(monkeypatch, tmp_path):
    monkeypatch.setenv("LAUNCHER_STOP_FILE", str(tmp_path / "stop"))
    monkeypatch.setattr(boot_deck, "claim_names", lambda *a: None)
    real, sleeper = subprocess.Popen, "import os, time\nwhile not os.path.exists(%r): time.sleep(0.05)" % str(tmp_path / "stop")
    monkeypatch.setattr(live.subprocess, "Popen", lambda argv, **k: real([sys.executable, "-c", "raise SystemExit(1)"]))
    monkeypatch.setattr(live.chain, "start_script", lambda *a, **k: real([sys.executable, "-c", sleeper]))
    live.main(["show", "1"])
    assert "the relay for the keys and the controller ended" in chain.stop_reason()


def test_a_board_program_that_does_not_come_up_is_named(tmp_path):
    m, lay = types.SimpleNamespace(id="djm450", title="DJM-450"), types.SimpleNamespace(logs=str(tmp_path))
    (tmp_path / "djm450-panel.log").write_text("starting\naddress in use\n")
    program = subprocess.Popen([sys.executable, "-c", "raise SystemExit(1)"])
    program.wait()
    board = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        said = deck.not_up(m, lay, [("panel", [])], [program], [board])
        assert said == "the DJM-450's panel did not come up (exit code 1): address in use"
    finally:
        board.communicate()
    assert deck.not_up(m, lay, [("panel", [])], [program], [board]) == ""       # the board itself had ended
