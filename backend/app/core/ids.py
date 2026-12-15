"""UUIDv7 — time-ordered UUIDs.

Every primary key in the system is a UUIDv7 (docs/03). The first 48 bits are a millisecond
timestamp, so generated keys sort by creation time. That keeps B-tree inserts append-friendly
instead of scattering them across the index the way UUIDv4 does — which matters for `answers`,
the one table that grows without bound.

Python 3.12 has no `uuid.uuid7()` (it lands in 3.14), so this is the RFC 9562 layout built by
hand: 48 bits of Unix ms, 4 bits of version, 12 bits random, 2 bits variant, 62 bits random.
"""

import os
import time
import uuid


def uuid7() -> uuid.UUID:
    ms = int(time.time() * 1000) & 0xFFFFFFFFFFFF  # 48 bits
    rand = int.from_bytes(os.urandom(10), "big")

    rand_a = (rand >> 62) & 0xFFF  # 12 bits
    rand_b = rand & 0x3FFFFFFFFFFFFFFF  # 62 bits

    value = (
        (ms << 80)
        | (0x7 << 76)  # version 7
        | (rand_a << 64)
        | (0b10 << 62)  # RFC 4122 variant
        | rand_b
    )
    return uuid.UUID(int=value)


def uuid7_str() -> str:
    return str(uuid7())
