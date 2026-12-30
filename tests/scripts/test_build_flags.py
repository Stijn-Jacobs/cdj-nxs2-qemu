# SPDX-License-Identifier: GPL-2.0-or-later
"""What the build scripts ask QEMU's configure for on macOS."""
import os
import shutil
import subprocess

import pytest

from helpers import path
from launcher import host


@pytest.mark.skipif(host.is_windows() or not host.find_bash(), reason="needs a Unix with bash 4")
@pytest.mark.parametrize("script, target, stamp", [("build_main.sh", "main", ".cdj-cfg-args"),
                                                   ("build_main.sh", "vm", ".cdj-cfg-args"),
                                                   ("build_main.sh", "m68k", ".cdj-cfg-args"),
                                                   ("build_display.sh", "", ".cdj-eb-cfg-args")])
def test_macos_builds_have_cocoa_and_no_display_out_of_homebrew(tmp_path, script, target, stamp):
    shutil.copytree(path("scripts"), str(tmp_path / "scripts"))
    for name in ("install_machine.sh", "qemu_python.sh", "ccache_cc.sh", "no_werror.sh"):
        (tmp_path / "scripts" / "build" / name).write_text("#!/bin/sh\n")
    src, tree, tools = tmp_path / "src", tmp_path / "tree", tmp_path / "tools"
    (src / "hw" / "sh4").mkdir(parents=True)
    (src / "VERSION").write_text("11.1.2\n")
    tools.mkdir()
    for tool, does in (("uname", "echo Darwin"), ("ninja", ""), ("meson", ""), ("pkg-config", ""), ("flex", ""), ("bison", "")):
        (tools / tool).write_text("#!/bin/sh\n%s\n" % does)
        (tools / tool).chmod(0o755)
    (src / "configure").write_text('#!/bin/sh\necho "$@" >> asked\n: > build.ninja\n')
    (src / "configure").chmod(0o755)
    env = dict(os.environ, PATH="%s:%s" % (tools, os.environ["PATH"]), QEMU_SRC=str(src))
    env.update(dict.fromkeys(("QEMU_BUILD", "QEMU_VM_BUILD", "QEMU_M68K_BUILD", "QEMU_EB_BUILD"), str(tree)))

    def build():
        subprocess.run([host.find_bash(), str(tmp_path / "scripts" / "build" / script)] + [target] * bool(target),
                       env=env, capture_output=True)
        return (tree / "asked").read_text().splitlines()

    asked, = build()
    assert {"--enable-cocoa", "--disable-sdl", "--disable-gtk", "--disable-spice"} <= set(asked.split())
    assert len(build()) == 1
    # A tree from before a flag was added gets it too.
    (tree / stamp).write_text(asked.replace(" --disable-sdl", ""))
    assert build() == [asked, asked]


@pytest.mark.skipif(not host.find_bash(), reason="needs bash")
def test_the_check_of_a_qemu_tree_finds_the_dsp_core_it_was_made_of(tmp_path):
    emu, tree = tmp_path / "emulator", tmp_path / "qemu-src"
    for name in (("hw", "patches", "verify.sh"), ("scripts", "cdj_paths.sh")):
        (emu.joinpath(*name)).parent.mkdir(parents=True)
        shutil.copy(path(*name), str(emu.joinpath(*name)))
    for name in ("board.c", "c6x/c66x.h", "c6x/soc_spi.c"):
        for folder in (emu / "hw" / "dj", tree / "hw" / "sh4" / "cdj"):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text("/* %s */\n" % name)
    said = subprocess.run([host.find_bash(), host.posix(emu / "hw" / "patches" / "verify.sh"), host.posix(tree)],
                          capture_output=True, text=True, encoding="utf-8").stdout
    for name in ("board.c", "c66x.h", "soc_spi.c"):
        assert "ok       %s (whole file)" % name in said
