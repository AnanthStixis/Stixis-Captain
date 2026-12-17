"""Write docs/licences.md: the licence of every direct dependency (v0.9 Appendix B, section 8.2).

    python scripts/licence_register.py            # rewrite docs/licences.md
    python scripts/licence_register.py --check    # CI: fail on a licence outside the allowed set

Python licences come from the installed package metadata, npm licences from node_modules, so
the table is what is really installed, not what anyone remembers. A dependency that is not
installed on this machine (for example an optional cloud library) is listed as "not
installed here" and is NOT checked: run the script where every extra is installed to
check them all. The infrastructure rows at the bottom are written by hand from each project's
own statement; re-check them at each release.
"""

# ruff: noqa: E501  (long lines are the generated document's prose)

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "licences.md"

# Permissive licences are the default (v0.9 section 8.2). MPL-2.0 is weak copyleft and is
# accepted for tooling and libraries we do not modify. Anything else needs a recorded reason.
ALLOWED = ("MIT", "BSD", "APACHE", "PSF", "PYTHON SOFTWARE FOUNDATION", "ISC", "MPL", "0BSD",
           "UNLICENSE", "ZLIB", "CC0", "BLUEOAK", "POSTGRESQL")  # fmt: skip
NPM_PACKAGES = ("console", "ide/vscode", "sdk/js")

# Licences outside the allowed set that are accepted, with the reason (v0.9 section 8.2).
# These are Stixis decisions: the reasons below are proposals until someone signs them off.
EXCEPTIONS = {
    "psycopg": "LGPL-3.0. Installed unmodified from PyPI as a separate library and imported, never "
    "copied into Captain's code. Proposed: accept; confirm with legal before a client handover.",
    "@fontsource-variable/public-sans": "SIL OFL-1.1. A font file, not code; the licence allows "
    "bundling a font with software. Proposed: accept.",
}  # fmt: skip

INFRA = [
    ("Open Policy Agent", "Apache-2.0", "Policy engine"),
    ("PostgreSQL", "PostgreSQL licence", "Database"),
    ("Kubernetes, Helm", "Apache-2.0", "Deployment"),
    ("OpenTofu", "MPL-2.0", "Infrastructure as code (tooling only, not distributed in Captain)"),
    ("Node.js, Python (container base images)", "MIT / PSF", "Runtime in the QA image"),
]  # fmt: skip


def _name(spec: str) -> str:
    return re.split(r"[=<>!~\[ ;]", spec.strip(), maxsplit=1)[0]


def python_deps() -> list[tuple[str, str]]:
    """(group, package name) for every direct dependency in pyproject.toml."""
    data = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text(encoding="utf8"))
    proj = data["project"]
    out = [("runtime", _name(s)) for s in proj.get("dependencies", [])]
    for extra, specs in proj.get("optional-dependencies", {}).items():
        out += [(extra, _name(s)) for s in specs]
    return out


def python_licence(name: str) -> str | None:
    try:
        md = metadata.metadata(name)
    except metadata.PackageNotFoundError:
        return None
    expr = md.get("License-Expression")
    if expr:
        return expr
    lic = (md.get("License") or "").strip()
    if lic and len(lic) < 80 and "\n" not in lic:
        return lic
    classes = [c.split("::")[-1].strip() for c in md.get_all("Classifier", []) if "License ::" in c]
    return " / ".join(classes) or "unknown"


def npm_deps(folder: str) -> list[tuple[str, str, str | None]]:
    pkg = json.loads((ROOT / folder / "package.json").read_text(encoding="utf8"))
    out: list[tuple[str, str, str | None]] = []
    for group in ("dependencies", "devDependencies"):
        for name in pkg.get(group, {}):
            f = ROOT / folder / "node_modules" / name / "package.json"
            lic = None
            if f.exists():
                v = json.loads(f.read_text(encoding="utf8")).get("license")
                lic = v if isinstance(v, str) else (v or {}).get("type", "unknown")
            out.append((group, name, lic))
    return out


def allowed(lic: str) -> bool:
    up = lic.upper()
    return any(a in up for a in ALLOWED) and "GPL" not in up.replace("LGPL", "L")


def build() -> tuple[str, list[str]]:
    bad: list[str] = []
    lines = [
        "# Licence register",
        "",
        "Written by `backend/scripts/licence_register.py` from the installed packages. Do not edit by",
        "hand; re-run the script at each release (`--check` runs in CI). Policy (v0.9 section 8.2):",
        "permissive licences by default; weak copyleft (MPL-2.0) only for tooling or libraries we do",
        "not modify; anything else needs a recorded reason below.",
        "",
        "## Python (backend)",
        "",
        "| Package | Group | Licence |",
        "|---|---|---|",
    ]
    for group, name in python_deps():
        lic = python_licence(name)
        if lic is None:
            lines.append(f"| {name} | {group} | not installed here (not checked) |")
            continue
        flag = ""
        if not allowed(lic):
            flag = " **EXCEPTION**" if name in EXCEPTIONS else " **REVIEW**"
            if name not in EXCEPTIONS:
                bad.append(f"python {name}: {lic}")
        lines.append(f"| {name} | {group} | {lic}{flag} |")
    for folder in NPM_PACKAGES:
        lines += ["", f"## npm (`{folder}`)", "", "| Package | Group | Licence |", "|---|---|---|"]
        for group, name, lic in npm_deps(folder):
            if lic is None:
                lines.append(f"| {name} | {group} | not installed here (not checked) |")
                continue
            flag = ""
            if not allowed(lic):
                flag = " **EXCEPTION**" if name in EXCEPTIONS else " **REVIEW**"
                if name not in EXCEPTIONS:
                    bad.append(f"npm {folder} {name}: {lic}")
            lines.append(f"| {name} | {group} | {lic}{flag} |")
    lines += ["", "## Accepted exceptions", "", "| Package | Reason |", "|---|---|"]
    lines += [f"| {n} | {r} |" for n, r in EXCEPTIONS.items()]
    lines += [
        "",
        "## Infrastructure (written by hand)",
        "",
        "| Component | Licence | Use |",
        "|---|---|---|",
    ]
    lines += [f"| {a} | {b} | {c} |" for a, b, c in INFRA]
    lines += [
        "",
        "Direct dependencies only; their own dependencies are not listed. LiteLLM is optional: a",
        "client may run it as a separate proxy in front of real providers. It is not a dependency of",
        "Captain and none of its code ships in the Captain image, so its licence is the client's to",
        "record (use the MIT open-source core, not the Enterprise folders).",
        "",
    ]
    return "\n".join(lines), bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    text, bad = build()
    if args.check:
        for b in bad:
            print("licence outside the allowed set:", b, file=sys.stderr)
        return 1 if bad else 0
    OUT.write_text(text, encoding="utf8", newline="\n")
    print(f"wrote {OUT} ({len(bad)} to review)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
