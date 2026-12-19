# Third-party notices

AT Launcher's own code is released under the [MIT License](LICENSE). It uses the projects below, each under its own license.

## Bundled in the Windows builds (`.exe` and portable `.zip`)

| Project | License |
| :--- | :--- |
| [Requests](https://github.com/psf/requests) | Apache-2.0 |
| [PyYAML](https://github.com/yaml/pyyaml) | MIT |
| [Pillow](https://github.com/python-pillow/Pillow) | MIT-CMU (HPND) |
| [pywebview](https://github.com/r0x0r/pywebview) | BSD-3-Clause |
| [Python.NET (pythonnet)](https://github.com/pythonnet/pythonnet) | MIT |
| [py7zr](https://github.com/miurahr/py7zr) and its compression libraries | LGPL-2.1-or-later (py7zr); see each project for its dependencies |
| [PyInstaller](https://github.com/pyinstaller/pyinstaller) bootloader | GPL-2.0 with the PyInstaller bootloader exception |
| [Python](https://www.python.org/) | PSF License |

The py7zr library (LGPL) ships unmodified as Python modules inside the bundle. Its source is available at the link above, and you may replace it with another version.

## Built into the interface

The stylesheet `web/app.css` is generated with [Tailwind CSS](https://github.com/tailwindlabs/tailwindcss) v3.4.17 and its [forms](https://github.com/tailwindlabs/tailwindcss-forms) and [container queries](https://github.com/tailwindlabs/tailwindcss-container-queries) plugins, all MIT. It includes Tailwind's base styles, and the file keeps their MIT notice.

## Used on Linux (installed from your distribution or pip, not bundled)

Requests, PyYAML, PyGObject/GTK/WebKitGTK (LGPL), py7zr (LGPL-2.1-or-later), [libarchive-c](https://github.com/Changaco/python-libarchive-c) (CC0-1.0) and [libarchive](https://github.com/libarchive/libarchive) (BSD-2-Clause).

## Loaded by the interface from the web

| Resource | License |
| :--- | :--- |
| Google Fonts: Space Grotesk, Geist, Space Mono | SIL Open Font License 1.1 |
| Google Fonts: Material Symbols | Apache-2.0 |

## Downloaded at your request, never shipped with AT Launcher

Mod loaders and mods are downloaded from their official sources when you install them, and stay under their authors' licenses:
- [BepInEx](https://github.com/BepInEx/BepInEx) (LGPL-2.1), usually as BepInExPack from Thunderstore;
- for native Linux builds of games, on their first modded launch: [UnityDoorstop](https://github.com/NeighTools/UnityDoorstop)'s Linux library (LGPL-2.1) and, for IL2CPP games, BepInEx's Linux build with its .NET runtime ([.NET](https://github.com/dotnet/runtime), MIT), from their official releases;
- [MelonLoader](https://github.com/LavaGang/MelonLoader) (Apache-2.0);
- the [Hollow Knight Modding API](https://github.com/hk-modding/api) (see its repository);
- mods from [Thunderstore](https://thunderstore.io/), [Nexus Mods](https://www.nexusmods.com/) and the Hollow Knight mod list.
