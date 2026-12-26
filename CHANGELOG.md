# Changelog

## 0.5.1 — 2026-12-26

- Editor: changes made on the iPhone since the last read are no longer lost without a word. Deleting an app while the draft had edits made the editor forget which read the edits came from, so the next Apply skipped the check. **Apply anyway** now lists what it changes on the phone as it is now, and stops again if the phone changes after that list. Apply also stops when a different iPhone is connected.
- Editor: Restore reads the phone and lists what the backup would change before you confirm, and warns when the backup was made on another iPhone. It stops if the phone changes after the list was shown.
- A backup from before an app was deleted or a web clip was added can be restored. Such a restore used to be rolled back every time. What is no longer on the iPhone is left out, web clips newer than the backup stay at the end, and both are named (editor, `restore` and the MCP server).
- An extra icon of an Apple app counts as that app's icon also when the phone names it in its own language, and a second Safari icon is told from a web app by its name. When it is still unclear, adding the app from the App Library warns that it may get two icons.
- Editor: Sort A-Z asks first, once per session, and says that apps on hidden pages are mixed in with the visible ones.
- Editor: the Apply dialog warns when a page's widgets and icons do not fit in their order, even though there are cells enough.
- Editor: deleting an app also takes the widgets that left the phone with it out of the draft. They used to block Apply.

## 0.5.0 — 2026-12-25

- An app whose only icon on the home screen is an extra one (a second icon, with an id of its own) no longer shows as "only in the App Library". Adding it from there gave it two icons on the phone. The editor, `pull`, `apps` and the MCP server now all count it as on the home screen.
- Editor: duplicate icons are easy to see. An extra icon shows the app's real icon and name, with a badge when the app has another icon too, and the App Library list says how many icons the app has. The explanation of why an extra icon cannot be removed from the computer now says how to remove it on the iPhone.
- Editor: the App Library list and the phone offer the same things for an app. Every row in the list has a **⋯** button (or right-click) that opens the same menu as the app on the phone: move to a page or the dock, into a new or an existing folder, to the App Library, **Show on the phone**, and **Delete from iPhone…** last, in red, with the same confirmation as before. Apps only in the library get **Add to page N** and **Add to the dock**. The phone's menu now also has **Delete from iPhone…** and lists existing folders. Select mode and drag work on every row, also apps already on the home screen, and the selection is shared with the phone; letting go of a drag over the list again changes nothing. The row's buttons show over its right end on hover or focus, so names have more room, and where an app is ("Page 2") is shown under its name.
- Editor: apps you installed can be deleted from the App Library list wherever they are, also when they are on the home screen (the rows that show "Page 1 · Finance" or "Dock"). Before, those rows had no delete button and the app had to go to the App Library and be applied first. The phone closes the gap the icon leaves; edits you have not applied yet are kept, and the app leaves them and the undo history.
- Editor: the App Library panel can be made wider or narrower by dragging its right edge (or focusing the edge and using the arrow keys); a double click goes back to the default width. The editor remembers the width.
- Editor: search the App Library by type, such as Games or Finance, as well as by name. Each app shows its type in small text under its name, and whether the type came from the App Store or was guessed from the name. After the first read the editor asks once whether it may get types from the App Store; it is off until you say yes, and a switch at the bottom of the App Library changes it. Only bundle ids of apps you installed are sent (never Apple's own apps), to Apple's public iTunes Lookup API, a few at a time with a pause; every answer is kept in `appstore.json` in the data folder, so each app is looked up once. Suggest folders uses the same types. Demo and showcase mode never look anything up.
- Two Apple system apps no longer show in the App Library list: Field Test (`com.apple.fieldtest`), which opens only from a dial code, and Web (`com.apple.webapp`), the host for web apps added from Safari. iOS does not tag either one hidden, but neither has an icon on the phone.
- Windows: when the editor cannot reach Apple Mobile Device Service, it offers **Start Apple Devices**. The Microsoft Store version of Apple Devices carries the service, which may only run while the app does; the button opens the app and reads the phone again until the service answers (up to about 20 seconds). The message no longer says that Apple Devices is not installed.
- Windows: the taskbar and title bar icon is the same crisp drawing as the logo in the editor at every size up to 64 px. It used the glass logo from 48 px up, so with display scaling at 150 % the taskbar showed a blurry, glassy icon.
- Editor: the App Library list can show every installed app. A filter over the list picks **All**, **On Home Screen** or **Only in library** (the default, as before). An app that is already placed shows where, such as "Page 2 · Social" or "Dock"; clicking that shows it on the phone.
- Editor: selecting several apps is easier to see and to leave. While select mode is on, a blue bar above the phone shows how many are selected, with **Move…** and **Cancel (Esc)**, and the phone gets a blue ring. Esc still ends select mode.
- Windows: running from a checkout with `uv run` works on Python 3.13 without a C compiler. The lock file held lzfse 0.4.2, which has no Windows build for 3.13; it now holds 0.4.2.post1, the same C code with the missing builds.
- The command is `iconshuffle`. `ios-homescreen` still runs the same program. The Python import and the folder that holds backups keep their names.
- MCP server: `iconshuffle mcp` lets Claude Desktop, Claude Code, Codex, Cursor, VS Code and other MCP clients read the home screen, plan changes and, after the person's explicit yes, write them. The tools are `find_phone`, `read_home_screen`, `list_apps`, `plan_layout`, `sort_pages`, `apply_layout`, `list_backups`, `plan_restore` and `restore_backup`; a write needs the id of a plan the server made and `confirm: true`, and goes through the same backup, read-back and automatic rollback as `push`. Works on Windows, macOS and Linux, from the command-line install (new `mcp` extra) or from the desktop app with no Python: `iconshuffle mcp` on macOS and Linux, `iconshuffle-mcp.exe` on Windows. `--demo` serves the pretend iPhone. Setup for each client is in [docs/mcp.md](docs/mcp.md).
- Only one write runs at a time: when the editor, `push`, `restore` or the MCP server is writing to the phone, another one stops with `busy` before it reads or writes anything.
- pymobiledevice3 is now 11.75.0. With 11.26.0, `wifi setup` failed on iOS 27.2 (the phone rejected the pairing proof). Tested on an iPhone 15 with iOS 27.2.1, over USB and over Wi-Fi: `wifi setup`, `pull`, a one-app move with `push`, and `restore latest`.
- Wi-Fi hands the phone it found to pymobiledevice3's tunnel through its `provider_factory` option instead of swapping a module function for the length of the call.
- A failed Wi-Fi pairing whose cause has no message now names the error type instead of ending with an empty reason.
- macOS USB has one real-iPhone report: IconShuffle 0.4.0 on macOS 27.0.1, over USB, with an iPhone 15 Pro on iOS 27.0. The user read the layout, previewed a TOML plan, applied it and read the phone back ([#6](https://github.com/YakupEmreYerli/IconShuffle/issues/6)). macOS stays beta; this is one device, and it is a user report rather than a test we ran. The platform page records it.

## 0.4.0 — 2026-11-20

- The editor speaks eight languages: English, Turkish, German, Spanish, French, Japanese, Brazilian Portuguese and Simplified Chinese. It opens in the system language (English when none of them matches), a menu in the top bar switches it, and the choice is remembered. Buttons, dialogs, the change list, refusals, connection errors and progress messages are all translated; the command line, logs, the agent guide, error codes and the API stay English.
- The README is available in the same eight languages, with a language switcher at the top of each.

## 0.3.0 — 2026-11-20

- The repository is now github.com/YakupEmreYerli/IconShuffle; the old ios-homescreen address redirects to it, so existing installs and pinned links keep working. The command and the Python package stay `ios-homescreen`.
- A new glass logo for the app, the installers and the editor, with a simplified drawing for 16 and 32 px.
- The editor follows the system theme: lavender with frosted cards when it is light, the brand's deep ink with a violet glow when it is dark. Demo mode has lit icons like current iOS and a violet dusk wallpaper.
- One-line installers: `curl -fsSL https://iconshuffle.app/install.sh | sh` on macOS and Linux, `irm https://iconshuffle.app/install.ps1 | iex` on Windows. They install the latest desktop app from GitHub releases.
- Windows: a layout file saved with a byte order mark is read, and `check` or `push` no longer crash when their output goes to a pipe that is not UTF-8 (`--json` stays exact). Push keeps a file's CRLF line endings on every system.
- The command line's connection errors name the USB service of the system it runs on, not usbmuxd everywhere.
- The desktop app's `--self-test` runs one edit through its own server on the demo phone. [docs/platforms.md](docs/platforms.md) lists what is tested on each system and how beta testers can help.

## 0.2.0 — 2026-11-16

- IconShuffle: the product is now called IconShuffle — the desktop window, installers (`IconShuffle-*.exe`, `.dmg`, `.AppImage`), the editor's title bar and icons all carry the new name and the purple brand accent. The command and the Python package stay `ios-homescreen`.
- Sort A-Z: `ios-homescreen sort` rewrites the layout file with every page's apps, folders, web clips and web apps in name order, and the editor's Sort A-Z button does the same to the draft — the change list shows the moves and nothing reaches the phone until Apply. The dock, folder contents and widgets keep their places.
- Desktop app: `ios-homescreen-app` opens the editor in its own window, with no terminal or browser. It connects over USB when a cable is in and looks on the network otherwise. Downloadable builds for macOS (.dmg), Windows (installer .exe) and Linux (AppImage) are made by the Desktop apps workflow.
- macOS and Windows: data and cache go to the system's own folders, and the connection help names the service each system uses.

## 0.1.3 — 2026-11-13

- A layout with more than 15 pages is refused before anything is written: an iPhone keeps 15 pages and drops the rest, so such a write always rolled back. The editor's Add page stops at 15 too.
- Astronomy's watch proxy and Continuity are treated as hidden system services. They are not tagged hidden, but SpringBoard shows no icon for them, so placing them made a write roll back. They no longer show in the App Library list and cannot be placed.
- Both found by a contributor to [Rejig](https://github.com/rejig-app/rejig) on iOS 27.2 ([rejig-app/rejig#2](https://github.com/rejig-app/rejig/pull/2)).

## 0.1.2 — 2026-11-13

- A correct write is no longer rolled back when iOS moves a widget within its page to keep a nearly full page packed ([rejig-app/rejig#3](https://github.com/rejig-app/rejig/issues/3)), or puts a web clip that no read had shown into a slot the write freed ([rejig-app/rejig#7](https://github.com/rejig-app/rejig/issues/7)). Either case is reported as a warning; any other difference still rolls back.
- A second home screen icon of an installed app is called an extra icon, not a web app ([rejig-app/rejig#6](https://github.com/rejig-app/rejig/issues/6)).
- The Apply dialog, the README and the agent guide say that a write makes hidden pages visible again: the iPhone reads the same whether a page is hidden or not ([rejig-app/rejig#5](https://github.com/rejig-app/rejig/issues/5)).

## 0.1.1 — 2026-11-13

- Offloaded apps that live only in the App Library stay there after a write. Installation Proxy lists them only when asked for placeholders, so a write left them out of its ignored list and SpringBoard put them back on a page. An offloaded app moved to the home screen is now written in SpringBoard's own form. Found by [Rejig](https://github.com/rejig-app/rejig).
- Over Wi-Fi, a read that fails after a write opens a new tunnel to the same iPhone and tries once more: a home screen write can drop the whole tunnel. Found by Rejig.
- The Apply dialog, the Backups dialog and the README say that empty spaces between icons are not kept. Found by Rejig.
- Model names over USB for the iPhone 17e, iPhone 18 Pro, iPhone 18 Pro Max and iPhone Duo (#3).

## 0.1.0 — 2026-10-10

First release.

- Browser editor (`ios-homescreen editor`): a mirror of the phone with its real icons and widgets. Drag apps between pages, the dock and folders, make and rename folders, send apps to the App Library, undo and redo, see the list of changes, then Apply. `--demo` runs it against a pretend phone.
- AI agents: [`docs/agent-guide.md`](docs/agent-guide.md) and `llms.txt` tell a coding agent how to install and use the tool and to show the changes and wait for a yes before writing. A Claude Code skill in `skills/ios-homescreen`. `--json` output on every command and `ios-homescreen apps` to find an app and where it is.
- Safe writes: every write saves a backup first, reads the phone back and compares, and puts the backup back if the phone does not match. `backups` and `restore latest` undo a change.
- Command line: `pull` writes the layout to an editable TOML file, `check` shows what would change without touching the phone, `push` asks and writes.
- USB, and Wi-Fi without root: `wifi setup` once over USB, then the tool reaches the phone through a RemotePairing tunnel and remembers its address.
- Tested on an iPhone 15 with iOS 27.0.1 from Linux. Wi-Fi needs iOS 17 or later.
- Known limits: web clips and Safari web apps can only be deleted on the phone; a configurable widget may fall back to its default selection after a write; iOS 27 does not hand out the wallpaper over Wi-Fi.
