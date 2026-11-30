"""Retro oyun menüsü: 'roms' klasöründeki .nes dosyalarını listeler, emülatörde açar."""
import json
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

# exe olarak derlenince roms ve ayar exe'nin yaninda dursun
BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ROMS = BASE / "roms"
CONFIG = BASE / "ayar.json"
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


class Launcher:
    def __init__(self, root):
        self.root = root
        self.games = load_games(ROMS)
        self.index = 0
        self.typed = ""
        self.process = None
        root.title("OYUN DİSKİ 300")
        root.resizable(False, False)
        self.canvas = tk.Canvas(root, width=W, height=H, bg="#10104a", highlightthickness=0)
        self.canvas.pack()
        root.bind("<Key>", self.on_key)
        self.draw()

    def text(self, x, y, value, size=16, color="white", anchor="center"):
        self.canvas.create_text(x, y, text=value, fill=color, anchor=anchor,
                                font=("Courier", size, "bold"))

    def draw(self):
        c = self.canvas
        c.delete("all")
        for i in range(70):  # yildizli arka plan
            x, y = (i * 137) % W, (i * 89) % H
            c.create_rectangle(x, y, x + 2, y + 2, fill="#8888cc", outline="")
        c.create_rectangle(20, 15, W - 20, 75, fill="#c8102e", outline="#ffd700", width=4)
        self.text(W // 2, 45, "★ OYUN DİSKİ 300 ★", 26, "#ffd700")
        c.create_rectangle(60, 90, W - 60, 405, fill="#000020", outline="#00e5ff", width=3)
        if not self.games:
            self.text(W // 2, 245, "'roms' klasörüne .nes dosyalarını at,\nsonra F5'e bas.", 16)
        start = self.index // PER_PAGE * PER_PAGE
        for row, game in enumerate(self.games[start:start + PER_PAGE]):
            number = start + row
            y = 112 + row * 30
            selected = number == self.index
            if selected:
                c.create_rectangle(70, y - 14, W - 70, y + 14, fill="#ffd700", outline="")
            self.text(85, y, f"{number + 1:3d}. {game.stem[:34]}", 15,
                      "#000000" if selected else "white", "w")
        pages = max(1, (len(self.games) + PER_PAGE - 1) // PER_PAGE)
        self.text(W // 2, 425, f"SAYFA {self.index // PER_PAGE + 1}/{pages}   {self.typed}",
                  14, "#00e5ff")
        self.text(W // 2, 455, "Oklar: Gez  Enter: Oyna  F2: Emülatör  F5: Yenile  Esc: Çık", 11)

    def on_key(self, event):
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
        elif key == "F2":
            self.choose_emulator()
        elif key == "F5":
            self.games = load_games(ROMS)
            self.index = 0
        elif key == "Escape":
            self.root.destroy()
            return
        self.draw()

    def emulator(self):
        try:
            path = json.loads(CONFIG.read_text(encoding="utf-8"))["emulator"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return path if Path(path).is_file() else None

    def choose_emulator(self):
        path = filedialog.askopenfilename(title="Emülatörün .exe dosyasını seç")
        if path:
            try:
                CONFIG.write_text(json.dumps({"emulator": path}), encoding="utf-8")
            except OSError as error:
                messagebox.showerror("Hata", f"Ayar kaydedilemedi:\n{error}")
        return path or None

    def play(self):
        if not self.games or (self.process and self.process.poll() is None):
            return
        emulator = self.emulator() or self.choose_emulator()
        if not emulator:
            return
        try:
            self.process = subprocess.Popen([emulator, str(self.games[self.index])],
                                            cwd=str(Path(emulator).parent))
        except OSError as error:
            messagebox.showerror("Hata", f"Oyun açılamadı:\n{error}")


if __name__ == "__main__":
    ROMS.mkdir(exist_ok=True)
    window = tk.Tk()
    Launcher(window)
    window.mainloop()
