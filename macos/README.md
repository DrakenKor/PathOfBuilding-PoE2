# macOS build

`macos/` and `.github/README.md` are the only files this fork adds. The rest is upstream's, and `manifest.xml` is generated from upstream's.

## Branches

| Branch | Content |
|---|---|
| `macos-master` (default) | Latest upstream release + `macos/`. **Users' apps update from it**, so never push to it by hand: use `tool.py sync --local`. |
| `macos-beta` | Upstream's weekly beta + `macos/` from `macos-master`. For users who opted in to betas. |
| `dev`, `master`, `beta` | Copies of upstream's branches. |

`tool.py sync` writes both `macos-*` branches. Each commit is upstream's tree with our files added, not a merge, so there are no conflicts to resolve.

## Parts

- **Host** (`host/`): the launcher, the SimpleGraphic engine, LuaJIT and the Lua C modules. The engine commit is in `host/engine.pin`. It changes rarely and is compiled once per `host/VERSION`.
- **Lua tree**: everything in `manifest.xml`. The app carries a copy, and the launcher places it in `~/Library/Application Support/PathOfBuildingPoE2-Mac/src`, where PoB runs and updates it. The signed app never changes.
- **`mac_entry.lua`**: starts PoB, and compares `host/VERSION` before each update.

## Updating in the app

This is upstream's `UpdateCheck.lua`, unmodified. `tool.py` makes it work on a Mac through the manifest: URLs point at this fork, Windows binaries are left out, and the Lua libraries and fonts of `runtime/` are in a part named `shared`, because a change in the part `runtime` needs the Windows `Update.exe`.

**Raise `host/VERSION` with every change to `host/`.** That produces a new release, and tells installed apps that updating needs a new download. It is also needed when upstream's Lua starts to use an engine function that ours lacks: merge upstream SimpleGraphic into the `macos-port` branch of the engine fork, push it, change `engine.pin`, raise `VERSION` and run `sync --local`.

## Commands

```sh
/usr/bin/python3 macos/tool.py build-host        # cmake and ninja needed; about 10 GB
/usr/bin/python3 macos/tool.py test --ref upstream/v0.27.0 --from-ref upstream/v0.26.0
/usr/bin/python3 macos/tool.py sync              # publish what is new upstream, if it passes the tests
/usr/bin/python3 macos/tool.py sync --local      # the same with the macos/ committed in this checkout
/usr/bin/python3 macos/tool.py sync --dry-run    # as --local, but publish nothing
```

To change something in `macos/`: commit it on a checkout of `macos-master`, run `sync --local`, then `git pull`.

The remote `upstream` must point at PathOfBuildingCommunity/PathOfBuilding-PoE2. Compiled hosts and temporary files are in `~/.local/share/pob-mac`.

## Tests

All must pass before anything is published:

| Test | Checks |
|---|---|
| manifest | Every listed file exists and has the listed hash |
| parse | Every Lua file compiles on the LuaJIT we ship |
| headless | PoB starts and opens a build with our C modules, without a window |
| boot | The signed app, started like Finder does on a Mac that never had it, draws every tab |
| update | The signed app with the previous version installed updates itself, restarts, and ends up with exactly the new files |
| newer host | When the published version needs a newer app, the app says so and updates nothing |

After publishing, the update test runs once more against GitHub.

## Signing

Needs a `Developer ID Application` certificate in the login keychain and a notarytool profile:

```sh
xcrun notarytool store-credentials pob-mac --apple-id <apple id> --team-id <team id>
```

`~/.config/pob-mac/config.json` can override the defaults: `{"identity": "...", "notary_profile": "pob-mac"}`.
