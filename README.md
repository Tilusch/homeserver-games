# homeserver-games

Game servers for the k3s homeserver. Every folder in `games/` becomes its own Argo CD Application, through the `games` ApplicationSet in [homeserver-argocd](https://github.com/Tilusch/homeserver-argocd), and lands in its own namespace. Each game has its own chart in `charts/`. The shared Deployment, PVCs and Service come from the `game-server` library chart, so a game's chart only holds what is specific to it.

```
charts/
  game-server/             # library chart: Deployment + PVCs + LoadBalancer Service, used by every game
  project-zomboid/         # Workshop startup script (files/) and its ConfigMap
  vintage-story/           # mod installer and mod configs (files/), turned into one ConfigMap
games/
  project-zomboid/values.yaml   # image, settings, mods, ports, volumes, resources
  vintage-story/values.yaml
renovate.json              # Renovate tracks images, GitHub Actions and the Vintage Story game version
.github/workflows/helm-template.yaml   # CI: lints and renders every game and checks the rules on every PR
```

| Game | Namespace | Connect to | Ports (open in the firewall) | RAM |
|---|---|---|---|---|
| Project Zomboid (Build 42) | `project-zomboid` | `tilheini.ch:16261` | 16261/udp, 16262/udp | 16 GiB (limit 18) |
| Vintage Story 1.22 | `vintage-story` | `tilheini.ch:42421` | 42421/tcp, 42421/udp | 8 GiB (limit 10) |

Any `*.tilheini.ch` name works too, for example `zomboid.tilheini.ch`, because the wildcard record points at the server.

## How it works

- **Ports:** each game gets one `LoadBalancer` Service for all of its ports. k3s (ServiceLB) binds them directly on the server's public IP, the same way Traefik gets 80 and 443. Game traffic doesn't go through Traefik. `externalTrafficPolicy: Local` keeps the players' real IPs visible to the server, for bans and logs.
- **Storage:** each game has two volumes (k3s `local-path`). `server` holds the game files, which can always be downloaded again. `data` holds config, saves, mods and backups. Each entry in `volumes` becomes one PVC named `<release>-<name>`. Argo CD never prunes or deletes these volumes, so the world data survives even if you remove a game or its Application.
- **One server per world:** the Deployment uses the `Recreate` strategy, so there are never two servers on the same world volume.
- **Passwords:** a game that needs passwords reads them from its own Secret (`existingSecret` in its values), created by hand, never in Git. Its pod doesn't start until that Secret exists, so a server can never come up with a default admin password. Project Zomboid has such a Secret. Vintage Story is public and has none.
- Renovate tracks both pinned container images through Helm values. Zomboid installs the latest stable game build through SteamCMD on startup, so it has no separate game version to bump. Vintage Story installs the pinned `GAME_VERSION`.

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

Vintage Story needs no Secret: the server is public and has no join password.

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

### Values of Project Zomboid

Each value in `games/project-zomboid/values.yaml` has a row here that says why it is set. One row can stand for everything below it, as `env` does for the plain game settings. A memory limit is the exception in these repos, so it always has a row of its own.

| `games/project-zomboid/values.yaml` | Why it is set |
|---|---|
| `image` | The Project Zomboid server (Build 42 stable) from [jsknnr/project-zomboid-server](https://github.com/jsknnr/project-zomboid-server). It installs and updates itself through SteamCMD on every start, so a restart is an update. |
| `existingSecret` | Passwords live in this Secret (keys `ADMIN_PASSWORD`, `SERVER_PASSWORD`, `RCON_PASSWORD`), never in Git, see [Secrets](#2-secrets). |
| `env` | The game settings kept in Git. The image writes them into the server `.ini` on every start. Everything else (sandbox settings, mod options) is edited in the data volume. |
| `env.SERVER_NAME` | Shown in the server browser and used as the name of the config and save files (`Server/Jonas.ini`, `Saves/Multiplayer/Jonas`). Never change it after the first start, or the server starts a brand-new world with default settings. |
| `env.PUBLIC` | Listed in the in-game server browser. Joining still needs the password. |
| `env.MAX_MEMORY` | The JVM heap. The pod gets 2 GiB extra on top, see `resources`. |
| `env.PAUSE_EMPTY` | World time stops while nobody is online. |
| `env.AUTOSAVE_INTERVAL` | In minutes. |
| `env.BACKUPS_PERIOD` | In minutes. |
| `env.ANTI_CHEAT_TYPE21` | Type 21 often kicks players on modded servers. |
| `env.RCON_PORT` | In-pod only, not exposed. It lets the server save and quit cleanly on shutdown. |
| `env.MOD_IDS` | Steam Workshop IDs, the number in the workshop URL. One workshop item can contain several mods. After a change the pod restarts and downloads the new items on start. |
| `env.MOD_NAMES` | The Mod IDs to activate, in Build 42 format with a leading backslash, for example `'\damnlib'`. |
| `ports` | The two UDP ports players connect to. They also have to be open in the firewall. |
| `volumes` | `server` holds the game files and workshop mods, which can be downloaded again. `data` holds config, saves and backups. |
| `podSecurityContext` | ? The server runs as user and group 10000, and the volumes belong to that group. |
| `resources.requests` | Reserves what the server needs at least: 2 CPUs and the 16 GiB heap. |
| `resources.limits.memory` | The JVM heap is capped at 16g by `MAX_MEMORY`. The limit sits 2 GiB above it, as a guardrail for the memory the JVM uses outside the heap. |
| `terminationGracePeriodSeconds` | Time to save the world after SIGTERM. |

A `?` marks an unknown reason. Missing explanations are reminders. A memory limit always needs a reason on its own row.

### Linux Workshop filenames

Some Build 42 mods request lowercase paths for mixed-case files. For example, a mod can request `handgunauto.xml` but ship `HandgunAuto.xml`. Before every start, the Project Zomboid chart creates relative lowercase symlinks alongside the original files and directories.

On every container start, SteamCMD downloads the configured `MOD_IDS` into `/home/steam/zomboid/steamapps/workshop` on the server PVC. The startup script checks Steam's confirmation and installed manifest for each ID, repairs new or changed items, then starts the image's normal entrypoint. Each successful repair gets its own checkpoint in `.pz-casefix-v1/` under the Workshop directory. A missing item or failed repair stops startup and the container retries. The pod logs identify the affected ID.

The `DoLuaChecksum` setting lives in `Server/Jonas.ini` on the data PVC. `DoLuaChecksum=false` disables client Lua consistency checks. For background on the filename issue, see the [Build 42 Linux report](https://theindiestone.com/forums/topic/89577-4213-regression-in-build-4213-linux-filename-case-sensitivity-issue-works-in-4178/).

## Vintage Story

- **Settings in Git:** `REGENERATE_CONFIG: "true"` rebuilds `serverconfig.json` from the `env` values on every start, so everything there is managed in Git. There is no join password: the server is public.
- **World creation settings** (`worldName`, `playStyle`, map size, `seed`) only matter when the world is first created. Don't change them afterwards.
- **Admin:** put `/op YourPlayerName` into `startupCommands` in the `env` values. For several admins, separate the commands with `\n` inside double quotes: `"/op Alice\n/op Bob"`. Or run it once by hand:
  ```bash
  kubectl -n vintage-story exec -it deploy/vintage-story -- bash -c "supervisorctl fg vintagestory"
  ```
  Then type `/op YourPlayerName` and detach with Ctrl+C. Output goes to `kubectl logs`.
- Renovate checks the [official stable feed](https://api.vintagestory.at/stable.json) for Linux server releases when `GAME_BRANCH` is `stable`. It proposes `GAME_VERSION` separately from the container image. Check mod compatibility and the world backup before merging. Neither game nor image updates automerge.
- **Backups:** daily at 04:00 UTC into `/home/vintagestory/data/Backups`, kept 7 days.

### Values of Vintage Story

| `games/vintage-story/values.yaml` | Why it is set |
|---|---|
| `image` | The Vintage Story server from [jsknnr/vintage-story-server](https://github.com/jsknnr/vintage-story-server). Image 1.4.x is for Vintage Story 1.22 and later. |
| `env` | The server settings kept in Git. The keys from `worldName` to `classExclusiveRecipes` are world creation settings, taken from the old JonasServerModded world. Settings that aren't listed matched the image's defaults. They only count when the world is first created, so don't change them afterwards. |
| `env.GAME_VERSION` | Pin the game build so a restart keeps the same version until a reviewed update is merged. |
| `env.REGENERATE_CONFIG` | Rebuilds `serverconfig.json` from these variables on every start, so Git stays the source of truth. |
| `env.advertiseServer` | Listed in the public server list. The server has no join password. |
| `env.mapSizeY` | The world height. |
| `env.startupCommands` | Admin rights. For several admins: `"/op Alice\n/op Bob"`. |
| `env.BACKUP_CRON_SCHEDULE` | A backup every day at 04:00 UTC. |
| `env.BACKUP_RETENTION_DAYS` | Backups are kept 7 days. |
| `ports` | Port 42421 on TCP and UDP. Both have to be open in the firewall. |
| `volumes` | `server` holds the game binaries, which can be downloaded again. `data` holds config, saves, mods and backups. |
| `podSecurityContext` | ? The server runs as user and group 10000, and the volumes belong to that group. |
| `resources.requests` | Reserves what the server needs at least: 1 CPU and 8 GiB. |
| `resources.limits.memory` | Vintage Story runs on .NET, which sizes its heap from the container's memory limit, by default 75% of it. Nothing else in these values caps the heap. 10 GiB leaves room during world generation. |
| `mods` | The exact mod releases that the `prepare-mods` init container installs into `Mods/` before the server starts, see [Mods and terrain configuration](#mods-and-terrain-configuration). |

### Mods and terrain configuration

On pod creation, the `prepare-mods` init container stages the pack before the game can generate spawn. The `mods` list in `games/vintage-story/values.yaml` pins the exact release of each mod: `id`, `version`, download `url` and the archive's `sha256`. It currently holds 90 mods, each at its newest release tagged for Vintage Story 1.22 except the [held-back mods](#held-back-mods). Vintage Story supplies `game`, `creative` and `survival`.

To add or update a mod, copy its download link from mods.vintagestory.at into `url` (write a space in the link as `%20`) and set `sha256` to the archive's checksum (`sha256sum file.zip`). Add the mods it lists as dependencies too. Worldgen mods such as Terra Prety, Watersheds, Rivers and BetterRuins should only change before a fresh world. The link name in `Mods/` is the URL's `dl=` parameter, or its last path segment, and must end in `.zip`. Helm refuses an entry without `id`, `version`, `url` or a valid `sha256`, so Argo CD shows the error before the pod restarts.

The server requests 8 GiB and has a 10 GiB limit to leave room during world generation. Account for the 8 GiB request when scheduling both game servers on the same node.

The first start needs outbound HTTPS to `moddbcdn.vintagestory.at`. Verified archives live on the data PVC in `.vintage-story-mod-cache/`, with relative links in `Mods/`. Later starts verify the cached files. An interrupted download can be retried, and a checksum mismatch stops startup. An existing manual ZIP with matching bytes is reused, including one with a different filename. If a different manual version conflicts, the init log identifies the file to move outside `Mods/`. Removing or updating a mod in the list prunes its old managed link. Manually installed mods stay on the PVC.

Edit Terra Prety and Watersheds JSON under `charts/vintage-story/files/ModConfig/`. Every file under `charts/vintage-story/files/` goes into the `vintage-story-config` ConfigMap, together with `mods.json` built from the `mods` list, and is mounted at `/opt/vintage-story` with the same relative path. ConfigMap keys can't contain `/`, so nested files use `__` in their key. The init container copies `ModConfig/` into the writable `data/ModConfig/` directory, preserving the nested `Watersheds/Braided`, `Meandering` and `Straight` paths. The ConfigMap checksum triggers a rollout when the mods, configs or scripts change.

```bash
kubectl -n vintage-story logs deploy/vintage-story -c prepare-mods
kubectl -n vintage-story logs -f deploy/vintage-story -c server
```

### Held-back mods

These mods have a newer 1.22 release that isn't safe for the running world yet. Check them first at the next update, then remove the row.

| Mods | Pinned | Skipped | Why |
|---|---|---|---|
| `aculinaryartillery`, `expandedfoods`, `efmealsmodule` | 2.0.0-dev.32, 2.0.0-dev.18, 1.0.0-dev.9 | 2.0.0-dev.34, 2.0.0-dev.20, 1.0.0-dev.11 | A Culinary Artillery dev.34 can crash the client on the tooltip of a crock with a seasoned meal. A fix is announced for the release after it. For the versions in between, players report handbook crashes on dried cactus fruit. Update all three together. |
| `vsvillage` | 6.2.1 | 7.0.0-pre.1 | A test preview. The author warns against using it on a world you want to keep. |

## Adding a game

1. Create the chart `charts/<name>/`. For a plain server, copy `Chart.yaml`, `values.schema.json` and `.helmignore` from `charts/project-zomboid`. Adapt the name, description and supported values, then add the three templates below.
   - `templates/deployment.yaml`: `{{ include "game-server.deployment" (dict "root" .) }}`
   - `templates/service.yaml`: `{{ include "game-server.service" . }}`
   - `templates/pvc.yaml`: `{{ include "game-server.pvcs" . }}`

   Scripts or configs go in `files/` with a ConfigMap template. Pass extra mounts, init containers or a command as `pod` to `game-server.deployment`, as the existing games do. [What the game-server library reads](#what-the-game-server-library-reads) lists the options.
2. Create `games/<name>/values.yaml`, using the existing games as templates: image, `env`, `ports`, `volumes`, `resources`, `existingSecret`.
3. Create its Secret, in namespace `<name>`, if it needs one.
4. Open its ports in the firewall.
5. Push. The ApplicationSet picks up the new folder as app `<name>` in namespace `<name>`, rendered from `charts/<name>`.

Use port numbers that aren't already used on the node. Each port can only be bound once on the public IP.

### What the game-server library reads

`game-server.deployment` renders the Deployment, with one container named `server`. Call it from a game chart with a dict. `root` is the chart's context. `pod` is optional and adds the game's own pieces: `annotations`, `initContainers`, `command`, `args`, `volumeMounts` (of the server container) and `volumes`. Extra mounts and volumes come before the PVCs.

The library reads these values from `games/<game>/values.yaml`:

| Value | Meaning |
|---|---|
| `image` | `repository`, `tag`, `pullPolicy` (default `IfNotPresent`) |
| `env` | Plain variables. Quote every value (`"16"`, `"true"`): Helm turns unquoted numbers into floats. A list is joined with `;`, so `[a, b]` becomes `"a;b"`. |
| `existingSecret` | A Secret whose keys become variables (passwords). Made by hand, never in Git. |
| `ports` | `name` (lowercase, at most 15 characters), `port`, `protocol` (default `TCP`) |
| `volumes` | One PVC each: `name`, `mountPath`, `size` |
| `storageClassName` | Optional. `""` or unset means the cluster default (k3s local-path). |
| `podSecurityContext`, `resources` | Optional, passed on as they are. |
| `terminationGracePeriodSeconds` | Time to save the world after SIGTERM (default 120) |
| `service` | Optional: `type`, `externalTrafficPolicy`, `annotations` |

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

## Renovate lookup

The [shared lookup](https://github.com/Tilusch/homeserver-ci#renovate-lookup) checks this repository's dependencies on relevant PRs and daily at 01:27 UTC. It uses read-only access and opens no PRs. To retry, use **Actions → Renovate lookup → Run workflow**. Review the workflow pin in `.github/workflows/renovate-lookup.yaml` when approving shared CI updates.

## Rules

Read [AGENTS.md](AGENTS.md) before editing. Human PRs and `feature/*` PRs opened through a user account may omit the `Rendered diff` line. Other agent PRs must include it. To assert an expectation use `none`, `versions` or the changed objects, for example `Rendered diff: Deployment project-zomboid`. Append JSON pointers only to check the exact fields on an object.

CI shows old and new values in the PR comment and job summary. Secret contents are hidden. A failed comparison or an incorrect expectation fails the check. Bots and `renovate/` branches default to `versions` and may only declare `none` or `versions`. See the [shared rules](https://github.com/Tilusch/homeserver-ci#rules) for the allowed changes, schema checks and secret scan.

When Renovate changes more than versions, review the rendered diff for the current commit before merging manually. Keep `template` required and `renovate-automerge` optional. The latter fails on broader changes or missing eligibility. With `platformAutomerge: false`, Renovate waits for all checks to pass. CI always runs the technical checks and validates any supplied declaration.

Helm validates each game's `values.schema.json`. The offline tests exercise the installer with the current pins, including archive names and corrupt-download handling. The rendered `mods.json` must match the values. Changes are compared by mod ID, including additions and removals.

For a Vintage Story pin change, put the requested IDs in the agent PR description, e.g. `Expected mods: aculinaryartillery, elkphysics`. For a human PR this is optional. Set `EXPECTED_MODS=aculinaryartillery,elkphysics` on the local verify command to check the same scope. Verify the ZIP and checksum for each changed URL separately. CI does not fetch third-party mods.

For an optional check of ineffective settings, run after building the chart dependencies.

```bash
mise x github:guarnz/deadvalues@0.1.9 -- deadvalues check \
  --chart charts/vintage-story -f games/vintage-story/values.yaml \
  --release vintage-story -n vintage-story --fail-on none
```

Follow the [local verification steps](https://github.com/Tilusch/homeserver-ci#local-verification) to review the pinned checker and set `checker` to its checkout. From this repository's root run `mise -C "$checker/rules" run --locked verify`. To check an expectation locally, prefix the command with `EXPECTED_DIFF=none`, `EXPECTED_DIFF=versions` or the expected object list.

Renovate tracks the checker and report workflow in `.github/workflows/helm-template.yaml` and the lookup workflow in `.github/workflows/renovate-lookup.yaml`. Review the commit on the [homeserver-ci main branch](https://github.com/Tilusch/homeserver-ci/tree/main) before approving the update in the Dependency Dashboard. Use the same commit for all three pins. Keep repository-specific instructions in `AGENTS.md`. In this workflow only the report job has permission to write a PR comment. After sync, confirm the running revision and [check the affected service](https://github.com/Tilusch/homeserver-argocd#check).

The comments in the Python scripts under `charts/*/files/` stay. The check doesn't read Python, and the scripts are part of the ConfigMaps whose checksum restarts the servers.

## Local preview

```bash
helm dependency build charts/project-zomboid
```
```bash
helm template project-zomboid charts/project-zomboid -n project-zomboid -f games/project-zomboid/values.yaml
```

`helm dependency build` copies the `game-server` library into `charts/<game>/charts/`, which Git ignores. Argo CD runs it by itself.
