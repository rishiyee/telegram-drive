"""The app window."""
import asyncio
import gc
import logging
import logging.handlers
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from . import background, service

log = logging.getLogger("tgdrive")
PAD = {"padx": 24}
RETRY_MS = 30_000


class App(tk.Tk):
    def __init__(self, demo=False, hidden=False):
        super().__init__()
        if hidden:
            self.withdraw()
        self.demo, self.told = demo, False
        self.session = self.thread = self.attempt = None
        self.busy = False
        self.posted = queue.SimpleQueue()
        self.run_posted()
        self.title("Telegram Drive" + (" (demo)" if demo else ""))
        self.geometry("460x440")
        self.resizable(False, False)
        style = ttk.Style(self)
        style.configure("Title.TLabel", font=("Segoe UI Semibold", 16))
        style.configure("Hint.TLabel", foreground="#555")
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.loop_thread.start()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.tray = background.make_tray(
            self.title(), lambda: self.post(self.show), lambda: self.post(self.explore),
            lambda: self.post(self.quit_app), lambda: self.session is not None)
        if demo or service.is_set_up():
            self.show_drive()
            if hidden:
                self.after(0, self.auto_connect)
        else:
            self.show_login()
            self.show()

    # ---- helpers ---------------------------------------------------------
    def post(self, fn, *args):
        """Have the UI thread call fn. The only method other threads may use."""
        self.posted.put((fn, args))

    def run_posted(self):
        self.poll = self.after(50, self.run_posted)
        while not self.posted.empty():
            fn, args = self.posted.get()
            fn(*args)

    def page(self, title, hint):
        for w in self.winfo_children():
            w.destroy()
        ttk.Label(self, text=title, style="Title.TLabel").pack(anchor="w", pady=(22, 2), **PAD)
        ttk.Label(self, text=hint, style="Hint.TLabel", wraplength=410,
                  justify="left").pack(anchor="w", pady=(0, 10), **PAD)

    def field(self, label, secret=False):
        ttk.Label(self, text=label).pack(anchor="w", pady=(6, 1), **PAD)
        entry = ttk.Entry(self, show="•" if secret else "")
        entry.pack(fill="x", **PAD)
        return entry

    def footer(self, text, command):
        self.button = ttk.Button(self, text=text, command=command)
        self.button.pack(anchor="w", pady=(16, 6), **PAD)
        self.status = ttk.Label(self, wraplength=410, justify="left")
        self.status.pack(anchor="w", **PAD)

    def work(self, message, job, done, failed=None):
        """Run job off the UI thread, then done(result) on it."""
        if self.busy:
            return
        self.busy = True
        self.button.state(["disabled"])
        self.status["text"] = message

        def finish(result, error):
            self.busy = False
            self.button.state(["!disabled"])
            self.status["text"] = ""
            if error:
                log.error("%s failed: %r", message, error)
                self.status["text"] = str(error) or type(error).__name__
                if failed:
                    failed(error)
            else:
                done(result)

        def run():
            result = error = None
            try:
                result = job()
            except Exception as e:
                error = e
            self.post(finish, result, error)
        threading.Thread(target=run, daemon=True).start()

    def telegram(self, message, coro, done):
        self.work(message, lambda: asyncio.run_coroutine_threadsafe(
            coro(), self.loop).result(90), done)

    # ---- sign-in ---------------------------------------------------------
    def show_login(self):
        self.page("Sign in to Telegram",
                  "Telegram asks each app to have its own ID. Create one under "
                  "\"API development tools\", then copy the two values here.")
        ttk.Button(self, text="Open my.telegram.org", command=lambda: webbrowser.open(
            "https://my.telegram.org/apps")).pack(anchor="w", **PAD)
        api_id = self.field("API ID")
        api_hash = self.field("API hash", secret=True)
        phone = self.field("Phone number, with country code")

        def submit():
            if not api_id.get().strip().isdigit() or not api_hash.get().strip() \
                    or not phone.get().strip():
                self.status["text"] = "Fill in all three. The API ID is a number."
                return
            ident, secret, number = (e.get().strip() for e in (api_id, api_hash, phone))

            async def send():
                if self.attempt:
                    await self.attempt.client.disconnect()
                self.attempt = service.Login(int(ident), secret)
                return await self.attempt.send_code(number)
            self.telegram("Contacting Telegram...", send,
                          lambda ready: self.finish_login() if ready else self.show_code())
        self.footer("Send code", submit)

    def show_code(self):
        self.page("Enter the code", "Telegram sent a sign-in code to your Telegram app or phone.")
        code = self.field("Code")
        code.focus()

        def submit():
            value = code.get().strip()
            self.telegram("Checking the code...", lambda: self.attempt.enter_code(value),
                          lambda ok: self.finish_login() if ok else self.show_password())
        self.footer("Sign in", submit)

    def show_password(self):
        self.page("Two-step verification", "Your account also has a password.")
        password = self.field("Password", secret=True)
        password.focus()

        def submit():
            value = password.get()
            self.telegram("Checking the password...",
                          lambda: self.attempt.enter_password(value),
                          lambda _: self.finish_login())
        self.footer("Sign in", submit)

    def finish_login(self):
        self.page("Almost done", f'Your files are kept in a private channel named '
                  f'"{service.CHANNEL}". If your account already has one, the app '
                  "reconnects to it. Otherwise it creates one.")
        self.footer("Finish", lambda: self.telegram(
            "Looking for your storage channel...", self.attempt.finish,
            lambda existed: self.show_drive(
                "Reconnected to your existing storage. " if existed
                else "Created your storage channel. ")))

    # ---- drive -----------------------------------------------------------
    def show_drive(self, note=""):
        self.page("Telegram Drive", note + "Your files appear in Explorer under this drive letter. "
                  "New files are saved here first, then uploaded.")
        ttk.Label(self, text="Drive letter").pack(anchor="w", pady=(6, 1), **PAD)
        letters = service.free_letters()
        self.letter = ttk.Combobox(self, values=letters, state="readonly", width=6)
        saved = service.settings().get("letter")
        self.letter.set(saved if saved in letters else letters[0])
        self.letter.pack(anchor="w", **PAD)
        if not self.demo:
            current = background.starts_with_windows()
            if current and getattr(sys, "frozen", False) and current != background.command():
                background.set_start_with_windows(True)  # the app folder was moved
            self.autostart = tk.BooleanVar(value=bool(current))
            ttk.Checkbutton(self, text="Start with Windows and connect in the background",
                            variable=self.autostart, command=lambda:
                            background.set_start_with_windows(self.autostart.get())
                            ).pack(anchor="w", pady=(12, 0), **PAD)
        self.footer("Connect", self.connect)
        self.open_button = ttk.Button(self, text="Open in Explorer", command=self.explore)
        try:
            service.load_fuse()
        except service.SetupError as e:
            self.need_driver(e)

    def need_driver(self, error):
        self.status["text"] = f"{error} Install it, then press Connect."
        ttk.Button(self, text="Install WinFsp", command=lambda: subprocess.Popen(
            ["cmd", "/k", "winget", "install", "--id", "WinFsp.WinFsp", "--exact"],
            creationflags=subprocess.CREATE_NEW_CONSOLE)).pack(anchor="w", pady=8, **PAD)

    def connect(self, failed=None):
        letter = self.letter.get()

        def job():
            service.load_fuse()
            session = service.Session(self.demo)
            errors = []

            def serve():
                try:
                    session.serve(letter)
                except Exception as e:
                    errors.append(e)
            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            for _ in range(100):
                if os.path.exists(f"{letter}:\\"):
                    return session, thread
                thread.join(0.1)
                if not thread.is_alive():
                    break
            else:
                session.unmount(thread)
            session.close()
            raise RuntimeError(f"Could not mount {letter}: {errors or 'timed out'}")

        def done(result):
            self.session, self.thread = result
            if not self.demo:
                service.save_settings(letter=letter)
            self.letter.state(["disabled"])
            self.button.configure(text="Disconnect", command=self.disconnect)
            self.open_button.pack(anchor="w", pady=8, **PAD)
            self.refresh()
        self.work("Reading your file list...", job, done, failed)

    def auto_connect(self):
        """Connect without the window; at sign-in the network may not be up yet."""
        if self.session or self.busy:
            return

        def failed(error):
            offline = isinstance(error, (OSError, TimeoutError)) \
                and not isinstance(error, PermissionError)
            if offline and self.state() == "withdrawn":
                self.after(RETRY_MS, self.auto_connect)
            else:
                self.show()  # needs the user
        self.connect(failed)

    def refresh(self):
        if self.session and not self.busy:
            if not self.thread.is_alive():
                return self.disconnect()
            n = self.session.store.pending()
            self.status["text"] = f"Connected. Uploading {n} file(s)..." if n \
                else "Connected. Everything is uploaded."
        if self.session:
            self.after(1000, self.refresh)

    def disconnect(self, then=None):
        session, thread = self.session, self.thread

        def job():
            if not session.unmount(thread):
                raise RuntimeError("The drive is still in use. Close its files and try again.")
            session.close()

        def done(_):
            self.session = self.thread = None
            (then or self.show_drive)()
        self.work("Disconnecting...", job, done)

    # ---- window and tray -------------------------------------------------
    def show(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def explore(self):
        if self.session:
            os.startfile(f"{self.session.letter}:\\")

    def on_close(self):
        """Closing the window keeps a connected drive running in the tray."""
        if not self.session:
            return self.quit_app()
        self.withdraw()
        if not self.told:
            self.told = True
            self.tray.notify("Your drive is still connected. To stop it, right-click "
                             "this icon and choose Quit.", "Telegram Drive")

    def destroy(self):
        self.after_cancel(self.poll)
        self.posted = queue.SimpleQueue()
        # Tk aborts if its window is freed on another thread, so end ours first.
        self.tray.stop()
        self.tray.thread.join(5)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.loop_thread.join(5)
        super().destroy()

    def quit_app(self):
        if self.busy:
            self.after(300, self.quit_app)
            return
        if not self.session:
            return self.destroy()
        if self.session.store.pending() and not messagebox.askokcancel(
                "Telegram Drive", "Some files are not uploaded yet. They are safe on this PC "
                "and will upload next time you connect. Close anyway?"):
            return
        self.show()  # so a drive that is still in use can say so
        self.disconnect(then=self.destroy)


def main():
    demo = "--demo" in sys.argv
    single = background.SingleInstance("TelegramDriveDemo" if demo else "TelegramDrive")
    if not single.first:
        return single.signal()
    service.HOME.mkdir(exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        service.HOME / "app.log", maxBytes=500_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(message)s")
    app = App(demo, hidden="--background" in sys.argv)
    single.on_signal(lambda: app.post(app.show))
    app.mainloop()
    gc.collect()
