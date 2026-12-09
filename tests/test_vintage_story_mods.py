import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile


REPO = Path(__file__).resolve().parents[1]
FILES = REPO / "chart/files/vintage-story/mods"
spec = importlib.util.spec_from_file_location("vintage_story_mods", FILES / "prepare.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class ModSetup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "configmap"
        self.src_configs = self.source / "ModConfig"
        self.src_configs.mkdir(parents=True)
        self.data = self.root / "data"
        self.mods = self.data / "Mods"
        self.mods.mkdir(parents=True)

    def release(self, name, version):
        path = self.root / f"{name}-{version}.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("modinfo.json", json.dumps({"modid": name, "version": version}))
        return {"id": name, "version": version, "url": path.as_uri(), "filename": path.name,
                "sha256": installer.file_hash(path)}

    def prepare(self, *pins):
        (self.source / "mods.lock.json").write_text(json.dumps(pins))
        installer.prepare(self.source, self.data)

    def test_cache_restart_upgrade_and_unrelated_files(self):
        first = self.release("first", "1.0.0")
        old = self.release("second", "1.0.0")
        new = self.release("second", "2.0.0")
        manual = self.mods / "already-installed.zip"
        shutil.copyfile(self.root / first["filename"], manual)
        unrelated = self.mods / "third-party.json"
        unrelated.write_text("{}")
        for subdir in ("Braided", "Straight"):
            config = self.src_configs / "Watersheds" / subdir / "StreamDimensionsConfig.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({"section": subdir}))
        self.prepare(first, old)
        self.assertFalse((self.mods / first["filename"]).exists())
        self.assertTrue((self.mods / old["filename"]).is_symlink())
        for p in self.src_configs.rglob("*.json"):
            self.assertEqual((self.data / "ModConfig" / p.relative_to(self.src_configs)).read_bytes(), p.read_bytes())
        with patch.object(installer.urllib.request, "urlopen", side_effect=AssertionError("unexpected download")):
            self.prepare(first, old)
        self.prepare(new)
        self.assertTrue(manual.is_file())
        self.assertTrue(unrelated.is_file())
        self.assertFalse((self.mods / old["filename"]).is_symlink())
        self.assertEqual(installer.file_hash(self.mods / new["filename"]), new["sha256"])

    def test_failed_download_keeps_active_set_and_reuses_verified_files_on_retry(self):
        old = self.release("a", "1.0.0")
        new = self.release("a", "1.1.0")
        extra = self.release("b", "1.0.0")
        self.prepare(old)
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self.prepare(new, {**extra, "sha256": "0" * 64})
        self.assertTrue((self.mods / old["filename"]).is_file())
        self.assertFalse((self.mods / new["filename"]).exists())
        (self.root / new["filename"]).unlink()
        self.prepare(new, extra)
        self.assertEqual(installer.file_hash(self.mods / new["filename"]), new["sha256"])

    def test_conflicting_manual_version_is_retained(self):
        old = self.release("manuallypacked", "1.0.0")
        new = self.release("manuallypacked", "2.0.0")
        path = self.mods / "custom-name.zip"
        shutil.copyfile(self.root / old["filename"], path)
        with self.assertRaisesRegex(ValueError, "Manual mod conflicts"):
            self.prepare(new)
        self.assertEqual(installer.file_hash(path), old["sha256"])


@unittest.skipUnless(shutil.which("helm") and shutil.which("yq"), "chart test requires Helm and yq")
class ModChart(unittest.TestCase):
    def render(self, game):
        rendered = subprocess.check_output(["helm", "template", game, str(REPO / "chart"), "-f",
                                            str(REPO / "games" / game / "values.yaml")])
        docs = subprocess.check_output(["yq", "-N", "-o=json", "-I=0", ".", "-"], input=rendered)
        return [json.loads(line) for line in docs.splitlines() if line.strip()]

    def test_projected_config_preserves_paths_and_content(self):
        docs = self.render("vintage-story")
        pod_template = next(d for d in docs if d["kind"] == "Deployment")["spec"]["template"]
        pod = pod_template["spec"]
        init, = pod["initContainers"]
        self.assertEqual(init["command"], ["python3", "/opt/vintage-story-mods/prepare.py"])
        self.assertEqual({v["name"] for v in init["volumeMounts"]}, {"vintage-story-mods", "data"})
        volume = next(v for v in pod["volumes"] if v["name"] == "vintage-story-mods")["configMap"]
        data = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == volume["name"])["data"]
        projected = {i["path"]: data[i["key"]].encode() for i in volume["items"]}
        sources = {p.relative_to(FILES).as_posix(): p.read_bytes() for p in FILES.rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts}
        self.assertEqual(projected, sources)
        self.assertRegex(pod_template["metadata"]["annotations"]["checksum/vintage-story-mods"], r"^[a-f0-9]{64}$")
        pins = json.loads(projected["mods.lock.json"])
        self.assertTrue(all(p["url"].startswith("https://moddbcdn.vintagestory.at/") for p in pins))
        self.assertTrue({"game", "creative", "survival"}.isdisjoint({p["id"] for p in pins}))
        self.assertNotIn("prepare-mods", json.dumps(self.render("project-zomboid")))
