import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("installer", ROOT / "charts/vintage-story/files/prepare-mods.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class VintageStory(unittest.TestCase):
    def test_installer_accepts_every_pin_and_links_distinct_zip_names(self):
        values = ROOT / "games/vintage-story/values.yaml"
        pins = json.loads(subprocess.check_output(["yq", "-o=json", ".mods // []", str(values)]))
        with tempfile.TemporaryDirectory() as folder:
            mods = Path(folder, "Mods")
            cache = Path(folder, installer.CACHE)
            mods.mkdir()
            cache.mkdir()

            def cached(pin, cache):
                archive = cache / (pin["sha256"] + ".zip")
                archive.touch()
                return archive

            with patch.object(installer, "cache_mod", cached):
                installer.install_mods(mods, cache, pins)
            self.assertEqual(len(list(mods.iterdir())), len(pins))
            for pin in pins:
                self.assertTrue((mods / pin["filename"]).samefile(cache / (pin["sha256"] + ".zip")))

    def test_corrupt_download_keeps_the_previous_pack(self):
        with tempfile.TemporaryDirectory() as folder:
            mods = Path(folder, "Mods")
            cache = Path(folder, installer.CACHE)
            mods.mkdir()
            cache.mkdir()
            previous = cache / ("a" * 64 + ".zip")
            previous.write_bytes(b"previous")
            (mods / "old.zip").symlink_to(Path("..", installer.CACHE, previous.name))
            pin = {"id": "new", "version": "1", "url": "https://example.org/new.zip", "sha256": "b" * 64}
            with (
                patch("urllib.request.urlopen", return_value=io.BytesIO(b"corrupt")),
                self.assertRaisesRegex(ValueError, "SHA-256 mismatch"),
            ):
                installer.install_mods(mods, cache, [pin])
            self.assertEqual((mods / "old.zip").read_bytes(), b"previous")
            self.assertEqual(list(cache.iterdir()), [previous])
            self.assertFalse((mods / "new.zip").is_symlink())
