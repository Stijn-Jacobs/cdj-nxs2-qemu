# SPDX-License-Identifier: GPL-2.0-or-later
"""The mods registry: every on/off tweak to how the deck behaves, one row per
mod folder, read from its mods/<mod>/mod.conf. setup.py asks about each row
the chosen model is offered and saves the choice to cdj.conf; start.py applies
it; rig.py falls back to a row's own default when nothing else set the knob.

A mod.conf sets, in the form of a unit's model.conf and in this order:

  MOD_ENV          the CDJ_* (or plain) knob the board actually reads, or
                   several '+'-joined for a mod that spans more than one image
  MOD_ON, MOD_OFF  the value that knob gets when the mod is enabled/disabled
  MOD_DEFAULT      "on" or "off": what a fresh install ships with
  MOD_MODELS       comma-separated model ids (units with a model.conf) the mod is offered
                   for, or * for every model; setup and start leave it out for
                   any other, and say so when it was switched on
  MOD_DATA         instead of MOD_MODELS: the JSON file whose presence in the
                   mod's folder of a player offers the mod for that player. Its
                   "how" is what {how} in MOD_DESCRIPTION and MOD_GUIDE becomes
  MOD_MEMORY       the players of MOD_MODELS whose running firmware can take the
                   mod in memory, over USB (modtools/install_mod.py); left out for
                   a mod that only works from a patched update
  MOD_STICK        "keep" for a mod that writes to the stick what its user wants
                   to have: a start with it on keeps the stick (stick_copy.py),
                   unless MEDIA_COPY says otherwise; left out otherwise
  MOD_NEEDS        the one mod this one is of no use without: nothing that lets a
                   user choose mods takes this one without it (missing_need);
                   left out for a mod that works by itself, as nearly all do
  MOD_DESCRIPTION  one line, asked as "<description>?" at setup and shown in
                   docs/mods.md
  MOD_NAME         the name the browser pages show the mod under
  MOD_BLURB        the sentence the patch page lists it with
  MOD_GUIDE        what a DJ needs to know of it: what shows, which keys, what
                   a track needs
  MOD_BROWSER      "no" for a mod the browser page cannot run, one that needs
                   the network or a USB host; left out otherwise
  MOD_PAGE         "no" for a withheld mod the patch page does not list either
  MOD_WITHHELD     why the mod does not go into a player yet: the patch page
                   lists it greyed with this; left out otherwise

The pages make a name from the folder's and use MOD_DESCRIPTION where
MOD_NAME, MOD_BLURB or MOD_GUIDE are left out.

The folder's name is the row's key, used for the setup prompt. A mod that
patches the display firmware has a routine gui_<name> in one of its player
folders, switched by the knob CDJ_GUI_<NAME> with on = 1; a MAIN routine
main_<name> likewise has CDJ_MAIN_<NAME>. A mod with several routines joins
their knobs with '+' in MOD_ENV, e.g. CDJ_GUI_WAVE3+CDJ_MAIN_WAVE3DATA; the
choice is still saved once, under the first knob. For a Linux player the
player folder holds standins.tbl instead, rows the guest's stand-in applies
while their knob is on (linux/image.py).

cdj.conf keeps each choice under CDJ_<ENV> (already true for env names that
start with CDJ_). SERVICE MODE is not a mod: it is a boot option (--service /
CDJ_SERVICE), not a behaviour change, and setup does not ask about it.
"""

import glob
import json
import os
import subprocess
from collections import namedtuple

from . import host, model

Mod = namedtuple("Mod", "key env on off default models description memory stick needs", defaults=("", "", ""))


def supports(mod, model_id):
    return mod.models == "*" or model_id in mod.models.split(",")


def missing_need(mods, chosen):
    """Why the mods of `mods` whose keys are in `chosen` cannot be used
    together, one sentence, or None when nothing is missing: a mod that needs
    another one (MOD_NEEDS) is refused without it."""
    for m in mods:
        if m.key in chosen and m.needs and m.needs not in chosen:
            return "%s works only together with %s: choose that one too, or leave %s out" % (m.key, m.needs, m.key)
    return None


def in_memory(mod, model_id):
    return model_id in mod.memory.split(",")


def _hows(folder, name):
    """{model id: "how"} from the data files of that name in a mod's player folders."""
    found = {}
    for path in sorted(glob.glob(os.path.join(folder, "*", name))):
        with open(path, encoding="utf-8") as f:
            found[os.path.basename(os.path.dirname(path))] = json.load(f)["how"]
    return found


def for_player(lay, key, conf, text, model_id):
    """A text of the mod `key`, whose mod.conf is `conf`, as this player's."""
    return _described(text, _hows(os.path.join(lay.emu, "mods", key), conf["MOD_DATA"]) if "MOD_DATA" in conf else {}, model_id)


def _described(text, hows, model_id):
    """MOD_DESCRIPTION for a player, or for all of them."""
    if model_id:
        how = hows.get(model_id, "")
    else:
        there = [m for m in model.list_models() if m in hows] if hows else []
        how = "; ".join("on the %s %s" % (model.load(m).title, hows[m]) for m in sorted(there))
    return text.replace("{how}", how)


def load(lay, model_id=None):
    """Every row of the registry, or with a model id only the rows offered for
    that model: the mods that are on by default first, so setup asks about
    those before the optional ones."""
    mods = []
    for conf in sorted(glob.glob(os.path.join(lay.emu, "mods", "*", "mod.conf"))):
        with open(conf, encoding="utf-8") as f:
            v = model.parse(f.read())
        folder = os.path.dirname(conf)
        hows = _hows(folder, v["MOD_DATA"]) if "MOD_DATA" in v else {}
        mods.append(Mod(os.path.basename(folder), v["MOD_ENV"], v["MOD_ON"], v["MOD_OFF"], v["MOD_DEFAULT"],
                        v["MOD_MODELS"] if "MOD_MODELS" in v else ",".join(hows),
                        _described(v["MOD_DESCRIPTION"], hows, model_id), v.get("MOD_MEMORY", ""),
                        v.get("MOD_STICK", ""), v.get("MOD_NEEDS", "")))
    mods.sort(key=lambda m: (m.default != "on", bool(m.needs)))
    return [m for m in mods if model_id is None or supports(m, model_id)]


def env_names(env):
    """A row's `env` field is usually one board knob, but a mod that patches
    more than one image (e.g. a MAIN fetch feeding a GUI draw routine) names
    all of them, '+'-joined, so one setup answer and one cdj.conf line drive
    every image together -- see wave3data's row."""
    return env.split("+")


def conf_key(env):
    """The cdj.conf key a knob is saved under: CDJ_-prefixed, so SERVICE
    becomes CDJ_SERVICE, the key setup used to hand-add for it before this
    registry existed. A multi-image row is saved under its first knob only;
    the others are derived from the same saved choice, never saved twice."""
    first = env_names(env)[0]
    return first if first.startswith("CDJ_") else "CDJ_" + first


def default(mods, env):
    """The value to fall back to for `env` when nothing else set it: that
    mod's own on or off value, whichever the registry defaults to."""
    for m in mods:
        if m.env == env:
            return m.on if m.default == "on" else m.off
    return ""


def apply(mods, c, env):
    """Set every mod's knob(s) in `env` (a dict, normally os.environ's own)
    from cdj.conf's values `c`, unless `env` already has a knob set -- the
    caller's own environment, or something start.py itself set (its
    --service flag). A mod that is on and needs the stick kept asks for that."""
    for m in mods:
        saved = c.get(conf_key(m.env), "")
        value = saved if saved in (m.on, m.off) else default(mods, m.env)
        for name in env_names(m.env):
            if env.get(name, "") == "":
                env[name] = value
        if m.stick == "keep" and switched_on(m, c, env) and env.get("MEDIA_COPY", "") == "":
            env["MEDIA_COPY"] = "keep"


def switched_on(mod, c, env):
    """Whether the caller's environment, or else cdj.conf's values `c`,
    switch `mod` on."""
    values = [env[name] for name in env_names(mod.env) if env.get(name, "")]
    if values:
        return any(v != mod.off for v in values)
    return c.get(conf_key(mod.env), "") == mod.on


def chosen(mods, c, env):
    """The keys of the mods a start with this environment and cdj.conf's
    values `c` has on, each row's own default included."""
    knobs = dict(env)
    apply(mods, c, knobs)
    return {m.key for m in mods if any(knobs[name] != m.off for name in env_names(m.env))}


def left_off(lay, model_id, c, env):
    """The mods switched on for another player that this one is not offered,
    e.g. from a cdj.conf set up for the CDJ-2000NXS2: start leaves them off."""
    return [m for m in load(lay) if not supports(m, model_id) and switched_on(m, c, env)]


def patch_argv(lay, model_id, *args):
    """The command line that patches a firmware image of a player."""
    return host.python_argv() + [os.path.join(lay.emu, "modtools", "patch_image.py"), "--model", model_id, *args]


def firmware_knobs(lay, model_id):
    """[(knob, image, name)] of every firmware patch patch_image.py has for a
    player: CDJ_MAIN_<NAME> or CDJ_GUI_<NAME>, after the image it is for."""
    out = subprocess.run(patch_argv(lay, model_id, "--list"), capture_output=True, text=True, check=True).stdout
    listed = [line.split()[:2] for line in out.splitlines()]
    return [("CDJ_%s_%s" % (image[1:-1].upper(), name.upper()), image[1:-1], name) for name, image in listed]
