"""Android (Kivy) front-end.  STATUS: written against the shared core, NOT yet built or tested on a device.

The business logic (database, video manager, scanner manager, playback manager, validation) is the very same
code the Windows application uses; only the user interface is different.

Scanner input
* USB-OTG HID scanner: the DC7121 in keyboard mode is just a hardware keyboard. Kivy delivers its key
  presses to ``Window.on_key_down``; we collect them and finish a scan on Enter (or after an idle time-out).
* Camera scanning is NOT included in this build (see README, "Android camera scanning").

NOTE: this folder must not contain an ``__init__.py`` - otherwise it would shadow python-for-android's own
``android`` module.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _select_app_home() -> None:
    """Use the app-private external-files directory (visible over USB, no permission required)."""
    if os.environ.get("BVS_HOME"):
        return
    try:
        from jnius import autoclass  # type: ignore
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        files_dir = activity.getExternalFilesDir(None) or activity.getFilesDir()
        os.environ["BVS_HOME"] = str(files_dir.getAbsolutePath())
    except Exception:  # noqa: BLE001 - desktop development run
        os.environ["BVS_HOME"] = str(Path.home() / ".bvs_android_dev")


_select_app_home()

from kivy.app import App                                    # noqa: E402
from kivy.clock import Clock                                # noqa: E402
from kivy.core.window import Window                         # noqa: E402
from kivy.lang import Builder                               # noqa: E402
from kivy.properties import BooleanProperty, StringProperty  # noqa: E402
from kivy.uix.boxlayout import BoxLayout                    # noqa: E402
from kivy.uix.button import Button                          # noqa: E402
from kivy.uix.label import Label                            # noqa: E402
from kivy.uix.popup import Popup                            # noqa: E402
from kivy.uix.screenmanager import Screen, ScreenManager    # noqa: E402
from kivy.uix.textinput import TextInput                    # noqa: E402
from kivy.uix.video import Video                            # noqa: E402

from config import setup_logging                            # noqa: E402
from core.context import AppContext                         # noqa: E402
from core.errors import AppError, DuplicateSerialError      # noqa: E402
from core.playback_manager import PlaybackStatus            # noqa: E402
from core.scanner_manager import ScanStatus                 # noqa: E402

KV = """
<ScanScreen>:
    orientation: 'vertical'
    canvas.before:
        Color:
            rgba: 0.055, 0.10, 0.17, 1
        Rectangle:
            pos: self.pos
            size: self.size
    BoxLayout:
        orientation: 'vertical'
        padding: dp(16)
        spacing: dp(10)
        Label:
            id: banner
            text: root.banner_text
            font_size: '30sp'
            bold: True
            size_hint_y: None
            height: dp(70)
            color: root.banner_color
        Label:
            text: root.serial_text
            font_size: '72sp'
            bold: True
            size_hint_y: None
            height: dp(100)
        Label:
            text: root.title_text
            font_size: '28sp'
            size_hint_y: None
            height: dp(50)
        BoxLayout:
            id: video_area
        BoxLayout:
            size_hint_y: None
            height: dp(64)
            spacing: dp(10)
            Button:
                text: 'Library'
                on_release: app.show('library')
            Button:
                text: 'Add video'
                on_release: app.show('add')
            Button:
                text: 'Stop / Ready'
                on_release: root.reset_to_ready()
"""
Builder.load_string(KV)


class ScanScreen(BoxLayout, Screen):
    banner_text = StringProperty("SCANNER READY - SCAN A BARCODE")
    banner_color = (0.2, 0.82, 0.48, 1)
    serial_text = StringProperty("-")
    title_text = StringProperty("")

    def __init__(self, app_ctx: AppContext, **kw):
        super().__init__(**kw)
        self.ctx = app_ctx
        self._buffer = ""
        self._video: Video | None = None
        self._idle_event = None
        Window.bind(on_key_down=self._on_key_down)

    # -- HID scanner (keyboard wedge) ------------------------------------------------
    def _on_key_down(self, _window, key, _scancode, codepoint, _modifiers):
        if self.manager is None or self.manager.current != "scan":
            return False
        if key in (13, 271):                                # Enter / keypad Enter
            self._finish_scan()
            return True
        if codepoint and codepoint.isprintable():
            self._buffer += codepoint
            if self.ctx.settings.scanner_mode == "wedge_timeout":
                if self._idle_event:
                    self._idle_event.cancel()
                self._idle_event = Clock.schedule_once(lambda _dt: self._finish_scan(),
                                                       self.ctx.settings.scanner_idle_ms / 1000.0)
            return True
        return False

    def _finish_scan(self) -> None:
        raw, self._buffer = self._buffer, ""
        if self._idle_event:
            self._idle_event.cancel()
        if raw.strip():
            self.handle_raw(raw)

    # -- shared logic -----------------------------------------------------------------
    def handle_raw(self, raw: str) -> None:
        ev = self.ctx.scanner.process(raw)
        if ev.status in (ScanStatus.DUPLICATE, ScanStatus.EMPTY):
            return
        self._stop_video()
        if ev.status is not ScanStatus.OK:
            self.serial_text, self.title_text = "?", ev.raw[:40]
            self._problem(ev.message)
            return
        req = self.ctx.playback.request(ev.serial)
        self.serial_text, self.title_text = req.serial, req.video_name
        if req.status is not PlaybackStatus.READY:
            self._problem(req.message)
            return
        self.banner_text, self.banner_color = "PLAYING", (0.44, 0.69, 1, 1)
        self._video = Video(source=str(req.video_path), state="play" if self.ctx.settings.autoplay else "pause",
                            volume=self.ctx.settings.volume / 100.0, allow_stretch=True)
        self._video.bind(eos=lambda *_: self._on_eos())
        self.ids.video_area.add_widget(self._video)

    def _problem(self, message: str) -> None:
        self.banner_text, self.banner_color = message, (1, 0.36, 0.36, 1)
        Clock.schedule_once(lambda _dt: self.reset_to_ready(), 10)

    def _on_eos(self) -> None:
        self.ctx.playback.finish()
        self.banner_text = "PLAYBACK COMPLETE"
        if self.ctx.settings.return_to_scan:
            Clock.schedule_once(lambda _dt: self.reset_to_ready(), 1.5)

    def _stop_video(self) -> None:
        if self._video is not None:
            self._video.state = "stop"
            self._video.unload()
            self.ids.video_area.remove_widget(self._video)
            self._video = None

    def reset_to_ready(self) -> None:
        self._stop_video()
        self.serial_text, self.title_text = "-", ""
        self.banner_text, self.banner_color = "SCANNER READY - SCAN A BARCODE", (0.2, 0.82, 0.48, 1)
        self.ctx.playback.finish()


class LibraryScreen(BoxLayout, Screen):
    def __init__(self, app_ctx: AppContext, **kw):
        super().__init__(orientation="vertical", **kw)
        self.ctx = app_ctx

    def on_pre_enter(self, *_):
        self.clear_widgets()
        bar = BoxLayout(size_hint_y=None, height="56dp", spacing="8dp")
        bar.add_widget(Button(text="< Back", on_release=lambda *_: App.get_running_app().show("scan")))
        bar.add_widget(Button(text="Download QR PDF", on_release=lambda *_: self._export_qr()))
        self.add_widget(bar)
        try:
            records = self.ctx.db.list_all()
        except AppError as exc:
            self.add_widget(Label(text=exc.user_message))
            return
        for rec in records:
            row = BoxLayout(size_hint_y=None, height="56dp", spacing="8dp")
            row.add_widget(Label(text=f"{rec.serial_number}   {rec.video_name}", halign="left"))
            row.add_widget(Button(text="Delete", size_hint_x=None, width="110dp",
                                  on_release=lambda _b, s=rec.serial_number: self._confirm_delete(s)))
            self.add_widget(row)

    def _export_qr(self) -> None:
        from core.qr_labels import generate_qr_pdf
        try:
            out = generate_qr_pdf(self.ctx.db.list_all(), self.ctx.paths.root / "exports" / "Video_QR_Labels.pdf")
            msg = f"QR labels saved to:\n{out}\n(copy it from the app's files folder over USB)"
        except AppError as exc:
            msg = exc.user_message
        Popup(title="QR PDF", content=Label(text=msg), size_hint=(0.8, 0.5)).open()

    def _confirm_delete(self, serial: str) -> None:
        box = BoxLayout(orientation="vertical", spacing="8dp", padding="8dp")
        box.add_widget(Label(text=f"Delete S.No {serial} and its video file?"))
        buttons = BoxLayout(size_hint_y=None, height="56dp", spacing="8dp")
        popup = Popup(title="Delete video", content=box, size_hint=(0.7, 0.4))

        def do_delete(*_):
            popup.dismiss()
            try:
                self.ctx.videos.delete_video(serial)
            except AppError as exc:
                Popup(title="Error", content=Label(text=exc.user_message), size_hint=(0.7, 0.4)).open()
            self.on_pre_enter()

        buttons.add_widget(Button(text="Cancel", on_release=lambda *_: popup.dismiss()))
        buttons.add_widget(Button(text="Delete", on_release=do_delete))
        box.add_widget(buttons)
        popup.open()


class AddScreen(BoxLayout, Screen):
    selected = StringProperty("")

    def __init__(self, app_ctx: AppContext, **kw):
        super().__init__(orientation="vertical", padding="16dp", spacing="10dp", **kw)
        self.ctx = app_ctx
        self.serial = TextInput(hint_text="S.No", multiline=False, size_hint_y=None, height="52dp", write_tab=False)
        self.name = TextInput(hint_text="Video name", multiline=False, size_hint_y=None, height="52dp", write_tab=False)
        self.file_label = Label(text="No file selected", size_hint_y=None, height="40dp")
        self.status = Label(text="", size_hint_y=None, height="60dp")
        for w in (self.serial, self.name):
            self.add_widget(w)
        self.add_widget(Button(text="Choose video...", size_hint_y=None, height="56dp", on_release=self._choose))
        self.add_widget(self.file_label)
        self.add_widget(Button(text="Save", size_hint_y=None, height="56dp", on_release=self._save))
        self.add_widget(Button(text="Cancel", size_hint_y=None, height="56dp",
                               on_release=lambda *_: App.get_running_app().show("scan")))
        self.add_widget(self.status)

    def _choose(self, *_):
        try:
            from plyer import filechooser  # type: ignore
            filechooser.open_file(on_selection=self._picked, filters=["*.mp4", "*.avi", "*.mov", "*.mkv"])
        except Exception as exc:  # noqa: BLE001
            self.status.text = f"File picker unavailable: {exc}"

    def _picked(self, selection):
        if selection:
            self.selected = str(selection[0])
            self.file_label.text = Path(self.selected).name

    def _save(self, *_):
        try:
            self.ctx.videos.add_video(self.serial.text, self.name.text, self.selected)
            self.status.text = "Video saved."
            self.serial.text = self.name.text = self.selected = ""
            self.file_label.text = "No file selected"
        except DuplicateSerialError:
            self.status.text = "That S.No already exists (replace is available on the desktop version)."
        except AppError as exc:
            self.status.text = exc.user_message


class BarcodeVideoApp(App):
    title = "Barcode Video System"

    def build(self):
        from config import resolve_paths
        paths = resolve_paths()
        setup_logging(paths.logs_dir)
        ctx = AppContext.create(paths)
        self.sm = ScreenManager()
        for name, cls in (("scan", ScanScreen), ("library", LibraryScreen), ("add", AddScreen)):
            screen = cls(ctx)
            screen.name = name
            self.sm.add_widget(screen)
        return self.sm

    def show(self, name: str) -> None:
        self.sm.current = name


if __name__ == "__main__":
    BarcodeVideoApp().run()
