# SPDX-License-Identifier: GPL-2.0-or-later
"""emulator/mods/: the shared signature-patch engine (sigpatch.py), the LZSS
encoder and GUI section re-encoder (scripts/firmware/), and the .UPD
container patcher (patch_update.py) that ties them together.

Everything below builds its own tiny synthetic images -- the real firmware is
never needed for these. A handful of tests at the bottom exercise the real
fw/unzipped/C2KNXS2.UPD and skip when it is not present, the same way the
rest of the suite treats firmware-gated tests."""
import collections
import os
import re
import check_image
import struct
import subprocess
import sys

import pytest

from scripts.firmware import lzss_decode
import patch_image
import patch_linux
import modelfw
import patch_update
import routines
import sigfind
import sigpatch
from firmware.formats import lzss, srec
from firmware.formats.crc import crc16_xmodem
from firmware.formats.upd import manifest
from firmware.formats.sections import MAIN_IMG_OFF, decode_gui, encode_gui, encode_main
from helpers import path, run_module, run_script

MAIN = patch_image.IMAGES["main"]
GUI = patch_image.IMAGES["gui"]
MAIN_MODS = patch_image.PATCH_SETS["main"]["cdj2000nxs2"].mods
MAIN_TABLES = patch_image.PATCH_SETS["main"]["cdj2000nxs2"].tables
GUI_MODS = patch_image.PATCH_SETS["gui"]["cdj2000nxs2"].mods
GUI_TABLES = patch_image.PATCH_SETS["gui"]["cdj2000nxs2"].tables


# -- formats.lzss: the production encoder -----------------------------------------

@pytest.mark.parametrize("data", [
    b"",
    b"A",
    b"AAAAAAAAAAAAAAAAAAAA",
    b"ABCDEFGHIJKLMNOPQRSTUVWXYZ" * 40,
    bytes((i * 37) % 256 for i in range(3000)),          # no short repeats
    (b"PUSH MEMORY rekordbox Database not found! " * 30),
])
def test_lzss_encode_round_trips(data):
    enc = lzss.pack(data)
    assert lzss_decode.unpack(enc, 0) == data


def test_lzss_encode_uses_matches_on_repeated_data():
    data = b"REPEATME" * 500
    enc = lzss.pack(data)
    assert len(enc) < len(data) // 4
    assert lzss_decode.unpack(enc, 0) == data


def test_lzss_encode_matches_reach_into_the_initial_space_fill():
    # The first bytes of a real stream are often spaces/padding; a match
    # referencing the ring's initial fill (before any real output exists)
    # must decode correctly, not just a match against prior real output.
    data = b"   " + b"padded header" + b"    trailer"
    enc = lzss.pack(data)
    assert lzss_decode.unpack(enc, 0) == data


# -- encode_gui: the section re-encoder ---------------------------------------

def test_crc16_xmodem_matches_the_standard_check_value():
    # The well-known CRC-16/XMODEM check value for the ASCII string
    # "123456789" -- confirms the polynomial/init/no-reflect choice
    # independently of anything in this project.
    assert crc16_xmodem(b"123456789") == 0x31C3


def test_encode_gui_round_trips_through_decode_gui():
    header = b"CDJ-2000NXS2GUI Ver9.99        0"
    payload = b"synthetic GUI image payload " * 200
    section = encode_gui(header, payload)
    hdr, declared, avail, out = decode_gui(section)
    assert patch_update.upd.version(hdr) == "9.99"
    assert out == payload
    # the trailer is a real checksum, not a placeholder: flipping a stream
    # byte must be caught by recomputing it, not silently accepted
    tampered = bytearray(section)
    tampered[0x24] ^= 0xFF
    assert crc16_xmodem(tampered[:-2]) != struct.unpack(">H", tampered[-2:])[0]


def test_encode_gui_output_bounds_decode_gui_input():
    # decode_gui() must read exactly the declared stream, not the
    # whole section -- otherwise the trailer bytes get fed to the LZSS
    # decoder as if they were more compressed data.
    header = b"CDJ-2000NXS2GUI Ver1.81        0"
    section = encode_gui(header, b"x" * 5000)
    declared = struct.unpack_from(">I", section, 0x20)[0]
    assert len(section) == 0x24 + declared + 2


def test_encode_main_keeps_the_s0_header_record():
    label = b"CDJ-2000NXS2MAINVer1.87        0"
    srecs = [b"S00E0000726F6D6F626A20206D6F74D8",
             srec.line(0, b"ipl-bytes"),
             srec.line(MAIN_IMG_OFF, b"old image"),
             b"S70500000000FA"]
    section = label + b"\r\n".join(srecs) + b"\r\n" + b"\x00\x00"
    out = encode_main(section, b"new image" * 10)
    lines = out[32:-2].split(b"\r\n")
    assert lines[:2] == srecs[:2]
    assert lines[-2] == srecs[3]


# -- sigpatch.py: the shared engine, on a made-up (non-GUI) profile --------------

def build_synthetic_image():
    """A tiny scatter-loaded image: one copy record carrying 16 halfwords of
    'code' with a signature in the middle, flanked by two untouched anchor
    halfwords; erased flash right after it for a new segment to land in."""
    flash_base, ram_base = 0x1000, 0x2000000
    profile = sigfind.ImageProfile(flash_base=flash_base, loadtab_off=0x10,
                                    loadtab_n=8, ram_base=ram_base, ram_end=ram_base + 0x2000)
    sig = [0xAAA1, 0x2222, 0x3333, 0x4444, 0x5555, 0x6666, 0x7777, 0x8888, 0x9999, 0xBBB2]
    code = [0x1010, 0x2020, 0x3030] + sig + [0xE0E0, 0xF0F0, 0xC0C0]
    assert len(code) == 16

    d = bytearray(0x100)
    for i, v in enumerate(code):
        struct.pack_into(">H", d, 0x70 + 2 * i, v)
    d[0x90:0xD0] = b"\xff" * 64                        # erased flash to place the routine in

    struct.pack_into(">III", d, 0x10 + 12 * 0, ram_base, flash_base + 0x70, 32)   # the code
    struct.pack_into(">III", d, 0x10 + 12 * 1, 0, 0, 0)                          # free record
    struct.pack_into(">III", d, 0x10 + 12 * 2, 0, 0, 0)                          # free record
    struct.pack_into(">III", d, 0x10 + 12 * 3, ram_base + 32, 16, 0)             # zero-fill closer

    mod = sigpatch.Mod(what="synthetic mod", target="test", fw_versions=("9.99",),
                       sig=sig, start=1, end=9, args=[], literal=False)
    return profile, bytes(d), {"synth": mod}


def test_sigpatch_places_the_routine_and_splices_the_call_site(tmp_path):
    profile, data, mods = build_synthetic_image()
    routine = b"\x12\x34\x56\x78"
    blob = tmp_path / "synth.bin"
    blob.write_bytes(routine)

    out = sigpatch.patch(profile, lambda name: str(blob), data, mods, ["synth"])

    img = sigfind.Image(profile, out)
    rec = img.recs[1]                          # the first free record, now used
    assert rec[2] == 16                        # routine padded up to 16 bytes
    seg_off = rec[1] - profile.flash_base
    assert out[seg_off:seg_off + len(routine)] == routine

    # sig[0] and sig[9] are outside start/end and must survive untouched
    assert struct.unpack_from(">H", out, 0x70 + 2 * 3)[0] == 0xAAA1
    assert struct.unpack_from(">H", out, 0x70 + 2 * 12)[0] == 0xBBB2
    # the replaced span in between is no longer the original signature
    assert out[0x70 + 2 * 4:0x70 + 2 * 12] != data[0x70 + 2 * 4:0x70 + 2 * 12]


def test_sigpatch_leaves_out_a_mod_whose_signature_is_not_found(tmp_path):
    profile, data, mods = build_synthetic_image()
    mods["synth"] = mods["synth"]._replace(sig=[0xDEAD, 0xBEEF, 0xF00D])
    blob = tmp_path / "synth.bin"
    blob.write_bytes(b"\0" * 4)
    report = {}
    out = sigpatch.patch(profile, lambda name: str(blob), data, mods, ["synth"], report=report)
    assert out == data
    assert report["synth"] == ("skipped", "call site found 0 times")


# -- sigpatch.py: two mods must stack, in either order, without colliding -------

def build_two_mod_image():
    """Two independent signatures in one image -- for the mod-combination
    guarantees: each mod gets its own non-overlapping routine space, that
    space and each mod's own call site do not move depending on which other
    mods are selected or in what order."""
    flash_base, ram_base = 0x1000, 0x2000000
    profile = sigfind.ImageProfile(flash_base=flash_base, loadtab_off=0x10,
                                    loadtab_n=8, ram_base=ram_base, ram_end=ram_base + 0x2000)
    sig_a = [0xAAA1, 0x2222, 0x3333, 0x4444, 0x5555, 0x6666, 0x7777, 0x8888, 0x9999, 0xBBB2]
    sig_b = [0xCCC1, 0x1112, 0x1113, 0x1114, 0x1115, 0x1116, 0x1117, 0x1118, 0x1119, 0xDDD2]
    code = ([0x1010, 0x2020, 0x3030] + sig_a + [0xE0E0, 0xF0F0, 0xC0C0]
            + [0x4040, 0x5050, 0x6060] + sig_b + [0x7070, 0x8080, 0x9090])

    d = bytearray(0x100)
    for i, v in enumerate(code):
        struct.pack_into(">H", d, 0x70 + 2 * i, v)
    seg_start = 0x70 + 2 * len(code)
    d[seg_start:seg_start + 64] = b"\xff" * 64

    struct.pack_into(">III", d, 0x10 + 12 * 0, ram_base, flash_base + 0x70, 2 * len(code))
    struct.pack_into(">III", d, 0x10 + 12 * 1, 0, 0, 0)
    struct.pack_into(">III", d, 0x10 + 12 * 2, 0, 0, 0)
    struct.pack_into(">III", d, 0x10 + 12 * 3, ram_base + 2 * len(code), 16, 0)

    mod_a = sigpatch.Mod(what="mod A", target="test", fw_versions=("9.99",),
                        sig=sig_a, start=1, end=9, args=[], literal=False)
    mod_b = sigpatch.Mod(what="mod B", target="test", fw_versions=("9.99",),
                        sig=sig_b, start=1, end=9, args=[], literal=False)
    return profile, bytes(d), {"mod_a": mod_a, "mod_b": mod_b}


def write_blobs(tmp_path, mods, size=4):
    """A routine file per mod, deliberately different sizes so padding to the
    next 16 bytes isn't accidentally the same for both."""
    paths = {}
    for i, name in enumerate(sorted(mods)):
        p = tmp_path / (name + ".bin")
        p.write_bytes(bytes([0x10 + i]) * (size + 3 * i))
        paths[name] = str(p)
    return lambda name: paths[name]


def replaced_span(profile, data, mod):
    off = sigfind.find_sig(sigfind.Image(profile, data), mod)
    return off + 2 * mod.start, off + 2 * mod.end


def test_mods_stack_regardless_of_order(tmp_path):
    profile, data, mods = build_two_mod_image()
    bp = write_blobs(tmp_path, mods)

    alone_a = sigpatch.patch(profile, bp, data, mods, ["mod_a"])
    both_ab = sigpatch.patch(profile, bp, data, mods, ["mod_a", "mod_b"])
    both_ba = sigpatch.patch(profile, bp, data, mods, ["mod_b", "mod_a"])

    assert both_ab == both_ba                     # combining does not care about order

    span_a = replaced_span(profile, data, mods["mod_a"])
    assert alone_a[slice(*span_a)] == both_ab[slice(*span_a)]   # same call site alone or combined

    offsets, _ = sigpatch.layout(bp, mods)
    rec = sigfind.Image(profile, both_ab).recs[1]
    seg_off = rec[1] - profile.flash_base
    routine_a = open(bp("mod_a"), "rb").read()
    lo, hi = seg_off + offsets["mod_a"], seg_off + offsets["mod_a"] + len(routine_a)
    assert both_ab[lo:hi] == alone_a[lo:hi] == routine_a


def test_a_mod_overlapping_another_is_left_out(tmp_path):
    profile, data, mods = build_two_mod_image()
    mods["mod_a_dup"] = mods["mod_a"]._replace(what="mod A duplicate")
    bp = write_blobs(tmp_path, mods)
    report = {}
    out = sigpatch.patch(profile, bp, data, mods, ["mod_a", "mod_a_dup"], report=report)
    assert report["mod_a"][0] == "applied"
    assert report["mod_a_dup"][0] == "skipped" and "overlaps" in report["mod_a_dup"][1]
    assert out == sigpatch.patch(profile, bp, data, mods, ["mod_a"])


def test_a_mod_added_to_a_patched_image_lands_where_patching_both_puts_it(tmp_path):
    # The segment layout is fixed by the registry, so adding mod_b to an image
    # that already has mod_a is the same image as patching both at once.
    profile, data, mods = build_two_mod_image()
    bp = write_blobs(tmp_path, mods, size=16)
    once = sigpatch.patch(profile, bp, data, mods, ["mod_a"])
    report = {}
    later = sigpatch.patch(profile, bp, once, mods, ["mod_a", "mod_b"], report=report)
    assert report == {"mod_a": ("present", ""), "mod_b": ("applied", "")}
    assert later == sigpatch.patch(profile, bp, data, mods, ["mod_a", "mod_b"])


# -- patch_image.py's list --------------------------------------------------------

def test_patch_image_list_prints_name_image_and_description():
    r = run_script("modtools/patch_image.py", "--list")
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert "%-8s [main] %s" % ("osc", MAIN_MODS["osc"].what) in lines
    assert "%-8s [gui] %s" % ("wave3", GUI_MODS["wave3"].what) in lines


# -- patch_update.py: the container-level tool -----------------------------------

def gui_section(version="1.81", payload=b"gui image bytes " * 50):
    header = ("CDJ-2000NXS2GUI Ver%s" % version).encode().ljust(32, b" ")
    return encode_gui(header, payload)


def build_upd(*sections):
    manifest = b"".join(b"%d\r\n" % len(s) for s in sections)
    return manifest + b"".join(sections)


def test_registry_only_lists_firmware_patchable_mods():
    reg = patch_update.registry("cdj2000nxs2")
    known = (set(GUI_MODS) | set(GUI_TABLES) | set(MAIN_MODS) | set(MAIN_TABLES)
             | set(patch_image.PATCH_SETS["dsp"]["cdj2000nxs2"].mods))
    withheld = {n for key, names in routines.by_row().items() if patch_linux.withheld(key) for n in names}
    assert withheld and set(reg) == known - withheld
    # the emulator-only knobs must never appear here
    assert "high_fps" not in reg and "live_clock" not in reg
    assert "three_band" not in reg          # that row's key, not the mod names
    options = {option for of in routines.parts().values() for option in of}     # these follow the mod they belong to
    rows = [row for row in routines.by_row() if row not in options]
    assert rows[-1] == "set_recorder_screen"    # behind the one it needs, for setup to ask in that order
    assert rows[:2] == ["high_fps", "live_clock"] and rows[2:-1] == sorted(rows[2:-1])
    assert {"ableton_link", "osc", "phrase", "tcnet", "three_band", "track_filter", "usb_midi"} <= set(rows)


@pytest.mark.parametrize("model", [m for m in modelfw.cdj_model.list_models() if not modelfw.no_update(m)])
def test_no_withheld_mod_goes_into_an_update_of_any_player(model, tmp_path, monkeypatch, capsys):
    """By its name, by a patch of it, or in the list: as the mods are now, and
    with every one of them withheld."""
    for why in (patch_linux.withheld, lambda mod: "Not yet."):
        monkeypatch.setattr(patch_linux, "withheld", why)
        rows = routines.by_row()
        kept_back = {key: why(key) for key in rows if why(key)}
        given = {n for key in rows if key not in kept_back for n in rows[key]}
        run_patch_update(monkeypatch, "--model", model, "--list")
        listed = [line.split()[0] for line in capsys.readouterr().out.splitlines()]
        assert "set_recorder_screen" in kept_back and not set(listed) & set(kept_back)
        for key, reason in kept_back.items():
            with pytest.raises(SystemExit, match=re.escape(reason)):
                run_patch_update(monkeypatch, "--model", model, tmp_path / "in.UPD", tmp_path / "out.UPD", key)
        assert not set(patch_update.registry(model)) & {n for key in kept_back for n in rows[key]} - given


def test_list_cli_shows_target_and_versions():
    r = run_script("modtools/patch_update.py", "--list")
    assert r.returncode == 0, r.stderr
    assert re.search(r"three_band\s+\[gui Ver1\.81, main Ver1\.87\] wave3 ", r.stdout)


def test_a_key_sign_does_not_end_a_run_whose_output_is_piped():
    """A Windows pipe is cp1252, which has no play sign: it becomes a question mark."""
    code = ("import sys; sys.path.insert(0, %r); import patch_update; "
            "patch_update.modelfw.no_update = lambda model: print('hold CALL \u25ba'); "
            "sys.argv = ['patch_update.py', '--list']; patch_update.main()" % path("modtools"))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=300, cwd=path(),
                       env=dict(os.environ, PYTHONIOENCODING="cp1252:strict", PYTHONUTF8="0"))
    assert r.returncode == 0, r.stderr
    assert b"hold CALL ?" in r.stdout


def test_repack_with_no_mods_is_byte_identical(tmp_path):
    upd = build_upd(gui_section(), b"driv-section", b"main-section", b"panl-section")
    src = tmp_path / "in.UPD"
    src.write_bytes(upd)
    out = tmp_path / "out.UPD"
    r = run_script("modtools/patch_update.py", src, out)
    assert r.returncode == 0, r.stderr
    assert out.read_bytes() == upd


def test_unknown_mod_errors_clearly(tmp_path):
    src = tmp_path / "in.UPD"
    src.write_bytes(build_upd(gui_section()))
    r = run_script("modtools/patch_update.py", src, tmp_path / "out.UPD", "not_a_mod")
    assert r.returncode != 0
    assert "unknown mod" in r.stderr


def test_version_mismatch_is_refused_unless_forced(tmp_path):
    src = tmp_path / "in.UPD"
    src.write_bytes(build_upd(gui_section(version="1.99")))
    out = tmp_path / "out.UPD"

    r = run_script("modtools/patch_update.py", src, out, "wave3")
    assert r.returncode != 0
    assert "verified only for gui Ver1.81" in r.stderr
    assert "Ver1.99" in r.stderr
    assert not out.exists()

    # --force-version bypasses the gate and reaches the real patch attempt,
    # which then fails for its own reason (no real wave3 signature here) --
    # proving the flag changed which check ran, not that patching succeeded.
    r = run_script("modtools/patch_update.py", src, out, "wave3", "--force-version")
    assert r.returncode != 0
    assert "verified only for" not in r.stderr
    assert "call site found" in r.stderr


def test_patch_update_calls_decode_then_patch_before_encoding(tmp_path):
    # --force-version walks the container all the way to GUI.patch(),
    # which fails on this synthetic payload for its own reason (no real
    # wave3 signature) -- proving decode() ran and handed the patcher real
    # image bytes, not just that the version gate can be bypassed.
    src = tmp_path / "in.UPD"
    src.write_bytes(build_upd(gui_section(version="1.81"), b"other-section"))
    r = run_script("modtools/patch_update.py", src, tmp_path / "out.UPD", "wave3")
    assert r.returncode != 0
    assert "call site found 0 times" in r.stderr


# -- patch_update.py combining mods, including across two target images ---------

class FakeTarget:
    """A stand-in for an image of patch_image.py: a MODS
    registry plus a patch() that runs it through sigpatch, for a target that
    is not the real GUI image."""

    def __init__(self, profile, mods, blob_path):
        self.MODS = mods
        self._profile = profile
        self._blob_path = blob_path
        self.sets = collections.defaultdict(lambda: sigpatch.PatchSet(profile, mods))

    def mods_for(self, model):
        return self.MODS

    def patch(self, image, names, model=None, report=None, spans=None):
        return sigpatch.patch(self._profile, self._blob_path, image, self.MODS, names, report=report, spans=spans)


def run_patch_update(monkeypatch, *args):
    # The made-up display images carry none of the real renderer sites.
    monkeypatch.setattr(check_image, "known_gui_sites", lambda img, profile: [(0, len(img))])
    monkeypatch.setattr(sys, "argv", ["patch_update.py"] + [str(a) for a in args])
    patch_update.main()


def fake_section(label, image):
    header = label.encode().ljust(32, b" ")
    return encode_gui(header, image)


def test_patch_update_combines_two_mods_on_one_target(tmp_path, monkeypatch):
    profile, image, mods = build_two_mod_image()
    bp = write_blobs(tmp_path, mods)
    fake = FakeTarget(profile, mods, bp)
    monkeypatch.setitem(patch_update.TARGETS, "gui", (lambda section, fw: decode_gui(section),
                                                       lambda section, image, fw: encode_gui(section[:32], image), fake))

    src = tmp_path / "in.UPD"
    src.write_bytes(build_upd(fake_section("FAKE-GUI Ver9.99", image)))

    out_ab, out_ba = tmp_path / "out_ab.UPD", tmp_path / "out_ba.UPD"
    run_patch_update(monkeypatch, src, out_ab, "mod_a", "mod_b")
    run_patch_update(monkeypatch, src, out_ba, "mod_b", "mod_a")
    assert out_ab.read_bytes() == out_ba.read_bytes()          # order does not reach the .UPD either

    sizes, hdrlen = manifest(out_ab.read_bytes())
    new_section = out_ab.read_bytes()[hdrlen:hdrlen + sizes[0]]
    _, _, _, patched_image = decode_gui(new_section)
    assert patched_image == sigpatch.patch(profile, bp, image, mods, ["mod_a", "mod_b"])


def test_patch_update_patches_two_targets_in_one_run(tmp_path, monkeypatch, synthetic_main):
    # The shape the phrase mod has: one mod for the display image,
    # others for MAIN, applied together -- each must only touch its own section.
    gui_profile, gui_image, gui_mods = build_two_mod_image()
    del gui_mods["mod_b"]                          # keep this target to one mod
    main_profile, main_image, main_mods = build_synthetic_image()

    gui_bp = write_blobs(tmp_path, gui_mods)
    main_bp = write_blobs(tmp_path, main_mods)

    fake_gui = FakeTarget(gui_profile, gui_mods, gui_bp)
    fake_main = FakeTarget(main_profile, main_mods, main_bp)
    monkeypatch.setitem(patch_update.TARGETS, "gui", (lambda section, fw: decode_gui(section),
                         lambda section, image, fw: encode_gui(section[:32], image), fake_gui))
    # main() calls a 'main' target's encode with the whole original section
    # (the real encode_main() needs it, to carry its bootloader/
    # emergency-updater S-records forward unchanged); this fake only needs
    # decode_gui/encode_gui's flat-blob shape, so it slices the header itself.
    monkeypatch.setitem(patch_update.TARGETS, "main",
                        (lambda section, fw: decode_gui(section),
                         lambda section, image, fw: encode_gui(section[:32], image), fake_main))
    monkeypatch.setattr(patch_update.modelfw, "load",
                        lambda model, key=None: modelfw.Firmware({"gui": 1, "main": 2}, 0x50000))

    src = tmp_path / "in.UPD"
    src.write_bytes(build_upd(fake_section("FAKE-GUI Ver9.99", gui_image),
                              fake_section("FAKE-MAIN Ver9.99", main_image)))
    out = tmp_path / "out.UPD"
    run_patch_update(monkeypatch, src, out, "mod_a", "synth")

    sizes, hdrlen = manifest(out.read_bytes())
    blob = out.read_bytes()
    _, _, _, patched_gui = decode_gui(blob[hdrlen:hdrlen + sizes[0]])
    _, _, _, patched_main = decode_gui(blob[hdrlen + sizes[0]:hdrlen + sizes[0] + sizes[1]])

    assert patched_gui == sigpatch.patch(gui_profile, gui_bp, gui_image, gui_mods, ["mod_a"])
    assert patched_main == sigpatch.patch(main_profile, main_bp, main_image, main_mods, ["synth"])
    assert patched_gui != gui_image and patched_main != main_image     # both sections actually changed


@pytest.mark.parametrize("opened", [("mod_a",), ()])
def test_no_update_is_written_with_a_mod_that_is_not_shown_safe(tmp_path, monkeypatch, opened):
    """The same run writes its file when the mod is not one of those."""
    profile, image, mods = build_two_mod_image()
    monkeypatch.setitem(patch_update.TARGETS, "gui", (lambda section, fw: decode_gui(section),
                         lambda section, image, fw: encode_gui(section[:32], image),
                         FakeTarget(profile, mods, write_blobs(tmp_path, mods))))
    monkeypatch.setattr(patch_update.modelfw, "load", lambda model, key=None: modelfw.Firmware({"gui": 1}, 0x50000))
    report = patch_update.check_update.Report()
    report.unproven("a site the first screens go through")
    monkeypatch.setattr(patch_update.validate, "verify", lambda *args: report)
    monkeypatch.setattr(check_image, "OPEN_GUI_SITES", opened)
    src, out = tmp_path / "in.UPD", tmp_path / "out.UPD"
    src.write_bytes(build_upd(fake_section("FAKE-GUI Ver9.99", image)))
    if opened:
        with pytest.raises(SystemExit, match="not shown safe with mod_a in it; nothing written"):
            run_patch_update(monkeypatch, src, out, "mod_a")
    else:
        run_patch_update(monkeypatch, src, out, "mod_a")
    assert out.exists() == (not opened)


@pytest.mark.parametrize("named, fine", [(["mod_b"], False), (["mod_a", "mod_b"], True), (["mod_a"], True)])
def test_a_mod_that_needs_another_one_is_refused_without_it(tmp_path, monkeypatch, named, fine):
    profile, image, mods = build_two_mod_image()
    target = FakeTarget(profile, mods, write_blobs(tmp_path, mods))
    monkeypatch.setitem(patch_update.TARGETS, "gui", (lambda section, fw: decode_gui(section),
                         lambda section, image, fw: encode_gui(section[:32], image), target))
    fw = modelfw.Firmware({"gui": 1}, 0x50000)
    section = fake_section("FAKE-GUI Ver9.99", image)
    row = patch_update.mod_rows.Mod("", "", "1", "0", "off", "", "")
    monkeypatch.setattr(patch_update.mod_rows, "load",
                        lambda lay, model: [row._replace(key="base"), row._replace(key="screen", needs="base")])
    reg = {name: ("gui", target) for name in mods}
    check = lambda: patch_update.check_needs([section], fw, "cdj2000nxs2", reg,
                                             {"base": ["mod_a"], "screen": ["mod_b"]}, named)
    if fine:
        check()
    else:
        with pytest.raises(SystemExit, match="screen works only together with base"):
            check()


# -- gated on the real, user-supplied firmware -----------------------------------

REAL_UPD = path("..", "fw", "unzipped", "C2KNXS2.UPD")
needs_real_upd = pytest.mark.skipif(not os.path.exists(REAL_UPD),
                                    reason="fw/unzipped/C2KNXS2.UPD not present")


@needs_real_upd
def test_real_upd_repacks_byte_identical_with_no_mods(tmp_path):
    data = open(REAL_UPD, "rb").read()
    out = tmp_path / "out.UPD"
    r = run_script("modtools/patch_update.py", REAL_UPD, out)
    assert r.returncode == 0, r.stderr
    assert out.read_bytes() == data


def test_repack_keeps_the_bytes_after_the_last_section(tmp_path):
    upd = build_upd(gui_section(), b"driv-section", b"main-section", b"panl-section") + b"TRAILER" * 50
    src = tmp_path / "in.UPD"
    src.write_bytes(upd)
    out = tmp_path / "out.UPD"
    r = run_script("modtools/patch_update.py", src, out)
    assert r.returncode == 0, r.stderr
    assert out.read_bytes() == upd


@needs_real_upd
def test_real_gui_section_lzss_round_trips_through_our_own_encoder():
    sizes, hdrlen = manifest(open(REAL_UPD, "rb").read())
    data = open(REAL_UPD, "rb").read()
    section = data[hdrlen:hdrlen + sizes[0]]
    header, declared, avail, decoded = decode_gui(section)

    reencoded = encode_gui(section[:32], decoded)
    header2, declared2, avail2, decoded2 = decode_gui(reencoded)
    assert decoded2 == decoded                  # decodes identically ...
    trailer = struct.unpack(">H", reencoded[-2:])[0]
    assert crc16_xmodem(reencoded[:-2]) == trailer   # ... and the checksum validates


@needs_real_upd
def test_real_patched_upd_unpacks_to_patch_images_own_output(tmp_path):
    out = tmp_path / "patched.UPD"
    r = run_script("modtools/patch_update.py", REAL_UPD, out, "wave3")
    assert r.returncode == 0, r.stderr

    split_dir = tmp_path / "split"
    r = run_module("scripts.firmware.split_update", out, split_dir)
    assert r.returncode == 0, r.stderr
    header, declared, avail, from_upd = decode_gui((split_dir / "section1.bin").read_bytes())

    orig_gui = open(path("..", "extract", "gui_unpacked.bin"), "rb").read()
    from_patch_image = GUI.patch(orig_gui, ["wave3"])
    assert from_upd == from_patch_image


def test_a_mods_conf_row_names_every_patch_it_switches_on():
    rows = routines.by_row()
    assert rows["three_band"] == ["wave3", "wave3ov", "wave3data", "wave3detail",
                                  "wave3ovfetch", "wave3ovdata"]
    assert rows["phrase"] == ["phrase", "phrasefetch", "phrasedata"]
    assert rows["osc"] == ["osc", "oscbeat"]


def test_an_emulator_only_row_is_refused(tmp_path):
    r = run_script("modtools/patch_update.py", tmp_path / "in.UPD", tmp_path / "out.UPD", "high_fps")
    assert r.returncode != 0
    assert "has nothing to write" in r.stderr


def test_a_row_name_wins_over_a_patch_of_the_same_name(tmp_path, monkeypatch):
    # `osc` is both a row and its first patch; the row must bring oscbeat too
    patched = []
    monkeypatch.setattr(MAIN, "patch", lambda image, names, model, report, spans=None: patched.extend(names) or report.update(dict.fromkeys(names, ("applied", ""))) or image)
    upd = build_upd(gui_section(), b"driv-section", b"CDJ-2000NXS2MAINVer1.87 main", b"panl-section")
    src = tmp_path / "in.UPD"
    src.write_bytes(upd)
    monkeypatch.setattr(patch_update, "TARGETS", dict(patch_update.TARGETS, main=(
        lambda section, fw: ("Ver1.87", 0, 0, section), lambda section, image, fw: image, MAIN)))
    monkeypatch.setattr(sys, "argv", ["patch_update.py", "--keep-label", str(src), str(tmp_path / "out.UPD"), "osc"])
    patch_update.main()
    assert patched == ["osc", "oscbeat"]
