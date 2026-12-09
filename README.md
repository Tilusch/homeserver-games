# homeserver-games

Game servers for the k3s homeserver. Every folder in `games/` becomes its own Argo CD Application, through the `games` ApplicationSet in [homeserver-argocd](https://github.com/Tilusch/homeserver-argocd), and lands in its own namespace. Each game has its own chart in `charts/`. The shared Deployment, PVCs and Service come from the `game-server` library chart, so a game's chart only holds what is specific to it.

```
charts/
  game-server/             # library chart: Deployment + PVCs + LoadBalancer Service, used by every game
  project-zomboid/         # Workshop startup script (files/) and its ConfigMap
  vintage-story/           # mod installer, start script and mod configs (files/), turned into one ConfigMap
games/
  project-zomboid/values.yaml   # image, settings, mods, ports, volumes, resources
  vintage-story/values.yaml
renovate.json              # Renovate: image + GitHub Actions updates (images never automerge)
.github/workflows/helm-template.yaml   # CI: renders every game on every PR
```

| Game | Namespace | Connect to | Ports (open in the firewall) | RAM |
|---|---|---|---|---|
| Project Zomboid (Build 42) | `project-zomboid` | `tilheini.ch:16261` | 16261/udp, 16262/udp | 16 GiB (limit 18) |
| Vintage Story 1.22 | `vintage-story` | `tilheini.ch:42421` | 42421/tcp, 42421/udp | 8 GiB (limit 10) |

Any `*.tilheini.ch` name works too, for example `zomboid.tilheini.ch`, because the wildcard record points at the server.

## How it works

- **Ports:** each game gets a `LoadBalancer` Service. k3s binds its ports directly on the server's public IP, the same way Traefik gets 80 and 443. Game traffic doesn't go through Traefik.
- **Storage:** each game has two volumes (k3s `local-path`). `server` holds the game files, which can always be downloaded again. `data` holds config, saves, mods and backups. Argo CD never deletes these volumes, even if you remove a game.
- **Passwords:** they live in a Secret per game, created by hand, never in Git. A pod doesn't start until its Secret exists, so a server can never come up with a default admin password.
- **Updates:** both servers download their game version on start. Zomboid always installs the latest stable build, so a restart is an update. Vintage Story installs `GAME_VERSION` from `values.yaml`.

## Setup

### 1. Firewall

Open the ports from the table above in the OVH Network Firewall (if enabled) and in `ufw` on the server, if you use it.

### 2. Secrets

Project Zomboid:
```bash
kubectl create namespace project-zomboid
```
```bash
kubectl -n project-zomboid create secret generic project-zomboid-secrets \
  --from-literal=ADMIN_PASSWORD="$(openssl rand -hex 16)" \
  --from-literal=SERVER_PASSWORD='<join password for your friends>' \
  --from-literal=RCON_PASSWORD="$(openssl rand -hex 16)"
```

Vintage Story:
```bash
kubectl create namespace vintage-story
```
```bash
kubectl -n vintage-story create secret generic vintage-story-secrets \
  --from-literal=password='<join password for your friends>'
```

Vintage Story also uses the private server template in the `vintage-story-profile` Secret.
Create it before syncing the Vintage Story Application. If you already installed the private world profile, its existing `serverconfig.json` key works as-is.

```bash
kubectl -n vintage-story create secret generic vintage-story-profile \
  --from-file=serverconfig.json=/path/to/serverconfig.template.json \
  --dry-run=client -o yaml | kubectl -n vintage-story apply --server-side -f -
```

To read a password later, for example the Zomboid admin password:
```bash
kubectl -n project-zomboid get secret project-zomboid-secrets -o jsonpath='{.data.ADMIN_PASSWORD}' | base64 -d; echo
```

If you change a password in a Secret, restart the server so it picks it up:
```bash
kubectl -n project-zomboid rollout restart deploy/project-zomboid
```

### 3. Push

Once this repo and `apps/games.yaml` in homeserver-argocd are pushed, Argo CD creates one app per game. On first start Zomboid downloads and prepares the Workshop mods, installs the server, then generates the world.

```bash
kubectl -n project-zomboid logs -f deploy/project-zomboid
```

## Project Zomboid

- **Settings in Git** (`env` in `values.yaml`, applied on every start): name, public listing, max players, memory, map, PvP, pause when empty, autosave and backups, VAC, mods.
- **Everything else** (sandbox settings like zombie population and loot, and mod options) lives in the `data` volume. Edit it inside the pod, then restart:
  ```bash
  kubectl -n project-zomboid exec -it deploy/project-zomboid -- vim "/home/steam/zomboid_data/Server/Jonas_SandboxVars.lua"
  ```
  The `.ini` is at `/home/steam/zomboid_data/Server/Jonas.ini`. Settings that `env` controls get overwritten on every start, so change those in Git.
- **`SERVER_NAME` (`Jonas`)** is also the name of the config and save files. Never change it after the first start, or the server starts a new world with default settings.
- **Mods:**
  - `MOD_IDS` lists Steam Workshop IDs; `MOD_NAMES` lists the Mod IDs to activate, in Build 42 format with a leading backslash (`'\damnlib'`). One workshop item can contain several mods, so the two lists don't have to match in length or order.
  - Quote every entry. The chart joins each list with `;`.
  - Removing a mod from a running world can break saves. Back up `data` first.
- **Admin:** log in in-game with username `admin` and the `ADMIN_PASSWORD` from the Secret.
- **Shutdown:** the server saves and quits through RCON inside the pod. RCON isn't exposed to the internet.

### Linux Workshop filenames

Some Build 42 mods request lowercase paths for mixed-case files. For example, a mod can request `handgunauto.xml` but ship `HandgunAuto.xml`. Before every start, the Project Zomboid chart creates relative lowercase symlinks alongside the original files and directories.

On every container start, SteamCMD downloads the configured `MOD_IDS` into `/home/steam/zomboid/steamapps/workshop` on the server PVC. The startup script checks Steam's confirmation and installed manifest for each ID, repairs new or changed items, then starts the image's normal entrypoint. Each successful repair gets its own checkpoint in `.pz-casefix-v1/` under the Workshop directory. A missing item or failed repair stops startup and the container retries. The pod logs identify the affected ID.

An existing world's `DoLuaChecksum` setting lives in `Server/Jonas.ini` on the data PVC. If you deliberately used `DoLuaChecksum=false`, keep that setting when migrating the INI. It disables client Lua consistency checks. For background on the filename issue, see the [Build 42 Linux report](https://theindiestone.com/forums/topic/89577-4213-regression-in-build-4213-linux-filename-case-sensitivity-issue-works-in-4178/).

## Vintage Story

- **Server settings:** `REGENERATE_CONFIG: "true"` rebuilds the private world template with the Helm environment overrides on every container start. The server identity comes from the data PVC and the join password comes from `vintage-story-secrets`. Restart the Deployment after updating the template Secret.
- **World creation settings** (`worldName`, `playStyle`, map size, `seed`) only matter when the world is first created. Don't change them afterwards.
- **Admin:** put `/op YourPlayerName` into `startupCommands`. Or run it once by hand:
  ```bash
  kubectl -n vintage-story exec -it deploy/vintage-story -- bash -c "supervisorctl fg vintagestory"
  ```
  Then type `/op YourPlayerName` and detach with Ctrl+C. Output goes to `kubectl logs`.
- **Updating:** bump `GAME_VERSION` and check the `mods` list for compatible releases.
- **Backups:** daily at 04:00 UTC into `/home/vintagestory/data/Backups`, kept 7 days.

### Mods and terrain configuration

On pod creation, the `prepare-mods` init container stages the pack before the game can generate spawn. The `mods` list in `games/vintage-story/values.yaml` pins the exact release of each mod: `id`, `version`, download `url` and the archive's `sha256`. It contains the 81 downloadable mods from the previous server and Terra Prety 7.11.2-pre.1. Vintage Story supplies `game`, `creative` and `survival`.

To add or update a mod, copy its download link from mods.vintagestory.at into `url` and set `sha256` to the archive's checksum (`sha256sum file.zip`). The link name in `Mods/` is the URL's `dl=` parameter, or its last path segment, and must end in `.zip`. Helm refuses an entry without `id`, `version`, `url` or a valid `sha256`, so Argo CD shows the error before the pod restarts.

A fresh 448-block-high world with the full pack peaked at 7.6 GiB resident memory in a local startup test. The server requests 8 GiB and has a 10 GiB limit to leave room during generation. Account for the 8 GiB request when scheduling both game servers on the same node.

The first start needs outbound HTTPS to `moddbcdn.vintagestory.at`. Verified archives live on the data PVC in `.vintage-story-mod-cache/`, with relative links in `Mods/`. Later starts verify the cached files. An interrupted download can be retried, and a checksum mismatch stops startup. An existing manual ZIP with matching bytes is reused, including one with a different filename. If a different manual version conflicts, the init log identifies the file to move outside `Mods/`. Removing or updating a mod in the list prunes its old managed link. Manually installed mods stay on the PVC.

Edit Terra Prety and Watersheds JSON under `charts/vintage-story/files/ModConfig/`. Every file under `charts/vintage-story/files/` goes into the `vintage-story-config` ConfigMap, together with `mods.json` built from the `mods` list, and is mounted at `/opt/vintage-story` with the same relative path. ConfigMap keys can't contain `/`, so nested files use `__` in their key. The init container copies `ModConfig/` into the writable `data/ModConfig/` directory, preserving the nested `Watersheds/Braided`, `Meandering` and `Straight` paths. The ConfigMap checksum triggers a rollout when the mods, configs or scripts change.

```bash
kubectl -n vintage-story logs deploy/vintage-story -c prepare-mods
kubectl -n vintage-story logs -f deploy/vintage-story -c server
```


## Adding a game

1. Create the chart `charts/<name>/`. For a plain server, copy `Chart.yaml` and `.helmignore` from another game, change `name` and `description`, then add three one-line templates:
   - `templates/deployment.yaml`: `{{ include "game-server.deployment" (dict "root" .) }}`
   - `templates/service.yaml`: `{{ include "game-server.service" . }}`
   - `templates/pvc.yaml`: `{{ include "game-server.pvcs" . }}`

   Scripts or configs go in `files/` with a ConfigMap template. Pass extra mounts, init containers or a command as `pod` to `game-server.deployment`, as the existing games do. `charts/game-server/templates/_deployment.tpl` lists the options.
2. Create `games/<name>/values.yaml`, using the existing games as templates: image, `env`, `ports`, `volumes`, `resources`, `existingSecret`.
3. Create its Secret, in namespace `<name>`, if it needs one.
4. Open its ports in the firewall.
5. Push. The ApplicationSet picks up the new folder as app `<name>` in namespace `<name>`, rendered from `charts/<name>`.

Use port numbers that aren't already used on the node. Each port can only be bound once on the public IP.

## Check

```bash
kubectl -n argocd get applications
```
```bash
kubectl -n project-zomboid get pods,svc,pvc
```
```bash
kubectl -n vintage-story get pods,svc,pvc
```

Each Service's `EXTERNAL-IP` should be the server IP, `167.114.208.190`.

## Troubleshooting

- **Pod stuck in `CreateContainerConfigError`:** the game's Secret is missing. See setup step 2.
- **Service `EXTERNAL-IP` stays `<pending>`:** another Service already uses that port on the node. Check with `kubectl get svc -A`.
- **Friends can't connect, but the pod is running:** the firewall ports aren't open. UDP for Zomboid; both TCP and UDP for Vintage Story.
- **Zomboid pod restarts with `OOMKilled`:** raise `MAX_MEMORY` together with the memory request and limit. The limit must stay about 2 GiB above the heap.
- **Zomboid: "workshop item version mismatch" for players:** a mod updated on Steam. Restart the server so it downloads the new version.
- **Logs:**
  ```bash
  kubectl -n project-zomboid logs deploy/project-zomboid
  ```
  ```bash
  kubectl -n vintage-story logs deploy/vintage-story
  ```

## Local preview

```bash
helm dependency build charts/project-zomboid
```
```bash
helm template project-zomboid charts/project-zomboid -n project-zomboid -f games/project-zomboid/values.yaml
```

`helm dependency build` copies the `game-server` library into `charts/<game>/charts/`, which Git ignores. Argo CD runs it by itself.
