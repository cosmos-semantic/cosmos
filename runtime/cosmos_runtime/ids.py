from __future__ import annotations

import secrets
import time
import uuid
from uuid import uuid4


def new_runtime_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def new_cosmos_id() -> str:
    """Generate a UUIDv7-shaped Cosmos ID without provider/session coupling."""
    timestamp_ms = int(time.time() * 1000) & ((1 << 48) - 1)
    rand_a = secrets.randbits(12)
    rand_b = secrets.randbits(62)
    value = (
        (timestamp_ms << 80)
        | (0x7 << 76)
        | (rand_a << 64)
        | (0b10 << 62)
        | rand_b
    )
    return f"cosmos:{uuid.UUID(int=value)}"
