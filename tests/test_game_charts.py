import copy
import hashlib
import json
import subprocess
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "charts/project-zomboid/files/start.py"
# Pin the existing world locations independently of the values and templates under test.
MOUNTS = {
    "project-zomboid": {"server": "/home/steam/zomboid", "data": "/home/steam/zomboid_data"},
    "vintage-story": {"server": "/home/vintagestory/server", "data": "/home/vintagestory/data"},
}


def template(game):
    return ["helm", "template", game, str(REPO / "charts" / game), "-n", game,
            "-f", str(REPO / "games" / game / "values.yaml")]


def render(game):
    subprocess.run(["helm", "dependency", "build", str(REPO / "charts" / game)], check=True)
    manifest = subprocess.check_output(template(game))
    documents = subprocess.check_output(["yq", "-N", "-o=json", "-I=0", ".", "-"], input=manifest)
    return [json.loads(line) for line in documents.splitlines() if line.strip()]


class GameCharts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.renders = {game: render(game) for game in MOUNTS}

    def test_schemas_require_both_volumes(self):
        for game in MOUNTS:
            values = REPO / "games" / game / "values.yaml"
            volumes = json.loads(subprocess.check_output(["yq", "-o=json", ".volumes", str(values)]))
            for missing in ("all", "server", "data"):
                with self.subTest(game=game, missing=missing):
                    changed = [] if missing == "all" else [
                        dict(v, name="other") if v["name"] == missing else v for v in volumes
                    ]
                    command = template(game) + ["--set-json", "volumes=" + json.dumps(changed)]
                    result = subprocess.run(command, capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("volumes", result.stderr)

    def assert_storage(self, game, docs):
        deployments = [d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"] == game]
        self.assertEqual(len(deployments), 1, f"Missing or duplicate Deployment for {game}")
        self.assertEqual(deployments[0]["metadata"].get("namespace", game), game)
        pod = deployments[0]["spec"]["template"]["spec"]
        servers = [c for c in pod["containers"] if c["name"] == "server"]
        self.assertEqual(len(servers), 1, f"Expected one server container for {game}")
        for name, path in MOUNTS[game].items():
            claim = f"{game}-{name}"
            mounts = [m for m in servers[0].get("volumeMounts", []) if m["mountPath"] == path]
            self.assertEqual(len(mounts), 1, f"{claim} must be mounted at {path}")
            mount = mounts[0]
            self.assertFalse(mount.get("readOnly") or mount.get("subPath") or mount.get("subPathExpr"),
                             f"{path} needs the writable root of {claim}")
            volumes = [v for v in pod.get("volumes", []) if v["name"] == mount["name"]]
            self.assertEqual(len(volumes), 1, f"Missing or duplicate volume for {path}")
            source = volumes[0].get("persistentVolumeClaim", {})
            self.assertEqual(source.get("claimName"), claim, f"{path} must use the existing claim")
            self.assertFalse(source.get("readOnly"), f"{claim} must be writable")
            pvcs = [d["metadata"] for d in docs if d["kind"] == "PersistentVolumeClaim"
                    and d["metadata"]["name"] == claim and d["metadata"].get("namespace", game) == game]
            self.assertEqual(len(pvcs), 1, f"Expected one PVC for {game}/{claim}")
            self.assertEqual(pvcs[0].get("annotations", {}).get("helm.sh/resource-policy"), "keep", claim)

    def test_each_game_mounts_its_original_claims(self):
        for game, docs in self.renders.items():
            with self.subTest(game=game):
                self.assert_storage(game, docs)

    def test_rejects_disconnected_worlds(self):
        for game, render_docs in self.renders.items():
            for change in ("missing", "renamed", "wrong claim", "emptyDir", "moved"):
                with self.subTest(game=game, change=change):
                    docs = copy.deepcopy(render_docs)
                    pod = next(d["spec"]["template"]["spec"] for d in docs if d["kind"] == "Deployment")
                    server = next(c for c in pod["containers"] if c["name"] == "server")
                    mount = next(m for m in server["volumeMounts"] if m["mountPath"] == MOUNTS[game]["data"])
                    volume = next(v for v in pod["volumes"] if v["name"] == mount["name"])
                    pvc = next(d for d in docs if d["kind"] == "PersistentVolumeClaim"
                               and d["metadata"]["name"] == f"{game}-data")
                    if change == "missing":
                        docs.remove(pvc)
                    elif change == "renamed":
                        pvc["metadata"]["name"] = volume["persistentVolumeClaim"]["claimName"] = "new-world"
                    elif change == "wrong claim":
                        volume["persistentVolumeClaim"]["claimName"] = f"{game}-server"
                    elif change == "emptyDir":
                        del volume["persistentVolumeClaim"]
                        volume["emptyDir"] = {}
                    else:
                        mount["mountPath"] += "-other"
                    with self.assertRaises(AssertionError):
                        self.assert_storage(game, docs)

    def test_only_zomboid_runs_the_mounted_script(self):
        docs = self.renders["project-zomboid"]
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
        for doc in self.renders["vintage-story"]:
            self.assertNotIn("/opt/zomboid-workshop", json.dumps(doc))
            self.assertFalse(doc["kind"] == "ConfigMap" and "start.py" in doc.get("data", {}))
