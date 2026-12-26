# SPDX-License-Identifier: GPL-2.0-or-later
"""models/<id>.conf as launcher/model.py reads it: the profiles committed in
models/ must parse the way cdj_model.sh's shell sourcing does, including the
one multi-line quoted field (MODEL_EXPECTED)."""

import os
import sys
from types import SimpleNamespace

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from firmware import containers  # noqa: E402
from launcher import deck, model  # noqa: E402


def test_lists_the_committed_profiles():
    on_disk = sorted(f[:-len(".conf")] for f in os.listdir(model.models_dir()) if f.endswith(".conf"))
    assert sorted(model.list_models()) == on_disk
    assert {"cdj2000nxs2", "xdj1000mk2", "xdj700", "xdj1000", "cdj900nxs", "cdj2000nxs", "cdj850", "cdj900", "cdj2000"} <= set(on_disk)


def test_default_first_then_newest_first():
    released = {m: model._released(m) for m in model.list_models()}
    rest = model.list_models()[1:]
    assert model.list_models()[0] == model.DEFAULT
    assert rest == sorted(rest, key=lambda m: -released[m])
    assert released["cdj900"] > released["cdj2000"]


def test_default_is_the_nxs2():
    m = model.load()
    assert (m.id, m.title, m.main_machine, m.gui_machine) == (
        "cdj2000nxs2", "CDJ-2000NXS2", "cdj2000nxs2", "sh7269gui")
    assert m.extract == "extract"
    assert m.upd == ["C2KNXS2.UPD"]
    assert m.fw_steps == ["sections", "srec_coverage", "lzss_decode", "gui_decode",
                          "gui_resources", "gui_artwork", "make_settings", "make_flash"]
    assert ("extract/flash.bin", "481d42e5843bc70d3a93df640878adb0d7035497e3b233b5cc85c14030a82563") in m.expected


def test_bring_up_models_have_no_gui_board():
    for mid in ("cdj2000", "cdj2000nxs"):
        m = model.load(mid)
        assert m.gui_machine == ""
        assert m.fw_steps == ["sections", "srec_coverage", "lzss_decode", "gui_decode"]


def test_every_profile_names_its_images_and_decodes_the_sparse_section():
    # No MODEL_EXPECTED made firmware.installed() vacuously true, and
    # lzss_decode reads the section<N>.sparse.bin that srec_coverage writes,
    # unless the profile names an image of its own.
    for mid in model.list_models():
        m = model.load(mid)
        if m.is_linux:
            boot = "initramfs.cpio"
        else:
            boot = m.main_flash if m.boots_flash else dict(m.main_images)["main"] if m.boots_images else "main_unpacked.bin"
        assert "extract/" + boot in [rel for rel, _ in m.expected], mid
        if "lzss_decode" in m.fw_steps and m.main_packed[0].endswith(".sparse.bin"):
            assert "srec_coverage" in m.fw_steps[:m.fw_steps.index("lzss_decode")], mid


def test_every_profile_names_a_known_family():
    # The families docs/platforms.md describes, one section each; the
    # CDJ-1500X's RK3566 is in the RK3399 players' section.
    for mid in model.list_models():
        assert model.load(mid).family in ("SH7724", "SH7763", "SH7263", "MCF5249", "RK3399", "RK3566", "i.MX6", "AM335x"), mid


def test_the_nxs2_platform_models_start_the_two_board_rig():
    # A profile without MODEL_LAUNCH=deck falls back to the rig, which boots
    # the NXS2 machines whatever the title says.
    rigs = [mid for mid in model.list_models() if model.load(mid).is_rig]
    assert rigs[0] == model.DEFAULT
    assert "cdj2000nxs" not in rigs and "xdj700" not in rigs


def test_the_default_rig_runs_with_the_rigs_own_knobs():
    assert model.load().rig_env == {} and not model.load().tablet_peer


def test_deck_model_may_not_share_the_default_extract_folder(tmp_path, monkeypatch):
    text = open(os.path.join(model.models_dir(), "cdj2000.conf"), encoding="utf-8").read()
    (tmp_path / "shared.conf").write_text(text.replace("MODEL_EXTRACT=extract/cdj2000", "MODEL_EXTRACT=extract"),
                                          encoding="utf-8")
    monkeypatch.setattr(model, "models_dir", lambda: str(tmp_path))
    with pytest.raises(model.ModelError, match="deck model installs to its own folder"):
        model.load("shared")


def test_a_container_must_be_one_the_registry_knows(tmp_path, monkeypatch):
    text = open(os.path.join(model.models_dir(), "cdj850.conf"), encoding="utf-8").read()
    (tmp_path / "boxed.conf").write_text(text.replace("MODEL_CONTAINER=flat_update", "MODEL_CONTAINER=flat_updat"),
                                         encoding="utf-8")
    monkeypatch.setattr(model, "models_dir", lambda: str(tmp_path))
    with pytest.raises(model.ModelError, match="MODEL_CONTAINER is 'flat_updat'"):
        model.load("boxed")


def test_every_container_a_profile_names_imports():
    for mid in model.list_models():
        m = model.load(mid)
        if m.container:
            assert containers.module(m.container).__name__.endswith(m.container)


def test_cdj2000_update_is_four_files_in_section_order():
    m = model.load("cdj2000")
    assert m.upd == ["C2KGUI.UPD", "C2KDRIV.UPD", "C2KMAIN.UPD", "C2KPANL.UPD"]
    assert len(m.upd) == len(m.upd_sha256)
    assert m.extract == "extract/cdj2000"


def test_cdj_model_env_names_the_profile(monkeypatch):
    monkeypatch.setenv("CDJ_MODEL", "cdj2000nxs")
    assert model.load().id == "cdj2000nxs"
    assert model.load("cdj2000").id == "cdj2000"  # an explicit id wins over CDJ_MODEL


def test_unknown_model_names_the_known_ones():
    with pytest.raises(model.ModelError, match=r"unknown model 'nope'; known: cdj2000nxs2 "):
        model.load("nope")


def test_incomplete_profile_names_the_first_missing_field(tmp_path, monkeypatch):
    (tmp_path / "half.conf").write_text('MODEL_TITLE="Half Player"\nMODEL_MAIN_MACHINE=half\n', encoding="utf-8")
    monkeypatch.setattr(model, "models_dir", lambda: str(tmp_path))
    with pytest.raises(model.ModelError, match="does not set MODEL_EXTRACT"):
        model.load("half")


def test_crlf_profile_still_parses(tmp_path, monkeypatch):
    text = model.models_dir()
    with open(os.path.join(text, "cdj2000nxs2.conf"), encoding="utf-8") as f:
        original = f.read()
    (tmp_path / "crlf.conf").write_bytes(original.replace("\n", "\r\n").encode("utf-8"))
    monkeypatch.setattr(model, "models_dir", lambda: str(tmp_path))
    m = model.load("crlf")
    assert m.main_machine == "cdj2000nxs2"
    assert m.gui_machine == "sh7269gui"


def test_extract_dir_is_the_layout_extract_for_the_default_model():
    class Lay:
        root = "/repo"
        extract = "/repo/extract"

    default = model.load()
    other = model.load("cdj2000")
    assert model.extract_dir(Lay(), default) == "/repo/extract"
    assert model.extract_dir(Lay(), other) == os.path.join("/repo/extract", "cdj2000")


def test_the_packaged_program_keeps_every_players_images_in_its_data_folder(tmp_path):
    lay = SimpleNamespace(packaged=True, root=str(tmp_path / "program"), extract=str(tmp_path / "data" / "firmware"))
    m = model.load("xdjaz")
    assert model.extract_dir(lay, model.load()) == lay.extract
    assert model.extract_dir(lay, m) == model.shown_dir(lay, m) == os.path.join(lay.extract, "xdjaz")
    # An earlier version's, beside the program, stays in use.
    beside = tmp_path / "program" / "extract" / "xdjaz"
    beside.mkdir(parents=True)
    assert model.extract_dir(lay, m) == os.path.join(lay.root, "extract/xdjaz")
    assert model.extract_dir(lay, model.load("xdjxz")) == os.path.join(lay.extract, "xdjxz")


def test_a_missing_image_is_named_where_it_belongs(tmp_path):
    lay = SimpleNamespace(packaged=True, root=str(tmp_path), extract=str(tmp_path / "data"))
    m = model.load("cdj2000")
    assert deck.missing_images(lay, m)[0] == os.path.join(lay.extract, "cdj2000") + "/" + m.images[0]
    lay.packaged = False
    assert deck.missing_images(lay, m)[0] == "extract/cdj2000/" + m.images[0]


def test_dsp_module_models_name_their_idle_loop_knob():
    for mid in ("cdj2000nxs", "xdj1000", "xdj700", "cdj900nxs", "xdj1000mk2"):
        m = model.load(mid)
        assert m.has_dsp_module
        assert m.dsp_idle_knob == "CDJ_C6747_IDLE"
        assert m.dsp_isr_fast == "1"
        assert m.dsp_gen_args.split() == ["--wide-mem", "--ret-predict", "16"]
        assert m.module_dir == "curated-" + mid
    # The CDJ-900 runs the CDJ-2000's DSP program.
    for mid in ("cdj2000", "cdj900"):
        c6727 = model.load(mid)
        assert c6727.has_dsp_module
        assert c6727.dsp_idle_knob == "CDJ_C6727_IDLE"
        assert c6727.dsp_gen_args == model.load("cdj2000").dsp_gen_args
        assert c6727.module_dir == "curated-" + mid
    for mid in ("cdj2000nxs2", "cdj850"):
        assert not model.load(mid).has_dsp_module
    assert model.load().module_dir == "curated"


def test_the_xdjaz_is_a_linux_player_with_its_family_settings():
    m = model.load("xdjaz")
    assert (m.platform, m.launch, m.linux_family, m.family) == ("linux", "vm", "rk3399-pdj", "RK3399")
    assert m.is_linux and not m.is_rig and not m.has_dsp_module and not m.builds_dsp_module
    # family.conf fills in what the profile leaves out.
    assert (m.guest_arch, m.guest_mem, m.guest_smp) == ("arm64", "2G", "8")
    assert m.build == ["vm", "linux"]
    assert (m.key, m.container, m.fw_steps) == ("byok", "luks1_iso", ["decrypt", "kernel_payload", "mcu"])
    assert m.images == ("initramfs.cpio", "kernel.config")
    assert m.usb == (("usb1", "/media/usb/sda1"), ("usb2", "/media/usb/sdb1"))
    assert [mcu[0] for mcu in m.mcus] == ["cdj.deck1", "cdj.deck2", "cdj.mixer"]
    assert [(mcu.chip.name, mcu.deck, mcu.straps) for mcu in m.mcus] == [
        ("imxrt1050", 1, ("gpio5.1",)), ("imxrt1050", 2, ()), ("imxrt1060", None, ())]
    assert m.emmc_size == 16 << 30


def test_the_cdj3000_takes_its_kernel_from_the_rk3399_image_inside_its_update():
    m = model.load("cdj3000")
    assert (m.platform, m.launch, m.linux_family, m.family) == ("linux", "vm", "rk3399-pdj", "RK3399")
    assert (m.key, m.container, m.fw_steps) == ("byok", "luks1_iso", ["decrypt", "kernel_payload"])
    assert m.linux_kernel == "images/CDJ3K-RK3399.iso:images/images.tar.gz:Image"
    # From v3.50 the kernel Image carries no embedded configuration.
    assert (m.fw_version, m.images) == ("3.64", ("initramfs.cpio",))
    assert (m.screen, m.usb) == ("1280x800", (("usb1", "/media/usb/sda1"),))


def test_the_opusquad_runs_on_the_xdjaz_family_with_its_own_patches():
    m = model.load("opusquad")
    assert (m.platform, m.launch, m.linux_family, m.family) == ("linux", "vm", "rk3399-pdj", "RK3399")
    assert (m.key, m.container, m.fw_steps) == ("byok", "luks1_iso", ["decrypt", "kernel_payload", "mcu"])
    assert m.linux_kernel == model.load("xdjaz").linux_kernel
    # Its two deck sections' MCUs run the XDJ-AZ's part, the left one
    # strapped; the jog's touch and the section's 13 keys are pins of theirs.
    assert [(mcu.name, mcu.chip.name, mcu.deck, mcu.straps) for mcu in m.mcus] == [
        ("cdj.deck1", "imxrt1050", 1, ("gpio5.1",)), ("cdj.deck2", "imxrt1050", 2, ()),
        ("cdj.mixer", "imxrt1060", None, ())]
    assert (m.deck_panel["frame"], m.deck_panel["wheel"], m.deck_panel["keys"][0]) == (
        0xC0, (0x0C, 0x0E, 1000, 4), (0x0B, 0x02, "gpio2.29"))
    assert len(m.deck_panel["keys"]) == 14 and len({pin for _at, _mask, pin in m.deck_panel["keys"]}) == 14
    assert (m.screen, m.usb, m.listed) == ("1280x800", (("usb1", "/media/usb/sda1"), ("usb2", "/media/usb/sdb1")), True)
    assert {"opus_block", "opus_standby", "opus_vsync"} <= set(m.standins)


def test_the_cdj1500x_takes_its_kernel_and_initramfs_from_a_fit_image():
    m = model.load("cdj1500x")
    assert (m.platform, m.launch, m.linux_family, m.family) == ("linux", "vm", "rk3399-pdj", "RK3566")
    assert (m.key, m.container, m.fw_steps) == ("byok", "luks1_iso", ["decrypt", "kernel_payload"])
    assert m.linux_kernel == "images/boot.img"
    assert m.images == ("initramfs.cpio", "kernel.config")
    assert (m.screen, m.usb, m.listed) == ("1280x800", (("usb1", "/media/usb/sda1"),), True)


def test_the_xdjxz_is_a_linux_player_whose_root_file_system_is_in_its_update():
    m = model.load("xdjxz")
    assert (m.platform, m.launch, m.linux_family, m.family) == ("linux", "vm", "imx6-pdj", "i.MX6")
    assert (m.guest_arch, m.guest_mem, m.guest_smp) == ("arm", "1G", "4")
    assert (m.key, m.container, m.fw_steps) == ("byok", "aescbc_sector_iso", ["rootfs", "bootlogo", "mcu"])
    assert [mcu[0] for mcu in m.mcus] == ["cdj.deck1", "cdj.deck2", "cdj.mixer"]
    assert m.linux_rootfs[0] == "images/rootfs.cramfs:/"
    assert m.linux_kernel == "images/uImage"
    assert m.images == ("initramfs.cpio", "bootlogo.ppm")
    assert m.usb == (("usb1", "/media/usb1/sda1"), ("usb2", "/media/usb2/sdb1"))


@pytest.mark.parametrize("mid,revision,screen", [
    ("xdjrx3", "63712", "1280x800"), ("xdjrx2", "63612", "800x480"), ("xdjrr", "63512", "800x480")])
def test_the_other_imx6_players_share_the_xdjxz_family(mid, revision, screen):
    m = model.load(mid)
    assert (m.platform, m.launch, m.linux_family, m.family) == ("linux", "vm", "imx6-pdj", "i.MX6")
    jog_cpus = mid == "xdjrx3"
    assert (m.key, m.container, m.fw_steps) == ("byok", "aescbc_sector_iso", ["rootfs", "bootlogo"] + ["mcu"] * jog_cpus)
    assert [mcu[0] for mcu in m.mcus] == ["cdj.deck1", "cdj.deck2"] * jog_cpus
    assert (m.linux_rootfs, m.linux_kernel) == (model.load("xdjxz").linux_rootfs, "images/uImage")
    assert (m.board_revision, m.screen, m.images) == (revision, screen, ("initramfs.cpio", "bootlogo.ppm"))


def test_the_xdjrx_keeps_its_player_and_settings_in_their_own_tarballs():
    m = model.load("xdjrx")
    assert (m.platform, m.launch, m.linux_family, m.family) == ("linux", "vm", "imx6-pdj", "i.MX6")
    assert (m.key, m.container, m.fw_steps) == ("byok", "aescbc_sector_iso", ["rootfs", "bootlogo"])
    assert m.linux_rootfs == ["images/rootfs.cramfs:/", "images/pioneer.tar.gz:/root", "images/gui.tar.gz:/root/gui",
                              "images/data.tar.gz:/root/rbp", "images/user.tar.gz:/root/user"]
    assert (m.player, m.board_revision, m.screen) == ("/root/pioneer/rbp -b 512", "63612", "800x480")
    assert "touch" not in m.standins


def test_a_profile_overrides_its_family(tmp_path, monkeypatch):
    text = open(os.path.join(model.models_dir(), "xdjaz.conf"), encoding="utf-8").read()
    (tmp_path / "small.conf").write_text(text + "MODEL_GUEST_SMP=4\n", encoding="utf-8")
    monkeypatch.setattr(model, "models_dir", lambda: str(tmp_path))
    assert model.load("small").guest_smp == "4"


def test_a_linux_profile_needs_a_known_family_and_the_vm_launch(tmp_path, monkeypatch):
    text = open(os.path.join(model.models_dir(), "xdjaz.conf"), encoding="utf-8").read()
    (tmp_path / "nofamily.conf").write_text(text.replace("rk3399-pdj", "nope"), encoding="utf-8")
    (tmp_path / "deck.conf").write_text(text.replace("MODEL_LAUNCH=vm", "MODEL_LAUNCH=deck"), encoding="utf-8")
    monkeypatch.setattr(model, "models_dir", lambda: str(tmp_path))
    with pytest.raises(model.ModelError, match="no Linux family 'nope'"):
        model.load("nofamily")
    with pytest.raises(model.ModelError, match="MODEL_LAUNCH is 'deck', not vm"):
        model.load("deck")


def test_the_shell_loader_merges_the_family_the_same_way():
    import subprocess

    script = ('. "%s"; cdj_model_load xdjaz && echo "$MODEL_PLATFORM $MODEL_GUEST_ARCH $MODEL_GUEST_SMP";'
              'cdj_model_load cdj850 && echo "[$MODEL_PLATFORM] [$MODEL_GUEST_ARCH]"'
              % os.path.join(EMU, "scripts", "cdj_model.sh").replace("\\", "/"))
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout.split("\n")
    assert out[:2] == ["linux arm64 8", "[] []"]
