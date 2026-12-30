# SPDX-License-Identifier: GPL-2.0-or-later
"""What the steps' logs say of the bytes they made."""

import collections
import math


def entropy(data):
    """Bits per byte of `data`."""
    return -sum((n / len(data)) * math.log2(n / len(data)) for n in collections.Counter(data).values())
