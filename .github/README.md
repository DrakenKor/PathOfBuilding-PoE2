# Path of Building (PoE2) for Mac

An unofficial native macOS build of [Path of Building Community (PoE2)](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2), the offline build planner for Path of Exile 2. It runs without Wine and updates itself.

**[Download the latest version](https://github.com/DrakenKor/PathOfBuilding-PoE2/releases/latest)**, open the disk image and drag the app to Applications.

It needs a Mac with Apple Silicon and macOS 13.3 or later.

## Updates

The app looks for updates when it starts, and when you press **Check for Update** at the bottom left, just as on Windows. Updates come from this repository. A version is offered here only after it has been tested on a Mac, normally within a day of the official release.

**Options → Opt-in to weekly beta test builds** works too.

Now and then an update needs a newer version of the app itself. The app then takes you to the download page.

## Your files

Builds and settings are in `~/Library/Application Support/Path of Building (PoE2)`. Updating or reinstalling the app does not touch them.

## Problems

If something is wrong only on the Mac (display, keyboard, updating), [report it here](https://github.com/DrakenKor/PathOfBuilding-PoE2/issues). If a calculation is wrong, check that the Windows version does the same and [report it upstream](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/issues).

## How it is made

Everything outside [`macos/`](../macos) is upstream's code, unchanged. [macos/README.md](../macos/README.md) describes the build.

The native engine is a [port of SimpleGraphic](https://github.com/DrakenKor/PathOfBuilding-SimpleGraphic/tree/macos-port) that is mostly the work of Steven Schmid ([PathOfBuilding-Mac](https://github.com/stevschmid/PathOfBuilding-Mac)) and Daniel Vela. Path of Building is [MIT licensed](../LICENSE.md). This project is not affiliated with Grinding Gear Games.
