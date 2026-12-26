# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/dsp_build.py: the DSP module build that build_dsp_module.sh and the
packaged program's setup share."""

import os
import re
import sys
from types import SimpleNamespace

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import chain, dsp_build, dsp_module, host, model  # noqa: E402

GCC = "gcc (GCC) 16.2.0\n"
CLANG = "clang version 21.1.0\n"


@pytest.fixture
def versions(monkeypatch):
    """What each compiler answers to --version; one not named does not run."""
    known = {"gcc": GCC}

    def run(argv, **kw):
        if argv[0] not in known:
            raise OSError
        return SimpleNamespace(returncode=0, stdout=known[argv[0]])

    monkeypatch.setattr(dsp_build.subprocess, "run", run)
    monkeypatch.setattr(dsp_build.shutil, "which", lambda name: None)
    return known


@pytest.fixture
def build(tmp_path, versions, monkeypatch):
    monkeypatch.setattr(host, "free_memory_mb", lambda: 8000)

    def make(model_id="cdj2000", packaged=False, dry=False, **env):
        lay = SimpleNamespace(packaged=packaged, jit_cache=str(tmp_path / "dsp"), extract=str(tmp_path / "extract"),
                              emu=EMU, root=str(tmp_path), tmp=str(tmp_path), usb_image=str(tmp_path / "stick.img"))
        return dsp_build.Build(lay, model.load(model_id), dict({"JOBS": "2"}, **env), dry=dry)
    return make


def test_the_packaged_gcc_builds_the_module(versions):
    versions["C:/cdj/cc/bin/gcc.exe"] = GCC
    cc = dsp_build.compiler({"C66X_JIT_CC": "C:/cdj/cc/bin/gcc.exe --sysroot=C:/cdj/cc"})
    assert cc.argv == ["C:/cdj/cc/bin/gcc.exe", "--sysroot=C:/cdj/cc"] and not cc.lacks()


def test_asking_a_compilers_version_leaves_no_file_behind(tmp_path, monkeypatch):
    cc = tmp_path / "cc.py"
    cc.write_text("open('a.o', 'w'); print('clang version 21')")
    here = tmp_path / "here"
    here.mkdir()
    monkeypatch.chdir(here)
    assert dsp_build.Compiler([sys.executable, str(cc)]).clang
    assert os.listdir(here) == []


def test_a_packaged_zig_leaves_the_module_to_the_gcc_on_path(versions):
    versions["/cdj/zig"] = CLANG
    assert dsp_build.compiler({"C66X_JIT_CC": "/cdj/zig cc"}).argv == ["gcc"]


def test_clang_needs_llvm_profdata(versions):
    versions["gcc"] = CLANG
    assert "llvm-profdata" in dsp_build.compiler({}).lacks()


def test_a_missing_compiler_is_named(versions):
    del versions["gcc"]
    assert dsp_build.compiler({}).lacks().startswith("needs gcc on PATH")


def test_the_compile_flags_are_the_generators(build):
    with open(os.path.join(EMU, "hw", "dj", "c6x", "tools", "dsp_jitgen.py"), encoding="utf-8") as f:
        listed = re.search(r"^JIT_CFLAGS = \[(.*?)\]", f.read(), re.MULTILINE | re.DOTALL).group(1)
    assert dsp_build.FLAGS == ["-O2"] + re.findall(r'"([^"]+)"', listed)


def test_the_package_works_and_installs_in_its_data_folder(build, tmp_path):
    b = build(packaged=True)
    assert b.work == host.native(str(tmp_path / "dsp" / "build-cdj2000"))
    assert b.dest == host.native(str(tmp_path / "dsp" / "curated-cdj2000"))


def test_the_knobs_name_every_place(build, tmp_path):
    b = build(WORK=str(tmp_path / "w"), DSP_MODULE_DIR=str(tmp_path / "d"), C66X_JIT_LIB=str(tmp_path / "lib.so"),
              MEDIA_IMG_SRC=str(tmp_path / "s.img"), PLAY_S="7")
    assert [b.work, b.dest, b.lib, b.stick] == [host.native(str(tmp_path / n)) for n in ("w", "d", "lib.so", "s.img")]
    assert (b.play_s, b.jobs) == ("7", 2)


def test_preflight_names_what_is_missing(build):
    lacks = "\n".join(build(C66X_JIT_LIB="none.so").preflight())
    assert "none.so" in lacks and "main_unpacked.bin" in lacks and "USB image" in lacks


def test_a_missed_play_is_run_once_more_from_empty_folders(build, tmp_path, monkeypatch):
    b, seen, out = build(), [], str(tmp_path / "profile")

    def run_script(name, args, env):
        seen.append((name, args, env["MODULE"], env["C66X_JIT_PROFILE"], os.listdir(out)))
        open(os.path.join(out, "profile.txt"), "w").close()
        return 1 if len(seen) == 1 else 0

    monkeypatch.setattr(chain, "run_script", run_script)
    b.play("prof", [out], {"C66X_JIT_PROFILE": out})
    assert seen == [("warm_jit", ["prof"], "none", out, [])] * 2


def test_a_deck_that_never_plays_ends_the_build(build, monkeypatch):
    monkeypatch.setattr(chain, "run_script", lambda *a: 1)
    with pytest.raises(dsp_build.BuildError, match="never played"):
        build().play("prof", [], {})


@pytest.mark.parametrize("model_id, leftover", [("xdj1000mk2", True), ("cdj2000", False)])
def test_a_leftover_module_comes_from_the_training_play(build, monkeypatch, capsys, model_id, leftover):
    b, generated = build(model_id, dry=True), []
    monkeypatch.setattr(b, "generate", lambda profile, out, args: generated.append((profile, out)))
    b.run()
    assert generated == [(b.prof, b.gen)] + [(b.leftover, b.path("supplement"))] * leftover
    assert ("C66X_JIT_PROFILE=%s warm_jit train" % b.leftover in capsys.readouterr().out) == leftover


def test_an_installed_module_replaces_the_old_one_and_is_stamped(build, tmp_path, monkeypatch):
    b = build()
    os.makedirs(b.obj)
    os.makedirs(b.dest)
    for path in (b.obj + "/m.so", b.dest + "/m.so", b.dest + "/m.extra.so"):
        with open(path, "w") as f:
            f.write(path)
    monkeypatch.setattr(dsp_module, "current", lambda lay, m: {"model": m.id})
    b.install("")
    assert sorted(os.listdir(b.dest)) == ["m.so", dsp_module.STAMP]
    assert host.read_text(b.dest + "/m.so") == b.obj + "/m.so"


@pytest.mark.parametrize("free_mb, cpus, jobs", [(None, 32, 14), (32000, 16, 14), (4000, 16, 3), (8000, 4, 4),
                                                 (100, 16, 1), (None, None, 4)])
def test_the_jobs_fit_the_threads_and_the_free_memory(free_mb, cpus, jobs):
    assert dsp_build.default_jobs(free_mb, cpus) == jobs


def test_fewer_jobs_take_longer():
    assert [dsp_build.build_minutes(j) for j in (14, 4, 2, 1)] == [15, 25, 40, 70]


def test_the_free_memory_of_this_machine_is_known():
    assert host.free_memory_mb() > 0


def test_too_little_memory_keeps_the_build_from_running(build, monkeypatch):
    monkeypatch.setattr(host, "free_memory_mb", lambda: 1500)
    assert any("free memory" in line for line in build().preflight())


def test_a_compiler_without_headers_is_named_before_the_profile_run(versions, monkeypatch):
    def run(argv, **kw):
        probe = "-shared" in argv
        return SimpleNamespace(returncode=int(probe), stdout=GCC, stderr="<stdin>:1: fatal error: math.h: none\n")

    monkeypatch.setattr(dsp_build.subprocess, "run", run)
    assert "math.h" in dsp_build.compiler({}).lacks()


def test_a_windows_user_name_outside_ascii_moves_the_work_folder(build, tmp_path, monkeypatch):
    monkeypatch.setattr(host, "is_windows", lambda: True)
    monkeypatch.setattr(host, "native", lambda p: p)
    b = build(packaged=False, PUBLIC=str(tmp_path / "public"))
    assert b.work.startswith(str(tmp_path / "extract"))
    monkeypatch.setattr(b.lay, "extract", str(tmp_path / "Jos\u00e9"))
    moved = dsp_build.Build(b.lay, b.m, b.env)
    assert moved.work == os.path.join(str(tmp_path / "public"), "cdj-dsp-build", b.m.id) and moved.work.isascii()


def test_a_failed_build_leaves_nothing_in_the_shared_work_folder(build, tmp_path, monkeypatch):
    b = build()
    b.moved, b.work = True, str(tmp_path / "public")
    os.makedirs(os.path.join(b.work, "gen"))
    monkeypatch.setattr(b, "preflight", lambda: ["needs gcc on PATH"])
    with pytest.raises(dsp_build.BuildError):
        b.run()
    assert not os.path.exists(b.work)


def test_a_stop_request_starts_no_further_compiler(build, tmp_path, monkeypatch):
    b = build()
    os.makedirs(b.gen)
    os.makedirs(b.obj)
    open(os.path.join(b.gen, "m.0.c"), "w").close()
    monkeypatch.setattr(chain, "stop_requested", lambda: True)
    monkeypatch.setattr(host, "native", lambda p: p)
    monkeypatch.setattr(dsp_build.subprocess, "run", lambda *a, **kw: pytest.fail("compiled"))
    with pytest.raises(dsp_build.BuildError, match="stopped"):
        b.compile("instrumented", b.gen, b.obj, 1)


@pytest.fixture
def steps(build, tmp_path, monkeypatch):
    """A build whose plays, generator and compiler only write their files and
    are noted in `ran`; `fail(what)` runs before each."""
    ran = []
    monkeypatch.setattr(dsp_module, "current", lambda lay, m: {"model": m.id})
    monkeypatch.setattr(host, "native", lambda p: p)
    steps = SimpleNamespace(ran=ran, fail=lambda what: None)

    def did(what, *files):
        steps.fail(what)
        ran.append(what)
        for f in files:
            os.makedirs(os.path.dirname(f), exist_ok=True)
            with open(f, "w") as out:
                out.write(what)

    def make(**env):
        b = build(**env)
        b.preflight, b.core_library = lambda: [], lambda: None
        b.profile = lambda: did("profile", b.prof + "/profile.txt")
        b.generate = lambda *a: did("generate", b.gen + "/m.0.c", b.gen + "/m.1.c")
        b.train = lambda: did("train", b.counts + "/m.0.gcda")

        def cc(argv, cwd=None, **kw):
            if "-o" not in argv:
                return SimpleNamespace(returncode=0, stdout=GCC)
            did(argv[argv.index("-o") + 1], os.path.join(cwd, argv[argv.index("-o") + 1]))
            return SimpleNamespace(returncode=0)

        monkeypatch.setattr(dsp_build.subprocess, "run", cc)
        return b
    steps.build = make
    return steps


WHOLE = ["profile", "generate", "m.0.o", "m.1.o", "m.so", "train", "m.0.o", "m.1.o", "m.so"]


@pytest.mark.parametrize("n", range(len(WHOLE)))
def test_a_stopped_build_goes_on_where_it_was(steps, n):
    def stop(what):
        if len(steps.ran) == n:
            raise KeyboardInterrupt

    steps.fail = stop
    with pytest.raises(KeyboardInterrupt):
        steps.build(JOBS="1").run()
    steps.fail = lambda what: None
    b = steps.build(JOBS="1")
    b.run()
    assert steps.ran == WHOLE and os.path.isfile(b.dest + "/m.so")
    assert not os.path.exists(b.progress)


def test_a_build_from_something_else_or_after_a_failure_starts_over(steps, monkeypatch):
    b = steps.build(JOBS="1")
    b.one_step = True
    for _ in range(2):
        with pytest.raises(dsp_build.StepDone):
            b.run()
    assert steps.ran == WHOLE[:2]
    monkeypatch.setattr(dsp_module, "current", lambda lay, m: {"model": m.id, "firmware": "another"})

    def fail(what):
        if what == "train":
            raise dsp_build.BuildError("the deck never played the track")

    steps.fail = fail
    for _ in range(2):
        del steps.ran[:]
        with pytest.raises(dsp_build.BuildError):
            steps.build(JOBS="1").run()
        assert steps.ran == WHOLE[:5]


def test_a_full_disk_ends_the_build_with_one_line(build, monkeypatch, capsys):
    def run(self):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(dsp_build.Build, "run", run)
    assert dsp_build.main([]) == 1
    assert "FAILED [Errno 28] No space left on device" in capsys.readouterr().out


def test_an_interrupted_install_leaves_no_module_that_would_load(build, monkeypatch):
    b = build()
    os.makedirs(b.obj)
    os.makedirs(b.dest)
    dsp_module.write(b.dest, {"model": "cdj2000"})
    with pytest.raises(OSError):
        b.install("")
    assert os.listdir(b.dest) == []


def test_the_number_of_files_does_not_follow_the_jobs(build, capsys):
    build(dry=True, JOBS="2").generate("prof", "out", [])
    assert "--jobs %d" % dsp_build.CHUNKS in capsys.readouterr().out


@pytest.fixture
def mixer_build(build, tmp_path, monkeypatch):
    """The build of the OPUS-QUAD's mixer module, whose plays land in `played`."""
    played = []
    monkeypatch.setattr(host, "native", lambda p: p)
    monkeypatch.setattr(dsp_build.subprocess, "run",
                        lambda argv, env=None, **kw: played.append((argv, env)) or SimpleNamespace(returncode=0, stdout=GCC))

    def make(packaged=False, given=(), **env):
        lay = build(packaged=packaged).lay
        if not packaged:
            (tmp_path / "c6747run").touch(0o755)
            env["CDJ_MIXER_DSP_RUNNER"] = str(tmp_path / "c6747run")
        env["JOBS"] = "2"
        return dsp_build.MixerBuild(lay, model.load("opusquad"), env, given=given)
    make.played = played
    return make


def test_a_mixer_module_is_built_from_plays_of_the_mixer_chain(mixer_build, tmp_path):
    b = mixer_build()
    assert b.dest.endswith("curated-opusquad-mixer") and b.work.endswith("dsp-module-opusquad-mixer")
    b.play("prof", [b.prof], {"C66X_JIT_PROFILE": b.prof})
    b.play("train", [b.counts], {"DSP_TRAIN_MODULE": "x"})
    (argv, recording), (_argv, training) = mixer_build.played[-2:]
    assert argv[-1] == "launcher.mixer_play" and recording["MIXER_PLAY_STEPS"] == b.m.mixer_play_steps
    assert recording["CDJ_MIXER_DSP_PROFILE"] == b.prof and "C66X_JIT" not in recording
    assert training["C66X_JIT"] == b.obj + "/m.so" and "CDJ_MIXER_DSP_PROFILE" not in training
    assert training["CDJ_MIXER_DSP_RUNNER"] == str(tmp_path / "c6747run")


def test_a_stopped_build_starts_over_once_its_play_has_changed(mixer_build, build, monkeypatch):
    monkeypatch.setattr(dsp_module, "current", lambda lay, m: {"model": m.id})
    monkeypatch.setattr(dsp_module, "mixer_current", lambda lay, m: {"model": m.id})
    for make, setting in ((mixer_build, "mixer_play_steps"), (build, "load_steps"), (build, "profile_steps")):
        def resumed(steps):
            b = make()
            b.m = model.load(b.m.id)
            setattr(b.m, setting, steps)
            b.resume()
            return b
        resumed("wait 1").finished("profile play")
        assert resumed("wait 1").done == {"profile play"}
        assert resumed("wait 1; wait 2").done == set(), setting


def test_a_dry_run_needs_no_mixer_program(mixer_build, capsys):
    b = mixer_build()
    b.dry = True
    b.run()
    assert "4/4" in capsys.readouterr().out and not os.path.exists(b.work)


def test_mixer_profiles_given_replace_the_first_play(mixer_build, tmp_path):
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "profile.txt").write_text("1")
    b = mixer_build(given=[str(tmp_path / "a"), str(tmp_path / "b")])
    assert b.reuse and b.profiles() == ",".join(host.native(str(tmp_path / n)) for n in "ab")
    with pytest.raises(dsp_build.BuildError, match="no profile"):
        mixer_build(given=[str(tmp_path)]).profiles()


def test_a_package_without_the_runner_says_so(mixer_build, tmp_path):
    b = mixer_build(packaged=True, C66X_JIT_LIB=str(tmp_path / "libc66x.so"))
    assert any("c6747run" in line for line in b.preflight())
