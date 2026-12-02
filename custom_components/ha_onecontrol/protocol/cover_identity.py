"""Cover identity guard — pure logic, no Home Assistant imports.

MyRvLink addresses a device by its row (table_id, device_id) in the
gateway's device table.  If the gateway rebuilds that table, devices can move
to different rows, so an entity bound to row ``16:02`` could silently start
driving whatever device now lives there (e.g. a slide instead of the awning).

What a device *is* is reported by the gateway's metadata (function_name +
function_instance).  The coordinator remembers the identity each cover row
had when it was first seen and, before starting any motion, checks that the
row's live metadata still matches.  Stop is never gated — a stray Stop is
harmless and a safety stop must never be blocked by this check.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True)
class CoverIdentity:
    """What a device is, as reported by gateway metadata."""

    function_name: int
    function_instance: int

    def to_list(self) -> list[int]:
        return [self.function_name, self.function_instance]

    @classmethod
    def from_list(cls, raw: object) -> "CoverIdentity | None":
        """Parse a persisted [function_name, function_instance] pair."""
        if (
            isinstance(raw, (list, tuple))
            and len(raw) == 2
            and all(isinstance(v, int) and not isinstance(v, bool) for v in raw)
        ):
            return cls(raw[0], raw[1])
        return None


class IdentityCheck(Enum):
    """Outcome of comparing a row's live identity with the remembered one."""

    OK = "ok"  # live matches remembered — motion allowed
    LEARN = "learn"  # nothing remembered yet — record live, motion allowed
    UNVERIFIED = "unverified"  # live metadata unknown — motion refused
    MISMATCH = "mismatch"  # row now holds a different device — motion refused


def check_cover_identity(
    remembered: CoverIdentity | None, live: CoverIdentity | None
) -> IdentityCheck:
    """Decide whether motion may start for a cover row.

    ``live`` is None when the gateway's metadata for the row hasn't been
    received yet; that is refused rather than guessed, because without it
    there is nothing to compare against.
    """
    if live is None:
        return IdentityCheck.UNVERIFIED
    if remembered is None:
        return IdentityCheck.LEARN
    return IdentityCheck.OK if remembered == live else IdentityCheck.MISMATCH
