"""The Captain version this process runs (ADR-013).

It is the image tag Helm deploys, passed to every service as CAPTAIN_VERSION. Without it
(local runs, Compose) it is the Python package's version. Each install reports it to Stixis
in the platform summary, so the Stixis console can show which installs need an upgrade.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from importlib import metadata

# An image tag (and a Helm chart version): letters, digits, "_", ".", "+", "-".
VERSION_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,63}$"
_VERSION = re.compile(VERSION_PATTERN)


def is_version(value: object) -> bool:
    return isinstance(value, str) and bool(_VERSION.match(value))


def running_version(env: Mapping[str, str]) -> str:
    v = (env.get("CAPTAIN_VERSION") or "").strip()
    if is_version(v):
        return v
    try:
        return metadata.version("captain")
    except metadata.PackageNotFoundError:
        return "unknown"
