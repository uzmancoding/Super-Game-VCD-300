"""Retro oyun menüsü: 'Roms' klasöründeki .nes dosyalarını listeler, emülatörde açar."""
import configparser
import json
import math
import os
import re
import subprocess
import sys
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from tkinter import messagebox

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageStat, ImageTk

# exe olarak derlenince roms ve emulator exe'nin yaninda dursun
BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ROMS = BASE / "Roms"
# ikon ve about gorselleri exe'nin icine gomulur, derlenince gecici klasorden okunur
ASSETS = Path(getattr(sys, "_MEIPASS", BASE))
ICON = ASSETS / "icon.ico"
ABOUT = ASSETS / "about"
APP_NAME = "Super Game VCD 300"
SPIN_DEGREES = 90      # about sayfasinda diskin saniyedeki donus acisi
DISC_FILL = 0.94       # diskin sayfa yuksekligine orani
SPIN_FPS = 60          # donus animasyonunun hedef kare hizi
WORKERS = max(1, min(4, os.cpu_count() or 1))  # diski dondururken kullanilan cekirdek sayisi
EMULATOR = BASE / "Mesen.exe"
BACKGROUNDS = BASE / "Backgrounds"  # 1.jpg, 2.jpg ... sayfa sirasiyla doner
PAGES_FILE = BASE / "pages.txt"  # sayfa sayfa oyun listesi; listede olmayan romlar en sondaki sayfalara eklenir
CONFIG_FILE = BASE / "settings.ini"  # yoksa ilk acilista olusturulur
CONFIG_TEMPLATE = """; Super Game VCD 300 ayarlari
; Degistirince launcher'i yeniden ac.

[ayarlar]
; default = pages.txt'deki hazir oyun listesi ve sirasi
; custom  = Roms klasorundeki butun oyunlar alfabetik sirayla
List = default

; 4:3  = orijinal goruntu
; 16:9 = menu ekrani/pencereyi doldurur; oyunlar tam ekranda 16:9, pencerede 4:3
AspectRatio = 4:3

; on  = oyunlar Mesen'in NTSC (blargg) filtresiyle acilir
; off = filtre yok, duz goruntu
Filter = off
"""
# Listede ayni oyunun farkli yazilmis halleri: rom hangisiyle adlandirilmissa ikisi de onu acar
NAME_ALIASES = (
    ("Dhexdes", "Dhexbian"), ("Gleimos", "Geimos"), ("Gygroone", "Gyrgroone"),
    ("Star Solider", "Star Soldier"), ("Toco", "Toko"), ("Maijang2", "Mahjong"),
)
PER_PAGE = 10
W, H = 640, 480
WIPE_SECONDS = 0.7  # sayfa gecis suresi; buyutursen efekt yavaslar
CRAWL_SECONDS = 0.1  # NTSC dalgalanmasinin faz degistirme hizi
FADE_PAGE_SECONDS = 0.6  # about sayfasinin erime (crossfade) suresi
ABOUT_TITLE = "made by d4"  # about acikken pencere basligi
BLANK = "black"  # acilistaki bos ekran
SETTLE_SECONDS = 0.5   # oyun yerine oturduktan sonra perdenin bekleme suresi
CURTAIN_SECONDS = 4.0  # oyun penceresi algilanamazsa perde en gec bu surede kalkar
RETURN_SECONDS = 0.3   # oyundan donerken menu hazirlanana kadar perdenin bekleme suresi
CLOSE_SECONDS = 2.0    # emulator kapanmazsa (soru penceresi vb.) cikis perdesi bu surede kalkar
CURSOR_HIDE_SECONDS = 2.0  # menude mouse bu kadar durursa imlec gizlenir
TEXT_COLOR = "#111111"
SELECT_COLOR = "#c00000"   # secili oyunun yazisi
FADE_SECONDS = 0.25        # rengin sonme suresi (belirme aninda olur)
WINDOW_RATIO = 0.76         # pencereli modda pencere yuksekligi / ekran yuksekligi
HOLD_MOUSE = 2.0           # mouse ile secilen satir bu kadar sonra sonmeye baslar
HOLD_KEY = 1.5             # klavye ile secilen satir bu kadar sonra sonmeye baslar
ROW_TOP, ROW_HEIGHT = 133, 26  # listedeki ilk satirin ortasi ve satir araligi
WHEEL_NOTCH = 120          # Windows'ta tekerlegin bir tik degeri
# Menu tuslari Mesen'in ayar dosyasindan (NES, 1. oyuncu) okunur; Mesen'de degisince burada da degisir
SETTINGS = EMULATOR.with_name("settings.json")
# Bu pad dugmelerinden herhangi biri menuden oyunu baslatir (istemediklerini listeden sil)
LAUNCH_BUTTONS = ("Start", "A", "B", "TurboA", "TurboB")
# Ayar dosyasi yoksa ya da okunamazsa kullanilir (Mesen'in tus kodlari)
DEFAULT_PAD = {"Up": 24, "Down": 26, "Left": 23, "Right": 25,
               "Start": 6, "A": 62, "B": 44, "TurboA": 67, "TurboB": 69}
# Ilk bulunan font kullanilir: once Windows, sonra Linux karsiligi
FONTS = {
    "title": ("arialbd.ttf", "LiberationSans-Bold.ttf"),
    "list": ("timesbd.ttf", "LiberationSerif-Bold.ttf"),
}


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


def norm(name):
    """Eslesme icin ad: parantezli etiketler gider, buyuk/kucuk harf ve isaretler onemsiz."""
    name = re.sub(r"\s*(\([^)]*\)|\[[^\]]*\])", "", name)
    return re.sub(r"[^0-9a-z]", "", name.lower())


def read_pages(path):
    """pages.txt -> her sayfa icin PER_PAGE uzunlugunda ad listesi (olmayan yer None)."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return []
    pages, current = {}, None
    for line in text.splitlines():
        match = re.match(r"\s*PAGE\s+(\d+)\s*$", line, re.I)
        if match:
            current = int(match.group(1))
            pages.setdefault(current, [None] * PER_PAGE)
            continue
        match = re.match(r"\s*(\d+)\s*[.)]\s*(.+?)\s*$", line)
        if match and current and 1 <= int(match.group(1)) <= PER_PAGE:
            pages[current][int(match.group(1)) - 1] = match.group(2)
    return [pages.get(n, [None] * PER_PAGE) for n in range(1, max(pages, default=0) + 1)]


def load_games(folder, pages_file=PAGES_FILE):
    """Menu sirasi: pages.txt'deki sayfalar aynen gelir, listede olmayan romlar bunlardan sonra eklenir.

    Roms klasorunde bulunamayan oyunun yeri None kalir, boylece sonraki sayfalar kaymaz.
    pages.txt yoksa eski gibi butun romlar siralanip dizilir.
    """
    roms = load_files(folder, (".nes",))
    layout = read_pages(pages_file)
    if not layout:
        return roms
    by_key = {}
    for rom in roms:
        by_key.setdefault(norm(rom.stem), rom)
    groups = {}
    for group in NAME_ALIASES:
        keys = {norm(name) for name in group}
        for key in keys:
            groups[key] = keys

    def find(name):
        key = norm(name)
        for candidate in (key, *sorted(groups.get(key, ()))):
            if candidate in by_key:
                return by_key[candidate]
        return None

    games, used = [], set()
    for page in layout:
        for name in page:
            rom = find(name) if name else None
            games.append(rom)
            if rom is not None:
                used.add(rom)
    games.extend(rom for rom in roms if rom not in used)  # yeni oyunlar listenin bittigi yerden baslar
    return games


def load_settings(path):
    """settings.ini'yi okur. Dosya ya da deger bozuksa default'a doner."""
    if not path.exists():
        try:
            path.write_text(CONFIG_TEMPLATE, encoding="utf-8")
        except OSError:
            pass
    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";", "#"))
    try:
        parser.read_string(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, configparser.Error):
        parser = configparser.ConfigParser()

    def value(key):
        return parser.get("ayarlar", key, fallback="").strip().lower()

    return {"custom": value("list") == "custom", "wide": value("aspectratio") == "16:9",
            "filter": value("filter") in ("on", "true", "1", "yes")}


MESEN_FILTER = "NtscBlargg"  # Mesen'in ayar dosyasindaki "NTSC (blargg)" adi


def set_mesen_filter(on):
    """Mesen'in kendi ayar dosyasindaki video filtresini ac/kapat (komut satiri ayari yetmeyebiliyor)."""
    home = Path.home()
    for path in (EMULATOR.parent / "settings.json", home / "Documents" / "Mesen2" / "settings.json",
                 home / "OneDrive" / "Documents" / "Mesen2" / "settings.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            video = next(v for k, v in data.items() if k.lower() == "video" and isinstance(v, dict))
        except (OSError, ValueError, StopIteration, AttributeError):
            continue
        key = next((k for k in video if k.lower() == "videofilter"), "VideoFilter")
        old = video.get(key)
        # sayi olarak saklanmissa sayi (0 yok, 1 NTSC blargg), yoksa enum adi yazilir
        new = (1 if on else 0) if isinstance(old, int) and not isinstance(old, bool) else (MESEN_FILTER if on else "None")
        if old == new:
            continue
        video[key] = new
        try:
            path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError:
            pass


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


@lru_cache(maxsize=32)
def load_font(kind, pixels):
    for name in FONTS[kind]:
        try:
            return ImageFont.truetype(name, pixels)
        except OSError:
            pass
    return ImageFont.load_default(pixels)


def wipe(old, new, progress):
    """Yeni sayfa ustten asagiya eskisinin ustunu kaplar. progress: 0..1"""
    frame = old.copy()
    edge = round(new.height * min(max(progress, 0), 1))
    if edge:
        frame.paste(new.crop((0, 0, new.width, edge)), (0, 0))
    return frame


def step_game(games, index, step):
    """Bos yerleri atlayarak yukari/asagi gider; bastan sona sarar."""
    for _ in range(len(games)):
        index = (index + step) % len(games)
        if games[index] is not None:
            break
    return index


def first_game(games, start=0):
    """start'tan itibaren ilk dolu yer; yoksa 0."""
    return next((i for i in range(start, len(games)) if games[i] is not None), 0)


def jump_page(games, index, step):
    """Sayfa degistirir, o sayfadaki ilk oyunu secer; tamamen bos sayfalari atlar."""
    count = (len(games) + PER_PAGE - 1) // PER_PAGE
    page = index // PER_PAGE
    for _ in range(count):
        page = (page + step) % count
        start = page * PER_PAGE
        for i in range(start, min(start + PER_PAGE, len(games))):
            if games[i] is not None:
                return i
    return index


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


def game_is_fullscreen(pid):
    """Emulatorun ana ekrani kaplayan bir penceresi var mi? (sadece Windows)"""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    width, height = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    found = []

    def visit(window, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(window):
            r = wintypes.RECT()
            user32.GetWindowRect(window, ctypes.byref(r))
            if r.left <= 0 and r.top <= 0 and r.right >= width and r.bottom >= height:
                found.append(window)
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return bool(found)


def window_rect(root):
    """Launcher penceresinin cerceve dahil (x, y, genislik, yukseklik) degeri."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        r = wintypes.RECT()
        window = user32.GetAncestor(root.winfo_id(), 2)  # GA_ROOT
        if user32.GetWindowRect(window, ctypes.byref(r)):
            return r.left, r.top, r.right - r.left, r.bottom - r.top
    return root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height()


def place_game_window(pid, rect):
    """Emulatorun ana penceresini verilen yere ve boyuta getirir. Bulursa True."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found = []

    def visit(window, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        # sahibi olmayan gorunur pencere = ana pencere (diyaloglar elenir)
        if (owner.value == pid and user32.IsWindowVisible(window)
                and not user32.GetWindow(window, 4)):
            r = wintypes.RECT()
            user32.GetWindowRect(window, ctypes.byref(r))
            found.append(((r.right - r.left) * (r.bottom - r.top), window))
        return True

    user32.EnumWindows(callback_type(visit), 0)
    if not found:
        return False
    window = max(found, key=lambda item: item[0])[1]
    if user32.IsZoomed(window):
        user32.ShowWindow(window, 9)  # buyutulmusse once normale al
    user32.SetWindowPos(window, None, *rect, 0x0004 | 0x0010)  # sira ve odak degismesin
    return True


def key_names():
    """Mesen 2'nin tus kodlari (Avalonia Key listesi) -> Tk keysym adlari."""
    names = {
        2: ("BackSpace",), 3: ("Tab",), 6: ("Return", "KP_Enter"), 13: ("Escape",),
        18: ("space",), 19: ("Prior",), 20: ("Next",), 21: ("End",), 22: ("Home",),
        23: ("Left",), 24: ("Up",), 25: ("Right",), 26: ("Down",),
        31: ("Insert",), 32: ("Delete",),
        116: ("Shift_L",), 117: ("Shift_R",), 118: ("Control_L",), 119: ("Control_R",),
        120: ("Alt_L",), 121: ("Alt_R",),
        140: ("semicolon",), 141: ("equal", "plus"), 142: ("comma",), 143: ("minus",),
        144: ("period",), 145: ("slash",), 146: ("grave",), 149: ("bracketleft",),
        150: ("backslash",), 151: ("bracketright",), 152: ("apostrophe",),
    }
    numpad = ("KP_Insert", "KP_End", "KP_Down", "KP_Next", "KP_Left",
              "KP_Begin", "KP_Right", "KP_Home", "KP_Up", "KP_Prior")  # NumLock kapaliyken
    for i in range(10):
        names[34 + i] = (str(i),)  # ust siradaki rakamlar
        names[74 + i] = (f"KP_{i}", numpad[i])  # numpad rakamlari
    for i in range(26):
        names[44 + i] = (chr(97 + i),)  # A-Z, Tk'de kucuk harf gelir
    for i in range(12):
        names[90 + i] = (f"F{i + 1}",)
    return names


KEY_NAMES = key_names()


class Controls:
    """Menu tuslarini Mesen'in settings.json dosyasindaki 1. oyuncu ayarindan okur."""

    def __init__(self, path):
        self.path = path
        self.mtime = None
        self.keys = {}  # Tk keysym -> "Up" / "Down" / "Left" / "Right" / "launch"
        self.refresh()

    @staticmethod
    def build(mappings):
        keys = {}
        for mapping in mappings:
            for button in ("Up", "Down", "Left", "Right", *LAUNCH_BUTTONS):
                action = button if button in ("Up", "Down", "Left", "Right") else "launch"
                for name in KEY_NAMES.get(mapping.get(button), ()):
                    keys.setdefault(name, action)  # ayni tus iki yerde varsa ilki kazanir
        return keys

    def refresh(self):
        """Ayar dosyasi degistiyse tuslari yeniden okur (Mesen'de degisiklik anlik yansir)."""
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = None
        if mtime is not None and mtime == self.mtime:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            keys = self.build([data["Nes"]["Port1"][f"Mapping{n}"] for n in range(1, 5)])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            if self.keys and mtime is not None:
                return  # Mesen yazarken yarim okunduysa eskiler kalir, sonraki tusta tekrar denenir
            keys = {}
        self.mtime = mtime
        self.keys = keys or self.build([DEFAULT_PAD])

    def action(self, keysym):
        return self.keys.get(keysym) or self.keys.get(keysym.lower())


def focus_game(pid):
    """Klavye ve pad girisi oyunda kalsin diye emulator penceresini one alir."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(window, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if (owner.value == pid and user32.IsWindowVisible(window)
                and not user32.GetWindow(window, 4)):
            user32.SetForegroundWindow(window)
            return False
        return True

    user32.EnumWindows(callback_type(visit), 0)


def force_foreground(root):
    """Windows odagi vermek istemese de launcher penceresini aktif pencere yapar."""
    if sys.platform != "win32":
        return
    import ctypes
    user32 = ctypes.windll.user32
    window = user32.GetAncestor(root.winfo_id(), 2)  # GA_ROOT
    ours = ctypes.windll.kernel32.GetCurrentThreadId()
    active = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
    # aktif pencerenin girdi kuyruguna gecici baglanmak odak kilidini asar
    attached = bool(active and active != ours and user32.AttachThreadInput(ours, active, True))
    user32.mouse_event(0x0001, 0, 0, 0, 0)  # sifir piksellik hareket: "son girdi bizde"
    user32.BringWindowToTop(window)
    user32.SetForegroundWindow(window)
    if attached:
        user32.AttachThreadInput(ours, active, False)


def load_about(folder):
    """About sayfasinin gorsellerini hazirlar. Eksik ya da bozuksa None."""
    try:
        background = Image.open(folder / "background.jpg").convert("RGB")
        disc = Image.open(folder / "disc.webp").convert("RGBA")
        label = Image.open(folder / "d4.png").convert("RGBA")
    except OSError:
        return None
    # saydam yerler koyu renkle doldurulur, donerken kenarda beyaz sacak olmaz
    filled = Image.new("RGB", disc.size, (30, 30, 34))
    filled.paste(disc, (0, 0), disc)
    return background, filled, disc.getchannel("A"), label


def shifted(image, dx):
    """Resmi sagda dx piksel kaydirir; acilan sol serit kenar sutunuyla dolar."""
    if dx <= 0:
        return image
    moved = ImageChops.offset(image, dx, 0)
    edge = image.crop((0, 0, 1, image.height)).resize((dx, image.height))
    moved.paste(edge, (0, 0))
    return moved


@lru_cache(maxsize=4)
def scanlines(size):
    """Tek ve cift satirlari ayiran maske (NES'in 240 satirina gore)."""
    pattern = Image.frombytes("L", (1, 240), bytes(255 if row % 2 else 0 for row in range(240)))
    return pattern.resize(size, Image.NEAREST)


def ntsc(image):
    """Eski TV (NTSC) taklidi; 2 faz doner. Renkler yatayda bulanip saga kayar, hafif hayalet olur.
    Fazlarda tek/cift satirlarin renk kaymasi yer degistirir: kenarlarda 'dot crawl' dalgalanmasi."""
    image = image.convert("RGB")
    width, height = image.size
    scale = width / W
    luma, blue, red = image.convert("YCbCr").split()
    narrow = max(2, round(width / 7))
    luma = luma.filter(ImageFilter.Kernel((3, 3), [0, 0, 0, 1, 2, 1, 0, 0, 0], 4))

    def chroma(channel):
        soft = channel.resize((narrow, height), Image.BILINEAR).resize((width, height), Image.BICUBIC)
        return shifted(soft, round(4 * scale)), shifted(soft, round(8 * scale))

    (blue_near, blue_far), (red_near, red_far) = chroma(blue), chroma(red)
    even = scanlines(image.size)
    ghost = max(1, round(3 * scale))
    phases = []
    for mask in (even, ImageChops.invert(even)):
        out = Image.merge("YCbCr", (luma, Image.composite(blue_near, blue_far, mask),
                                    Image.composite(red_near, red_far, mask))).convert("RGB")
        phases.append(Image.blend(out, shifted(out, ghost), 0.18))
    return phases


def overlay_lut(blend):
    """Photoshop "overlay" karisiminin tek renk kanali icin tablosu."""
    return [round(2 * base * blend / 255) if base < 128
            else round(255 - 2 * (255 - base) * (255 - blend) / 255) for base in range(256)]


class About:
    """Arkada donen disk, ortada sabit D4 yazisi."""

    # verilen gorsellerden olculen degerler (disc.webp pikseli)
    PIVOT = (601.5, 605.5)       # diskin ortasindaki deligin merkezi (donme merkezi)
    REFERENCE = 1191             # d4.png'nin cizildigi ornekte disk capi
    LABEL_CENTER = (207.6, 179.9)  # d4.png icinde "D4" ortasi; buyutursen yazi sola / yukari kayar
    pool = None

    def __init__(self, assets, size, wide, retro=False):
        background, filled, mask, label = assets
        if not wide:  # 16:9 arkaplanin ortasi 4:3 olarak kirpilir
            width = round(background.height * W / H)
            left = (background.width - width) // 2
            background = background.crop((left, 0, left + width, background.height))
        self.page = background.resize(size, Image.LANCZOS)
        self.pages = ntsc(self.page) if retro else [self.page]  # her faz icin bir sayfa
        self.page = self.pages[0]
        diameter = min(size) * DISC_FILL
        scale = diameter / filled.width
        disc_size = (max(1, round(filled.width * scale)), max(1, round(filled.height * scale)))
        self.disc = filled.resize(disc_size, Image.LANCZOS)
        # disk donmeden once filtrelenir: kareler basina filtre maliyeti olmaz
        self.discs = ntsc(self.disc) if retro else [self.disc]
        self.disc = self.discs[0]
        self.mask = mask.resize(disc_size, Image.LANCZOS)
        self.pivot = (self.PIVOT[0] * scale, self.PIVOT[1] * scale)
        self.origin = ((size[0] - disc_size[0]) // 2, (size[1] - disc_size[1]) // 2)
        x, y = self.origin
        self.unders = [page.crop((x, y, x + disc_size[0], y + disc_size[1])) for page in self.pages]
        label_scale = diameter / self.REFERENCE
        self.label = label.resize(
            (max(1, round(label.width * label_scale)),
             max(1, round(label.height * label_scale))), Image.LANCZOS)
        # overlay karisimi: koyu zemin acik yaziyla parlar, dokusu altindan gorunur
        self.label_alpha = self.label.getchannel("A")
        self.label_luts = [overlay_lut(channel) for channel in self.label_color(self.label)]
        self.label_pos = (round(self.pivot[0] - self.LABEL_CENTER[0] * label_scale),
                          round(self.pivot[1] - self.LABEL_CENTER[1] * label_scale))

    def rotate(self, angle, disc):
        """Diski saat yonunde dondurur; yatay seritlere bolup cekirdeklere paylastirir."""
        radians = math.radians(angle % 360)
        cos, sin = math.cos(radians), math.sin(radians)
        cx, cy = self.pivot
        a, b, d, e = cos, sin, -sin, cos
        c = cx - a * cx - b * cy
        f = cy - d * cx - e * cy
        width, height = disc.size
        edges = [height * i // WORKERS for i in range(WORKERS + 1)]

        def strip(i):
            top = edges[i]
            return disc.transform((width, edges[i + 1] - top), Image.AFFINE,
                                       (a, b, c + b * top, d, e, f + e * top), Image.BILINEAR)

        if WORKERS == 1:
            return strip(0)
        if About.pool is None:
            About.pool = ThreadPoolExecutor(WORKERS)
        turned = Image.new("RGB", disc.size)
        for top, part in zip(edges, About.pool.map(strip, range(WORKERS))):
            turned.paste(part, (0, top))
        return turned

    def frame(self, angle, phase=0):
        """Diskin bulundugu karenin verilen acidaki hali."""
        phase %= len(self.pages)
        image = self.unders[phase].copy()
        image.paste(self.rotate(angle, self.discs[phase]), (0, 0), self.mask)
        x, y = self.label_pos
        under = image.crop((x, y, x + self.label.width, y + self.label.height))
        blended = under.point(self.label_luts[0] + self.label_luts[1] + self.label_luts[2])
        image.paste(blended, self.label_pos, self.label_alpha)
        return image

    @staticmethod
    def label_color(label):
        """Yazinin rengi: tam opak piksellerin ortalamasi."""
        solid = label.getchannel("A").point(lambda value: 255 if value > 200 else 0)
        stat = ImageStat.Stat(label.convert("RGB"), solid if solid.getbbox() else None)
        return [round(value) for value in stat.mean]

    def still(self, angle):
        """Gecis efekti icin sayfanin tamami."""
        image = self.page.copy()
        image.paste(self.frame(angle), self.origin)
        return image


def set_window_icon(window):
    """Oyun penceresinin (ve gorev cubugunun) Mesen simgesini launcher ikonuyla degistirir."""
    if sys.platform != "win32" or not ICON.exists():
        return
    import ctypes
    user32 = ctypes.windll.user32
    user32.LoadImageW.restype = ctypes.c_void_p
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
    # (WM_SETICON turu, sistem olcusu): 0 = kucuk (baslik cubugu), 1 = buyuk (alt+tab, gorev cubugu)
    for kind, metric in ((0, 49), (1, 11)):
        size = user32.GetSystemMetrics(metric)
        icon = user32.LoadImageW(None, str(ICON), 1, size, size, 0x10)  # IMAGE_ICON, dosyadan yukle
        if icon:
            user32.SendMessageW(window, 0x0080, kind, icon)


def rename_game_window(pid, name):
    """Emulatorun "MesenCE - Oyun" basligini sadece oyun adina cevirir."""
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
            text = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(window, text, 512)
            if text.value.startswith("Mesen"):  # ayar ve diyalog pencerelerine dokunma
                user32.SetWindowTextW(window, name)
                set_window_icon(window)
        return True

    user32.EnumWindows(callback_type(visit), 0)


class Launcher:
    def __init__(self, root):
        self.root = root
        settings = load_settings(CONFIG_FILE)  # liste, goruntu orani, oyun filtresi
        self.wide = settings["wide"]
        self.game_filter = settings["filter"]
        self.games = load_files(ROMS, (".nes",)) if settings["custom"] else load_games(ROMS)
        self.controls = Controls(SETTINGS)
        self.index = first_game(self.games)
        self.backgrounds = load_backgrounds(BACKGROUNDS)
        self.cache = None  # (resim no, boyut, hazir resim)
        self.page = None  # ekrandaki sayfa
        self.ready = False  # pencere oturana kadar siyah ekran
        self.frame = None  # su an gosterilen resim
        self.photo = None
        self.old = None  # gecis sirasinda alttaki resim
        self.started = 0.0
        self.source = None  # gecis sirasinda ustten inen yeni sayfa (Tk resmi)
        self.edge = 0  # yeni sayfanin indigi satir
        self.job = None
        self.about_assets = None  # ilk F10'da yuklenir
        self.about = None  # about sayfasi acikken About nesnesi
        self.about_open = False
        self.fade = False  # su anki gecis kararip belirme mi (degilse serit)
        self.spin_job = None
        self.angle = 0.0  # diskin su anki acisi
        self.process = None
        self.curtain = None  # oyun acilirken ustte duran siyah perde
        self.cursor_job = None  # imleci gizleyecek zamanlayici
        self.mouse_pos = root.winfo_pointerxy()  # gercek hareket fark edilsin diye
        self.pointer = None  # imlecin canvas uzerindeki yeri
        self.mouse_active = False  # son kullanilan mouse mu (klavye degil)
        self.wheel = 0  # birikmis tekerlek hareketi
        self.rows = {}  # ekrandaki oyunlarin yazi kutulari (640x480'e gore)
        self.lit = None  # sayfanin butun yazilari secim renginde hali
        self.levels = {}  # oyun sirasi -> renk gorunurlugu (0..1), sonmekte olanlar dahil
        self.lit_until = {}  # oyun sirasi -> rengin sabit kalacagi an
        self.hover_row = None  # mouse'un uzerinde durdugu oyun
        self.glow_time = 0.0
        self.glow_job = None
        self.phase = 0  # NTSC dalgalanma fazi
        self.phases = None  # menu sayfasinin (resim, kirmizi resim) cifti, faz basina
        self.crawl_job = None
        self.glow_items = {}  # oyun sirasi -> canvas ogesi
        self.glow_photos = {}  # resimler silinmesin diye tutulur
        self.painted = {}  # oyun sirasi -> son cizilen seviye
        self.flash_pending = True  # sayfa ekrana gelince secim yansin
        root.title(APP_NAME)
        try:
            root.iconbitmap(default=str(ICON))
        except tk.TclError:
            pass  # ikon bulunamazsa varsayilan kalir
        root.geometry("%dx%d" % self.window_size())  # pencereli moda donunce bu boyut
        root.minsize(W // 2, H // 2)
        self.fullscreen = True
        root.attributes("-fullscreen", True)
        self.canvas = tk.Canvas(root, width=W, height=H, bg="black", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda event: self.draw())
        root.bind("<Key>", self.on_key)
        root.bind("<Motion>", self.on_motion)
        root.bind("<ButtonPress>", self.on_motion)
        root.bind("<MouseWheel>", self.on_wheel)
        self.canvas.bind("<Leave>", self.on_leave)
        self.hide_cursor()  # menu acilirken imlec gizli baslar
        root.focus_force()
        self.draw()
        root.after(400, self.open_menu)

    def hide_cursor(self):
        self.cursor_job = None
        self.canvas.config(cursor="none")

    def on_motion(self, event):
        """Mouse oynayinca imlec gelir ve altindaki oyun secilir; sol tik oyunu acar."""
        pos = (event.x_root, event.y_root)
        if pos == self.mouse_pos and event.type != tk.EventType.ButtonPress:
            return  # gercek hareket yok (pencere olaylari sahte Motion uretebilir)
        self.mouse_pos = pos
        self.canvas.config(cursor="")
        if self.cursor_job:
            self.root.after_cancel(self.cursor_job)
        self.cursor_job = self.root.after(int(CURSOR_HIDE_SECONDS * 1000), self.hide_cursor)
        self.pointer = (event.x, event.y)
        self.mouse_active = True
        target = self.point_at()
        if event.type == tk.EventType.ButtonPress and event.num == 1 and target is not None:
            self.play()

    def game_under(self, pointer):
        """Imlecin altindaki oyunun sirasi; yoksa None."""
        if pointer is None or not self.rows:
            return None
        width, height = self.target.size
        x = (pointer[0] - (self.center[0] - width // 2)) * W / width
        y = (pointer[1] - (self.center[1] - height // 2)) * H / height
        return next((index for index, (left, top, right, bottom) in self.rows.items()
                     if left <= x < right and top <= y < bottom), None)

    def menu_idle(self):
        """Menu ekranda duruyor mu (gecis, oyun ve about sayfasi yok)."""
        return self.ready and not (self.process or self.about_open or self.old is not None)

    def point_at(self):
        """Mouse'un altindaki oyunu secer, rengi aninda degisir ve mouse ustundeyken sabit kalir."""
        if not self.menu_idle():
            return None
        target = self.game_under(self.pointer)
        if target is None:
            self.release_hover()
            return None
        if target != self.hover_row:
            self.release()  # onceki oyun kendi suresiyle soner, digerleri etkilenmez
            self.hover_row = target
            self.index = target
            self.light(target, time.monotonic() + HOLD_MOUSE)
        return target

    def release(self):
        """Mouse'un tuttugu oyunu serbest birakir: HOLD_MOUSE sonra sonmeye baslar."""
        if self.hover_row is not None:
            row = self.hover_row  # sure hover basladigi andan sayilir, ayrilinca uzamaz
            if row in self.levels:
                self.lit_until[row] = min(self.lit_until[row], time.monotonic() + HOLD_MOUSE)
            self.hover_row = None

    def release_hover(self):
        if self.hover_row is not None:
            self.release()
            self.start_glow()

    def on_leave(self, event):
        self.pointer = None
        self.release_hover()

    def on_wheel(self, event):
        """Tekerlek yukari: sonraki sayfa, asagi: onceki sayfa."""
        if self.process or self.about_open or not self.ready or not self.games:
            return
        if self.wheel * event.delta < 0:
            self.wheel = 0  # yon degisti
        self.wheel += event.delta
        notches = int(self.wheel / WHEEL_NOTCH)
        if not notches:
            return  # dokunmatik yuzeyler kucuk adimlarla yollar
        self.wheel -= notches * WHEEL_NOTCH
        self.pointer = (event.x, event.y)
        self.mouse_active = True
        before = self.index // PER_PAGE
        for _ in range(abs(notches)):
            self.index = jump_page(self.games, self.index, 1 if notches > 0 else -1)
        if self.index // PER_PAGE != before:
            self.draw()

    # --- secim rengi: her oyunun kendi zamanlayicisi var ---
    def light(self, index, until):
        """Oyunu aninda renklendirir; `until` ani gecince sonmeye baslar."""
        for other in [i for i in self.levels if i != index]:  # biri yanınca diğerleri anında söner
            del self.levels[other]
            self.lit_until.pop(other, None)
            self.paint_glow(other)
        self.levels[index] = 1.0
        self.lit_until[index] = until
        self.start_glow()

    def flash(self):
        """Klavyeyle secilen oyun renklenir; HOLD_KEY sonra soner."""
        self.release()  # mouse'un tuttugu oyun varsa o da normal suresine doner
        self.light(self.index, time.monotonic() + HOLD_KEY)

    def select(self, index):
        """Klavyeyle ayni sayfa icinde secim: sayfayi yeniden cizmeden renk degisir."""
        self.index = index
        if self.old is None:
            self.flash()
        else:
            self.flash_pending = True

    def reset_glow(self):
        """Butun renkleri siler (sayfa degisti, oyun acildi vb.)."""
        self.stop_glow()
        self.levels = {}
        self.lit_until = {}
        self.hover_row = None
        self.glow_items = {}
        self.glow_photos = {}
        self.painted = {}

    def start_glow(self):
        self.stop_glow()
        self.glow_time = time.monotonic()
        self.glow()

    def stop_glow(self):
        if self.glow_job:
            self.root.after_cancel(self.glow_job)
            self.glow_job = None

    def glow(self):
        self.glow_job = None
        now = time.monotonic()
        step = (now - self.glow_time) / FADE_SECONDS
        self.glow_time = now
        for index in list(self.levels):
            if now < self.lit_until[index]:
                self.levels[index] = 1.0
            else:
                level = self.levels[index] - step
                if level > 0:
                    self.levels[index] = level
                else:
                    del self.levels[index]
                    del self.lit_until[index]
            self.paint_glow(index)
        if self.levels:
            self.glow_job = self.root.after(16, self.glow)

    def paint_glow(self, index):
        """Sadece o satirin kucuk parcasini gunceller, tam ekranda da hizlidir."""
        level = self.levels.get(index, 0.0)
        box = self.rows.get(index)
        if box is None or level <= 0:
            item = self.glow_items.pop(index, None)
            if item:
                self.canvas.delete(item)
            self.glow_photos.pop(index, None)
            self.painted.pop(index, None)
            return
        if self.painted.get(index) == (level, self.phase):
            return  # renk ayni, tekrar cizmeye gerek yok
        self.painted[index] = (level, self.phase)
        width, height = self.target.size
        area = (int(box[0] * width / W), int(box[1] * height / H),
                math.ceil(box[2] * width / W), math.ceil(box[3] * height / H))
        target, lit = self.phases[self.phase] if self.phases else (self.target, self.lit)
        patch = Image.blend(target.crop(area), lit.crop(area), level)
        self.glow_photos[index] = ImageTk.PhotoImage(patch)
        item = self.glow_items.get(index)
        if item:
            self.canvas.itemconfig(item, image=self.glow_photos[index])
        else:
            x = self.center[0] - width // 2 + area[0]
            y = self.center[1] - height // 2 + area[1]
            self.glow_items[index] = self.canvas.create_image(
                x, y, image=self.glow_photos[index], anchor="nw")

    def start_crawl(self):
        self.stop_crawl()
        if self.game_filter:
            self.crawl_job = self.root.after(round(CRAWL_SECONDS * 1000), self.crawl)

    def stop_crawl(self):
        if self.crawl_job:
            self.root.after_cancel(self.crawl_job)
            self.crawl_job = None

    def crawl(self):
        """Filtre dalgalanmasi: sayfanin iki faz resmi arasinda gecer (sadece bosta calisir)."""
        self.crawl_job = None
        if self.process or self.job or self.photo is None:
            return
        self.phase ^= 1
        if self.about_open:
            if self.about is None:
                return
            image = self.about.pages[self.phase % len(self.about.pages)]
        elif self.phases:
            image = self.phases[self.phase][0]
        else:
            return
        if (self.photo.width(), self.photo.height()) == image.size:
            self.photo.paste(image)
        self.painted.clear()  # parlayan satirlarin parcalari yeni fazla yeniden cizilir
        for index in list(self.levels):
            self.paint_glow(index)
        self.crawl_job = self.root.after(round(CRAWL_SECONDS * 1000), self.crawl)

    def window_size(self):
        """Pencereli modun varsayilan boyutu: ekran yuksekliginin %76'si kadar, 4:3."""
        height = max(H, int(self.root.winfo_screenheight() * WINDOW_RATIO))
        return height * 4 // 3, height

    def center_window(self):
        """Pencereyi varsayilan boyutta ekranin tam ortasina koyar."""
        self.root.update_idletasks()
        width, height = self.window_size()
        x = max(0, (self.root.winfo_screenwidth() - width) // 2)
        y = max(0, (self.root.winfo_screenheight() - height) // 2)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def open_menu(self):
        self.ready = True
        self.draw()

    # Her sey 640x480'e gore yerlestirilir; esnek modda sayfa pencereyi doldurur
    def background(self, page, size):
        if not self.backgrounds:
            return Image.new("RGB", size, "#ffbb22")
        number = page % len(self.backgrounds)  # resimler bitince basa sarar
        if not self.cache or self.cache[:2] != (number, size):
            self.cache = (number, size, self.backgrounds[number].resize(size, Image.LANCZOS))
        return self.cache[2].copy()

    def render(self, page, size, lit=False):
        """Bir sayfayi arkaplani ve yazilariyla tek resim yapar; lit: oyun adlari secim renginde."""
        image = self.background(page, size)
        pen = ImageDraw.Draw(image)
        scale = size[0] / W
        self.rows = {}

        def text(x, y, value, pixels, kind="title", fill=TEXT_COLOR):
            font = load_font(kind, max(1, round(pixels * scale)))
            pen.text((x * scale, y * scale), value, fill=fill, font=font, anchor="lm")
            return pen.textlength(value, font=font) / scale

        text(56, 89, "GAME MENU", 29)
        if not any(game is not None for game in self.games):
            text(85, 145, "'Roms' klasörüne .nes at, launcher'ı yeniden aç.", 18)
        start = page * PER_PAGE
        for row, game in enumerate(self.games[start:start + PER_PAGE]):
            if game is None:  # listede var ama Roms'ta olmayan oyunun yeri bos kalir
                continue
            number = start + row + 1
            name = title(game, number)
            if len(name) > 24:
                name = name[:23] + "…"
            y = ROW_TOP + row * ROW_HEIGHT
            length = text(84, y, f"{row + 1}.{name}", 22, "list", SELECT_COLOR if lit else TEXT_COLOR)
            half = ROW_HEIGHT / 2
            self.rows[number - 1] = (81, y - half, 87 + length, y + half)
        text(60, 411, f"PAGE {page + 1}", 22)
        return image

    def page_image(self, page, size, lit):
        # sayfa hep 4:3 cizilir, esnek modda istenen boyuta stretch edilir
        wide_side = max(size[0], round(size[1] * W / H))
        drawn = (wide_side, max(1, round(wide_side * H / W)))
        image = self.render(page, drawn, lit)
        if drawn != size:
            image = image.resize(size, Image.BICUBIC)
        return ntsc(image) if self.game_filter else [image]

    def draw(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width <= 1 or height <= 1:  # pencere henuz olusmadi
            width, height = W, H
        if self.wide:  # esnek: pencere ne boyuttaysa o
            size = (width, height)
        else:
            scale = min(width / W, height / H)
            size = (max(1, round(W * scale)), max(1, round(H * scale)))
        self.center = (width // 2, height // 2)
        if not self.ready or self.process:  # acilista ve oyun acikken bos ekran
            self.old = self.source = None
            self.stop_crawl()
            self.reset_glow()
            self.rows = {}
            self.flash_pending = True
            self.show_frame(Image.new("RGB", size, BLANK))
            return
        page = "about" if self.about_open else self.index // PER_PAGE
        new_page = page != self.page
        if new_page and self.source:  # gecis bitmeden yenisi: ekrandaki yarim hal alta alinir
            self.frame = wipe(self.old, self.target, self.edge / self.target.height)
        if self.about_open:
            key = (size, self.wide)
            if self.about is None or self.about_key != key:
                self.about = About(self.about_assets, size, self.wide, self.game_filter)
                self.about_key = key
            self.rows = {}
            self.target = self.about.still(self.angle)
            self.phases = None
        else:
            shots = self.page_image(page, size, False)
            lits = self.page_image(page, size, True)  # yazilarin kirmizi hali: secilince bu belirir
            self.target, self.lit = shots[0], lits[0]
            self.phases = list(zip(shots, lits))
        if new_page:  # acilista ve sayfa degisince gecis baslar
            self.fade = "about" in (page, self.page)  # about'a girerken/cikarken sayfalar birbirine erir
            self.page = page
            self.old = self.frame or Image.new("RGB", size, BLANK)
            self.started = None  # resimler hazir olunca saat baslar
            self.reset_glow()  # yeni sayfada mouse'un altindaki oyun gecis bitince secilir
            self.flash_pending = True
        self.source = None
        self.animate()

    def animate(self):
        """Gecisi oynatir. Her karede sadece yeni inen serit kopyalanir, tam ekranda da akicidir."""
        if self.job:
            self.root.after_cancel(self.job)
            self.job = None
        self.stop_spin()
        self.stop_glow()
        self.stop_crawl()
        if self.old is None:
            self.finish()
            return
        if self.old.size != self.target.size:  # gecis sirasinda boyut degisti
            self.old = self.old.resize(self.target.size)
        width, height = self.target.size
        progress = 0.0
        if self.started is not None:
            progress = (time.monotonic() - self.started) / (FADE_PAGE_SECONDS if self.fade else WIPE_SECONDS)
        if progress >= 1:
            self.old = self.source = None
            self.finish()
            return
        if self.fade:
            self.fade_step(max(progress, 0.0))
            self.job = self.root.after(8, self.animate)
            return
        edge = round(height * max(progress, 0))
        if self.source is None:  # hazirlik: alttaki ve ustteki resim bir kere olusturulur
            self.show_frame(wipe(self.old, self.target, progress))
            self.source = ImageTk.PhotoImage(self.target)
            self.edge = edge
            if self.started is None:
                self.started = time.monotonic()
        elif edge > self.edge:
            self.root.tk.call(str(self.photo), "copy", str(self.source),
                              "-from", 0, self.edge, width, edge, "-to", 0, self.edge)
            self.edge = edge
        self.job = self.root.after(8, self.animate)

    def fade_step(self, progress):
        """Eski sayfa silinerek yeni sayfaya dogru erir (siyaha inmeden)."""
        fresh = self.started is None  # ilk karede tuvali temizle (donen disk de gider)
        if fresh:
            self.started = time.monotonic()
        image = Image.blend(self.old.convert("RGB"), self.target.convert("RGB"), min(progress, 1.0))
        self.frame = image  # gecis yarida kesilirse buradan devam eder
        if not fresh and self.photo is not None and (self.photo.width(), self.photo.height()) == image.size:
            self.photo.paste(image)  # yeni resim olusturmaktan hizlidir
        else:
            self.show_frame(image)

    def finish(self):
        """Gecis bitti: sayfayi goster; about sayfasinda diski dondur, menude secimi yak."""
        self.show_frame(self.target)
        self.phase = 0
        self.start_crawl()
        if self.about_open:
            self.start_spin()
            return
        if self.flash_pending:
            self.flash_pending = False
            # mouse kullaniliyorsa ve bir oyunun uzerinde duruyorsa o secilir
            if not (self.mouse_active and self.point_at() is not None):
                self.flash()
        else:  # boyut degisti vb.: renk kaldigi yerden devam eder
            self.start_glow()

    def toggle_about(self):
        if not self.about_open:
            if self.about_assets is None:
                self.about_assets = load_about(ABOUT)
            if self.about_assets is None:
                return  # gorseller yoksa sayfa acilmaz
            self.angle = 0.0
        elif self.spin_job:  # kapanis gecisi diskin o anki halinden baslar
            self.frame = self.about.still(self.angle)
        self.stop_spin()
        self.about_open = not self.about_open
        self.root.title(ABOUT_TITLE if self.about_open else APP_NAME)

    def start_spin(self):
        x = self.center[0] - self.target.width // 2 + self.about.origin[0]
        y = self.center[1] - self.target.height // 2 + self.about.origin[1]
        self.disc_photo = ImageTk.PhotoImage(self.about.frame(self.angle, self.phase))
        self.canvas.create_image(x, y, image=self.disc_photo, anchor="nw")
        now = time.monotonic()
        self.spin_origin = now - self.angle / SPIN_DEGREES
        self.next_frame = now
        self.spin()

    def spin(self):
        self.angle = (time.monotonic() - self.spin_origin) * SPIN_DEGREES % 360
        self.disc_photo.paste(self.about.frame(self.angle, self.phase))
        # kareler sabit araliklarla planlanir; yetisemezse birikme yapmaz
        now = time.monotonic()
        self.next_frame = max(self.next_frame + 1 / SPIN_FPS, now)
        self.spin_job = self.root.after(max(1, round((self.next_frame - now) * 1000)), self.spin)

    def stop_spin(self):
        if self.spin_job:
            self.root.after_cancel(self.spin_job)
            self.spin_job = None

    def show_frame(self, image):
        self.frame = image
        self.photo = ImageTk.PhotoImage(image)  # referans tutulmazsa resim kaybolur
        self.canvas.delete("all")
        self.glow_items = {}
        self.glow_photos = {}
        self.painted = {}
        self.canvas.create_image(*self.center, image=self.photo, anchor="center")

    def on_key(self, event):
        if self.process:  # oyun acikken menu tus dinlemez
            return
        key = event.keysym
        if (key == "F10" and self.ready) or (self.about_open and key == "Escape"):
            self.toggle_about()
            self.draw()
            return "break"  # Windows'un F10 menu davranisi devreye girmesin
        if self.about_open and key != "F11":
            return
        self.controls.refresh()
        action = self.controls.action(key)
        self.mouse_active = False
        steps = {"Up": -1, "Down": 1}
        pages = {"Left": -1, "Right": 1}
        target = None
        if action in steps:
            target = step_game(self.games, self.index, steps[action])
        elif action in pages:  # sayfa degisince hep ilk oyun secilir
            target = jump_page(self.games, self.index, pages[action])
        elif action == "launch":
            self.play()
            return
        elif event.char and event.char in "0123456789":
            # 1-9 o sayfadaki oyunu secer, 0 onuncu oyun
            row = (int(event.char) - 1) % PER_PAGE
            wanted = self.index // PER_PAGE * PER_PAGE + row
            if wanted < len(self.games) and self.games[wanted] is not None:
                target = wanted
        elif key == "F11":
            self.fullscreen = not self.fullscreen
            self.root.attributes("-fullscreen", self.fullscreen)
            if not self.fullscreen:
                self.center_window()
        elif key == "Escape":
            self.root.destroy()
            return
        if target is not None:
            if self.ready and target // PER_PAGE == self.index // PER_PAGE:
                self.select(target)
                return
            self.index = target
        self.draw()

    def play(self):
        if not self.games or self.games[self.index] is None or self.process:
            return
        if not EMULATOR.is_file():
            messagebox.showerror("Hata", f"Mesen.exe bulunamadı:\n{EMULATOR}")
            return
        # launcher pencereliyse oyun da ayni yer ve boyutta acilir
        self.game_rect = None if self.fullscreen else window_rect(self.root)
        options = ["/fullscreen"] if self.fullscreen else []
        # 16:9 modunda oyun sadece tam ekranda genis, pencereli modda hep 4:3
        # Mesen bu ayari kaydettigi icin her seferinde acikca yollaniyor
        aspect = "Widescreen" if self.wide and self.fullscreen else "Standard"
        options.append(f"--video.aspectRatio={aspect}")
        # filtre de her seferinde acikca yollanir: Mesen son ayari hatirlar, kapaliysa eski efekt kalmasin
        options.append(f"--video.videoFilter={MESEN_FILTER if self.game_filter else 'None'}")
        set_mesen_filter(self.game_filter)
        self.cover()
        try:
            self.process = subprocess.Popen(
                [str(EMULATOR), *options, str(self.games[self.index])], cwd=str(BASE))
        except OSError as error:
            self.uncover()
            messagebox.showerror("Hata", f"Oyun açılamadı:\n{error}")
            return
        self.game_name = title(self.games[self.index], self.index + 1)
        self.escape_was_down = escape_down()
        self.leaving = None  # Esc ile cikis basladiysa zamani
        if self.job:
            self.root.after_cancel(self.job)
            self.job = None
        self.draw()
        self.root.after(30, self.watch)

    def cover(self):
        """Oyuna girip cikarken pencere gecisleri gorunmesin diye siyah perde."""
        self.uncover()
        curtain = tk.Toplevel(self.root, bg="black", cursor="none")
        curtain.overrideredirect(True)
        if self.game_rect:
            x, y, width, height = self.game_rect
        else:
            x, y = 0, 0
            width, height = curtain.winfo_screenwidth(), curtain.winfo_screenheight()
        curtain.geometry(f"{width}x{height}+{x}+{y}")
        curtain.attributes("-topmost", True)
        self.root.update_idletasks()
        curtain.update()  # emulator baslamadan once ekrana cizilsin
        self.curtain = curtain
        self.covered_at = time.monotonic()
        self.ready_at = None  # oyun penceresi yerine oturdugu an

    def uncover(self):
        if self.curtain:
            self.curtain.destroy()
            self.curtain = None

    def check_curtain(self):
        now = time.monotonic()
        if self.game_rect:
            # Mesen acilirken boyutunu kendi degistirebilir, perde kalkana kadar tekrarla
            ready = place_game_window(self.process.pid, self.game_rect)
        else:
            ready = game_is_fullscreen(self.process.pid)
        if ready and self.ready_at is None:
            self.ready_at = now
        settled = self.ready_at is not None and now - self.ready_at >= SETTLE_SECONDS
        if settled or now - self.covered_at >= CURTAIN_SECONDS:
            self.root.withdraw()  # oyun yerine oturdu, launcher tamamen gizlensin
            focus_game(self.process.pid)
            self.uncover()
        else:
            self.curtain.lift()  # Mesen ustune cikmasin

    def watch(self):
        pressed = escape_down()
        if self.process.poll() is None:
            rename_game_window(self.process.pid, self.game_name)  # Mesen geri yazarsa yine degisir
            if pressed and not self.escape_was_down:
                if self.leaving is None:
                    self.cover()  # once perde, sonra kapatma: masaustu gorunmez
                    self.leaving = time.monotonic()
                close_windows(self.process.pid)
            elif self.leaving is not None:
                if time.monotonic() - self.leaving >= CLOSE_SECONDS:
                    self.leaving = None
                    self.uncover()
            elif self.curtain:
                self.check_curtain()
        elif not pressed:  # Esc birakilmadan donersek menu de kapanir
            self.process = None
            self.show()
            return
        self.escape_was_down = pressed
        self.root.after(30 if self.curtain else 100, self.watch)

    def drop(self, curtain):
        if self.curtain is curtain:  # bu arada yeni perde acildiysa ona dokunma
            self.uncover()
            self.grab_focus()  # perde kalkinca odak baska yere kacmasin

    def grab_focus(self):
        if self.process:  # bu arada yeni oyun acildiysa odak onda kalsin
            return
        force_foreground(self.root)
        self.root.focus_force()

    def show(self):
        self.controls.refresh()
        self.mouse_active = False
        self.mouse_pos = self.root.winfo_pointerxy()
        self.hide_cursor()  # menuye donunce de mouse oynamadikca gizli
        self.root.deiconify()  # oyun sirasinda simge durumuna alindiysa geri getirir
        self.root.lift()
        self.draw()
        self.root.update()  # pencere ekrana gelmeden odak verilemez
        self.grab_focus()
        if self.curtain:  # menu cizilip pencere oturduktan sonra perde kalkar
            self.curtain.lift()
            self.root.after(int(RETURN_SECONDS * 1000), self.drop, self.curtain)


if __name__ == "__main__":
    ROMS.mkdir(exist_ok=True)
    if sys.platform == "win32":
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # yuksek DPI ekranda bulanik gorunmesin
        except (AttributeError, OSError):
            pass
        ctypes.windll.winmm.timeBeginPeriod(1)  # zamanlayici 15 ms yerine 1 ms hassas olsun: animasyon akar
    window = tk.Tk()
    Launcher(window)
    window.mainloop()
"""Retro oyun menüsü: 'Roms' klasöründeki .nes dosyalarını listeler, emülatörde açar."""
import configparser
import json
import math
import os
import re
import subprocess
import sys
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from tkinter import messagebox

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageStat, ImageTk

# exe olarak derlenince roms ve emulator exe'nin yaninda dursun
BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ROMS = BASE / "Roms"
# ikon ve about gorselleri exe'nin icine gomulur, derlenince gecici klasorden okunur
ASSETS = Path(getattr(sys, "_MEIPASS", BASE))
ICON = ASSETS / "icon.ico"
ABOUT = ASSETS / "about"
APP_NAME = "Super Game VCD 300"
SPIN_DEGREES = 90      # about sayfasinda diskin saniyedeki donus acisi
DISC_FILL = 0.94       # diskin sayfa yuksekligine orani
SPIN_FPS = 60          # donus animasyonunun hedef kare hizi
WORKERS = max(1, min(4, os.cpu_count() or 1))  # diski dondururken kullanilan cekirdek sayisi
EMULATOR = BASE / "Mesen.exe"
BACKGROUNDS = BASE / "Backgrounds"  # 1.jpg, 2.jpg ... sayfa sirasiyla doner
PAGES_FILE = BASE / "pages.txt"  # sayfa sayfa oyun listesi; listede olmayan romlar en sondaki sayfalara eklenir
CONFIG_FILE = BASE / "settings.ini"  # yoksa ilk acilista olusturulur
CONFIG_TEMPLATE = """; Super Game VCD 300 ayarlari
; Degistirince launcher'i yeniden ac.

[ayarlar]
; default = pages.txt'deki hazir oyun listesi ve sirasi
; custom  = Roms klasorundeki butun oyunlar alfabetik sirayla
List = default

; 4:3  = orijinal goruntu
; 16:9 = menu ekrani/pencereyi doldurur; oyunlar tam ekranda 16:9, pencerede 4:3
AspectRatio = 4:3

; on  = oyunlar Mesen'in NTSC (blargg) filtresiyle acilir
; off = filtre yok, duz goruntu
Filter = off
"""
# Listede ayni oyunun farkli yazilmis halleri: rom hangisiyle adlandirilmissa ikisi de onu acar
NAME_ALIASES = (
    ("Dhexdes", "Dhexbian"), ("Gleimos", "Geimos"), ("Gygroone", "Gyrgroone"),
    ("Star Solider", "Star Soldier"), ("Toco", "Toko"), ("Maijang2", "Mahjong"),
)
PER_PAGE = 10
W, H = 640, 480
WIPE_SECONDS = 0.7  # sayfa gecis suresi; buyutursen efekt yavaslar
FADE_PAGE_SECONDS = 0.6  # about sayfasinin erime (crossfade) suresi
ABOUT_TITLE = "made by d4"  # about acikken pencere basligi
BLANK = "black"  # acilistaki bos ekran
SETTLE_SECONDS = 0.5   # oyun yerine oturduktan sonra perdenin bekleme suresi
CURTAIN_SECONDS = 4.0  # oyun penceresi algilanamazsa perde en gec bu surede kalkar
RETURN_SECONDS = 0.3   # oyundan donerken menu hazirlanana kadar perdenin bekleme suresi
CLOSE_SECONDS = 2.0    # emulator kapanmazsa (soru penceresi vb.) cikis perdesi bu surede kalkar
CURSOR_HIDE_SECONDS = 2.0  # menude mouse bu kadar durursa imlec gizlenir
TEXT_COLOR = "#111111"
SELECT_COLOR = "#c00000"   # secili oyunun yazisi
FADE_SECONDS = 0.25        # rengin sonme suresi (belirme aninda olur)
WINDOW_RATIO = 0.76         # pencereli modda pencere yuksekligi / ekran yuksekligi
HOLD_MOUSE = 2.0           # mouse ile secilen satir bu kadar sonra sonmeye baslar
HOLD_KEY = 1.5             # klavye ile secilen satir bu kadar sonra sonmeye baslar
ROW_TOP, ROW_HEIGHT = 133, 26  # listedeki ilk satirin ortasi ve satir araligi
WHEEL_NOTCH = 120          # Windows'ta tekerlegin bir tik degeri
# Menu tuslari Mesen'in ayar dosyasindan (NES, 1. oyuncu) okunur; Mesen'de degisince burada da degisir
SETTINGS = EMULATOR.with_name("settings.json")
# Bu pad dugmelerinden herhangi biri menuden oyunu baslatir (istemediklerini listeden sil)
LAUNCH_BUTTONS = ("Start", "A", "B", "TurboA", "TurboB")
# Ayar dosyasi yoksa ya da okunamazsa kullanilir (Mesen'in tus kodlari)
DEFAULT_PAD = {"Up": 24, "Down": 26, "Left": 23, "Right": 25,
               "Start": 6, "A": 62, "B": 44, "TurboA": 67, "TurboB": 69}
# Ilk bulunan font kullanilir: once Windows, sonra Linux karsiligi
FONTS = {
    "title": ("arialbd.ttf", "LiberationSans-Bold.ttf"),
    "list": ("timesbd.ttf", "LiberationSerif-Bold.ttf"),
}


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


def norm(name):
    """Eslesme icin ad: parantezli etiketler gider, buyuk/kucuk harf ve isaretler onemsiz."""
    name = re.sub(r"\s*(\([^)]*\)|\[[^\]]*\])", "", name)
    return re.sub(r"[^0-9a-z]", "", name.lower())


def read_pages(path):
    """pages.txt -> her sayfa icin PER_PAGE uzunlugunda ad listesi (olmayan yer None)."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return []
    pages, current = {}, None
    for line in text.splitlines():
        match = re.match(r"\s*PAGE\s+(\d+)\s*$", line, re.I)
        if match:
            current = int(match.group(1))
            pages.setdefault(current, [None] * PER_PAGE)
            continue
        match = re.match(r"\s*(\d+)\s*[.)]\s*(.+?)\s*$", line)
        if match and current and 1 <= int(match.group(1)) <= PER_PAGE:
            pages[current][int(match.group(1)) - 1] = match.group(2)
    return [pages.get(n, [None] * PER_PAGE) for n in range(1, max(pages, default=0) + 1)]


def load_games(folder, pages_file=PAGES_FILE):
    """Menu sirasi: pages.txt'deki sayfalar aynen gelir, listede olmayan romlar bunlardan sonra eklenir.

    Roms klasorunde bulunamayan oyunun yeri None kalir, boylece sonraki sayfalar kaymaz.
    pages.txt yoksa eski gibi butun romlar siralanip dizilir.
    """
    roms = load_files(folder, (".nes",))
    layout = read_pages(pages_file)
    if not layout:
        return roms
    by_key = {}
    for rom in roms:
        by_key.setdefault(norm(rom.stem), rom)
    groups = {}
    for group in NAME_ALIASES:
        keys = {norm(name) for name in group}
        for key in keys:
            groups[key] = keys

    def find(name):
        key = norm(name)
        for candidate in (key, *sorted(groups.get(key, ()))):
            if candidate in by_key:
                return by_key[candidate]
        return None

    games, used = [], set()
    for page in layout:
        for name in page:
            rom = find(name) if name else None
            games.append(rom)
            if rom is not None:
                used.add(rom)
    games.extend(rom for rom in roms if rom not in used)  # yeni oyunlar listenin bittigi yerden baslar
    return games


def load_settings(path):
    """settings.ini'yi okur. Dosya ya da deger bozuksa default'a doner."""
    if not path.exists():
        try:
            path.write_text(CONFIG_TEMPLATE, encoding="utf-8")
        except OSError:
            pass
    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";", "#"))
    try:
        parser.read_string(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, configparser.Error):
        parser = configparser.ConfigParser()

    def value(key):
        return parser.get("ayarlar", key, fallback="").strip().lower()

    return {"custom": value("list") == "custom", "wide": value("aspectratio") == "16:9",
            "filter": value("filter") in ("on", "true", "1", "yes")}


MESEN_FILTER = "NtscBlargg"  # Mesen'in ayar dosyasindaki "NTSC (blargg)" adi


def set_mesen_filter(on):
    """Mesen'in kendi ayar dosyasindaki video filtresini ac/kapat (komut satiri ayari yetmeyebiliyor)."""
    home = Path.home()
    for path in (EMULATOR.parent / "settings.json", home / "Documents" / "Mesen2" / "settings.json",
                 home / "OneDrive" / "Documents" / "Mesen2" / "settings.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            video = next(v for k, v in data.items() if k.lower() == "video" and isinstance(v, dict))
        except (OSError, ValueError, StopIteration, AttributeError):
            continue
        key = next((k for k in video if k.lower() == "videofilter"), "VideoFilter")
        old = video.get(key)
        # sayi olarak saklanmissa sayi (0 yok, 1 NTSC blargg), yoksa enum adi yazilir
        new = (1 if on else 0) if isinstance(old, int) and not isinstance(old, bool) else (MESEN_FILTER if on else "None")
        if old == new:
            continue
        video[key] = new
        try:
            path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError:
            pass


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


@lru_cache(maxsize=32)
def load_font(kind, pixels):
    for name in FONTS[kind]:
        try:
            return ImageFont.truetype(name, pixels)
        except OSError:
            pass
    return ImageFont.load_default(pixels)


def wipe(old, new, progress):
    """Yeni sayfa ustten asagiya eskisinin ustunu kaplar. progress: 0..1"""
    frame = old.copy()
    edge = round(new.height * min(max(progress, 0), 1))
    if edge:
        frame.paste(new.crop((0, 0, new.width, edge)), (0, 0))
    return frame


def step_game(games, index, step):
    """Bos yerleri atlayarak yukari/asagi gider; bastan sona sarar."""
    for _ in range(len(games)):
        index = (index + step) % len(games)
        if games[index] is not None:
            break
    return index


def first_game(games, start=0):
    """start'tan itibaren ilk dolu yer; yoksa 0."""
    return next((i for i in range(start, len(games)) if games[i] is not None), 0)


def jump_page(games, index, step):
    """Sayfa degistirir, o sayfadaki ilk oyunu secer; tamamen bos sayfalari atlar."""
    count = (len(games) + PER_PAGE - 1) // PER_PAGE
    page = index // PER_PAGE
    for _ in range(count):
        page = (page + step) % count
        start = page * PER_PAGE
        for i in range(start, min(start + PER_PAGE, len(games))):
            if games[i] is not None:
                return i
    return index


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


def game_is_fullscreen(pid):
    """Emulatorun ana ekrani kaplayan bir penceresi var mi? (sadece Windows)"""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    width, height = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    found = []

    def visit(window, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(window):
            r = wintypes.RECT()
            user32.GetWindowRect(window, ctypes.byref(r))
            if r.left <= 0 and r.top <= 0 and r.right >= width and r.bottom >= height:
                found.append(window)
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return bool(found)


def window_rect(root):
    """Launcher penceresinin cerceve dahil (x, y, genislik, yukseklik) degeri."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        r = wintypes.RECT()
        window = user32.GetAncestor(root.winfo_id(), 2)  # GA_ROOT
        if user32.GetWindowRect(window, ctypes.byref(r)):
            return r.left, r.top, r.right - r.left, r.bottom - r.top
    return root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height()


def place_game_window(pid, rect):
    """Emulatorun ana penceresini verilen yere ve boyuta getirir. Bulursa True."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found = []

    def visit(window, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        # sahibi olmayan gorunur pencere = ana pencere (diyaloglar elenir)
        if (owner.value == pid and user32.IsWindowVisible(window)
                and not user32.GetWindow(window, 4)):
            r = wintypes.RECT()
            user32.GetWindowRect(window, ctypes.byref(r))
            found.append(((r.right - r.left) * (r.bottom - r.top), window))
        return True

    user32.EnumWindows(callback_type(visit), 0)
    if not found:
        return False
    window = max(found, key=lambda item: item[0])[1]
    if user32.IsZoomed(window):
        user32.ShowWindow(window, 9)  # buyutulmusse once normale al
    user32.SetWindowPos(window, None, *rect, 0x0004 | 0x0010)  # sira ve odak degismesin
    return True


def key_names():
    """Mesen 2'nin tus kodlari (Avalonia Key listesi) -> Tk keysym adlari."""
    names = {
        2: ("BackSpace",), 3: ("Tab",), 6: ("Return", "KP_Enter"), 13: ("Escape",),
        18: ("space",), 19: ("Prior",), 20: ("Next",), 21: ("End",), 22: ("Home",),
        23: ("Left",), 24: ("Up",), 25: ("Right",), 26: ("Down",),
        31: ("Insert",), 32: ("Delete",),
        116: ("Shift_L",), 117: ("Shift_R",), 118: ("Control_L",), 119: ("Control_R",),
        120: ("Alt_L",), 121: ("Alt_R",),
        140: ("semicolon",), 141: ("equal", "plus"), 142: ("comma",), 143: ("minus",),
        144: ("period",), 145: ("slash",), 146: ("grave",), 149: ("bracketleft",),
        150: ("backslash",), 151: ("bracketright",), 152: ("apostrophe",),
    }
    numpad = ("KP_Insert", "KP_End", "KP_Down", "KP_Next", "KP_Left",
              "KP_Begin", "KP_Right", "KP_Home", "KP_Up", "KP_Prior")  # NumLock kapaliyken
    for i in range(10):
        names[34 + i] = (str(i),)  # ust siradaki rakamlar
        names[74 + i] = (f"KP_{i}", numpad[i])  # numpad rakamlari
    for i in range(26):
        names[44 + i] = (chr(97 + i),)  # A-Z, Tk'de kucuk harf gelir
    for i in range(12):
        names[90 + i] = (f"F{i + 1}",)
    return names


KEY_NAMES = key_names()


class Controls:
    """Menu tuslarini Mesen'in settings.json dosyasindaki 1. oyuncu ayarindan okur."""

    def __init__(self, path):
        self.path = path
        self.mtime = None
        self.keys = {}  # Tk keysym -> "Up" / "Down" / "Left" / "Right" / "launch"
        self.refresh()

    @staticmethod
    def build(mappings):
        keys = {}
        for mapping in mappings:
            for button in ("Up", "Down", "Left", "Right", *LAUNCH_BUTTONS):
                action = button if button in ("Up", "Down", "Left", "Right") else "launch"
                for name in KEY_NAMES.get(mapping.get(button), ()):
                    keys.setdefault(name, action)  # ayni tus iki yerde varsa ilki kazanir
        return keys

    def refresh(self):
        """Ayar dosyasi degistiyse tuslari yeniden okur (Mesen'de degisiklik anlik yansir)."""
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = None
        if mtime is not None and mtime == self.mtime:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            keys = self.build([data["Nes"]["Port1"][f"Mapping{n}"] for n in range(1, 5)])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            if self.keys and mtime is not None:
                return  # Mesen yazarken yarim okunduysa eskiler kalir, sonraki tusta tekrar denenir
            keys = {}
        self.mtime = mtime
        self.keys = keys or self.build([DEFAULT_PAD])

    def action(self, keysym):
        return self.keys.get(keysym) or self.keys.get(keysym.lower())


def focus_game(pid):
    """Klavye ve pad girisi oyunda kalsin diye emulator penceresini one alir."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(window, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if (owner.value == pid and user32.IsWindowVisible(window)
                and not user32.GetWindow(window, 4)):
            user32.SetForegroundWindow(window)
            return False
        return True

    user32.EnumWindows(callback_type(visit), 0)


def force_foreground(root):
    """Windows odagi vermek istemese de launcher penceresini aktif pencere yapar."""
    if sys.platform != "win32":
        return
    import ctypes
    user32 = ctypes.windll.user32
    window = user32.GetAncestor(root.winfo_id(), 2)  # GA_ROOT
    ours = ctypes.windll.kernel32.GetCurrentThreadId()
    active = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
    # aktif pencerenin girdi kuyruguna gecici baglanmak odak kilidini asar
    attached = bool(active and active != ours and user32.AttachThreadInput(ours, active, True))
    user32.mouse_event(0x0001, 0, 0, 0, 0)  # sifir piksellik hareket: "son girdi bizde"
    user32.BringWindowToTop(window)
    user32.SetForegroundWindow(window)
    if attached:
        user32.AttachThreadInput(ours, active, False)


def load_about(folder):
    """About sayfasinin gorsellerini hazirlar. Eksik ya da bozuksa None."""
    try:
        background = Image.open(folder / "background.jpg").convert("RGB")
        disc = Image.open(folder / "disc.webp").convert("RGBA")
        label = Image.open(folder / "d4.png").convert("RGBA")
    except OSError:
        return None
    # saydam yerler koyu renkle doldurulur, donerken kenarda beyaz sacak olmaz
    filled = Image.new("RGB", disc.size, (30, 30, 34))
    filled.paste(disc, (0, 0), disc)
    return background, filled, disc.getchannel("A"), label


def shifted(image, dx):
    """Resmi sagda dx piksel kaydirir; acilan sol serit kenar sutunuyla dolar."""
    if dx <= 0:
        return image
    moved = ImageChops.offset(image, dx, 0)
    edge = image.crop((0, 0, 1, image.height)).resize((dx, image.height))
    moved.paste(edge, (0, 0))
    return moved


def ntsc(image):
    """Eski TV (NTSC) taklidi: renkler yatayda bulanip saga kayar, hafif hayalet; yazi okunur kalir."""
    image = image.convert("RGB")
    width, height = image.size
    scale = width / W
    luma, blue, red = image.convert("YCbCr").split()
    narrow = max(2, round(width / 7))

    def chroma(channel):
        soft = channel.resize((narrow, height), Image.BILINEAR).resize((width, height), Image.BICUBIC)
        return shifted(soft, round(6 * scale))

    luma = luma.filter(ImageFilter.Kernel((3, 3), [0, 0, 0, 1, 2, 1, 0, 0, 0], 4))
    out = Image.merge("YCbCr", (luma, chroma(blue), chroma(red))).convert("RGB")
    return Image.blend(out, shifted(out, max(1, round(3 * scale))), 0.18)


def overlay_lut(blend):
    """Photoshop "overlay" karisiminin tek renk kanali icin tablosu."""
    return [round(2 * base * blend / 255) if base < 128
            else round(255 - 2 * (255 - base) * (255 - blend) / 255) for base in range(256)]


class About:
    """Arkada donen disk, ortada sabit D4 yazisi."""

    # verilen gorsellerden olculen degerler (disc.webp pikseli)
    PIVOT = (601.5, 605.5)       # diskin ortasindaki deligin merkezi (donme merkezi)
    REFERENCE = 1191             # d4.png'nin cizildigi ornekte disk capi
    LABEL_CENTER = (207.6, 179.9)  # d4.png icinde "D4" ortasi; buyutursen yazi sola / yukari kayar
    pool = None

    def __init__(self, assets, size, wide, retro=False):
        background, filled, mask, label = assets
        if not wide:  # 16:9 arkaplanin ortasi 4:3 olarak kirpilir
            width = round(background.height * W / H)
            left = (background.width - width) // 2
            background = background.crop((left, 0, left + width, background.height))
        self.page = background.resize(size, Image.LANCZOS)
        if retro:
            self.page = ntsc(self.page)
        diameter = min(size) * DISC_FILL
        scale = diameter / filled.width
        disc_size = (max(1, round(filled.width * scale)), max(1, round(filled.height * scale)))
        self.disc = filled.resize(disc_size, Image.LANCZOS)
        if retro:  # disk donmeden once filtrelenir: kareler basina filtre maliyeti olmaz
            self.disc = ntsc(self.disc)
        self.mask = mask.resize(disc_size, Image.LANCZOS)
        self.pivot = (self.PIVOT[0] * scale, self.PIVOT[1] * scale)
        self.origin = ((size[0] - disc_size[0]) // 2, (size[1] - disc_size[1]) // 2)
        x, y = self.origin
        self.under = self.page.crop((x, y, x + disc_size[0], y + disc_size[1]))
        label_scale = diameter / self.REFERENCE
        self.label = label.resize(
            (max(1, round(label.width * label_scale)),
             max(1, round(label.height * label_scale))), Image.LANCZOS)
        # overlay karisimi: koyu zemin acik yaziyla parlar, dokusu altindan gorunur
        self.label_alpha = self.label.getchannel("A")
        self.label_luts = [overlay_lut(channel) for channel in self.label_color(self.label)]
        self.label_pos = (round(self.pivot[0] - self.LABEL_CENTER[0] * label_scale),
                          round(self.pivot[1] - self.LABEL_CENTER[1] * label_scale))

    def rotate(self, angle):
        """Diski saat yonunde dondurur; yatay seritlere bolup cekirdeklere paylastirir."""
        radians = math.radians(angle % 360)
        cos, sin = math.cos(radians), math.sin(radians)
        cx, cy = self.pivot
        a, b, d, e = cos, sin, -sin, cos
        c = cx - a * cx - b * cy
        f = cy - d * cx - e * cy
        width, height = self.disc.size
        edges = [height * i // WORKERS for i in range(WORKERS + 1)]

        def strip(i):
            top = edges[i]
            return self.disc.transform((width, edges[i + 1] - top), Image.AFFINE,
                                       (a, b, c + b * top, d, e, f + e * top), Image.BILINEAR)

        if WORKERS == 1:
            return strip(0)
        if About.pool is None:
            About.pool = ThreadPoolExecutor(WORKERS)
        turned = Image.new("RGB", self.disc.size)
        for top, part in zip(edges, About.pool.map(strip, range(WORKERS))):
            turned.paste(part, (0, top))
        return turned

    def frame(self, angle):
        """Diskin bulundugu karenin verilen acidaki hali."""
        image = self.under.copy()
        image.paste(self.rotate(angle), (0, 0), self.mask)
        x, y = self.label_pos
        under = image.crop((x, y, x + self.label.width, y + self.label.height))
        blended = under.point(self.label_luts[0] + self.label_luts[1] + self.label_luts[2])
        image.paste(blended, self.label_pos, self.label_alpha)
        return image

    @staticmethod
    def label_color(label):
        """Yazinin rengi: tam opak piksellerin ortalamasi."""
        solid = label.getchannel("A").point(lambda value: 255 if value > 200 else 0)
        stat = ImageStat.Stat(label.convert("RGB"), solid if solid.getbbox() else None)
        return [round(value) for value in stat.mean]

    def still(self, angle):
        """Gecis efekti icin sayfanin tamami."""
        image = self.page.copy()
        image.paste(self.frame(angle), self.origin)
        return image


def set_window_icon(window):
    """Oyun penceresinin (ve gorev cubugunun) Mesen simgesini launcher ikonuyla degistirir."""
    if sys.platform != "win32" or not ICON.exists():
        return
    import ctypes
    user32 = ctypes.windll.user32
    user32.LoadImageW.restype = ctypes.c_void_p
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
    # (WM_SETICON turu, sistem olcusu): 0 = kucuk (baslik cubugu), 1 = buyuk (alt+tab, gorev cubugu)
    for kind, metric in ((0, 49), (1, 11)):
        size = user32.GetSystemMetrics(metric)
        icon = user32.LoadImageW(None, str(ICON), 1, size, size, 0x10)  # IMAGE_ICON, dosyadan yukle
        if icon:
            user32.SendMessageW(window, 0x0080, kind, icon)


def rename_game_window(pid, name):
    """Emulatorun "MesenCE - Oyun" basligini sadece oyun adina cevirir."""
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
            text = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(window, text, 512)
            if text.value.startswith("Mesen"):  # ayar ve diyalog pencerelerine dokunma
                user32.SetWindowTextW(window, name)
                set_window_icon(window)
        return True

    user32.EnumWindows(callback_type(visit), 0)


class Launcher:
    def __init__(self, root):
        self.root = root
        settings = load_settings(CONFIG_FILE)  # liste, goruntu orani, oyun filtresi
        self.wide = settings["wide"]
        self.game_filter = settings["filter"]
        self.games = load_files(ROMS, (".nes",)) if settings["custom"] else load_games(ROMS)
        self.controls = Controls(SETTINGS)
        self.index = first_game(self.games)
        self.backgrounds = load_backgrounds(BACKGROUNDS)
        self.cache = None  # (resim no, boyut, hazir resim)
        self.page = None  # ekrandaki sayfa
        self.ready = False  # pencere oturana kadar siyah ekran
        self.frame = None  # su an gosterilen resim
        self.photo = None
        self.old = None  # gecis sirasinda alttaki resim
        self.started = 0.0
        self.source = None  # gecis sirasinda ustten inen yeni sayfa (Tk resmi)
        self.edge = 0  # yeni sayfanin indigi satir
        self.job = None
        self.about_assets = None  # ilk F10'da yuklenir
        self.about = None  # about sayfasi acikken About nesnesi
        self.about_open = False
        self.fade = False  # su anki gecis kararip belirme mi (degilse serit)
        self.spin_job = None
        self.angle = 0.0  # diskin su anki acisi
        self.process = None
        self.curtain = None  # oyun acilirken ustte duran siyah perde
        self.cursor_job = None  # imleci gizleyecek zamanlayici
        self.mouse_pos = root.winfo_pointerxy()  # gercek hareket fark edilsin diye
        self.pointer = None  # imlecin canvas uzerindeki yeri
        self.mouse_active = False  # son kullanilan mouse mu (klavye degil)
        self.wheel = 0  # birikmis tekerlek hareketi
        self.rows = {}  # ekrandaki oyunlarin yazi kutulari (640x480'e gore)
        self.lit = None  # sayfanin butun yazilari secim renginde hali
        self.levels = {}  # oyun sirasi -> renk gorunurlugu (0..1), sonmekte olanlar dahil
        self.lit_until = {}  # oyun sirasi -> rengin sabit kalacagi an
        self.hover_row = None  # mouse'un uzerinde durdugu oyun
        self.glow_time = 0.0
        self.glow_job = None
        self.glow_items = {}  # oyun sirasi -> canvas ogesi
        self.glow_photos = {}  # resimler silinmesin diye tutulur
        self.painted = {}  # oyun sirasi -> son cizilen seviye
        self.flash_pending = True  # sayfa ekrana gelince secim yansin
        root.title(APP_NAME)
        try:
            root.iconbitmap(default=str(ICON))
        except tk.TclError:
            pass  # ikon bulunamazsa varsayilan kalir
        root.geometry("%dx%d" % self.window_size())  # pencereli moda donunce bu boyut
        root.minsize(W // 2, H // 2)
        self.fullscreen = True
        root.attributes("-fullscreen", True)
        self.canvas = tk.Canvas(root, width=W, height=H, bg="black", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda event: self.draw())
        root.bind("<Key>", self.on_key)
        root.bind("<Motion>", self.on_motion)
        root.bind("<ButtonPress>", self.on_motion)
        root.bind("<MouseWheel>", self.on_wheel)
        self.canvas.bind("<Leave>", self.on_leave)
        self.hide_cursor()  # menu acilirken imlec gizli baslar
        root.focus_force()
        self.draw()
        root.after(400, self.open_menu)

    def hide_cursor(self):
        self.cursor_job = None
        self.canvas.config(cursor="none")

    def on_motion(self, event):
        """Mouse oynayinca imlec gelir ve altindaki oyun secilir; sol tik oyunu acar."""
        pos = (event.x_root, event.y_root)
        if pos == self.mouse_pos and event.type != tk.EventType.ButtonPress:
            return  # gercek hareket yok (pencere olaylari sahte Motion uretebilir)
        self.mouse_pos = pos
        self.canvas.config(cursor="")
        if self.cursor_job:
            self.root.after_cancel(self.cursor_job)
        self.cursor_job = self.root.after(int(CURSOR_HIDE_SECONDS * 1000), self.hide_cursor)
        self.pointer = (event.x, event.y)
        self.mouse_active = True
        target = self.point_at()
        if event.type == tk.EventType.ButtonPress and event.num == 1 and target is not None:
            self.play()

    def game_under(self, pointer):
        """Imlecin altindaki oyunun sirasi; yoksa None."""
        if pointer is None or not self.rows:
            return None
        width, height = self.target.size
        x = (pointer[0] - (self.center[0] - width // 2)) * W / width
        y = (pointer[1] - (self.center[1] - height // 2)) * H / height
        return next((index for index, (left, top, right, bottom) in self.rows.items()
                     if left <= x < right and top <= y < bottom), None)

    def menu_idle(self):
        """Menu ekranda duruyor mu (gecis, oyun ve about sayfasi yok)."""
        return self.ready and not (self.process or self.about_open or self.old is not None)

    def point_at(self):
        """Mouse'un altindaki oyunu secer, rengi aninda degisir ve mouse ustundeyken sabit kalir."""
        if not self.menu_idle():
            return None
        target = self.game_under(self.pointer)
        if target is None:
            self.release_hover()
            return None
        if target != self.hover_row:
            self.release()  # onceki oyun kendi suresiyle soner, digerleri etkilenmez
            self.hover_row = target
            self.index = target
            self.light(target, time.monotonic() + HOLD_MOUSE)
        return target

    def release(self):
        """Mouse'un tuttugu oyunu serbest birakir: HOLD_MOUSE sonra sonmeye baslar."""
        if self.hover_row is not None:
            row = self.hover_row  # sure hover basladigi andan sayilir, ayrilinca uzamaz
            if row in self.levels:
                self.lit_until[row] = min(self.lit_until[row], time.monotonic() + HOLD_MOUSE)
            self.hover_row = None

    def release_hover(self):
        if self.hover_row is not None:
            self.release()
            self.start_glow()

    def on_leave(self, event):
        self.pointer = None
        self.release_hover()

    def on_wheel(self, event):
        """Tekerlek yukari: sonraki sayfa, asagi: onceki sayfa."""
        if self.process or self.about_open or not self.ready or not self.games:
            return
        if self.wheel * event.delta < 0:
            self.wheel = 0  # yon degisti
        self.wheel += event.delta
        notches = int(self.wheel / WHEEL_NOTCH)
        if not notches:
            return  # dokunmatik yuzeyler kucuk adimlarla yollar
        self.wheel -= notches * WHEEL_NOTCH
        self.pointer = (event.x, event.y)
        self.mouse_active = True
        before = self.index // PER_PAGE
        for _ in range(abs(notches)):
            self.index = jump_page(self.games, self.index, 1 if notches > 0 else -1)
        if self.index // PER_PAGE != before:
            self.draw()

    # --- secim rengi: her oyunun kendi zamanlayicisi var ---
    def light(self, index, until):
        """Oyunu aninda renklendirir; `until` ani gecince sonmeye baslar."""
        for other in [i for i in self.levels if i != index]:  # biri yanınca diğerleri anında söner
            del self.levels[other]
            self.lit_until.pop(other, None)
            self.paint_glow(other)
        self.levels[index] = 1.0
        self.lit_until[index] = until
        self.start_glow()

    def flash(self):
        """Klavyeyle secilen oyun renklenir; HOLD_KEY sonra soner."""
        self.release()  # mouse'un tuttugu oyun varsa o da normal suresine doner
        self.light(self.index, time.monotonic() + HOLD_KEY)

    def select(self, index):
        """Klavyeyle ayni sayfa icinde secim: sayfayi yeniden cizmeden renk degisir."""
        self.index = index
        if self.old is None:
            self.flash()
        else:
            self.flash_pending = True

    def reset_glow(self):
        """Butun renkleri siler (sayfa degisti, oyun acildi vb.)."""
        self.stop_glow()
        self.levels = {}
        self.lit_until = {}
        self.hover_row = None
        self.glow_items = {}
        self.glow_photos = {}
        self.painted = {}

    def start_glow(self):
        self.stop_glow()
        self.glow_time = time.monotonic()
        self.glow()

    def stop_glow(self):
        if self.glow_job:
            self.root.after_cancel(self.glow_job)
            self.glow_job = None

    def glow(self):
        self.glow_job = None
        now = time.monotonic()
        step = (now - self.glow_time) / FADE_SECONDS
        self.glow_time = now
        for index in list(self.levels):
            if now < self.lit_until[index]:
                self.levels[index] = 1.0
            else:
                level = self.levels[index] - step
                if level > 0:
                    self.levels[index] = level
                else:
                    del self.levels[index]
                    del self.lit_until[index]
            self.paint_glow(index)
        if self.levels:
            self.glow_job = self.root.after(16, self.glow)

    def paint_glow(self, index):
        """Sadece o satirin kucuk parcasini gunceller, tam ekranda da hizlidir."""
        level = self.levels.get(index, 0.0)
        box = self.rows.get(index)
        if box is None or level <= 0:
            item = self.glow_items.pop(index, None)
            if item:
                self.canvas.delete(item)
            self.glow_photos.pop(index, None)
            self.painted.pop(index, None)
            return
        if self.painted.get(index) == level:
            return  # renk ayni, tekrar cizmeye gerek yok
        self.painted[index] = level
        width, height = self.target.size
        area = (int(box[0] * width / W), int(box[1] * height / H),
                math.ceil(box[2] * width / W), math.ceil(box[3] * height / H))
        patch = Image.blend(self.target.crop(area), self.lit.crop(area), level)
        self.glow_photos[index] = ImageTk.PhotoImage(patch)
        item = self.glow_items.get(index)
        if item:
            self.canvas.itemconfig(item, image=self.glow_photos[index])
        else:
            x = self.center[0] - width // 2 + area[0]
            y = self.center[1] - height // 2 + area[1]
            self.glow_items[index] = self.canvas.create_image(
                x, y, image=self.glow_photos[index], anchor="nw")

    def window_size(self):
        """Pencereli modun varsayilan boyutu: ekran yuksekliginin %76'si kadar, 4:3."""
        height = max(H, int(self.root.winfo_screenheight() * WINDOW_RATIO))
        return height * 4 // 3, height

    def center_window(self):
        """Pencereyi varsayilan boyutta ekranin tam ortasina koyar."""
        self.root.update_idletasks()
        width, height = self.window_size()
        x = max(0, (self.root.winfo_screenwidth() - width) // 2)
        y = max(0, (self.root.winfo_screenheight() - height) // 2)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def open_menu(self):
        self.ready = True
        self.draw()

    # Her sey 640x480'e gore yerlestirilir; esnek modda sayfa pencereyi doldurur
    def background(self, page, size):
        if not self.backgrounds:
            return Image.new("RGB", size, "#ffbb22")
        number = page % len(self.backgrounds)  # resimler bitince basa sarar
        if not self.cache or self.cache[:2] != (number, size):
            self.cache = (number, size, self.backgrounds[number].resize(size, Image.LANCZOS))
        return self.cache[2].copy()

    def render(self, page, size, lit=False):
        """Bir sayfayi arkaplani ve yazilariyla tek resim yapar; lit: oyun adlari secim renginde."""
        image = self.background(page, size)
        pen = ImageDraw.Draw(image)
        scale = size[0] / W
        self.rows = {}

        def text(x, y, value, pixels, kind="title", fill=TEXT_COLOR):
            font = load_font(kind, max(1, round(pixels * scale)))
            pen.text((x * scale, y * scale), value, fill=fill, font=font, anchor="lm")
            return pen.textlength(value, font=font) / scale

        text(56, 89, "GAME MENU", 29)
        if not any(game is not None for game in self.games):
            text(85, 145, "No games found on 'Roms' folder.", 18)
        start = page * PER_PAGE
        for row, game in enumerate(self.games[start:start + PER_PAGE]):
            if game is None:  # listede var ama Roms'ta olmayan oyunun yeri bos kalir
                continue
            number = start + row + 1
            name = title(game, number)
            if len(name) > 24:
                name = name[:23] + "…"
            y = ROW_TOP + row * ROW_HEIGHT
            length = text(84, y, f"{row + 1}.{name}", 22, "list", SELECT_COLOR if lit else TEXT_COLOR)
            half = ROW_HEIGHT / 2
            self.rows[number - 1] = (81, y - half, 87 + length, y + half)
        text(60, 411, f"PAGE {page + 1}", 22)
        return image

    def page_image(self, page, size, lit):
        # sayfa hep 4:3 cizilir, esnek modda istenen boyuta stretch edilir
        wide_side = max(size[0], round(size[1] * W / H))
        drawn = (wide_side, max(1, round(wide_side * H / W)))
        image = self.render(page, drawn, lit)
        if drawn != size:
            image = image.resize(size, Image.BICUBIC)
        return ntsc(image) if self.game_filter else image

    def draw(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width <= 1 or height <= 1:  # pencere henuz olusmadi
            width, height = W, H
        if self.wide:  # esnek: pencere ne boyuttaysa o
            size = (width, height)
        else:
            scale = min(width / W, height / H)
            size = (max(1, round(W * scale)), max(1, round(H * scale)))
        self.center = (width // 2, height // 2)
        if not self.ready or self.process:  # acilista ve oyun acikken bos ekran
            self.old = self.source = None
            self.reset_glow()
            self.rows = {}
            self.flash_pending = True
            self.show_frame(Image.new("RGB", size, BLANK))
            return
        page = "about" if self.about_open else self.index // PER_PAGE
        new_page = page != self.page
        if new_page and self.source:  # gecis bitmeden yenisi: ekrandaki yarim hal alta alinir
            self.frame = wipe(self.old, self.target, self.edge / self.target.height)
        if self.about_open:
            key = (size, self.wide)
            if self.about is None or self.about_key != key:
                self.about = About(self.about_assets, size, self.wide, self.game_filter)
                self.about_key = key
            self.rows = {}
            self.target = self.about.still(self.angle)
        else:
            self.target = self.page_image(page, size, False)
            self.lit = self.page_image(page, size, True)  # yazilarin kirmizi hali: secilince bu belirir
        if new_page:  # acilista ve sayfa degisince gecis baslar
            self.fade = "about" in (page, self.page)  # about'a girerken/cikarken sayfalar birbirine erir
            self.page = page
            self.old = self.frame or Image.new("RGB", size, BLANK)
            self.started = None  # resimler hazir olunca saat baslar
            self.reset_glow()  # yeni sayfada mouse'un altindaki oyun gecis bitince secilir
            self.flash_pending = True
        self.source = None
        self.animate()

    def animate(self):
        """Gecisi oynatir. Her karede sadece yeni inen serit kopyalanir, tam ekranda da akicidir."""
        if self.job:
            self.root.after_cancel(self.job)
            self.job = None
        self.stop_spin()
        self.stop_glow()
        if self.old is None:
            self.finish()
            return
        if self.old.size != self.target.size:  # gecis sirasinda boyut degisti
            self.old = self.old.resize(self.target.size)
        width, height = self.target.size
        progress = 0.0
        if self.started is not None:
            progress = (time.monotonic() - self.started) / (FADE_PAGE_SECONDS if self.fade else WIPE_SECONDS)
        if progress >= 1:
            self.old = self.source = None
            self.finish()
            return
        if self.fade:
            self.fade_step(max(progress, 0.0))
            self.job = self.root.after(8, self.animate)
            return
        edge = round(height * max(progress, 0))
        if self.source is None:  # hazirlik: alttaki ve ustteki resim bir kere olusturulur
            self.show_frame(wipe(self.old, self.target, progress))
            self.source = ImageTk.PhotoImage(self.target)
            self.edge = edge
            if self.started is None:
                self.started = time.monotonic()
        elif edge > self.edge:
            self.root.tk.call(str(self.photo), "copy", str(self.source),
                              "-from", 0, self.edge, width, edge, "-to", 0, self.edge)
            self.edge = edge
        self.job = self.root.after(8, self.animate)

    def fade_step(self, progress):
        """Eski sayfa silinerek yeni sayfaya dogru erir (siyaha inmeden)."""
        fresh = self.started is None  # ilk karede tuvali temizle (donen disk de gider)
        if fresh:
            self.started = time.monotonic()
        image = Image.blend(self.old.convert("RGB"), self.target.convert("RGB"), min(progress, 1.0))
        self.frame = image  # gecis yarida kesilirse buradan devam eder
        if not fresh and self.photo is not None and (self.photo.width(), self.photo.height()) == image.size:
            self.photo.paste(image)  # yeni resim olusturmaktan hizlidir
        else:
            self.show_frame(image)

    def finish(self):
        """Gecis bitti: sayfayi goster; about sayfasinda diski dondur, menude secimi yak."""
        self.show_frame(self.target)
        if self.about_open:
            self.start_spin()
            return
        if self.flash_pending:
            self.flash_pending = False
            # mouse kullaniliyorsa ve bir oyunun uzerinde duruyorsa o secilir
            if not (self.mouse_active and self.point_at() is not None):
                self.flash()
        else:  # boyut degisti vb.: renk kaldigi yerden devam eder
            self.start_glow()

    def toggle_about(self):
        if not self.about_open:
            if self.about_assets is None:
                self.about_assets = load_about(ABOUT)
            if self.about_assets is None:
                return  # gorseller yoksa sayfa acilmaz
            self.angle = 0.0
        elif self.spin_job:  # kapanis gecisi diskin o anki halinden baslar
            self.frame = self.about.still(self.angle)
        self.stop_spin()
        self.about_open = not self.about_open
        self.root.title(ABOUT_TITLE if self.about_open else APP_NAME)

    def start_spin(self):
        x = self.center[0] - self.target.width // 2 + self.about.origin[0]
        y = self.center[1] - self.target.height // 2 + self.about.origin[1]
        self.disc_photo = ImageTk.PhotoImage(self.about.frame(self.angle))
        self.canvas.create_image(x, y, image=self.disc_photo, anchor="nw")
        now = time.monotonic()
        self.spin_origin = now - self.angle / SPIN_DEGREES
        self.next_frame = now
        self.spin()

    def spin(self):
        self.angle = (time.monotonic() - self.spin_origin) * SPIN_DEGREES % 360
        self.disc_photo.paste(self.about.frame(self.angle))
        # kareler sabit araliklarla planlanir; yetisemezse birikme yapmaz
        now = time.monotonic()
        self.next_frame = max(self.next_frame + 1 / SPIN_FPS, now)
        self.spin_job = self.root.after(max(1, round((self.next_frame - now) * 1000)), self.spin)

    def stop_spin(self):
        if self.spin_job:
            self.root.after_cancel(self.spin_job)
            self.spin_job = None

    def show_frame(self, image):
        self.frame = image
        self.photo = ImageTk.PhotoImage(image)  # referans tutulmazsa resim kaybolur
        self.canvas.delete("all")
        self.glow_items = {}
        self.glow_photos = {}
        self.painted = {}
        self.canvas.create_image(*self.center, image=self.photo, anchor="center")

    def on_key(self, event):
        if self.process:  # oyun acikken menu tus dinlemez
            return
        key = event.keysym
        if (key == "F10" and self.ready) or (self.about_open and key == "Escape"):
            self.toggle_about()
            self.draw()
            return "break"  # Windows'un F10 menu davranisi devreye girmesin
        if self.about_open and key != "F11":
            return
        self.controls.refresh()
        action = self.controls.action(key)
        self.mouse_active = False
        steps = {"Up": -1, "Down": 1}
        pages = {"Left": -1, "Right": 1}
        target = None
        if action in steps:
            target = step_game(self.games, self.index, steps[action])
        elif action in pages:  # sayfa degisince hep ilk oyun secilir
            target = jump_page(self.games, self.index, pages[action])
        elif action == "launch":
            self.play()
            return
        elif event.char and event.char in "0123456789":
            # 1-9 o sayfadaki oyunu secer, 0 onuncu oyun
            row = (int(event.char) - 1) % PER_PAGE
            wanted = self.index // PER_PAGE * PER_PAGE + row
            if wanted < len(self.games) and self.games[wanted] is not None:
                target = wanted
        elif key == "F11":
            self.fullscreen = not self.fullscreen
            self.root.attributes("-fullscreen", self.fullscreen)
            if not self.fullscreen:
                self.center_window()
        elif key == "Escape":
            self.root.destroy()
            return
        if target is not None:
            if self.ready and target // PER_PAGE == self.index // PER_PAGE:
                self.select(target)
                return
            self.index = target
        self.draw()

    def play(self):
        if not self.games or self.games[self.index] is None or self.process:
            return
        if not EMULATOR.is_file():
            messagebox.showerror("Hata", f"Mesen.exe bulunamadı:\n{EMULATOR}")
            return
        # launcher pencereliyse oyun da ayni yer ve boyutta acilir
        self.game_rect = None if self.fullscreen else window_rect(self.root)
        options = ["/fullscreen"] if self.fullscreen else []
        # 16:9 modunda oyun sadece tam ekranda genis, pencereli modda hep 4:3
        # Mesen bu ayari kaydettigi icin her seferinde acikca yollaniyor
        aspect = "Widescreen" if self.wide and self.fullscreen else "Standard"
        options.append(f"--video.aspectRatio={aspect}")
        # filtre de her seferinde acikca yollanir: Mesen son ayari hatirlar, kapaliysa eski efekt kalmasin
        options.append(f"--video.videoFilter={MESEN_FILTER if self.game_filter else 'None'}")
        set_mesen_filter(self.game_filter)
        self.cover()
        try:
            self.process = subprocess.Popen(
                [str(EMULATOR), *options, str(self.games[self.index])], cwd=str(BASE))
        except OSError as error:
            self.uncover()
            messagebox.showerror("Hata", f"Oyun açılamadı:\n{error}")
            return
        self.game_name = title(self.games[self.index], self.index + 1)
        self.escape_was_down = escape_down()
        self.leaving = None  # Esc ile cikis basladiysa zamani
        if self.job:
            self.root.after_cancel(self.job)
            self.job = None
        self.draw()
        self.root.after(30, self.watch)

    def cover(self):
        """Oyuna girip cikarken pencere gecisleri gorunmesin diye siyah perde."""
        self.uncover()
        curtain = tk.Toplevel(self.root, bg="black", cursor="none")
        curtain.overrideredirect(True)
        if self.game_rect:
            x, y, width, height = self.game_rect
        else:
            x, y = 0, 0
            width, height = curtain.winfo_screenwidth(), curtain.winfo_screenheight()
        curtain.geometry(f"{width}x{height}+{x}+{y}")
        curtain.attributes("-topmost", True)
        self.root.update_idletasks()
        curtain.update()  # emulator baslamadan once ekrana cizilsin
        self.curtain = curtain
        self.covered_at = time.monotonic()
        self.ready_at = None  # oyun penceresi yerine oturdugu an

    def uncover(self):
        if self.curtain:
            self.curtain.destroy()
            self.curtain = None

    def check_curtain(self):
        now = time.monotonic()
        if self.game_rect:
            # Mesen acilirken boyutunu kendi degistirebilir, perde kalkana kadar tekrarla
            ready = place_game_window(self.process.pid, self.game_rect)
        else:
            ready = game_is_fullscreen(self.process.pid)
        if ready and self.ready_at is None:
            self.ready_at = now
        settled = self.ready_at is not None and now - self.ready_at >= SETTLE_SECONDS
        if settled or now - self.covered_at >= CURTAIN_SECONDS:
            self.root.withdraw()  # oyun yerine oturdu, launcher tamamen gizlensin
            focus_game(self.process.pid)
            self.uncover()
        else:
            self.curtain.lift()  # Mesen ustune cikmasin

    def watch(self):
        pressed = escape_down()
        if self.process.poll() is None:
            rename_game_window(self.process.pid, self.game_name)  # Mesen geri yazarsa yine degisir
            if pressed and not self.escape_was_down:
                if self.leaving is None:
                    self.cover()  # once perde, sonra kapatma: masaustu gorunmez
                    self.leaving = time.monotonic()
                close_windows(self.process.pid)
            elif self.leaving is not None:
                if time.monotonic() - self.leaving >= CLOSE_SECONDS:
                    self.leaving = None
                    self.uncover()
            elif self.curtain:
                self.check_curtain()
        elif not pressed:  # Esc birakilmadan donersek menu de kapanir
            self.process = None
            self.show()
            return
        self.escape_was_down = pressed
        self.root.after(30 if self.curtain else 100, self.watch)

    def drop(self, curtain):
        if self.curtain is curtain:  # bu arada yeni perde acildiysa ona dokunma
            self.uncover()
            self.grab_focus()  # perde kalkinca odak baska yere kacmasin

    def grab_focus(self):
        if self.process:  # bu arada yeni oyun acildiysa odak onda kalsin
            return
        force_foreground(self.root)
        self.root.focus_force()

    def show(self):
        self.controls.refresh()
        self.mouse_active = False
        self.mouse_pos = self.root.winfo_pointerxy()
        self.hide_cursor()  # menuye donunce de mouse oynamadikca gizli
        self.root.deiconify()  # oyun sirasinda simge durumuna alindiysa geri getirir
        self.root.lift()
        self.draw()
        self.root.update()  # pencere ekrana gelmeden odak verilemez
        self.grab_focus()
        if self.curtain:  # menu cizilip pencere oturduktan sonra perde kalkar
            self.curtain.lift()
            self.root.after(int(RETURN_SECONDS * 1000), self.drop, self.curtain)


if __name__ == "__main__":
    ROMS.mkdir(exist_ok=True)
    if sys.platform == "win32":
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # yuksek DPI ekranda bulanik gorunmesin
        except (AttributeError, OSError):
            pass
        ctypes.windll.winmm.timeBeginPeriod(1)  # zamanlayici 15 ms yerine 1 ms hassas olsun: animasyon akar
    window = tk.Tk()
    Launcher(window)
    window.mainloop()
