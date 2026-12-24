#!/usr/bin/env python3
"""Structural validation for mrfyda's Umbrel community app store."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
errors: list[str] = []


def fail(msg: str) -> None:
    errors.append(msg)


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


def parse_image(image: str) -> tuple[str, str]:
    ref, _, digest = image.partition("@")
    if ":" not in ref.rsplit("/", 1)[-1]:
        return ref, ""
    repo, tag = ref.rsplit(":", 1)
    return repo, tag


store = load(ROOT / "umbrel-app-store.yml")
store_id = store["id"]
prefix = f"{store_id}-"

app_dirs = sorted(
    p for p in ROOT.iterdir() if p.is_dir() and p.name.startswith(prefix)
)
if not app_dirs:
    fail(f"no app folders found with prefix '{prefix}'")

renovate = json.loads((ROOT / "renovate.json").read_text())
renovate_topics = {
    pkg
    for rule in renovate.get("packageRules", [])
    if "commitMessageTopic" in rule
    for pkg in rule.get("matchPackageNames", [])
}

for d in app_dirs:
    name = d.name
    app_yml = d / "umbrel-app.yml"
    compose_yml = d / "docker-compose.yml"

    if not app_yml.exists():
        fail(f"{name}: missing umbrel-app.yml")
        continue
    if not compose_yml.exists():
        fail(f"{name}: missing docker-compose.yml")
        continue

    app_text = app_yml.read_text()
    app = load(app_yml) or {}

    if app.get("id") != name:
        fail(f"{name}: umbrel-app.yml id '{app.get('id')}' must equal folder name")
    if not str(app.get("id", "")).startswith(prefix):
        fail(f"{name}: id must start with '{prefix}'")

    annotation = re.search(
        r"# renovate: datasource=docker depName=(\S+)\s*\nversion:\s*\"([^\"]+)\"",
        app_text,
    )
    if not annotation:
        fail(
            f"{name}: missing '# renovate: datasource=docker depName=<image>' "
            "directly above version:"
        )

    icon = str(app.get("icon", ""))
    icon_match = re.match(
        r"https://raw\.githubusercontent\.com/mrfyda/umbrel-app-store/main/(.+)$",
        icon,
    )
    if not icon_match:
        fail(f"{name}: icon must be a raw GitHub URL from this store")
    else:
        icon_rel = icon_match.group(1)
        if not icon_rel.startswith(f"{name}/"):
            fail(f"{name}: icon path '{icon_rel}' is outside the app folder")
        if not (ROOT / icon_rel).is_file():
            fail(f"{name}: icon file missing: {icon_rel}")
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", icon_rel],
            cwd=ROOT,
            capture_output=True,
        )
        if tracked.returncode != 0:
            fail(f"{name}: icon is not tracked: {icon_rel}")

    compose = load(compose_yml) or {}
    services = compose.get("services", {})

    version = str(app.get("version", ""))
    if not re.fullmatch(r"\d+(?:\.\d+)*[a-z]?", version):
        fail(f"{name}: unexpected version '{version}'")

    for svc, spec in services.items():
        image = str((spec or {}).get("image") or "")
        if svc == "app_proxy" or not image:
            continue
        repo, tag = parse_image(image)
        if not re.search(r"@sha256:[a-f0-9]{64}$", image):
            fail(f"{name}: service '{svc}' image is not digest-pinned: {image}")
        if not tag:
            fail(f"{name}: service '{svc}' image has no tag: {image}")
        if repo not in renovate_topics:
            fail(
                f"{name}: renovate.json has no commitMessageTopic packageRule for {repo}"
            )

    if annotation:
        dep_name, app_version = annotation.group(1), annotation.group(2)
        if dep_name not in renovate_topics:
            fail(
                f"{name}: renovate.json has no commitMessageTopic packageRule for {dep_name}"
            )
        matching = [
            parse_image(str((spec or {}).get("image") or ""))
            for svc, spec in services.items()
            if svc != "app_proxy"
            and parse_image(str((spec or {}).get("image") or ""))[0] == dep_name
        ]
        if len(matching) != 1:
            fail(
                f"{name}: expected exactly one service image for annotated {dep_name}, "
                f"found {len(matching)}"
            )
        else:
            tag = matching[0][1]
            tag_version = re.search(r"\d+(?:\.\d+)+", tag)
            base = re.sub(r"[a-z]$", "", app_version.split('"')[0])
            if not tag_version or tag_version.group(0) != base:
                fail(
                    f"{name}: image tag '{tag}' does not match version '{app_version}'"
                )

    base_app = base_version(f"{name}/umbrel-app.yml")
    base_compose = base_version(f"{name}/docker-compose.yml")
    if (
        base_app
        and base_compose
        and images(base_compose) != images(compose)
        and str(base_app.get("version")) == str(app.get("version"))
    ):
        fail(
            f"{name}: an image changed but version is still {app.get('version')}: "
            "bump it with a packaging suffix so existing installs get the update"
        )

if errors:
    print(f"❌ {len(errors)} validation error(s):")
    for e in errors:
        print(f"  - {e}")
    sys.exit(1)

print(f"✅ {len(app_dirs)} apps valid (store id '{store_id}').")
