import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "charts/project-zomboid/files/start.py"
spec = importlib.util.spec_from_file_location("workshop", SCRIPT)
workshop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workshop)

# Emulate the SteamCMD process boundary, including a per-item failure with exit status zero.
FAKE_STEAM = '''#!/bin/sh
set -eu
test "$1" = +force_install_dir
test "$3" = +runscript
grep -qx 'login anonymous' "$4"
grep -qx quit "$4"
root="$2/steamapps/workshop"
if test -f "$2/use-default-cache"; then root="$(dirname "$0")/steamapps/workshop"; fi
mkdir -p "$root"
cp "$2/available.acf" "$root/appworkshop_108600.acf"
for id in $(awk '$1 == "workshop_download_item" && $2 == "108600" {print $3}' "$4"); do
    if test -f "$2/fail-$id"; then
        echo "ERROR! Download item $id failed (No Connection)."
        continue
    fi
    item="$root/content/108600/$id"
    if ! test -f "$2/missing-$id"; then
        mkdir -p "$item/Mods/Test Mod/Media"
        touch "$item/Mods/Test Mod/Media/HandgunAuto.xml"
    fi
    echo "Success. Downloaded item $id to \\"$item\\" (1234 bytes)"
done
'''


class WorkshopStartup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.install = Path(tmp.name) / "server files"
        self.install.mkdir()
        self.steam = Path(tmp.name) / "steamcmd.sh"
        self.steam.write_text(FAKE_STEAM)
        self.steam.chmod(0o755)
        self.root = self.install / "steamapps/workshop"
        self.content = self.root / "content/108600"
        self.state = self.root / ".pz-casefix-v1"
        self.manifest({"11": "1001", "22": "2001"})

    def manifest(self, versions):
        entries = "\n".join(f'"{item}" {{ "manifest" "{version}" "timeupdated" "17" }}'
                            for item, version in versions.items())
        (self.install / "available.acf").write_text(
            f'"AppWorkshop" {{ "WorkshopItemsInstalled" {{ {entries} }} '
            '"WorkshopItemDetails" { "11" { "manifest" "9999" } "22" { "manifest" "9999" } } }'
        )

    def start(self):
        env = {"ZOMBOID_PATH": str(self.install), "STEAMCMD_PATH": str(self.steam.parent),
               "MOD_IDS": "11;22;11"}
        with patch.dict(os.environ, env), patch.object(workshop.sys, "argv", ["start.py"]), \
                patch.object(workshop.os, "execv") as handoff:
            workshop.main()
            handoff.assert_called_once_with("/home/steam/entrypoint.sh", ["/home/steam/entrypoint.sh"])

    def test_cold_start_then_only_rescan_changed_installed_revision(self):
        self.start()
        folder = self.content / "11/Mods/Test Mod/Media"
        self.assertEqual((folder / "handgunauto.xml").readlink(), Path("HandgunAuto.xml"))
        self.assertTrue((self.content / "11/mods/test mod/media/handgunauto.xml").is_file())
        with patch.object(workshop, "fix_case", wraps=workshop.fix_case) as scan:
            self.start()
            scan.assert_not_called()
            self.manifest({"11": "1002", "22": "2001"})
            (folder / "NewFile.xml").touch()
            self.start()
            scan.assert_called_once_with(self.content / "11")
        self.assertEqual((folder / "newfile.xml").readlink(), Path("NewFile.xml"))

    def test_missing_directory_does_not_checkpoint_and_retries_only_that_item(self):
        (self.install / "missing-22").touch()
        with self.assertRaisesRegex(ValueError, "Missing or invalid Workshop content for 22"):
            self.start()
        self.assertTrue((self.state / "11").exists())
        self.assertFalse((self.state / "22").exists())
        (self.install / "missing-22").unlink()
        with patch.object(workshop, "fix_case", wraps=workshop.fix_case) as scan:
            self.start()
            scan.assert_called_once_with(self.content / "22")

    def test_steam_error_with_cached_content_stops_before_handoff(self):
        self.start()
        stamp = (self.state / "22").read_bytes()
        (self.install / "fail-22").touch()
        self.manifest({"11": "1001", "22": "2002"})
        with self.assertRaisesRegex(RuntimeError, "did not confirm Workshop items: 22"):
            self.start()
        self.assertEqual((self.state / "22").read_bytes(), stamp)

    def test_remote_details_cannot_stand_in_for_installed_manifest(self):
        self.manifest({"11": "1001"})
        with self.assertRaisesRegex(ValueError, "No installed Steam manifest for Workshop item 22"):
            self.start()
        self.assertFalse((self.state / "22").exists())

    def test_steamcmd_default_cache_uses_the_server_pvc(self):
        (self.install / "use-default-cache").touch()
        self.start()
        self.assertTrue((self.content / "22/mods/test mod/media/handgunauto.xml").is_file())

    def test_existing_paths_and_external_symlinks_are_preserved(self):
        directory = self.install / "item"
        directory.mkdir()
        (directory / "File").write_text("original")
        (directory / "file").write_text("author supplied")
        (directory / "Other").touch()
        (directory / "other").symlink_to("File")
        outside = self.install / "outside"
        outside.mkdir()
        (outside / "KeepMe").touch()
        (directory / "Linked").symlink_to(outside)
        self.assertEqual(workshop.fix_case(directory), 0)
        self.assertEqual((directory / "file").read_text(), "author supplied")
        self.assertEqual((directory / "other").readlink(), Path("File"))
        self.assertFalse((outside / "keepme").exists())

    def test_mod_free_start_hands_off_without_contacting_steam(self):
        with patch.dict(os.environ, {"MOD_IDS": ""}, clear=True), \
                patch.object(workshop, "download_items") as download, \
                patch.object(workshop.os, "execv") as handoff:
            workshop.main()
            download.assert_not_called()
            handoff.assert_called_once()


@unittest.skipUnless(shutil.which("helm"), "Helm is required for the chart wiring test")
class WorkshopChart(unittest.TestCase):
    def render(self, game):
        chart = REPO / "charts" / game
        subprocess.run(["helm", "dependency", "build", str(chart)], check=True, capture_output=True)
        manifest = subprocess.check_output(
            ["helm", "template", game, str(chart), "-f", str(REPO / "games" / game / "values.yaml")]
        )
        documents = subprocess.check_output(["yq", "-N", "-o=json", "-I=0", ".", "-"], input=manifest)
        return [json.loads(line) for line in documents.splitlines() if line.strip()]

    def test_only_zomboid_runs_the_mounted_script(self):
        docs = self.render("project-zomboid")
        template = next(doc["spec"]["template"] for doc in docs if doc["kind"] == "Deployment")
        pod = template["spec"]
        server = pod["containers"][0]
        interpreter, script = server["command"]
        self.assertEqual(interpreter, "python3")
        mount = next(vol for vol in server["volumeMounts"] if vol["mountPath"] == str(Path(script).parent))
        self.assertTrue(mount["readOnly"])
        volume = next(vol for vol in pod["volumes"] if vol["name"] == mount["name"])
        config = next(doc for doc in docs if doc["metadata"]["name"] == volume["configMap"]["name"]
                      and doc["kind"] == "ConfigMap")
        self.assertEqual(config["data"][Path(script).name], SCRIPT.read_text())
        checksum = template["metadata"]["annotations"]["checksum/zomboid-workshop"]
        self.assertEqual(checksum, hashlib.sha256(SCRIPT.read_bytes()).hexdigest())
        for doc in self.render("vintage-story"):
            self.assertNotIn("/opt/zomboid-workshop", json.dumps(doc))
            self.assertFalse(doc["kind"] == "ConfigMap" and "start.py" in doc.get("data", {}))
