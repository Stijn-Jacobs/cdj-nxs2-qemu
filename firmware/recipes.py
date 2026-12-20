# SPDX-License-Identifier: GPL-2.0-or-later
"""The firmware install recipes of recipes.tbl: which steps a profile's
MODEL_FW_RECIPE runs, given the parts its MODEL_FW_PARTS names, and the tool
and arguments of each step."""

import functools
import os
import re

TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recipes.tbl")

_FIELD = re.compile(r"\{(!?)([a-z_0-9]+)(?:\.(\d+)(\+?))?(?::([^}]*))?\}")


@functools.lru_cache(maxsize=None)
def table():
    """{recipe: [(step, part or None, tool, argument words)]}, in file order."""
    recipes = {}
    with open(TABLE, encoding="utf-8") as f:
        for line in f:
            fields = line.split("#", 1)[0].split()
            if fields and fields[0] != "install":
                part = None if fields[2] == "-" else fields[2]
                recipes.setdefault(fields[0], []).append((fields[1], part, fields[3], tuple(fields[4:])))
    return recipes


@functools.lru_cache(maxsize=None)
def installs():
    """{step: (file template, name template)}: what the step leaves for the
    install to copy besides the pinned images."""
    found = {}
    with open(TABLE, encoding="utf-8") as f:
        for line in f:
            fields = line.split("#", 1)[0].split()
            if fields[:1] == ["install"]:
                found[fields[1]] = (fields[2], fields[3])
    return found


def steps(recipe, parts=()):
    """The steps `recipe` runs for a profile with `parts`. Raises ValueError
    on a recipe or a part the table does not have."""
    if recipe not in table():
        raise ValueError("MODEL_FW_RECIPE is '%s', not one of: %s" % (recipe, " ".join(table())))
    known = {row[1] for row in table()[recipe] if row[1]}
    for part in parts:
        if part not in known:
            raise ValueError("MODEL_FW_PARTS names '%s', not a part of the %s recipe (%s)"
                             % (part, recipe, " ".join(sorted(known)) or "it has none"))
    return [row[0] for row in table()[recipe] if row[1] is None or row[1] in parts]


def step(recipe, name):
    """(tool, argument words) of step `name` of `recipe`, or None."""
    for row in table().get(recipe, ()):
        if row[0] == name:
            return row[2], row[3]
    return None


def _value(fields, name, index, rest):
    value = fields[name]
    if index is None:
        return value
    items = list(value)
    return items[int(index):] if rest else items[int(index)]


def arguments(words, fields):
    """The arguments the table's `words` make for a profile whose values are
    `fields` (a name -> value mapping)."""
    args = []
    for word in words:
        whole = _FIELD.fullmatch(word)
        if not whole:
            args.append(_FIELD.sub(lambda g: str(_value(fields, g[2], g[3], g[4])), word))
            continue
        negate, name, index, rest, flag = whole.groups()
        value = _value(fields, name, index, rest)
        if flag is not None:
            if bool(value) != bool(negate):
                args += [flag] + ([] if isinstance(value, bool) else [str(value)])
        elif isinstance(value, (list, tuple)):
            args += [str(v) for v in value]
        else:
            args.append(str(value))
    return args


def _each(template, fields):
    """`template` once for each item of the list its {name} reads (once when
    none is a list); nothing when a field it reads is empty."""
    values = [_value(fields, g[2], g[3], g[4]) for g in _FIELD.finditer(template)]
    if not all(values):
        return []
    lists = [v for v in values if isinstance(v, (list, tuple))]
    return [_FIELD.sub(lambda g, i=i: str(_item(_value(fields, g[2], g[3], g[4]), i)), template)
            for i in range(len(lists[0]) if lists else 1)]


def _item(value, i):
    return value[i] if isinstance(value, (list, tuple)) else value


def unpinned(step, fields):
    """[(file, name)] the install of `fields`' profile copies for `step`
    besides the pinned images."""
    if step not in installs():
        return []
    file, name = installs()[step]
    return list(zip(_each(file, fields), _each(name, fields)))
