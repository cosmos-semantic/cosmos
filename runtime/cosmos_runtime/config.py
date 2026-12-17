from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    database_path: Path
    environment_ref: str = "cosmos:local"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "RuntimeConfig":
        raw = os.environ.get("COSMOS_RUNTIME_DB", ".cosmos/runtime.sqlite3")
        return cls(
            database_path=Path(raw),
            environment_ref=os.environ.get("COSMOS_ENVIRONMENT_REF", "cosmos:local"),
            log_level=os.environ.get("COSMOS_LOG_LEVEL", "INFO").upper(),
        )
