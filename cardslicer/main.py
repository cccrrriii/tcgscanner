"""Application entry point."""

from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, VERSION  # noqa: E402


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.set_accels_for_action("win.scan", ["<Control>s", "F5"])
        self.set_accels_for_action("win.open", ["<Control>o"])
        self.set_accels_for_action("win.save", ["<Control><Shift>s"])
        self.set_accels_for_action("app.quit", ["<Control>q"])
        for name, callback in (("about", self.on_about), ("quit", lambda *_: self.quit())):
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
            website="https://github.com/cccrrriii/cardsclicer",
            issue_url="https://github.com/cccrrriii/cardsclicer/issues",
            comments="Scan trading cards, cut them out and name the images after the card.\n\n"
            "Card data: YGOPRODeck. This app is not affiliated with Konami or Cardmarket.",
        )
        about.present(self.get_active_window())


def main() -> int:
    return Application().run(sys.argv)
