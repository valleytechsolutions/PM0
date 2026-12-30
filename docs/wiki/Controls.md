# Controls

PM0 uses the stock Cardputer Zero keyboard driver. Hold **Fn** with the keys that have printed arrow symbols to send real arrows. In menus, F/X/Z/C also act as Up/Down/Left/Right unless a letter already has a screen action. In **Connections, C means Connect Bluetooth**; use Fn+Right to page.

## Menus and help

![Built-in help with navigation and paging instructions](../../screenshots/controls.png)

| Key | Action |
| --- | --- |
| Up / Down | Move one item. |
| Left / Right or PageUp / PageDown | Move one page in a list. Home pages six entries; the catalog, Connections, Bluetooth chooser, Files, Themes, and local bundle picker page five. |
| Home / End | Select the first / last entry in those lists. |
| Enter | Select the highlighted item. |
| Esc | Go back; from Home, exit PM0. |
| ? | Open contextual controls help on supported menus. |

**Help & controls** on Home opens the full local reference. Contextual help is available in Connections, the Bluetooth chooser/retry screen, catalog and command help, Files, Themes, Updates, the local bundle picker, and finished Output. In the help overlay, arrows scroll, Left/Right or PageUp/PageDown move a page, Home/End select the first/last page, and Esc/Enter/? return with the prior selection preserved.

## Console

Yes: type upstream Proxmark commands directly into **Console**. The running client, its selected connection, and its firmware determine which commands can execute. PM0 does not rename their arguments.

| Key | Action |
| --- | --- |
| Enter | Send the entered command. |
| Tab | Upstream command completion. |
| Ctrl+P / Ctrl+N | Previous / next command history entry. |
| Fn+Up / Fn+Down | Scroll older / newer terminal output. |
| Fn+L / Fn+M | PageUp / PageDown: scroll eight lines. |
| Fn+N | End: return to live output. |
| Left / Right, Home / End, Delete | Edit the command through the upstream terminal. |
| Ctrl+C | Interrupt the active upstream operation. |
| Ctrl+[ | Send Escape to the upstream program. |
| Esc | Return to Home while retaining the console session. |

When scrollback is active, End returns to the newest output before normal editing resumes. The question-mark key remains literal text in Console and input forms.

On a small screen, the final lines of `help` may be all that fit. Scroll upward to see the preceding output; the presence of `msleep`, `rem`, `ws`, and `quit` at the bottom does not itself mean the earlier help is missing.

## Screen shortcuts

| Screen | Shortcut |
| --- | --- |
| All commands | S searches names, summaries, and full help. Enter opens help, then prepares an editable command when runnable. |
| Connections | C automatic Bluetooth setup; I USB identity/access; D remove saved endpoint and recognition; P BWM pairing; B start/stop optional BWM bridge. |
| Files | Enter opens a directory or preview; L opens upstream logs; W returns to the PM0 workspace. |
| Local bundle picker | R refreshes; Enter verifies and stages the selected archive and sidecar. |
| Themes | Enter applies and saves the highlighted theme. |
| Finished Output | Up/Down scroll one line; PageUp/PageDown scroll eight; Esc returns. |

During automatic Bluetooth setup, Esc requests cancellation after the current scan or read-only check finishes. PM0 ignores a late connection result rather than saving it. A system pairing that already completed may remain bonded.

## Color themes

**Terminal Green** is the green-on-black default. **Amber CRT**, **Cyan Slate**, **Violet Night**, and **Daylight** provide four alternatives. The black and gold PM0 crown remains a separate project mark. The selected theme persists across launches.

![Theme selector listing all five palettes](../../screenshots/themes.png)

Compare every palette in the [visual tour](Visual-tour.md#five-color-themes).

Firmware writing has its own guarded progress screen. Ordinary console interruption controls are not a promise that an image write can be cancelled safely; follow [Firmware and recovery](Firmware-and-recovery.md).
