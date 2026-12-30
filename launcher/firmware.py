# SPDX-License-Identifier: GPL-2.0-or-later
"""Turn one of Pioneer's public firmware updates into the images the emulator
reads, and prove each one against its known SHA-256. What the update is, how
it unpacks and what comes out are in the model's profile (model.conf in its folder);
the default model is the CDJ-2000NXS2 v1.87 (C2KNXS2.UPD).

For a Linux player the pinned version is a tested reference, not a gate: any
official firmware that unpacks is installed, with a warning when it is not the
tested version. An SH player takes only its pinned version unless --any-firmware
is given.

Only the update is needed, never a device dump.

By default everything is written to a NEW directory and nothing in the
repository is touched. The output mirrors the repository layout:

  <outdir>/extract/<image>.bin       the verified images
  <outdir>/extract/section*.bin ...  intermediates
  <outdir>/log/<step>.log            each tool's own output

--install then copies the verified images into the model's folder in the
repository (extract/ for the CDJ-2000NXS2, extract/<model>/ for the others).
It refuses if any of them already exists, unless --force is also given, and
it installs nothing unless every image passed.

  usage: scripts/firmware/prepare_firmware.sh [--model <id>] [--install [--force]] [--any-firmware] [--key <file>] <update> [outdir]

  update     the .UPD file, or for a model whose update is several files
             (the CDJ-2000) the folder holding them
  --model    a unit with a profile (default: $CDJ_MODEL, else cdj2000nxs2)
  outdir     must not exist yet, or be empty; default: a new mktemp dir.
             It may not be the repository root or lie inside its extract/
             or fw/ -- use --install for that.
  --any-firmware
             accept an update that is not the supported version (another
             version, or one already modded). A different sha256 or image
             becomes a warning, a file that cannot be unpacked still fails,
             and start says which installed image is not the supported one.
  --key      the key file from your own player, for an encrypted update
             (a profile with MODEL_KEY=byok). It is read while the update is
             unpacked and is not copied or stored anywhere.
  PYTHON=    interpreter to use (default: the one running this).
             Only the standard library is needed, and for an encrypted update
             the cryptography package.

Exit status: 0 when every image matches (with --any-firmware: when every
image was produced), 1 on any mismatch or error.
"""

import functools
import os
import re
import shutil
import subprocess
import sys
import tempfile

from firmware import recipes

from . import host, model as _model, units
from .layout import Layout

# The default model's profile, read once: the update sha256 and the expected
# images, kept as module attributes for the packager, which only ever deals
# with the CDJ-2000NXS2.
_DEFAULT = _model.load(_model.DEFAULT)
UPD_SHA256 = _DEFAULT.upd_sha256[0]
EXPECTED = _DEFAULT.expected

class FirmwareError(Exception):
    pass


sha256 = host.sha256_file


def stock_main_sha256(m):
    """The sha256 of the MAIN image the supported update unpacks to."""
    return next(sha for rel, sha in m.expected if rel.endswith("main_unpacked.bin"))


def installed(extract, model_id=None):
    # A profile with no MODEL_EXPECTED names no images; that is not "installed".
    images = _model.load(model_id).images
    return bool(images) and all(os.path.isfile(os.path.join(extract, f)) for f in images)


@functools.lru_cache(maxsize=None)
def _installed_sha256(path, mtime_ns, size):
    return sha256(path)


def installed_sha256(path):
    st = os.stat(path)
    return _installed_sha256(path, st.st_mtime_ns, st.st_size)


def differing_images(folder, m):
    """The images installed in `folder` that are not the ones the supported
    update of `m` unpacks to (installed with --any-firmware); an image that is
    not installed is not a difference."""
    differ = []
    for rel, want in m.expected:
        path = os.path.join(folder, os.path.basename(rel))
        if os.path.isfile(path):
            if installed_sha256(path) != want:
                differ.append(os.path.basename(rel))
    return differ


def version_labels(path):
    """The VerN.NN labels the file carries, in file order, without repeats."""
    with open(path, "rb") as f:
        data = f.read()
    seen = []
    for m in re.finditer(rb"Ver(\d+\.\d+)", data):
        label = m.group(1).decode()
        if label not in seen:
            seen.append(label)
    return seen


def _python():
    # The packaged program's own Python has what the steps import.
    if os.environ.get("PYTHON") and not Layout().packaged:
        return [os.environ["PYTHON"]]
    return host.python_argv()


def _upd_files(m, src):
    """The update file(s) `src` names, in section order: `src` itself for a
    one-file update, else every MODEL_UPD name found next to it (or inside it,
    when `src` is the folder that holds them)."""
    if not os.path.exists(src):
        raise FirmwareError("no such file or folder: %s" % src)
    if len(m.upd) == 1 and os.path.isfile(src):
        return [os.path.abspath(src)]
    upd_dir = os.path.abspath(src) if os.path.isdir(src) else os.path.dirname(os.path.abspath(src))
    files = []
    for n in m.upd:
        p = os.path.join(upd_dir, n)
        if not os.path.isfile(p):
            raise FirmwareError("%s needs %s next to the other update files in %s" % (m.title, n, upd_dir))
        files.append(p)
    return files


def _run_steps(py, m, out, upd_files, key, say, temporary):
    """Run the install's steps in one child on `py` (python -m firmware.run),
    relaying what it says; True when every step finished."""
    argv = (py + ["-m", "firmware.run"] + (["--temporary"] if temporary else []) + ["--model", m.id]
            + (["--key", key] if key else []) + [out] + upd_files)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=os.pathsep.join(
        p for p in (Layout().emu, os.environ.get("PYTHONPATH")) if p))
    with subprocess.Popen(argv, cwd=out, stdout=subprocess.PIPE, env=env, text=True, encoding="utf-8",
                          errors="replace") as child:
        for line in child.stdout:
            say(line.rstrip("\n"))
    return child.returncode == 0


def plan(m, upd_files, key=None):
    """The steps of `m`'s install, in order: (step, how, arguments), where
    `how` is "sections", "linux" (linux.prepare <step>) or the tool in
    scripts/firmware/ that runs it, cwd <outdir>. The tools and arguments
    are in firmware/recipes.tbl."""
    fields = _Fields(m, upd_files, key)
    steps = []
    for name in m.fw_steps:
        row = recipes.step(m.fw_recipe, name)
        if not row:
            raise FirmwareError("%s: unknown step '%s'" % (units.name(m.id), name))
        steps.append((name, row[0], recipes.arguments(row[1], fields)))
    return steps


class _Fields:
    """What the recipe table's {names} read: the profile's attributes, and
    the update files and key of this install."""

    def __init__(self, m, upd_files, key):
        self.m, self.extra = m, {"upd": upd_files, "key": key}

    def __getitem__(self, name):
        return self.extra[name] if name in self.extra else getattr(self.m, name)


def install_list(m):
    """(file under <outdir>, installed name) of everything an install of `m`
    copies: the pinned images, then the unpinned outputs of its steps."""
    pinned = [(rel, os.path.basename(rel)) for rel, _ in m.expected]
    fields = _Fields(m, [], None)
    return pinned + [item for name in m.fw_steps for item in recipes.unpinned(name, fields)]


def prepare(upd, out=None, install_to=None, force=False, root=None, model=None, say=print, prog=None,
            any_firmware=False, key=None):
    """Unpack and verify `upd` for `model` (the default profile when None)
    into `out` (a new temporary directory when None); with install_to, copy
    the verified images there. With any_firmware, an update that is not the
    supported one is unpacked and installed anyway, with warnings. `key` is
    the key file an encrypted update needs. Raises FirmwareError with the
    script's message on any failure."""
    m = model or _model.load(None)
    if not m.fw_steps:
        raise FirmwareError("the %s has no firmware to install: only its face is drawn" % m.title)
    if m.key == "byok" and not key:
        raise FirmwareError("the %s update is encrypted: name the key file from your own player with --key <file>"
                            % m.title)
    if key:
        if not os.path.isfile(key):
            raise FirmwareError("no such key file: %s" % key)
        key = os.path.abspath(key)
    if len(m.upd) != len(m.upd_sha256):
        raise FirmwareError("%s: MODEL_UPD and MODEL_UPD_SHA256 differ in length" % units.name(m.id))
    upd_files = _upd_files(m, upd)
    lay = Layout()
    shown = _model.shown_dir(lay, m)
    # A player whose pin is a reference (MODEL_FW_PIN, the Linux players: their
    # code is not hard-pinned to one build the way the SH players' addresses
    # are) installs any official firmware that unpacks, with a warning.
    # --any-firmware does the same for every model.
    accept_any = any_firmware or m.fw_pin == "reference"
    unofficial = []
    for f, want in zip(upd_files, m.upd_sha256):
        got = sha256(f)
        if got == want:
            continue
        if not accept_any:
            raise FirmwareError(
                "%s is not the %s v%s update (sha256 %s, want %s).\n"
                "Only v%s is supported: every address in the model and the harness is for it.\n"
                "To try this file anyway: --any-firmware (unsupported)."
                % (f, m.title, m.fw_version, got, want, m.fw_version))
        labels = ", ".join("Ver" + v for v in version_labels(f)) or "no version label"
        warning = ("%s is not the tested %s firmware (v%s). It will be unpacked and run, but "
                   "version-specific code (audio block size, panel frames, boot patches) is built for "
                   "v%s, so audio or boot may not work on this version (sha256 %s; labels in the file: %s)."
                   % (os.path.basename(f), m.title, m.fw_version, m.fw_version, got[:12], labels))
        unofficial.append(warning)
        # An exact pin reaches this only through --any-firmware, where the user
        # opted in; a reference pin reaches it by default, so say it loudly too.
        if not any_firmware:
            sys.stderr.write("WARNING: " + warning + "\n")
    # A folder nobody named is removed once its images are installed, or when
    # the run fails: it can hold decrypted firmware.
    made_out = not out
    if out:
        outc = os.path.realpath(out)
        if root:
            rootc = os.path.realpath(root)
            if os.path.normcase(outc) == os.path.normcase(rootc):
                raise FirmwareError("outdir is the repository root; write elsewhere and use --install")
            for guarded in ("extract", "fw"):
                g = os.path.normcase(os.path.join(rootc, guarded)) + os.sep
                if (os.path.normcase(outc) + os.sep).startswith(g):
                    raise FirmwareError("outdir is inside %s/; write elsewhere and use --install" % guarded)
        if os.path.exists(out):
            if not os.path.isdir(out):
                raise FirmwareError("outdir exists and is not a directory: %s" % out)
            if os.listdir(out):
                raise FirmwareError("outdir is not empty: %s" % out)
        os.makedirs(out, exist_ok=True)
    else:
        out = tempfile.mkdtemp(prefix="cdj-firmware.")
    out = os.path.abspath(out)
    for d in ("extract", "log"):
        os.makedirs(os.path.join(out, d), exist_ok=True)

    keep = not made_out
    try:
        py = _python()
        version = subprocess.run(py + ["--version"], capture_output=True, text=True)
        say("python : %s (%s)" % ((version.stdout or version.stderr).strip(), " ".join(py)))
        say("model  : %s (%s)" % (m.title, m.id))
        for f in upd_files:
            say("update : %s" % f)
        say("outdir : %s" % out)
        if unofficial:
            for line in unofficial:
                say("WARNING: " + line)
        else:
            say("update : sha256 ok (v%s)" % m.fw_version)
        say("")
        if not _run_steps(py, m, out, upd_files, key, say, made_out):
            raise FirmwareError(None)
        say("")
        say("verify:")
        fail = False
        differ = []
        for rel, want in m.expected:
            p = os.path.join(out, rel)
            if not os.path.isfile(p):
                say("  FAIL  %-26s missing" % rel)
                fail = True
                continue
            got = sha256(p)
            if got == want:
                say("  PASS  %-26s %s" % (rel, got))
            elif accept_any:
                say("  DIFF  %-26s %s (supported: %s)" % (rel, got, want[:12]))
                differ.append(os.path.basename(rel))
            else:
                say("  FAIL  %-26s %s (want %s)" % (rel, got, want))
                fail = True
        say("")
        if fail:
            raise FirmwareError("at least one image %s; nothing installed."
                                % ("is missing" if accept_any else "does not match"))
        if differ:
            unofficial.append("images that differ from the supported update: %s" % " ".join(differ))
            say("WARNING: " + unofficial[-1])
            say("")
        if not install_to:
            say("%s. To use them:  %s --model %s --install%s %s"
                % ("all images produced" if unofficial else "all images match", prog or "prepare_firmware", m.id,
                   " --any-firmware" if unofficial and m.fw_pin == "exact" else "", upd))
            say("(or copy the images from %s/extract/ into %s/ by hand)"
                % (out, shown if lay.packaged else "the repository's " + shown))
            keep = True
            return out
        # Check every destination before copying anything, so a refusal leaves
        # the repository exactly as it was.
        if not force:
            clash = [name for name in m.images if os.path.exists(os.path.join(install_to, name))]
            if clash:
                raise FirmwareError("refusing to overwrite: %s (add --force to replace them)"
                                    % " ".join(shown + "/" + name for name in clash))
        os.makedirs(install_to, exist_ok=True)
        for rel, name in install_list(m):
            shutil.copyfile(os.path.join(out, rel), os.path.join(install_to, name))
            say("installed %s/%s" % (shown, name))
        return out
    finally:
        if not keep:
            shutil.rmtree(out, ignore_errors=True)


def main(argv):
    """scripts/firmware/prepare_firmware.sh"""
    usage = __doc__[__doc__.index("  usage:"):].rstrip()
    install = force = any_firmware = False
    key = None
    model_id = os.environ.get("CDJ_MODEL")
    args = []
    a_iter = iter(argv)
    for a in a_iter:
        if a == "--install":
            install = True
        elif a == "--force":
            force = True
        elif a == "--any-firmware":
            any_firmware = True
        elif a == "--model":
            try:
                model_id = next(a_iter)
            except StopIteration:
                sys.stderr.write("prepare_firmware: --model needs a model id\n")
                return 1
        elif a == "--key":
            key = next(a_iter, None)
            if not key:
                sys.stderr.write("prepare_firmware: --key needs the key file\n")
                return 1
        elif a in ("-h", "--help"):
            sys.stderr.write(usage + "\n")
            return 1
        elif a.startswith("-"):
            sys.stderr.write("prepare_firmware: unknown option %s\n" % a)
            return 1
        else:
            args.append(a)
    if not 1 <= len(args) <= 2:
        sys.stderr.write(usage + "\n")
        return 1
    if force and not install:
        sys.stderr.write("prepare_firmware: --force only means something with --install\n")
        return 1
    lay = Layout()
    try:
        m = _model.load(model_id)
    except _model.ModelError as e:
        sys.stderr.write(str(e) + "\n")
        return 1
    try:
        prepare(args[0], args[1] if len(args) == 2 else None,
                install_to=_model.extract_dir(lay, m) if install else None, force=force, root=lay.root,
                model=m, say=lambda s: print(s, flush=True), prog=os.environ.get("LAUNCHER_PROG"),
                any_firmware=any_firmware, key=key)
    except FirmwareError as e:
        if e.args and e.args[0]:
            sys.stderr.write("prepare_firmware: %s\n" % e.args[0])
        return 1
    return 0
