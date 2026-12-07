"""Release versions and the upgrade path (ADR-041 §4, ADR-025 §4). No I/O.

A version is ``X.Y.Z`` (a release) or ``X.Y.Z-dev.N`` (a commit on the way to ``X.Y.Z``, ADR-009). A dev
version sorts before its release: ``1.2.0-dev.5 < 1.2.0``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

_VERSION_RE: Final = re.compile(
    r"^(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})(?:-dev\.([1-9]\d{0,8}))?$"
)


class InvalidVersionError(ValueError):
    pass


@dataclass(frozen=True, slots=True, order=True)
class Version:
    major: int
    minor: int
    patch: int
    # A release sorts after every dev version of itself: (1, 2, 0, False, 0) > (1, 2, 0, True, 99).
    _release_rank: int = 1
    dev: int = 0

    @classmethod
    def parse(cls, value: str) -> Version:
        match = _VERSION_RE.fullmatch(value.strip().removeprefix("v"))
        if match is None:
            raise InvalidVersionError(f"not a version: {value[:40]!r}")
        major, minor, patch, dev = match.groups()
        if dev is None:
            return cls(int(major), int(minor), int(patch))
        return cls(int(major), int(minor), int(patch), 0, int(dev))

    @property
    def is_dev(self) -> bool:
        return self._release_rank == 0

    @property
    def release(self) -> Version:
        """``X.Y.Z`` of a dev version (itself for a release)."""
        return Version(self.major, self.minor, self.patch)

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        return f"{base}-dev.{self.dev}" if self.is_dev else base


# The oldest version this code upgrades from directly. Within a major any version upgrades to any later one;
# from the previous major only this version and later (ADR-025 §4: 0.5.0 → 1.x; older ones go through 0.5.0).
# For 2.0.0 this becomes the last 1.x minor.
MIN_UPGRADE_FROM: Final = Version(0, 5, 0)


class UpgradeRefusal(StrEnum):
    SAME_VERSION = "same_version"
    DOWNGRADE = "downgrade"
    TOO_OLD = "too_old"  # more than one major behind, or before MIN_UPGRADE_FROM
    DEV_VERSION = "dev_version"  # a dev version on either side without --allow-dev


@dataclass(frozen=True, slots=True)
class UpgradePath:
    current: Version
    target: Version
    refusal: UpgradeRefusal | None
    message: str

    @property
    def allowed(self) -> bool:
        return self.refusal is None

    @property
    def crosses_major(self) -> bool:
        return self.target.major != self.current.major


def check_upgrade_path(
    current: Version, target: Version, *, min_from: Version = MIN_UPGRADE_FROM, allow_dev: bool = False
) -> UpgradePath:
    """Whether ``target`` (the code about to run) may start on data of ``current`` (the installed version)."""

    def refuse(refusal: UpgradeRefusal, message: str) -> UpgradePath:
        return UpgradePath(current, target, refusal, message)

    if (current.is_dev or target.is_dev) and not allow_dev:
        return refuse(
            UpgradeRefusal.DEV_VERSION,
            f"{current} → {target}: development versions are upgraded only with --allow-dev",
        )
    if target == current:
        return refuse(UpgradeRefusal.SAME_VERSION, f"{current} is already installed")
    if target < current:
        return refuse(
            UpgradeRefusal.DOWNGRADE,
            f"{target} is older than the installed {current}: downgrades are not supported, "
            "restore the backup made before the upgrade instead",
        )
    if current.release < min_from:
        return refuse(
            UpgradeRefusal.TOO_OLD,
            f"{target} upgrades from {min_from} or later; upgrade {current} to {min_from} first",
        )
    return UpgradePath(current, target, None, f"{current} → {target}")
