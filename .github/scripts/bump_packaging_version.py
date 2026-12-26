#!/usr/bin/env python3
"""Bump the packaging suffix of apps whose images changed without a version bump.

Renovate rewrites sidecar images in docker-compose.yml but only bumps the
manifest version for the primary image. This script applies the packaging
suffix bump that validate_apps.py requires, so sidecar-only updates can
auto-merge.
"""
import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def load(path: Path):
    with path.open() as f:
        return yaml.safe_load(f)


def images(compose: dict) -> list[str]:
    return sorted(
        str((spec or {}).get("image"))
        for spec in (compose.get("services") or {}).values()
        if (spec or {}).get("image")
    )


def base_version(path: str):
    base_ref = os.environ.get("BASE_REF")
    if not base_ref:
        return None
    shown = subprocess.run(
        ["git", "show", f"{base_ref}:{path}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    return yaml.safe_load(shown.stdout) if shown.returncode == 0 else None


def next_version(version: str) -> str:
    match = re.fullmatch(r"(\d+(?:\.\d+)*)([a-z]?)", version)
    if not match:
        raise SystemExit(f"unsupported version format: {version}")
    base, suffix = match.groups()
    if not suffix:
        return f"{base}a"
    if suffix == "z":
        raise SystemExit(f"packaging suffix exhausted for version {version}")
    return f"{base}{chr(ord(suffix) + 1)}"


store = load(ROOT / "umbrel-app-store.yml")
prefix = f"{store['id']}-"
bumped = []

for app_dir in sorted(ROOT.iterdir()):
    if not app_dir.is_dir() or not app_dir.name.startswith(prefix):
        continue
    app_yml = app_dir / "umbrel-app.yml"
    compose_yml = app_dir / "docker-compose.yml"
    if not app_yml.exists() or not compose_yml.exists():
        continue

    base_app = base_version(f"{app_dir.name}/umbrel-app.yml")
    base_compose = base_version(f"{app_dir.name}/docker-compose.yml")
    if not base_app or not base_compose:
        continue

    compose = load(compose_yml) or {}
    if images(base_compose) == images(compose):
        continue

    text = app_yml.read_text()
    match = re.search(r'^version:\s*"([^"]+)"\s*$', text, re.MULTILINE)
    if not match:
        continue
    version = match.group(1)
    if str(base_app.get("version")) != version:
        continue

    new_version = next_version(version)
    updated = text[: match.start(1)] + new_version + text[match.end(1) :]
    app_yml.write_text(updated)
    bumped.append(f"{app_dir.name}: {version} -> {new_version}")

if bumped:
    print("Bumped packaging versions:")
    for line in bumped:
        print(f"  - {line}")
else:
    print("No packaging version bump needed.")
