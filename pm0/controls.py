"""Offline controls reference for PM0's menus and upstream console."""

HELP_SCREENS = frozenset({
    "home", "devices", "bluetooth_choose", "bluetooth_retry", "bluetooth_connected", "catalog",
    "catalog_detail", "files", "themes", "updates", "bundle_picker", "output",
})

_GENERAL = (
    "Menus",
    "Fn + printed arrows: move or page. F/X/Z/C also act as arrows except where a letter is an action.",
    "Enter selects; Esc goes back. Esc on Home exits PM0.",
    "Left/Right or PageUp/PageDown: one page. Home/End: first/last entry in the main lists.",
    "? opens controls on menus. It remains ordinary text in the console and input fields.",
    "",
    "Console",
    "Type exact upstream commands. Tab completes; Ctrl+P/N recalls command history.",
    "Fn+Up/Down scrolls output. Fn+L/M (PageUp/PageDown) moves eight lines. Fn+N (End) returns to live output.",
    "Left/Right, Home/End and Delete edit the command. Ctrl+C interrupts; Ctrl+[ sends Escape to upstream.",
    "Esc returns to Home while keeping the console session available.",
    "",
    "Offline use",
    "The installed catalog, help, file browser and supported offline client commands need no Internet connection.",
    "Choose Connections > Use offline console to clear the selected device.",
    "System check reports local setup and bundle status without opening a Proxmark connection.",
)

_CONTEXT = {
    "devices": (
        "Connections",
        "C: Connect Bluetooth. Fn+Right still moves one page.",
        "One verified saved module gets a quick reconnect check before scanning. A new live reply is required.",
        "Enter: select a connection or action. Up/Down: one item. Left/Right: five items. Home/End: first/last item.",
        "I: USB identity and permissions. D: remove a saved endpoint and its automatic-recognition record.",
        "P: pair the selected BWM. B: start or stop its local bridge.",
        "An automatically selected Bluetooth endpoint is saved only after its live hardware identity is verified.",
        "Esc during automatic setup cancels after the current scan or check returns. A completed system pairing may remain paired.",
    ),
    "bluetooth_choose": (
        "Choose a Proxmark",
        "Up/Down chooses one module; Left/Right pages. Home/End jumps to the first/last module.",
        "Enter connects to the highlighted module. Esc returns without choosing one.",
    ),
    "bluetooth_retry": (
        "Bluetooth connection",
        "Enter opens the PIN/passkey form. Esc returns to Connections.",
        "A failed connection is not saved as a verified endpoint. Check module power and any other connected client before retrying.",
    ),
    "bluetooth_retry": (
        "Bluetooth retry",
        "R retries the selected module. S discovers nearby modules again.",
        "Enter supplies a pairing code; Esc returns to Connections. Codes are not saved by PM0.",
        "If no code prompt arrived, check power, range and other connected clients first.",
    ),
    "bluetooth_connected": (
        "Bluetooth connected",
        "Enter opens Console using the verified endpoint. Esc returns Home.",
        "The hardware identity check proves this connection responded; it does not validate every device function.",
    ),
    "catalog": (
        "All commands",
        "S searches names, summaries and full help. Enter opens the selected entry.",
        "Up/Down moves one entry; Left/Right moves five. Home/End jumps to the first/last match.",
        "The catalog describes the installed upstream revision. An indexed command may require specific hardware or optional tools.",
    ),
    "catalog_detail": (
        "Command help",
        "Up/Down scrolls help; PageUp/PageDown moves eight lines.",
        "Enter prepares an editable command when the entry can run. Esc returns to the catalog.",
        "PM0 passes the command to the installed upstream client. Its help describes that client's arguments.",
    ),
    "files": (
        "Files",
        "Enter opens the selected folder or previews a file. Esc moves to the parent folder, then Home.",
        "L opens upstream client logs. W returns to the PM0 workspace.",
        "Left/Right pages five files. Home/End jumps to the first/last file.",
    ),
    "updates": (
        "Upstream bundles",
        "Choose a channel before checking for a new bundle. Online checks need Internet access.",
        "Import local bundle works offline with a matching SHA-256 sidecar. Stage first, then activate the selected bundle.",
        "Changing the selected client does not itself flash the Proxmark. Rollback selects the previous client bundle.",
    ),
    "bundle_picker": (
        "Local bundles",
        "R refreshes the list. Enter checks the selected archive and its checksum sidecar before staging.",
        "Left/Right pages five bundles. Home/End jumps to the first/last bundle.",
    ),
    "themes": (
        "Color themes",
        "Enter applies the selected theme. The choice is saved for the next launch.",
        "Left/Right pages five themes. Home/End jumps to the first/last theme.",
    ),
    "output": (
        "Output",
        "Up/Down scrolls one line; PageUp/PageDown scrolls eight lines. Esc returns when the current task has finished.",
    ),
}


def controls_text(screen: str = "home") -> str:
    """Return local text only; never inspect a device or change application state."""
    context = _CONTEXT.get(screen, ())
    return "\n".join((*context, "", *_GENERAL) if context else _GENERAL)
