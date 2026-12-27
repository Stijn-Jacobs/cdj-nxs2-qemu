# SPDX-License-Identifier: GPL-2.0-or-later
"""The update containers a profile can name (MODEL_CONTAINER): an update that
is not S-record sections is read, and for the mod tools written, by one
module of its own.

  flat_update        the update is the flash image itself (CDJ-850, CDJ-350);
                     flat_update.py here, used by the mod tools
  luks1_iso          a LUKS1 volume holding an ISO 9660 image (the RK3399
                     players), linux/unpack/
  aescbc_sector_iso  an AES-CBC sector-encrypted ISO 9660 image (the i.MX6
                     players), linux/unpack/
"""

import importlib

# name -> module
CONTAINERS = {
    "flat_update": "firmware.flat_update",
    "luks1_iso": "linux.unpack.luks1_iso",
    "aescbc_sector_iso": "linux.unpack.aescbc_sector_iso",
}


def module(name):
    """The module that reads the container `name`. Raises KeyError for a name
    that is not one."""
    return importlib.import_module(CONTAINERS[name])
