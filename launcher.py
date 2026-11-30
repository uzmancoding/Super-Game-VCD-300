"""Retro oyun menüsü: 'roms' klasöründeki .nes dosyalarını listeler, emülatörde açar."""
import re
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from PIL import Image, ImageTk

# exe olarak derlenince roms ve emulator exe'nin yaninda dursun
BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ROMS = BASE / "roms"
EMULATOR = BASE / "Mesen.exe"
BACKGROUNDS = BASE / "arkaplan"  # 1.png, 2.png ... sayfa sirasiyla doner
PER_PAGE = 10
W, H = 640, 480


def load_files(folder, suffixes):
    if not folder.is_dir():
        return []
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in suffixes]
    # Basinda numara olanlar dogru siralansin: 2, 10'dan once gelir
    def key(p):
        digits = ""
        for ch in p.stem:
            if not ch.isdecimal():
                break
            digits += ch
        return (0, int(digits), p.stem.lower()) if digits else (1, 0, p.stem.lower())
    return sorted(files, key=key)


def load_games(folder):
    return load_files(folder, (".nes",))


def load_backgrounds(folder):
    images = []
    for path in load_files(folder, (".png", ".jpg", ".jpeg")):
        try:
            images.append(Image.open(path).convert("RGB"))
        except OSError:
            pass  # bozuk resim atlanir
    return images


def title(game, number):
    """Dosya adindan menude gorunecek ismi cikarir."""
    name = re.sub(r"\s*(\([^)]*\)|\[[^\]]*\])", "", game.stem).strip() or game.stem
    # Bastaki sira numarasini at; "1942" gibi oyun adlarina dokunma
    match = re.match(r"(\d+)(?:\s*[.)_-]\s*|\s+)(.+)", name)
    if match and int(match.group(1)) == number:
        name = match.group(2)
    return name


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
        self.backgrounds = load_backgrounds(BACKGROUNDS)
        self.cache = None  # (resim no, boyut, hazir resim)
        self.process = None
        root.title("OYUN DİSKİ 300")
        root.geometry(f"{W}x{H}")  # pencereli moda donunce bu boyut
        root.minsize(W // 2, H // 2)
        self.fullscreen = True
        root.attributes("-fullscreen", True)
        self.scale, self.dx, self.dy = 1.0, 0, 0
        self.canvas = tk.Canvas(root, width=W, height=H, bg="black", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda event: self.draw())
        root.bind("<Key>", self.on_key)
        root.focus_force()
        self.draw()

    # Her sey 640x480'e gore yerlestirilir, point() pencereye uyarlar
    def point(self, x, y):
        return self.dx + x * self.scale, self.dy + y * self.scale

    def text(self, x, y, value, size, color="#111111", family="Arial"):
        # Eksi font boyutu = piksel
        pixels = -max(1, round(size * self.scale))
        self.canvas.create_text(*self.point(x, y), text=value, fill=color, anchor="w",
                                font=(family, pixels, "bold"))

    def background(self, page):
        size = (max(1, round(W * self.scale)), max(1, round(H * self.scale)))
        if not self.backgrounds:
            self.canvas.create_rectangle(*self.point(0, 0), *self.point(W, H),
                                         fill="#ffbb22", outline="")
            return
        number = page % len(self.backgrounds)  # resimler bitince basa sarar
        if not self.cache or self.cache[:2] != (number, size):
            image = self.backgrounds[number].resize(size, Image.LANCZOS)
            self.cache = (number, size, ImageTk.PhotoImage(image))
        self.canvas.create_image(*self.point(0, 0), image=self.cache[2], anchor="nw")

    def draw(self):
        c = self.canvas
        c.delete("all")
        width, height = c.winfo_width(), c.winfo_height()
        if width <= 1 or height <= 1:  # pencere henuz olusmadi
            width, height = W, H
        self.scale = min(width / W, height / H)
        self.dx = (width - W * self.scale) / 2
        self.dy = (height - H * self.scale) / 2
        page = self.index // PER_PAGE
        self.background(page)
        self.text(56, 89, "GAME MENU", 29)
        if not self.games:
            self.text(85, 145, "'roms' klasörüne .nes at, F5'e bas.", 18)
        start = page * PER_PAGE
        for row, game in enumerate(self.games[start:start + PER_PAGE]):
            number = start + row + 1
            name = title(game, number)
            if len(name) > 24:
                name = name[:23] + "…"
            color = "#c00000" if number - 1 == self.index else "#111111"
            if number - 1 == self.index:
                self.text(65, 133 + row * 26, "▶", 15, color)
            self.text(84, 133 + row * 26, f"{number}.{name}", 22, color, "Times New Roman")
        typed = f"   [{self.typed}]" if self.typed else ""
        self.text(60, 411, f"PAGE {page + 1}{typed}", 22)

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
