# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/sites.py: the firmware addresses the launcher pokes are looked up
in the installed MAIN image by the anchors of the model's player module, and
the poke that needs a site that is not found is left out."""

import os
import struct
import sys
from types import SimpleNamespace

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import boot_decks, dsp_module, firmware, host, instrumented_batch, model, play_real_dsp, rig, sites  # noqa: E402

REAL_MAIN = os.path.join(EMU, "..", "extract", "main_unpacked.bin")
REAL_GUI = os.path.join(EMU, "..", "extract", "gui_unpacked.bin")
GUI_IDLE_LOOP = bytes.fromhex("62127201AFFC2122")    # mov.l @r1,r2 / add #1,r2 / bra back / mov.l r2,@r1
needs_real_main = pytest.mark.skipif(not os.path.exists(REAL_MAIN), reason="extract/main_unpacked.bin not present")

# Where the anchors land in the supported update (CDJ-2000NXS2 MAIN 1.87).
NXS2_187 = {
    "load_poke_pc": 0x082F04D8,
    "load_poke_addr": 0x0994CC18,
    "set_flag": 0x08516448,
    "own_mac": 0x0A35F754,
    "deck_ready": 0x0B5125B8,
    "colour_capability": 0x0A35FAAA,
    "sr_save_slot": 0x0AB87D8C,
    "native_memcmp": 0x085336B0,
    "native_strlen": 0x085341C0,
    "native_memcpy": 0x085336DC,
    "native_memset": 0x08533D50,
    "native_movmem": 0x08531F88,
    "dsp_idle": (0x80076F00, 0x008AC668, 0x008BC670),
    "dsp_play": (0x008A738C, 0x008A7802),
}


def layout_with(tmp_path, main=None, m=None):
    extract = tmp_path / "extract"
    lay = SimpleNamespace(root=str(tmp_path), extract=str(extract), emu=EMU)
    folder = model.extract_dir(lay, m or model.load())
    os.makedirs(folder, exist_ok=True)
    if main is not None:
        with open(os.path.join(folder, "main_unpacked.bin"), "wb") as f:
            f.write(main)
    return lay


def test_no_installed_image_has_no_sites(tmp_path):
    found = sites.find(layout_with(tmp_path))
    assert found.pinned and found.board_image and found.values == {}
    assert found.switched_off(model.load()) == []


def test_an_image_without_the_sites_leaves_every_poke_out(tmp_path):
    found = sites.find(layout_with(tmp_path, bytes(0x40000)))
    assert not found.pinned and not found.board_image
    assert found.values == dict.fromkeys(NXS2_187)
    off = found.switched_off(model.load())
    assert len(off) == len([1 for names, _ in sites.OFF if all(n in found.values for n in names)]) + len(sites.UNPINNED)
    assert any("load poke" in line for line in off)
    assert found.sr_seed_slot() == "0"


def test_a_player_is_warned_about_the_sites_it_names(tmp_path):
    xdj700 = model.load("xdj700")
    found = sites.find(layout_with(tmp_path, bytes(0x40000), xdj700), xdj700)
    assert not found.pinned and found.values == {"own_mac": None, "main_idle": None, "dsp_idle": None}
    off = dict(sites.OFF)
    assert found.switched_off(xdj700) == [off[("own_mac",)], off[("dsp_idle",)], off[("main_idle",)]]
    assert found.dsp_idle() is None and found.main_idle() == {}


def test_an_image_run_in_place_of_the_installed_one_is_pinned_by_its_own_hash(tmp_path, monkeypatch):
    m = model.load()
    lay = layout_with(tmp_path, bytes(0x40000))
    other = tmp_path / "under_test.bin"
    other.write_bytes(bytes(0x40000) + b"\x01")
    assert not sites.find(lay, m, str(other)).pinned
    stock = sites.firmware.stock_main_sha256(m)
    real = sites.firmware.installed_sha256
    monkeypatch.setattr(sites.firmware, "installed_sha256", lambda path: stock if path == str(other) else real(path))
    found = sites.find(lay, m, str(other))
    assert found.pinned and found.board_image
    assert not sites.find(lay, m).pinned


def test_an_image_run_in_place_of_the_installed_one_gets_its_own_sites(tmp_path, monkeypatch):
    m = model.load()
    lay = layout_with(tmp_path, bytes(0x40000))
    other = tmp_path / "under_test.bin"
    other.write_bytes(bytes(0x40000) + b"\x01")
    seen = []
    monkeypatch.setattr(sites, "_found", lambda path, *rest: seen.append(path) or dict.fromkeys(NXS2_187))
    sites.find(lay, m)
    sites.find(lay, m, str(other))
    assert seen[0].endswith("main_unpacked.bin") and seen[1] == str(other)


def test_the_load_driver_waits_for_the_ready_word_only_where_it_is_found(tmp_path, monkeypatch):
    lay = layout_with(tmp_path, bytes(0x40000))
    lay.run = str(tmp_path)
    env = {"AUTOLOAD": "1"}
    boot_decks.batch_env(env, lay)
    assert env["READY_WAIT"] == "0" and "READY_ADDR" not in env
    monkeypatch.setattr(sites, "find", lambda lay: sites.Sites(dict(NXS2_187), True, True))
    env = {"AUTOLOAD": "1"}
    boot_decks.batch_env(env, lay)
    assert env["READY_ADDR"] == "0x0B5125B8" and "READY_WAIT" not in env


@pytest.mark.parametrize("board_image", [True, False])
def test_the_native_libc_hooks_follow_the_found_routines_and_the_ram_reads_the_nxs2_image(monkeypatch, board_image):
    monkeypatch.setattr(host, "is_windows", lambda: True)
    monkeypatch.setattr(host, "windows_reserved_ranges", lambda proto: [])
    monkeypatch.setattr(sites, "find", lambda lay, m: sites.Sites(dict(NXS2_187), True, board_image))
    env = {"NOSOUND": "1", "C66X_JIT": "", "MODULE": "none", "DJLINK": "0"}
    rig.rig_env(env, "t", "1", "120")
    assert env["CDJ_NATIVE_LIBC"] == "0x085336B0:0x085341C0"
    assert env.get("CDJ_RAM_DIAG") == (None if board_image else "0")


def test_the_native_copy_tier_is_opt_in_and_needs_all_its_routines(monkeypatch):
    monkeypatch.setattr(host, "is_windows", lambda: True)
    monkeypatch.setattr(host, "windows_reserved_ranges", lambda proto: [])
    base = {"NOSOUND": "1", "C66X_JIT": "", "MODULE": "none", "DJLINK": "0"}
    monkeypatch.setattr(sites, "find", lambda lay, m: sites.Sites(dict(NXS2_187), True, True))
    env = dict(base)
    rig.rig_env(env, "t", "1", "120")
    assert "CDJ_NATIVE_COPY" not in env
    env = dict(base, CDJ_NATIVE_COPY="1")
    rig.rig_env(env, "t", "1", "120")
    assert env["CDJ_NATIVE_COPY"] == "0x085336DC:0x08533D50:0x08531F88"
    monkeypatch.setattr(sites, "find", lambda lay, m: sites.Sites(dict(NXS2_187, native_movmem=None), True, True))
    env = dict(base, CDJ_NATIVE_COPY="1")
    rig.rig_env(env, "t", "1", "120")
    assert env["CDJ_NATIVE_COPY"] == "0"
    monkeypatch.setattr(sites, "find", lambda lay, m: sites.Sites(dict(NXS2_187, native_strlen=None), True, True))
    env = dict(base)
    rig.rig_env(env, "t", "1", "120")
    assert env["CDJ_NATIVE_LIBC"] == "0"


def test_the_seed_slot_is_the_found_one_else_the_boards_on_the_boards_own_image():
    assert sites.Sites({"sr_save_slot": 0x0AB87D8C}, True, True).sr_seed_slot() == "0x0AB87D8C"
    assert sites.Sites({"sr_save_slot": None}, True, True).sr_seed_slot() == "0"
    assert sites.Sites({}, False, False).sr_seed_slot() == "0"


def test_the_rig_arms_the_dsp_skips_only_where_their_code_is_found(monkeypatch):
    monkeypatch.setattr(host, "is_windows", lambda: True)
    monkeypatch.setattr(host, "windows_reserved_ranges", lambda proto: [])
    base = {"NOSOUND": "1", "C66X_JIT": "", "MODULE": "none", "DJLINK": "0"}
    monkeypatch.setattr(sites, "find", lambda lay, m: sites.Sites(dict(NXS2_187), True, True))
    env = dict(base)
    rig.rig_env(env, "t", "1", "120")
    assert env["CDJ_C6X_IDLE"] == "0x80076F00:0x008AC668:0x008BC670"
    assert env["C66X_IDLE_ISR_FAST"] == "1"
    assert env["CDJ_C6X_PLAY"] == "0x008A738C:0x008A7802"
    monkeypatch.setattr(sites, "find",
                        lambda lay, m: sites.Sites(dict(NXS2_187, dsp_idle=None, dsp_play=None), True, True))
    env = dict(base)
    rig.rig_env(env, "t", "1", "120")
    assert not {"CDJ_C6X_IDLE", "C66X_IDLE_ISR_FAST", "CDJ_C6X_PLAY"} & set(env)


@pytest.mark.parametrize("pc, knob", [(0x0E51058A, "0x0E51058A"), (None, "")])
def test_the_rig_halts_the_display_idle_loop_only_where_it_is_found(monkeypatch, pc, knob):
    monkeypatch.setattr(host, "windows_reserved_ranges", lambda proto: [])
    monkeypatch.setattr(sites, "find", lambda lay, m: sites.Sites({"gui_idle": pc}, False, False))
    env = {"NOSOUND": "1", "C66X_JIT": "", "MODULE": "none", "DJLINK": "0"}
    rig.rig_env(env, "t", "1", "120")
    assert env["CDJ_GUI_IDLE_PC"] == knob


@pytest.mark.parametrize("loops, pc", [((0x40,), 0x0E500040), ((0x120,), 0x0E500120), ((), None), ((0x40, 0x120), None)])
def test_the_display_idle_loop_is_found_by_its_code_wherever_it_is(tmp_path, loops, pc):
    image = bytearray(0x400)
    struct.pack_into(">III", image, 0x10, 0x0E500000, 0x30200, 0x200)    # one segment, its source at 0x200
    for at in loops:
        image[0x200 + at:0x208 + at] = GUI_IDLE_LOOP
    path = tmp_path / "gui_unpacked.bin"
    path.write_bytes(image)
    assert sites._gui_idle(str(path), 0, 0, EMU, "cdj2000nxs2") == pc


@pytest.mark.skipif(not os.path.exists(REAL_GUI), reason="extract/gui_unpacked.bin not present")
def test_the_real_display_image_holds_one_idle_loop():
    assert sites._gui_idle(REAL_GUI, 0, 0, EMU, "cdj2000nxs2") == 0x0E51058A


def test_modules_compiled_while_playing_are_kept_per_generator_version(monkeypatch):
    monkeypatch.setattr(host, "windows_reserved_ranges", lambda proto: [])
    monkeypatch.setattr(sites, "find", lambda lay, m: sites.Sites({}, False, False))
    monkeypatch.setattr(rig, "jit_module", lambda env, m: "")
    folders = []
    for version in ("1", "2"):
        monkeypatch.setattr(dsp_module, "_generator", lambda lay, version=version: version)
        env = {"NOSOUND": "1", "DJLINK": "0"}
        rig.rig_env(env, "t", "1", "120")
        folders.append(env["C66X_JIT_AUTO"])
    assert [os.path.basename(f) for f in folders] == ["auto-1", "auto-2"]


def test_the_load_poke_needs_both_its_sites(tmp_path):
    env = {}
    instrumented_batch.batch_env(env, sites.Sites({}, False, False), model.load())
    assert env["CDJ_PPOKE"] == ""
    assert "CDJ_FWTRACE" not in env and "CDJ_FWLOG" not in env
    env = {}
    instrumented_batch.batch_env(env, sites.Sites(dict(NXS2_187), True, True), model.load())
    assert env["CDJ_PPOKE"] == "0x082f04d8:0x0994CC18:1:0"
    assert "CDJ_FWTRACE" not in env and "CDJ_FWLOG" not in env
    assert env["RAMSNAP"] == "0x09947000:0x01713000"
    env = {"TAPS": "0x08000100", "LOGPCS": "0x08000200"}
    instrumented_batch.batch_env(env, sites.Sites({}, False, False), model.load())
    assert env["CDJ_FWTRACE"] == "0x08000100" and env["CDJ_FWLOG"] == "0x08000200"


def test_a_found_site_replaces_the_supported_address():
    found = sites.Sites(dict(NXS2_187, load_poke_pc=0x082F0238, colour_capability=0x0A35F9AA), False, False)
    env = {}
    instrumented_batch.batch_env(env, found, model.load())
    assert env["CDJ_PPOKE"].startswith("0x082f0238:0x0994CC18:")
    env = {}
    play_real_dsp.batch_env(env, found)
    assert env["MPOKE"] == "0x0A35F9AA:3:1"
    assert "TAPS" not in env and "CDJ_PPOKE_ARM" not in env


def test_the_supported_update_keeps_its_pokes():
    env = {"LADDER": "0"}
    play_real_dsp.batch_env(env, sites.Sites(dict(NXS2_187), True, True))
    assert env["MPOKE"] == "0x0A35FAAA:3:1"
    assert env["TAPS"] == "0x08443252,0x08443276,0x0842A160,0x084E294E"


@needs_real_main
def test_the_signatures_find_the_supported_addresses_in_the_supported_image(tmp_path):
    values = sites._found(os.path.abspath(REAL_MAIN), 0, 0, EMU, "cdj2000nxs2")
    assert values == NXS2_187


# What the older players' launcher anchors find in their stock MAIN image: the
# SR seed slot the SH7763 boards (hw/dj/boards/cdj2000, cdj900) default to,
# the buffer the firmware keeps its own MAC in, and the DSP's busy-wait loop
# with its stack range, and the entry of the function the C6727 board hooks (measured by sampling the PC of recorded plays).
C6727_STACK = (0x10005000, 0x10006600)
C6747_STACK = (0x11804AE0, 0x11805C00)
OLDER_STOCK = {
    "cdj2000": {"sr_save_slot": 0x04FC45F0, "own_mac": 0x04C0878C, "main_idle": (0x04238BB0, 0x4B0B),
                "dsp_idle": (0x80047B80,) + C6727_STACK, "dsp_creg9": 0x8004CDA0},
    "cdj2000nxs": {"sr_save_slot": 0x04D13694, "own_mac": 0x04CF2498, "dsp_idle": (0xC004CB8C,) + C6747_STACK,
                   "main_idle": (0x042855EC, 0x4B0B)},
    "cdj900": {"sr_save_slot": 0x04FC287C, "own_mac": 0x04C06398, "dsp_idle": (0x80047B80,) + C6727_STACK,
               "dsp_creg9": 0x8004CDA0, "main_idle": (0x04239B28, 0x4B0B)},
    "cdj900nxs": {"own_mac": 0x0A4DEA6C, "dsp_idle": (0xC004CD0C,) + C6747_STACK,
                  "main_idle": (0x08AC2256, 0x4A0B)},
    "xdj1000": {"own_mac": 0x0D2BE5C0, "dsp_idle": (0xC004CD0C,) + C6747_STACK,
                "main_idle": (0x08C5D796, 0x4A0B)},
    "xdj1000mk2": {"own_mac": 0x0C7A491C, "dsp_idle": (0xC004EDCC,) + C6747_STACK,
                   "main_idle": (0x093F1E8E, 0x4A0B)},
    "cdj850": {"main_idle": (0x0C0B8EAE, 0xB013)},
    "xdj700": {"own_mac": 0x0A8BE5F4, "dsp_idle": (0xC004C8CC,) + C6747_STACK,
               "main_idle": (0x08CB86A2, 0x4A0B)},
}


@pytest.mark.parametrize("model_id", sorted(OLDER_STOCK))
def test_the_older_decks_find_their_sites_in_their_stock_image(model_id):
    m = model.load(model_id)
    path = os.path.join(EMU, "..", m.extract, "main_unpacked.bin")
    if not os.path.exists(path):
        pytest.skip("%s not present" % path)
    if firmware.installed_sha256(path) != firmware.stock_main_sha256(m):
        pytest.skip("%s is not the supported update" % path)
    values = sites._found(os.path.abspath(path), 0, 0, EMU, model_id)
    assert values == OLDER_STOCK[model_id]


@pytest.mark.parametrize("model_id", ["cdj2000", "xdj1000", "cdj850"])
def test_the_main_idle_loop_is_found_by_its_code_wherever_it_is(tmp_path, model_id):
    m = model.load(model_id)
    layout_with(tmp_path, bytes(0x100), m)    # puts mods/ and players/ on the path
    player = sites._player(EMU, m)
    order = "big" if player.MAIN_PROFILE.byteorder == ">" else "little"
    loop = b"".join(w.to_bytes(2, order) for w in player.LAUNCHER["main_idle"].sig)
    head = "0x%04X" % player.LAUNCHER["main_idle"].sig[0]
    for places, pc in (((0x40,), 0x40), ((0x1230,), 0x1230), ((), None), ((0x40, 0x1230), None)):
        image = bytearray(0x4000)
        for at in places:
            image[at:at + len(loop)] = loop
        path = tmp_path / ("main%s.bin" % "-".join(map(str, places)))
        path.write_bytes(image)
        values = sites._found(str(path), 0, len(image), EMU, model_id)
        knobs = sites.Sites(values, False, False).main_idle()
        assert knobs == ({} if pc is None else {
            "CDJ_MAIN_IDLE_PC": "0x%08X" % (player.MAIN_PROFILE.flash_base + pc), "CDJ_MAIN_IDLE_HEAD": head})


def test_a_main_that_counts_its_instructions_as_time_keeps_its_idle_loop():
    assert "main_idle" not in sites._player(EMU, model.load("cdj2000nxs2")).LAUNCHER


def test_a_dsp_loop_found_in_no_program_or_twice_is_left_out():
    sys.path.insert(0, os.path.join(EMU, "modtools"))
    import dspfind
    import sigfind
    loop = dspfind.DspLoop(program="11111111,22222222", load=0x80000000, sig="33333333,4444??44", off=4,
                            stack=(0, 0))
    word = lambda w: w.to_bytes(4, "little")
    image = word(0x11111111) + word(0x22222222) + word(0x33333333) + word(0x44441244)
    assert dspfind.loop_head(image, loop) == 0x8000000C
    for bad in (image[8:], image + image[8:], image + image):
        with pytest.raises(sigfind.NotApplied):
            dspfind.loop_head(bad, loop)


def test_a_dsp_address_is_the_one_its_mvk_and_mvkh_build():
    sys.path.insert(0, os.path.join(EMU, "modtools"))
    import dspfind
    place = dspfind.DspAddress(program="11111111", load=0x80000000, sig="33333333,0?????28,0?????68", at=4)
    word = lambda w: w.to_bytes(4, "little")
    mvk = 0x01800028 | 0x738C << 7
    mvkh = 0x01800068 | 0x008A << 7
    assert dspfind.built_address(word(0x11111111) + word(0x33333333) + word(mvk) + word(mvkh), place) == 0x008A738C


def test_a_dsp_function_is_found_once_by_its_code():
    sys.path.insert(0, os.path.join(EMU, "modtools"))
    import dspfind
    import sigfind
    function = dspfind.DspFunction(program="11111111,22222222", load=0x80000000, sig="33333333,4444??44", off=4)
    word = lambda w: w.to_bytes(4, "little")
    image = word(0x11111111) + word(0x22222222) + word(0x33333333) + word(0x44441244)
    assert dspfind.function_head(image, function) == 0x8000000C
    for bad in (image[8:], image + image[8:], image + image):
        with pytest.raises(sigfind.NotApplied):
            dspfind.function_head(bad, function)


def test_the_creg9_stand_in_is_armed_where_the_function_is_found():
    assert sites.Sites({"dsp_creg9": 0x8004CDA0}, True, True).dsp_creg9() == "0x8004CDA0"
    assert sites.Sites({"dsp_creg9": None}, True, True).dsp_creg9() is None
    assert sites.Sites({}, True, True).dsp_creg9() is None
