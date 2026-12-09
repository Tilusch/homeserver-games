"""Prepare Linux Workshop paths before handing PID 1 to the Zomboid image."""

import fcntl
import os
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path


ENTRYPOINT = "/home/steam/entrypoint.sh"


def installed_items(manifest):
    """Read Steam's quoted KeyValues tree, keeping installed and remote details separate."""
    tokens = iter(re.findall(r'"(?:\\.|[^"\\])*"|[{}]', manifest.read_text(encoding="utf-8-sig")))
    root = {}
    stack = [root]
    for key in tokens:
        if key == "}" and len(stack) > 1:
            stack.pop()
            continue
        value = next(tokens, None)
        if not key.startswith('"') or value in (None, "}"):
            raise ValueError(f"Malformed Steam manifest: {manifest}")
        if value == "{":
            section = {}
            stack[-1][key[1:-1]] = section
            stack.append(section)
        else:
            stack[-1][key[1:-1]] = value[1:-1]
    app = root.get("AppWorkshop")
    installed = app.get("WorkshopItemsInstalled") if isinstance(app, dict) else None
    if len(stack) != 1 or not isinstance(installed, dict):
        raise ValueError(f"Incomplete Steam manifest: {manifest}")
    return installed


def download_items(steamcmd, install, ids):
    # A runscript fits long mod lists in one anonymous Steam session.
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt") as script:
        script.write("@ShutdownOnFailedCommand 1\n@NoPromptForPassword 1\nlogin anonymous\n")
        for item_id in ids:
            script.write(f"workshop_download_item 108600 {item_id}\n")
        script.write("quit\n")
        script.flush()
        command = [steamcmd, "+force_install_dir", install, "+runscript", script.name]
        confirmed = set()
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace", start_new_session=True) as steam:
            try:
                for line in steam.stdout:
                    print(line, end="", flush=True)
                    match = re.search(r'Success\. Downloaded item ([0-9]+) to "([^"]+)"', line)
                    if match:
                        item_id, path = match.groups()
                        expected = install / "steamapps/workshop/content/108600" / item_id
                        if Path(path).resolve() != expected.resolve():
                            raise ValueError(f"Steam downloaded {item_id} to {path}. Expected {expected}")
                        confirmed.add(item_id)
                if steam.wait() != 0:
                    raise RuntimeError(f"SteamCMD exited with status {steam.returncode}")
            finally:
                if steam.poll() is None:
                    try:
                        os.killpg(steam.pid, signal.SIGTERM)
                        steam.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(steam.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        # SteamCMD can exit zero after an individual Workshop download fails.
        missing = [item_id for item_id in ids if item_id not in confirmed]
        if missing:
            raise RuntimeError(f"Steam did not confirm Workshop items: {', '.join(missing)}")


def fix_case(directory):
    def raise_walk_error(error):
        raise error

    created = 0
    for parent, dirs, files in os.walk(directory, topdown=False, onerror=raise_walk_error, followlinks=False):
        parent = Path(parent)
        for name in sorted(dirs + files):
            lower = name.lower()
            if lower == name or (parent / name).is_symlink():
                continue
            alias = parent / lower
            try:
                alias.symlink_to(name)
            except FileExistsError:
                if alias.is_symlink() and not alias.exists():
                    raise ValueError(f"Existing broken symlink blocks case repair: {alias}")
            else:
                created += 1
    return created


def prepare(install, steamcmd, ids):
    workshop = install / "steamapps/workshop"
    content = workshop / "content/108600"
    state = workshop / ".pz-casefix-v1"
    state.mkdir(parents=True, exist_ok=True)
    with (state / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # Also cover SteamCMD versions using their own steamapps directory for Workshop downloads.
        default_cache = steamcmd.parent / "steamapps/workshop"
        if not os.path.lexists(default_cache):
            default_cache.parent.mkdir(parents=True, exist_ok=True)
            default_cache.symlink_to(workshop.resolve(), target_is_directory=True)
        # Invalidate before downloading. A failed attempt can partially recreate a deleted item.
        for item_id in ids:
            if not (content / item_id).is_dir():
                (state / item_id).unlink(missing_ok=True)
        download_items(steamcmd, install, ids)
        items = installed_items(workshop / "appworkshop_108600.acf")
        repaired = 0
        for item_id in ids:
            item = items.get(item_id)
            if not isinstance(item, dict) or not re.fullmatch(r"[1-9][0-9]*", str(item.get("manifest", ""))):
                raise ValueError(f"No installed Steam manifest for Workshop item {item_id}")
            directory = content / item_id
            if directory.is_symlink() or not directory.is_dir() or not any(directory.iterdir()):
                raise ValueError(f"Missing or invalid Workshop content for {item_id}: {directory}")
            stamp = f"{item['manifest']} {item.get('timeupdated', '')} {directory.stat().st_ino}\n"
            checkpoint = state / item_id
            if checkpoint.is_file() and checkpoint.read_text() == stamp:
                continue
            links = fix_case(directory)
            pending = checkpoint.with_suffix(".tmp")
            pending.write_text(stamp)
            pending.replace(checkpoint)
            repaired += 1
            print(f"[workshop] Repaired {item_id} at manifest {item['manifest']} ({links} new links)", flush=True)
        print(f"[workshop] Repaired {repaired} of {len(ids)} configured items", flush=True)


def main():
    parts = (part.strip() for part in os.environ.get("MOD_IDS", "").split(";"))
    ids = list(dict.fromkeys(part for part in parts if part))
    if any(not re.fullmatch(r"[1-9][0-9]*", item_id) for item_id in ids):
        raise ValueError("MOD_IDS must contain numeric Workshop IDs separated by semicolons")
    if ids:
        install = Path(os.environ["ZOMBOID_PATH"])
        steamcmd = Path(os.environ["STEAMCMD_PATH"]) / "steamcmd.sh"
        prepare(install, steamcmd, ids)
    os.execv(ENTRYPOINT, [ENTRYPOINT, *sys.argv[1:]])


if __name__ == "__main__":
    # PID 1 needs an explicit handler during preparation. exec restores the image's signal handling.
    def terminate(signum, _frame):
        sys.exit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"[workshop] {error}")
