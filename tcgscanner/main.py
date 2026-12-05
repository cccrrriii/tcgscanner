"""Application entry point."""

from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, VERSION, log, pipeline  # noqa: E402

ISSUES_URL = "https://github.com/cccrrriii/tcgscanner/issues/new?template=bug_report.yml"


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.set_accels_for_action("win.scan", ["<Control>s", "F5"])
        self.set_accels_for_action("win.open", ["<Control>o"])
        self.set_accels_for_action("win.save", ["<Control><Shift>s"])
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("win.preferences", ["<Control>comma"])
        for name, callback in (("about", self.on_about), ("report", self.on_report),
                               ("quit", lambda *_: self.quit())):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)

    def do_activate(self):
        from .window import Window

        window = self.get_active_window() or Window(application=self)
        window.present()

    def on_about(self, *_):
        about = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon=APP_ID,
            version=VERSION,
            developer_name="cccrrriii",
            license_type=Gtk.License.GPL_3_0,
            website="https://github.com/cccrrriii/tcgscanner",
            issue_url="https://github.com/cccrrriii/tcgscanner/issues",
            debug_info=self._debug_info(),
            debug_info_filename="tcgscanner-debug-info.txt",
            comments="Scan trading cards: every card is found, cut out, recognised "
            "and saved as an image named after the card.\n\n"
            "Card data: Yugipedia (CC BY-SA 4.0), YGOPRODeck and TCGdex. "
            "This app is not affiliated with Konami, The Pokémon Company, Yugipedia, "
            "YGOPRODeck or TCGdex.",
        )
        about.present(self.get_active_window())

    def _debug_info(self) -> str:
        from . import scanner

        log.facts["SANE"] = scanner.sane_version or "not queried yet"
        log.facts["Recent raw scans"] = str(pipeline.recent_scans_dir())
        try:
            return log.debug_info()
        except Exception:  # never let the report break the About dialog
            log.logger.exception("Could not build the debug info")
            return "Debug info unavailable, see the log file."

    def on_report(self, *_):
        """Copy the debug info and open the issue form on GitHub."""
        window = self.get_active_window()
        window.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(self._debug_info()))
        Gtk.UriLauncher(uri=ISSUES_URL).launch(window, None, None)
        if hasattr(window, "toast"):
            window.toast("Debug info copied: paste it into the issue form")


def main() -> int:
    log.setup()
    return Application().run(sys.argv)
