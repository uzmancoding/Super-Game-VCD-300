"""Retro oyun menüsü: 'roms' klasöründeki .nes dosyalarını listeler, emülatörde açar."""
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

# exe olarak derlenince roms ve emulator exe'nin yaninda dursun
BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ROMS = BASE / "roms"
EMULATOR = BASE / "Mesen.exe"
PER_PAGE = 10
W, H = 640, 480


def load_games(folder):
    if not folder.is_dir():
        return []
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".nes"]
    # Basinda numara olanlar dogru siralansin: 2, 10'dan once gelir
    def key(p):
        digits = ""
        for ch in p.stem:
            if not ch.isdecimal():
                break
            digits += ch
        return (0, int(digits), p.stem.lower()) if digits else (1, 0, p.stem.lower())
    return sorted(files, key=key)


def move(index, step, count):
    return (index + step) % count if count else 0


def escape_down():
    """Esc su an basili mi? Oyun pencerede odakliyken de calisir (sadece Windows)."""
    if sys.platform != "win32":
        return False
    import ctypes
    return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)


def close_windows(pid):
    """Emulatore X'e basilmis gibi kapanma istegi yollar, kayitlar kaybolmaz."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(window, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(window):
            user32.PostMessageW(window, 0x0010, 0, 0)  # WM_CLOSE
        return True

    user32.EnumWindows(callback_type(visit), 0)


class Launcher:
    def __init__(self, root):
        self.root = root
        self.games = load_games(ROMS)
        self.index = 0
        self.typed = ""
        self.process = None
        root.title("OYUN DİSKİ 300")
        root.geometry(f"{W}x{H}")  # pencereli moda donunce bu boyut
        root.minsize(W // 2, H // 2)
        self.fullscreen = True
        root.attributes("-fullscreen", True)
        self.scale, self.dx, self.dy = 1.0, 0, 0
        self.canvas = tk.Canvas(root, width=W, height=H, bg="#10104a", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda event: self.draw())
        root.bind("<Key>", self.on_key)
        root.focus_force()
        self.draw()

    # Her sey 640x480'e gore cizilir, point() ve box() pencereye uyarlar
    def point(self, x, y):
        return self.dx + x * self.scale, self.dy + y * self.scale

    def box(self, x1, y1, x2, y2, border=0, **options):
        self.canvas.create_rectangle(*self.point(x1, y1), *self.point(x2, y2),
                                     width=max(1, border * self.scale), **options)

    def text(self, x, y, value, size=16, color="white", anchor="center"):
        # Eksi font boyutu = piksel
        pixels = -max(1, int(size * 4 / 3 * self.scale))
        self.canvas.create_text(*self.point(x, y), text=value, fill=color, anchor=anchor,
                                justify="center", font=("Courier", pixels, "bold"))

    def draw(self):
        c = self.canvas
        c.delete("all")
        width, height = c.winfo_width(), c.winfo_height()
        if width <= 1 or height <= 1:  # pencere henuz olusmadi
            width, height = W, H
        self.scale = min(width / W, height / H)
        self.dx = (width - W * self.scale) / 2
        self.dy = (height - H * self.scale) / 2
        star = max(2, 2 * self.scale)
        for i in range(70):  # yildizli arka plan tum pencereyi kaplar
            x = (i * 137) % W / W * width
            y = (i * 89) % H / H * height
            c.create_rectangle(x, y, x + star, y + star, fill="#8888cc", outline="")
        self.box(20, 15, W - 20, 75, 4, fill="#c8102e", outline="#ffd700")
        self.text(W // 2, 45, "★ OYUN DİSKİ 300 ★", 26, "#ffd700")
        self.box(60, 90, W - 60, 405, 3, fill="#000020", outline="#00e5ff")
        if not self.games:
            self.text(W // 2, 245, "'roms' klasörüne .nes dosyalarını at,\nsonra F5'e bas.", 16)
        start = self.index // PER_PAGE * PER_PAGE
        for row, game in enumerate(self.games[start:start + PER_PAGE]):
            number = start + row
            y = 112 + row * 30
            selected = number == self.index
            if selected:
                self.box(70, y - 14, W - 70, y + 14, fill="#ffd700", outline="")
            self.text(85, y, f"{number + 1:3d}. {game.stem[:34]}", 15,
                      "#000000" if selected else "white", "w")
        pages = max(1, (len(self.games) + PER_PAGE - 1) // PER_PAGE)
        self.text(W // 2, 425, f"SAYFA {self.index // PER_PAGE + 1}/{pages}   {self.typed}",
                  14, "#00e5ff")
        self.text(W // 2, 455, "Oklar: Gez  Enter: Oyna  F5: Yenile  F11: Ekran  Esc: Çık", 11)

    def on_key(self, event):
        if self.process:  # oyun acikken menu tus dinlemez
            return
        key = event.keysym
        steps = {"Up": -1, "Down": 1, "Left": -PER_PAGE, "Right": PER_PAGE}
        if key in steps:
            self.typed = ""
            self.index = move(self.index, steps[key], len(self.games))
        elif event.char and event.char in "0123456789":
            self.typed = (self.typed + event.char)[-3:]
            if 1 <= int(self.typed) <= len(self.games):
                self.index = int(self.typed) - 1
        elif key == "BackSpace":
            self.typed = ""
        elif key in ("Return", "KP_Enter"):
            self.typed = ""
            self.play()
        elif key == "F11":
            self.fullscreen = not self.fullscreen
            self.root.attributes("-fullscreen", self.fullscreen)
        elif key == "F5":
            self.games = load_games(ROMS)
            self.index = 0
        elif key == "Escape":
            self.root.destroy()
            return
        self.draw()

    def play(self):
        if not self.games or self.process:
            return
        if not EMULATOR.is_file():
            messagebox.showerror("Hata", f"Mesen.exe bulunamadı:\n{EMULATOR}")
            return
        try:
            self.process = subprocess.Popen(
                [str(EMULATOR), "/fullscreen", str(self.games[self.index])], cwd=str(BASE))
        except OSError as error:
            messagebox.showerror("Hata", f"Oyun açılamadı:\n{error}")
            return
        self.escape_was_down = escape_down()
        self.root.withdraw()  # launcher gizlensin
        self.root.after(100, self.watch)

    def watch(self):
        pressed = escape_down()
        if self.process.poll() is None:
            if pressed and not self.escape_was_down:
                close_windows(self.process.pid)
        elif not pressed:  # Esc birakilmadan donersek menu de kapanir
            self.process = None
            self.show()
            return
        self.escape_was_down = pressed
        self.root.after(100, self.watch)

    def show(self):
        self.root.deiconify()
        self.root.attributes("-fullscreen", self.fullscreen)
        self.root.lift()
        self.root.focus_force()
        self.draw()


if __name__ == "__main__":
    ROMS.mkdir(exist_ok=True)
    if sys.platform == "win32":  # yuksek DPI ekranda bulanik gorunmesin
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    window = tk.Tk()
    Launcher(window)
    window.mainloop()
