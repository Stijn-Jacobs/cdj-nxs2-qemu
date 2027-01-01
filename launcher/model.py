# SPDX-License-Identifier: GPL-2.0-or-later
"""Model profiles: the model.conf in a unit's own folder (units.py). The
firmware and launch scripts read the profile named by CDJ_MODEL (or --model),
so they carry no model specifics of their own. See docs/models.md for what
each variable means.
"""

import os
import re

from firmware import containers, recipes

from . import deck_panel, mcu_chips, units
from .layout import Layout

DEFAULT = "cdj2000nxs2"
DEFAULT_MIXER = "djm900nxs2"

# Where the display board's own update is kept beside the main images, for a
# model whose display runs inside the MAIN emulator.
DISPLAY_UPD_IMAGE = "display.upd"

# Checked in this order: what is reported is the first field a profile leaves
# out, not every one of them.
REQUIRED = {
    "sh": ("MODEL_TITLE", "MODEL_MAIN_MACHINE", "MODEL_EXTRACT", "MODEL_FW_VERSION",
           "MODEL_UPD", "MODEL_UPD_SHA256", "MODEL_MAIN_SECTION", "MODEL_MAIN_LZSS",
           "MODEL_MAIN_BASE", "MODEL_FW_RECIPE"),
    "linux": ("MODEL_TITLE", "MODEL_LINUX_FAMILY", "MODEL_EXTRACT", "MODEL_FW_VERSION",
              "MODEL_UPD", "MODEL_UPD_SHA256", "MODEL_CONTAINER", "MODEL_FW_RECIPE",
              "MODEL_GUEST_ARCH", "MODEL_PLAYER"),
}

# What a start can be asked for, by cdj.conf, a flag or a knob, and how start
# names it to the user. Every profile decides each one, in MODEL_SUPPORTS or
# MODEL_UNSUPPORTED (a Linux family's family.conf decides it for the family,
# and the profile's own lines override it feature by feature), so a new player
# cannot leave one undecided; start says "<feature> is not supported on the
# <player>" for one it was asked and starts without it.
FEATURES = {
    "two_decks": "two decks (CDJ_DECKS=2)",
    "djlink": "Pro DJ Link (CDJ_DJLINK=1)",
    "app": "the virtual deck app (--app)",
    "web": "the web deck (--web)",
    "service": "SERVICE MODE (--service)",
    "net": "a network card to the internet (--net)",
    "midi": "a MIDI controller (CDJ_CONTROLLER)",
    "headphones": "the headphones on a sound device of their own (CDJ_HEADPHONES)",
    "snapshot": "a saved start (SNAPSHOT)",
    "stick_image": "another stick image (MEDIA_IMG_SRC, MEDIA_IMG_SRC2)",
    "stick_folder": "a folder as the stick (MEDIA_MODE)",
    "prio": "the QEMU priority (PRIO)",
}

# What kind of machine a profile is, and the heading setup's menu gives it.
KINDS = {"player": "Players", "all-in-one": "All-in-ones", "sampler": "Samplers", "mixer": "Mixers"}
# How far a player is, as the README's tables say it.
STATES = ("experimental", "supported")
# What MODEL_LISTED can say; hidden is out of docs/models.md's table as well.
LISTED = ("yes", "no", "hidden")
# The channels of the largest mixer the booth's sound hub feeds (booth_hub.CHANNELS).
MAX_CHANNELS = 4

# A field starts at the beginning of a line; its value runs to the next one
# (or the end of the file), which lets MODEL_EXPECTED hold several lines
# inside one quoted string, the way the profile is written for a person to
# read.
_FIELD = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=", re.MULTILINE)


class ModelError(Exception):
    pass


def _size(text, where):
    """The bytes of a size written 16G, 512M or 64K; 0 for none."""
    if not text:
        return 0
    if not re.fullmatch(r"\d+[KMG]", text):
        raise ModelError("%s: MODEL_EMMC_SIZE is '%s', not a size like 16G" % (where, text))
    return int(text[:-1]) << {"K": 10, "M": 20, "G": 30}[text[-1]]


def emu_dir():
    """The emulator/ the profiles are read from."""
    return Layout().emu


def parse(text):
    # A checkout with core.autocrlf can give the profile CRLF endings; a value
    # ending in a carriage return would name no machine.
    text = text.replace("\r\n", "\n")
    text = "\n".join(line for line in text.split("\n") if not line.lstrip().startswith("#"))
    fields = list(_FIELD.finditer(text))
    values = {}
    for i, m in enumerate(fields):
        end = fields[i + 1].start() if i + 1 < len(fields) else len(text)
        v = text[m.end():end].strip()
        if len(v) >= 2 and v[0] == v[-1] == '"':
            v = v[1:-1]
        values[m.group(1)] = v
    return values


def _released(model_id):
    with open(units.profile(model_id, emu_dir()), encoding="utf-8") as f:
        return float(parse(f.read())["MODEL_RELEASED"])


def list_models():
    """The default player first, then the others newest first."""
    ids = units.profiled(emu_dir())
    return sorted(ids, key=lambda m: (m != DEFAULT, -_released(m)))


def machines():
    """Every profile that has a machine to run, in list_models()'s order: what
    setup and a booth choose from. A mixer that is only drawn is not one."""
    return [m for m in map(load, list_models()) if not m.drawn_only]


def group_by_kind(models):
    """The ids of `models` as (heading, [ids]) in the order of KINDS, each group
    in the order given; a kind none of them is has no group."""
    groups = [(heading, [m.id for m in models if m.kind == kind]) for kind, heading in KINDS.items()]
    return [(heading, ids) for heading, ids in groups if ids]


def _family_values(name):
    """A Linux family's family.conf, which the model's own fields override."""
    from linux import image

    path = os.path.join(image.family_dir(name), "family.conf")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        return parse(f.read())


def decisions(values, where):
    """{feature: supported} from one file's MODEL_SUPPORTS and MODEL_UNSUPPORTED."""
    decided = {}
    for field, supported in (("MODEL_SUPPORTS", True), ("MODEL_UNSUPPORTED", False)):
        for feature in values.get(field, "").split():
            if feature not in FEATURES:
                raise ModelError("%s: %s names '%s', not one of: %s" % (where, field, feature, " ".join(FEATURES)))
            if feature in decided:
                raise ModelError("%s decides '%s' twice" % (where, feature))
            decided[feature] = supported
    return decided


class Model:
    def __init__(self, model_id, values, features=None):
        self.id = model_id
        self.title = values["MODEL_TITLE"]
        self.family = values.get("MODEL_FAMILY", "")
        self.kind = values.get("MODEL_KIND") or "player"
        self.channels = int(values.get("MODEL_CHANNELS") or 0)
        self.host_threads = float(values.get("MODEL_HOST_THREADS") or 0)
        self.platform = values.get("MODEL_PLATFORM") or "sh"
        self.main_machine = values.get("MODEL_MAIN_MACHINE", "")
        self.drawn_only = self.main_machine == "none"       # a face, and no machine that runs it yet
        self.main_arch = values.get("MODEL_MAIN_ARCH") or "sh4"
        self.main_machine_opts = values.get("MODEL_MAIN_MACHINE_OPTS", "")
        self.main_ram = values.get("MODEL_MAIN_RAM", "")
        self.main_icount = values.get("MODEL_MAIN_ICOUNT", "")
        self.main_pace = values.get("MODEL_MAIN_PACE", "")
        self.main_idle = values.get("MODEL_MAIN_IDLE", "")
        self.main_cache = values.get("MODEL_MAIN_CACHE", "")
        self.has_stick = values.get("MODEL_STICK") != "no"
        self.main_boot = values.get("MODEL_MAIN_BOOT") or "kernel"
        self.main_flash = values.get("MODEL_MAIN_FLASH") or "flash.bin"
        # MODEL_MAIN_BOOT=images: the machine takes its images as properties,
        # name=<file of the extract folder>.
        self.main_images = tuple(tuple(item.split("=", 1)) for item in values.get("MODEL_MAIN_IMAGES", "").split())
        self.has_window = values.get("MODEL_WINDOW") != "no"
        self.has_audio = values.get("MODEL_AUDIO") != "no"
        self.serials = int(values.get("MODEL_SERIALS") or 1)
        self.flash_size = values.get("MODEL_FLASH_SIZE", "")
        self.flash_map = values.get("MODEL_FLASH_MAP", "").split()
        self.flash_flat_end = values.get("MODEL_FLASH_FLAT_END", "")
        self.container = values.get("MODEL_CONTAINER", "")
        self.boot_sha256 = values.get("MODEL_BOOT_SHA256", "")
        self.gui_machine = values.get("MODEL_GUI_MACHINE", "")
        self.extract = values["MODEL_EXTRACT"]
        self.fw_version = values.get("MODEL_FW_VERSION", "")
        self.upd = values.get("MODEL_UPD", "").split()
        self.upd_sha256 = values.get("MODEL_UPD_SHA256", "").split()
        self.upd_url = values.get("MODEL_UPD_URL", "")
        self.fw_page = values.get("MODEL_FW_PAGE", "")
        self.update_skips = values.get("MODEL_UPDATE_SKIPS", "")
        self.update_start, _, self.update_start_as = values.get("MODEL_UPDATE_START", "").partition(" ")
        self.update_rev = values.get("MODEL_UPDATE_REV", "")
        self.update_keys = values.get("MODEL_UPDATE_KEYS", "")
        # "<label byte> <mark>": how a patched section is made newer than the maker's
        at, _, mark = values.get("MODEL_UPDATE_RAISE", "").partition(" ")
        self.update_raise = (int(at), mark.encode()) if mark else None
        self.update_raise_run = values.get("MODEL_UPDATE_RAISE_RUN", "") == "1"
        self.update_other_parts = values.get("MODEL_UPDATE_OTHER_PARTS", "")
        self.update_keys_source = values.get("MODEL_UPDATE_KEYS_SOURCE", "")
        self.update_force_keys = values.get("MODEL_UPDATE_FORCE_KEYS", "")
        # whether those keys write the program that starts the player too
        self.update_force_boot = values.get("MODEL_UPDATE_FORCE_BOOT", "") == "1"
        self.update_force_used = values.get("MODEL_UPDATE_FORCE_USED", "") == "1"
        self.sections = values.get("MODEL_SECTIONS") or ("files" if len(self.upd) > 1 else "manifest")
        self.fw_pin = values.get("MODEL_FW_PIN") or "exact"
        self.flash_id = values.get("MODEL_FLASH_ID", "")
        self.main_section = values.get("MODEL_MAIN_SECTION", "")
        self.gui_section = values.get("MODEL_GUI_SECTION") or "1"
        self.main_lzss = values.get("MODEL_MAIN_LZSS", "")
        self.main_packed = (values.get("MODEL_MAIN_PACKED")
                            or "section%s.sparse.bin %s" % (self.main_section, self.main_lzss)).split()
        self.main_base = int(values["MODEL_MAIN_BASE"], 0) if values.get("MODEL_MAIN_BASE") else None
        self.ram_snapshot = values.get("MODEL_RAM_SNAPSHOT", "")
        self.update_window_end = int(values["MODEL_UPDATE_WINDOW_END"], 0) if values.get("MODEL_UPDATE_WINDOW_END") else None
        self.fw_recipe = values.get("MODEL_FW_RECIPE", "")
        self.fw_parts = values.get("MODEL_FW_PARTS", "").split()
        self.display_upd = values.get("MODEL_DISPLAY_UPD", "")
        self.display_flash = values.get("MODEL_DISPLAY_FLASH", "")
        self.launch = values.get("MODEL_LAUNCH") or "rig"
        self.build = (values.get("MODEL_BUILD", "").split()
                      or {"rig": ["main", "display", "dsp"], "vm": ["vm", "linux"]}.get(self.launch, ["main"]))
        self.app_face = values.get("MODEL_APP_FACE", "")
        self.dsp_idle_knob = values.get("MODEL_DSP_IDLE_KNOB", "")
        self.dsp_isr_fast = values.get("MODEL_DSP_ISR_FAST", "")
        self.dsp_mhz = values.get("MODEL_DSP_MHZ", "")
        self.dsp_gen_args = values.get("MODEL_DSP_GEN_ARGS", "")
        # yes: the DSP runs through a module, on a board that finds its idle loop itself
        self.dsp_module = values.get("MODEL_DSP_MODULE") == "yes"
        self.dsp_supplement_args = values.get("MODEL_DSP_SUPPLEMENT_ARGS", "")
        self.dsp_leftover_args = values.get("MODEL_DSP_LEFTOVER_ARGS", "")
        self.mixer_dsp_gen_args = values.get("MODEL_MIXER_DSP_GEN_ARGS", "")
        self.mixer_dsp_recipe = values.get("MODEL_MIXER_DSP_RECIPE", "0")
        self.mixer_play_steps = values.get("MODEL_MIXER_PLAY_STEPS", "")
        self.idle_s = values.get("MODEL_IDLE_S", "")
        self.mixer_dsp_horizon = values.get("MODEL_MIXER_DSP_HORIZON", "")
        self.mixer_dsp_poll_sigs = values.get("MODEL_MIXER_DSP_POLL_SIGS", "").split()
        self.load_steps = values.get("MODEL_LOAD_STEPS", "")
        ready = values.get("MODEL_MIXER_READY", "")
        if ready and self.load_steps and os.environ.get("CDJ_MIXER_DSP") == "1":
            self.load_steps = "%s; %s" % (ready, self.load_steps)
        self.idle_lit = values.get("MODEL_IDLE_LIT", "")
        self.snapshot = values.get("MODEL_SNAPSHOT") != "no"
        self.snapshot_default = values.get("MODEL_SNAPSHOT_DEFAULT") != "no"
        self.listed = (values.get("MODEL_LISTED") or "yes") == "yes"
        self.hidden = values.get("MODEL_LISTED") == "hidden"
        self.state = values.get("MODEL_STATE") or STATES[0]
        self.profile_steps = values.get("MODEL_PROFILE_STEPS", "")
        self.tablet_peer = values.get("MODEL_TABLET_PEER") == "1"
        self.rig_env = dict(w.split("=", 1) for w in values.get("MODEL_RIG_ENV", "").split())
        self.expected = tuple(tuple(line.split(None, 1))
                              for line in values.get("MODEL_EXPECTED", "").splitlines() if line.strip())
        # A Linux player (MODEL_PLATFORM=linux, MODEL_LAUNCH=vm).
        self.linux_family = values.get("MODEL_LINUX_FAMILY", "")
        self.key = values.get("MODEL_KEY") or "none"
        self.linux_kernel = values.get("MODEL_LINUX_KERNEL", "")
        self.linux_rootfs = values.get("MODEL_LINUX_ROOTFS", "").split()
        self.guest_arch = values.get("MODEL_GUEST_ARCH", "")
        self.guest_mem = values.get("MODEL_GUEST_MEM", "")
        self.guest_smp = values.get("MODEL_GUEST_SMP", "")
        self.player = values.get("MODEL_PLAYER", "")
        # A mod written into the player's own update (modtools/patch_linux.py).
        # None for one that is closed; "unproven" opens for a trial.
        self.update_closed = values.get("MODEL_UPDATE_CLOSED", "")
        shut = self.update_closed and (self.update_closed, os.environ.get("CDJ_PATCH_WITHHELD")) != ("unproven", "1")
        self.update_room = int(values["MODEL_UPDATE_ROOM"], 0) if values.get("MODEL_UPDATE_ROOM") and not shut else None
        self.update_mixer = values.get("MODEL_UPDATE_MIXER", "")
        self.update_fixes = {name: (row, what) for name, row, what in
                             (line.split(None, 2) for line in values.get("MODEL_UPDATE_FIXES", "").splitlines() if line.strip())}
        self.update_sha256 = values.get("MODEL_UPDATE_SHA256", "")
        self.update_recovery = values.get("MODEL_UPDATE_RECOVERY", "")
        self.player_unit = values.get("MODEL_PLAYER_UNIT", "")
        self.standins = values.get("MODEL_STANDINS", "").split()
        self.screen = values.get("MODEL_SCREEN", "")
        self.board_revision = values.get("MODEL_BOARD_REVISION", "")
        self.modeline = values.get("MODEL_MODELINE", "")
        usb = values.get("MODEL_USB", "").split()
        self.usb = tuple(zip(usb[::2], usb[1::2]))
        records_to = values.get("MODEL_RECORDS_TO", "")
        # The number of that port, from 1; 0 for a player that says none.
        self.records_to = [name for name, _where in self.usb].index(records_to) + 1 if records_to else 0
        self.storage = tuple(values.get("MODEL_STORAGE", "ext2 /root/settings").split())
        self.dirs = tuple(values.get("MODEL_DIRS", "").split())
        self.files = tuple(tuple(item.split(":", 1)) for item in values.get("MODEL_FILES", "").split())
        where = "model profile %s" % units.name(model_id, emu_dir())
        try:
            self.fw_steps = recipes.steps(self.fw_recipe, self.fw_parts) if self.fw_recipe else []
            self.mcus = mcu_chips.parse_rows(values.get("MODEL_MCU", ""))
            self.deck_panel = deck_panel.parse(values.get("MODEL_DECK_PANEL", ""))
            self.dsps = mcu_chips.parse_dsp_rows(values.get("MODEL_DSPS", ""))
        except ValueError as e:
            raise ModelError("%s: %s" % (where, e)) from None
        self.emmc_size = _size(values.get("MODEL_EMMC_SIZE", ""), where)
        self.features = features or {}

    def supports(self, feature):
        """Whether the profile says the player supports `feature` (FEATURES)."""
        return self.features.get(feature, False)

    @property
    def undecided(self):
        return [f for f in FEATURES if f not in self.features]

    @property
    def is_linux(self):
        return self.platform == "linux"

    @property
    def is_mixer(self):
        return self.kind == "mixer"

    @property
    def progress(self):
        """How far it is, in the words of docs/models.md's table."""
        if self.drawn_only:
            return "drawn only"
        far = self.state if self.listed else "first starts"
        return far if self.has_audio else far + ", no sound"

    @property
    def silent_note(self):
        """What setup and start say of a mixer without a sound output."""
        return "the %s makes no sound here yet: no music goes in, and none comes out." % self.title

    @property
    def mixes_a_booth(self):
        """Whether players can be put on its channels: a booth is heard
        through its mixer."""
        return self.is_mixer and self.listed and self.has_audio

    @property
    def has_settings_sector(self):
        return "make_settings" in self.fw_steps

    @property
    def mcu_images(self):
        """The sub-MCU firmware images the player's update carries, by path."""
        return sorted({image for _port, image, *_rest in self.mcus})

    @property
    def is_rig(self):
        """The two-board real-DSP rig (rig.py); any other model starts as one
        MAIN emulator (deck.py)."""
        return self.launch == "rig"

    @property
    def main_is_eb(self):
        """Whether MAIN runs on the big-endian SH emulator (qemu-system-sh4eb)."""
        return self.main_arch == "sh4eb"

    @property
    def machine_arg(self):
        """MAIN's -M: the machine and its per-model properties. A ColdFire
        board is told the size of the flash MODEL_FLASH_SIZE names."""
        props = [p for p in self.main_machine_opts.split(",") if p]
        if self.main_is_m68k and self.flash_size:
            props.append("flash-size=" + self.flash_size)
        return ",".join([self.main_machine] + props)

    @property
    def main_is_m68k(self):
        """Whether MAIN runs on the ColdFire/m68k emulator (qemu-system-m68k)."""
        return self.main_arch == "m68k"

    @property
    def boots_images(self):
        """Whether the machine is given its images as properties (MODEL_MAIN_IMAGES)."""
        return self.main_boot == "images"

    @property
    def boots_flash(self):
        """Whether MAIN boots from NOR flash (-drive if=pflash) rather than -kernel."""
        return self.main_boot == "flash"

    @property
    def has_dsp_module(self):
        """A one-window model whose DSP runs through a generated module."""
        return not self.is_rig and (bool(self.dsp_idle_knob) or self.dsp_module)

    @property
    def builds_dsp_module(self):
        """Setup builds this player's DSP module: the rig players, and a
        one-window model whose profile names its DSP's idle-loop knob or
        says MODEL_DSP_MODULE=yes."""
        return self.is_rig or self.has_dsp_module

    @property
    def module_dir(self):
        """The folder of the jit cache that holds this model's built module;
        the default model's is the one build_dsp_module.sh calls curated."""
        return "curated" if self.id == DEFAULT else "curated-" + self.id

    @property
    def mixer_module_dir(self):
        """The jit-cache folder of the module of the mixer's own DSP (the
        MODEL_MCU row with a dsp= mark, or a mixer's MODEL_DSPS row that has
        the players' lanes), beside the model's other modules."""
        mixing = next((row.name for row in self.dsps if row.pcmin), "mixer")
        return "%s-%s" % (self.module_dir, mixing)

    @property
    def display_upd_section(self):
        """The section the display board's own update is, or "" for a player
        without one."""
        return str(self.upd.index(self.display_upd) + 1) if self.display_upd else ""

    @property
    def display_image(self):
        return DISPLAY_UPD_IMAGE

    @property
    def mcu_files(self):
        """The sub-MCU firmware images' file names, sorted."""
        return sorted({image.rsplit("/", 1)[-1] for image in self.mcu_images})

    @property
    def images(self):
        """What a firmware install leaves in the extract folder."""
        # A profile that has not pinned its images yet still needs the kernel.
        names = tuple(os.path.basename(rel) for rel, _ in self.expected) or ("main_unpacked.bin",)
        return names + (DISPLAY_UPD_IMAGE,) if self.display_upd else names


def load(model_id=None):
    """The named profile (CDJ_MODEL, else cdj2000nxs2). Raises ModelError with
    the script's message on an unknown id or an incomplete profile."""
    model_id = (model_id or os.environ.get("CDJ_MODEL") or DEFAULT).strip().lower()
    path = units.profile(model_id, emu_dir())
    if not os.path.isfile(path):
        raise ModelError("unknown model '%s'; known: %s" % (model_id, "".join(m + " " for m in list_models())))
    with open(path, encoding="utf-8") as f:
        values = parse(f.read())
    platform = values.get("MODEL_PLATFORM") or "sh"
    features = decisions(values, path)
    if platform not in REQUIRED:
        raise ModelError("model profile %s: MODEL_PLATFORM is '%s', not sh or linux" % (path, platform))
    if platform == "linux" and values.get("MODEL_LINUX_FAMILY"):
        family = _family_values(values["MODEL_LINUX_FAMILY"])
        if family is None:
            raise ModelError("model profile %s: no Linux family '%s' in linux/families/"
                             % (path, values["MODEL_LINUX_FAMILY"]))
        features = dict(decisions(family, "the %s family.conf" % values["MODEL_LINUX_FAMILY"]), **features)
        values = dict(family, **values)
    container = values.get("MODEL_CONTAINER")
    if container and container not in containers.CONTAINERS:
        raise ModelError("model profile %s: MODEL_CONTAINER is '%s', not one of: %s"
                         % (path, container, " ".join(containers.CONTAINERS)))
    required = REQUIRED[platform]
    if values.get("MODEL_MAIN_BOOT") == "images":
        # The images are the update's own sections: no unpacked MAIN image.
        required = tuple(v for v in required if v not in ("MODEL_MAIN_SECTION", "MODEL_MAIN_LZSS", "MODEL_MAIN_BASE"))
    if values.get("MODEL_MAIN_MACHINE") == "none":
        # Only a face is drawn: its update may not be known or readable yet.
        required = tuple(v for v in required if v not in ("MODEL_FW_VERSION", "MODEL_UPD", "MODEL_UPD_SHA256", "MODEL_FW_RECIPE"))
    for v in required:
        if not values.get(v):
            raise ModelError("model profile %s does not set %s" % (path, v))
    # The folder says which units are mixers; MODEL_KIND sorts the rest.
    in_mixers = units.shelf(model_id, emu_dir()) == units.MIXERS
    others = [k for k in KINDS if k != "mixer"]
    kind = values.get("MODEL_KIND") or ("mixer" if in_mixers else "player")
    if in_mixers and "MODEL_KIND" in values:
        raise ModelError("model profile %s: a unit in mixers/ sets no MODEL_KIND" % path)
    if not in_mixers and kind not in others:
        raise ModelError("model profile %s: MODEL_KIND is '%s', not one of: %s" % (path, kind, " ".join(others)))
    if in_mixers:
        values["MODEL_KIND"] = kind
    state = values.get("MODEL_STATE") or STATES[0]
    if state not in STATES:
        raise ModelError("model profile %s: MODEL_STATE is '%s', not one of: %s" % (path, state, " ".join(STATES)))
    listed = values.get("MODEL_LISTED") or "yes"
    if listed not in LISTED:
        raise ModelError("model profile %s: MODEL_LISTED is '%s', not one of: %s" % (path, listed, " ".join(LISTED)))
    channels = values.get("MODEL_CHANNELS", "")
    if kind == "mixer" and values.get("MODEL_MAIN_MACHINE") != "none" and channels not in [str(n) for n in range(1, MAX_CHANNELS + 1)]:
        raise ModelError("model profile %s: a mixer's MODEL_CHANNELS is a number from 1 to %d, not '%s'"
                         % (path, MAX_CHANNELS, channels))
    threads = values.get("MODEL_HOST_THREADS", "")
    if threads and not re.fullmatch(r"\d+(\.\d+)?", threads):
        raise ModelError("model profile %s: MODEL_HOST_THREADS is '%s', not a number" % (path, threads))
    launch = values.get("MODEL_LAUNCH") or "rig"
    if launch not in (("vm",) if platform == "linux" else ("rig", "deck")):
        raise ModelError("model profile %s: MODEL_LAUNCH is '%s', not %s"
                         % (path, launch, "vm" if platform == "linux" else "rig or deck"))
    # The rig starts the CDJ-2000NXS2's machines, and a deck model sharing
    # extract/ would overwrite the NXS2's firmware.
    if launch == "rig" and values["MODEL_MAIN_MACHINE"] != "cdj2000nxs2":
        raise ModelError("model profile %s: only a model on the cdj2000nxs2 machine starts the rig "
                         "(MODEL_LAUNCH=deck is missing)" % path)
    if launch == "deck" and values["MODEL_EXTRACT"] == "extract":
        raise ModelError("model profile %s: a deck model installs to its own folder, not extract "
                         "(MODEL_EXTRACT is wrong)" % path)
    return Model(model_id, values, features)


def extract_dir(lay, model):
    """Where this model's images live: lay.extract (the checkout's extract/, or
    the packaged program's firmware data folder) for the default model, and the
    model's own folder in it for the others. Earlier packages put that folder
    in extract/ beside the program; one that is there stays in use."""
    if model.extract == "extract":
        return lay.extract
    beside = os.path.join(lay.root, model.extract)
    return beside if os.path.isdir(beside) else os.path.join(lay.extract, model.extract.split("/", 1)[1])


def shown_dir(lay, model):
    """extract_dir as messages name it: a checkout's as the profile has it, the
    packaged program's in full."""
    return extract_dir(lay, model) if lay.packaged else model.extract
