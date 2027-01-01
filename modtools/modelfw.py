# SPDX-License-Identifier: GPL-2.0-or-later
"""What the mod tools need to know about one model's firmware, read from its
profile (players/<id>/model.conf): which sections of its update hold the images a mod
can patch, and where the packed MAIN application starts in the update's
address space.
"""
import collections
import importlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
from firmware import containers
import sigfind
from launcher import model as cdj_model
from launcher import units

DEFAULT_MODEL = cdj_model.DEFAULT


def update_window_end(model):
    """Where the updater of `model` stops erasing and programming the MAIN
    region of a public update (label byte 31 = 0), from its profile; None while
    the updater has not been read. The end is the first sector the updater's
    erase routine does not reach: it loops over a table of sector offsets in
    the flash driver, starting at the entry of the packed image (main_lzss - 4),
    for a fixed count, and the count is a "mov #n" in front of the table
    pointer. The sectors are 64 KiB, except 128 KiB on the XDJ-1000 and MK2."""
    return cdj_model.load(model).update_window_end


Firmware = collections.namedtuple('Firmware', 'sections main_off bare container linux update_raise',
                                  defaults=(False, '', None, None))


def model_id(args):
    """(model id, args without --model <id>)."""
    if '--model' not in args:
        return DEFAULT_MODEL, args
    i = args.index('--model')
    if i + 1 >= len(args):
        raise SystemExit('--model needs a model id')
    return args[i + 1], args[:i] + args[i + 2:]


def main_base(model):
    """Address the unpacked MAIN image of `model` starts at, from its profile."""
    return cdj_model.load(model).main_base


def main_profile(model, cave=None, room=(None, None)):
    """The shape of the unpacked MAIN image of `model` (sigfind.ImageProfile),
    from its profile: where it is loaded and its byte order. `cave` is the
    room a player's image offers a mod beyond its erased runs; `room` is the
    part of its erased run routines go in (start, end), where the whole run
    starts too close behind data to be told from its literals."""
    return sigfind.ImageProfile(flash_base=main_base(model), loadtab_off=0, loadtab_n=0, ram_base=room[0],
                                 ram_end=room[1], byteorder='>' if cdj_model.load(model).main_is_eb else '<',
                                 cave=cave)


def other_files(model):
    """[(file name, sha256)] of the files a one-file-per-section update has
    besides MAIN's; none for a player whose update is one file."""
    m = cdj_model.load(model)
    if len(m.upd) < 2:
        return []
    main = int(m.main_section) - 1
    return [(name, digest) for k, (name, digest) in enumerate(zip(m.upd, m.upd_sha256)) if k != main]


def main_file(model):
    """(file name, sha256) of the official file that holds MAIN."""
    m = cdj_model.load(model)
    k = int(m.main_section) - 1 if len(m.upd) > 1 else 0
    return m.upd[k], m.upd_sha256[k]


def load(model, key=None):
    """Firmware of `model`. A Linux player's holds one image, its program, and
    opens with the file `key`. A GUI section is listed only for a model whose
    display firmware runs on its own board. A model whose update is one file
    per section (the CDJ-2000 and CDJ-900) is `bare`: the MAIN file is a
    single section with no manifest in front of it."""
    try:
        m = cdj_model.load(model)
    except cdj_model.ModelError as e:
        raise SystemExit(str(e))
    if m.is_linux:
        return Firmware({'player': 1, **({'mixer': 1} if m.update_mixer else {})}, None, bare=True, linux=(m, key))
    if m.sections != 'manifest':
        return Firmware({'main': 1}, int(m.main_lzss, 0) - 4, bare=True, container=m.container)
    sections = {'main': int(m.main_section)}
    if m.gui_machine:
        sections['gui'] = int(m.gui_section)
    return Firmware(sections, int(m.main_lzss, 0) - 4, update_raise=m.update_raise)


# Why a Linux player gets no patched update, by its profile's
# MODEL_UPDATE_CLOSED; '' is one whose MODEL_UPDATE_ROOM is not known. The patch
# page tells it in the same words, of several players at once.
NO_UPDATE = {
    'signed': 'No patched update for the %s: the maker signs it, and a changed one is not accepted.',
    'kernel': 'No patched update for the %s: the player is built into the kernel, and the kernel is never changed here.',
    'unproven': 'No patched update for the %s yet: one can be written, and has not been proven in the player\'s own updater.',
    '': 'No patched update for the %s yet: how to write one has not been worked out.',
}


# Lets patch_update.py change a player inside its kernel's initramfs, to try the
# update in the emulator. It has never been on a real unit.
KERNEL_TOO = 'CDJ_PATCH_KERNEL'


def no_update(model):
    """Why no patched update can be made for `model`, a sentence of NO_UPDATE
    with a place for the player's title, or None."""
    m = cdj_model.load(model)
    if not m.is_linux or m.update_room:
        return None
    if m.update_closed == 'kernel' and m.update_start and os.environ.get(KERNEL_TOO) == '1':
        return None
    return NO_UPDATE[m.update_closed]


def container(fw, target=None):
    """The module that reads and writes the update of `fw`, where its profile
    names one (MODEL_CONTAINER: decode, encode, write_flash, label, version,
    identify, check_section); None for the S-record and LZSS sections
    firmware/formats/sections.py reads. A Linux player's is an object with
    the same functions, as it needs the profile and the key, and `target` says
    which of the images in its one section is meant."""
    if fw.linux:
        import patch_linux
        return patch_linux.LinuxUpdate(*fw.linux, target or 'player')
    return containers.module(fw.container) if fw.container else None


def player(model):
    """What the mods of `model` share: players/<model>/firmware.py."""
    return importlib.import_module(units.package(model) + '.firmware')


def dsp_profile(model):
    """Where MAIN of `model` carries its DSP program (dspfind.DspProfile), or
    None for a player this is not known for."""
    try:
        return getattr(player(model), 'DSP_PROFILE', None)
    except ModuleNotFoundError:
        return None
