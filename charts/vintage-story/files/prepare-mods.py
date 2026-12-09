"""Install the Vintage Story mods from the chart values and copy the mod configs into the data volume."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile


CACHE = ".vintage-story-mod-cache"
HASH = re.compile(r"[0-9a-f]{64}")


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def archive_name(url):
    """The download's filename: the dl= parameter of moddbcdn links, otherwise the last path segment."""
    parts = urllib.parse.urlsplit(url)
    names = urllib.parse.parse_qs(parts.query).get("dl") or [urllib.parse.unquote(parts.path).rsplit("/", 1)[-1]]
    return names[0]


def managed_link(path):
    if not path.is_symlink():
        return False
    target = path.readlink()
    return target.parent == Path("..", CACHE) and target.suffix == ".zip" and bool(HASH.fullmatch(target.stem))


def mod_id(path):
    # The game also accepts comments and trailing commas in modinfo.json.
    # Only the root mod ID is needed to detect conflicting hand-installed mods.
    try:
        if path.is_dir():
            text = (path / "modinfo.json").read_text(encoding="utf-8-sig")
        else:
            with zipfile.ZipFile(path) as archive:
                name = next(n for n in archive.namelist() if n.lower() == "modinfo.json")
                text = archive.read(name).decode("utf-8-sig")
        match = re.search(r'"modid"\s*:\s*"([a-z0-9_]+)"', text, re.IGNORECASE)
        return match[1].lower() if match else None
    except (FileNotFoundError, StopIteration, UnicodeError, zipfile.BadZipFile):
        return None


def manual_mods(mods, pins):
    """Reuse byte-identical manual ZIPs, including ones with custom filenames."""
    by_hash = {p["sha256"]: p for p in pins}
    by_name = {p["filename"]: p for p in pins}
    ids = {p["id"] for p in pins}
    found = {}
    for path in mods.iterdir():
        if managed_link(path):
            continue
        pin = None
        if path.is_file() and path.suffix.lower() == ".zip":
            pin = by_hash.get(file_hash(path))
        if pin:
            if pin["id"] in found:
                raise ValueError(f"Duplicate manual copies: {found[pin['id']]} and {path}")
            if path.name in by_name and by_name[path.name] != pin:
                raise ValueError(f"{path} has another listed mod's filename")
            found[pin["id"]] = path
        elif path.name in by_name or ((path.is_dir() or path.suffix.lower() == ".zip") and mod_id(path) in ids):
            raise ValueError(f"Manual mod conflicts with the mods list: {path}. Move it outside Mods and retry.")
    return found


def cache_mod(pin, cache):
    dest = cache / (pin["sha256"] + ".zip")
    if dest.is_file() and file_hash(dest) == pin["sha256"]:
        return dest

    print(f"Downloading {pin['id']} {pin['version']}", flush=True)
    partial = dest.with_suffix(".part")
    request = urllib.request.Request(pin["url"], headers={"User-Agent": "VintageStory-Kubernetes-Mod-Installer/1"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as f:
            shutil.copyfileobj(response, f, length=1024 * 1024)
        if file_hash(partial) != pin["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {pin['id']} {pin['version']}")
        partial.replace(dest)
    finally:
        partial.unlink(missing_ok=True)
    return dest


def install_mods(mods, cache, pins):
    for pin in pins:
        name = pin["filename"] = archive_name(pin["url"])
        if Path(name).name != name or not name.lower().endswith(".zip") or not HASH.fullmatch(pin["sha256"]):
            raise ValueError(f"Invalid mod entry for {pin['id']}: needs a .zip download name and a SHA-256")
    names = [p["filename"] for p in pins]
    if len(set(names)) != len(pins) or len({p["id"] for p in pins}) != len(pins):
        raise ValueError("Duplicate download name or mod ID in the mods list")

    existing = manual_mods(mods, pins)
    # Validate all downloads before changing the active pack. Completed ZIPs
    # stay on the PVC even if a later download fails and Kubernetes retries.
    active = {p["filename"]: cache_mod(p, cache) for p in pins if p["id"] not in existing}
    for name, archive in active.items():
        dest = mods / name
        target = Path("..", CACHE, archive.name)
        if dest.is_symlink() and dest.readlink() == target:
            continue
        temp_link = cache / ".next-link"
        temp_link.unlink(missing_ok=True)
        temp_link.symlink_to(target)
        temp_link.replace(dest)

    # A relative link into our cache marks a file we own. Never prune a manual ZIP.
    for path in mods.iterdir():
        if managed_link(path) and path.name not in active:
            path.unlink()
    keep = set(active.values())
    for path in cache.glob("*.zip"):
        if HASH.fullmatch(path.stem) and path not in keep:
            path.unlink()
    print(f"Prepared {len(pins)} pinned mods ({len(existing)} already installed manually).", flush=True)


def install_configs(source, destination):
    for path in sorted(source.rglob("*.json")):
        dest = destination / path.relative_to(source)
        if dest.is_file() and dest.read_bytes() == path.read_bytes():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
            temp = Path(f.name)
        try:
            shutil.copyfile(path, temp)
            temp.replace(dest)
        finally:
            temp.unlink(missing_ok=True)


def prepare(source, data):
    pins = json.loads((source / "mods.json").read_text())
    mods = data / "Mods"
    cache = data / CACHE
    mods.mkdir(parents=True, exist_ok=True)
    cache.mkdir(exist_ok=True)
    with (cache / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        install_mods(mods, cache, pins)
        install_configs(source / "ModConfig", data / "ModConfig")


if __name__ == "__main__":
    try:
        prepare(Path(__file__).absolute().parent, Path(os.environ["VINTAGE_STORY_PATH"]) / "data")
    except (OSError, ValueError) as exc:
        sys.exit(f"Vintage Story mod setup failed: {exc}")
