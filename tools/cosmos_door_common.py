"""Constants shared by the Claude Code doorway and the project adapter registry.

The two modules historically depended on each other (the registry needed the
doorway's marker strings, and the doorway now wraps the registry). Breaking
that cycle by extracting the few shared constants into a single leaf module
keeps both sides source-compatible with their original CLI contracts.
"""

from __future__ import annotations

START_MARKER = "<!-- COSMOS-CLAUDE-DOOR:START -->"
END_MARKER = "<!-- COSMOS-CLAUDE-DOOR:END -->"
MANIFEST_NAME = "cosmos.environment.json"
LOCAL_MEMORY_NAME = "CLAUDE.local.md"
CURRENT_RELATIVE = ".cosmos/CURRENT.md"
NAVIGATOR_RELATIVE = ".cosmos/cosmos-world.ps1"
