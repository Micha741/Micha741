"""Barva LED mikrofonu Maono PD200X podle stavu nahrávání (nahrávací studio).

Mikrofon se ovládá přes USB HID stejnými příkazy jako aplikace MAONO Link (popis protokolu: projekt
pd200x od advnpzn, licence MIT). Jen Windows (hid.dll přes ctypes, nic se neinstaluje); bez mikrofonu
nebo mimo Windows se nic nestane. Všechna práce s USB běží v jednom vlákně na pozadí – okno nečeká.
"""
from __future__ import annotations

import queue
import sys
import threading

VID, PID = 0x352F, 0x0104
MIC_MUTE = 0x2022  # 1 = ztlumeno tlačítkem na mikrofonu
RGB_ENABLE, RGB_BRIGHTNESS, RGB_COLOR, LIGHTING_LINKAGE = 0x2036, 0x2037, 0x2038, 0x2039
COLORS = {"white": 0, "red": 1, "orange": 2, "yellow": 3, "green": 4, "cyan": 5, "blue": 6, "purple": 7,
          "rainbow": 8}
# barvy, jak jdou po sobě šipkami ↑ ↓ (off = světlo zhasnuté)
ORDER = ["off", "white", "red", "orange", "yellow", "green", "cyan", "blue", "purple", "rainbow"]
NAMES = {"off": "vypnuto", "white": "bílá", "red": "červená", "orange": "oranžová", "yellow": "žlutá",
         "green": "zelená", "cyan": "azurová", "blue": "modrá", "purple": "fialová", "rainbow": "duha"}
# režim nahrávacího studia → barva (výchozí: nenahrávám = zhasnuto, nahrávám = červená, přehrávám = zelená)
MODES = {"idle": "nenahrávám", "rec": "nahrávám", "play": "přehrávám"}
# mute_rec: tlačítko mute na mikrofonu ovládá nahrávání jako mezerník (odtlumit = nahrávat, ztlumit = stop)
DEFAULTS = {"enabled": True, "idle": "off", "rec": "red", "play": "green", "mute_rec": False}
FLAGS = ("enabled", "mute_rec")


def load_settings(path) -> dict:
    """Nastavení LED (zapnuto, barva pro každý režim) – společné pro všechny hlasy."""
    import json
    from pathlib import Path

    out = dict(DEFAULTS)
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        out.update({k: v for k, v in d.items() if k in DEFAULTS and (k in FLAGS or v in ORDER)})
        for k in FLAGS:
            out[k] = bool(out[k])
    except (OSError, ValueError, AttributeError):
        pass
    return out


def save_settings(path, settings: dict) -> None:
    import json
    from pathlib import Path

    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({k: settings[k] for k in DEFAULTS}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def next_color(name: str, step: int) -> str:
    i = ORDER.index(name) if name in ORDER else 0
    return ORDER[(i + step) % len(ORDER)]


def _checksum(p: bytes | bytearray, end: int) -> int:
    return (-sum(p[1:end])) & 0xFFFF


def command_packet(cmd: int, value: int) -> bytes:
    """Nastavení hodnoty (65 bajtů včetně čísla zprávy 0x4B); mikrofon ho provede hned, bez odpovědi."""
    p = bytearray(65)
    p[0:6] = bytes([0x4B, 0xC4, 0x0B, 0x00, 0x00, 0x03])
    p[6:8] = cmd.to_bytes(2, "little")
    p[8:10] = value.to_bytes(2, "little")
    p[10:12] = _checksum(p, 10).to_bytes(2, "little")
    return bytes(p)


def query_packet(cmd: int) -> bytes:
    p = bytearray(65)
    p[0:6] = bytes([0x4B, 0xC4, 0x09, 0x00, 0x00, 0x04])
    p[6:8] = cmd.to_bytes(2, "little")
    p[8:10] = _checksum(p, 8).to_bytes(2, "little")
    return bytes(p)


def parse_response(raw: bytes) -> tuple[int, int] | None:
    """(příkaz, hodnota) z odpovědi mikrofonu, nebo None (jiná zpráva, např. průběžná hlasitost)."""
    if len(raw) < 12 or raw[1] != 0xC4:
        return None
    if int.from_bytes(raw[10:12], "little") != _checksum(raw, 10):
        return None
    return int.from_bytes(raw[6:8], "little"), int.from_bytes(raw[8:10], "little")


class _WinHid:
    """Jedno otevřené HID rozhraní mikrofonu (Windows)."""

    def __init__(self, path: str):
        import ctypes as C
        from ctypes import wintypes as W

        self.C, self.W = C, W
        self.k32 = C.WinDLL("kernel32", use_last_error=True)
        self.hid = C.WinDLL("hid")
        self.k32.CreateFileW.restype = W.HANDLE
        self.k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
        h = self.k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0, None)  # čtení+zápis, sdílené, OPEN_EXISTING
        if not h or h == C.c_void_p(-1).value:
            raise OSError("mikrofon nejde otevřít")
        self.h = h
        caps = (C.c_ushort * 32)()  # HIDP_CAPS
        pp = C.c_void_p()
        self.in_len = self.out_len = 0
        if self.hid.HidD_GetPreparsedData(W.HANDLE(h), C.byref(pp)):
            try:
                if self.hid.HidP_GetCaps(pp, C.byref(caps)) == 0x110000:  # HIDP_STATUS_SUCCESS
                    self.in_len, self.out_len = caps[2], caps[3]
            finally:
                self.hid.HidD_FreePreparsedData(pp)

    def write(self, data: bytes) -> bool:
        C, W = self.C, self.W
        n = self.out_len or len(data)
        buf = C.create_string_buffer(data[:n].ljust(n, b"\0"), n)
        written = W.DWORD()
        return bool(self.k32.WriteFile(W.HANDLE(self.h), buf, n, C.byref(written), None))

    def read(self, timeout: float = 0.5) -> bytes | None:
        """Jedna zpráva od mikrofonu; po timeoutu se čtení zruší (CancelIoEx)."""
        C, W = self.C, self.W
        n = self.in_len or 65
        buf = C.create_string_buffer(n)
        got = W.DWORD()
        done = threading.Event()
        ok = []

        def run():
            ok.append(bool(self.k32.ReadFile(W.HANDLE(self.h), buf, n, C.byref(got), None)))
            done.set()

        threading.Thread(target=run, daemon=True).start()
        if not done.wait(timeout):
            self.k32.CancelIoEx(W.HANDLE(self.h), None)
            done.wait(0.5)
            return None
        return buf.raw[:got.value] if ok and ok[0] else None

    def close(self):
        self.k32.CloseHandle(self.W.HANDLE(self.h))


def _hid_paths() -> list[str]:
    """Cesty HID rozhraní mikrofonu Maono PD200X (Windows SetupAPI)."""
    import ctypes as C
    import struct
    from ctypes import wintypes as W

    class GUID(C.Structure):
        _fields_ = [("Data1", W.DWORD), ("Data2", W.WORD), ("Data3", W.WORD), ("Data4", C.c_ubyte * 8)]

    class IFDATA(C.Structure):
        _fields_ = [("cbSize", W.DWORD), ("guid", GUID), ("Flags", W.DWORD), ("Reserved", C.c_void_p)]

    setup = C.WinDLL("setupapi", use_last_error=True)
    hid = C.WinDLL("hid")
    setup.SetupDiGetClassDevsW.restype = W.HANDLE
    setup.SetupDiGetClassDevsW.argtypes = [C.c_void_p, W.LPCWSTR, W.HWND, W.DWORD]
    setup.SetupDiEnumDeviceInterfaces.argtypes = [W.HANDLE, C.c_void_p, C.c_void_p, W.DWORD, C.c_void_p]
    setup.SetupDiGetDeviceInterfaceDetailW.argtypes = [W.HANDLE, C.c_void_p, C.c_void_p, W.DWORD, C.c_void_p,
                                                       C.c_void_p]
    setup.SetupDiDestroyDeviceInfoList.argtypes = [W.HANDLE]
    guid = GUID()
    hid.HidD_GetHidGuid(C.byref(guid))
    info = setup.SetupDiGetClassDevsW(C.byref(guid), None, None, 0x02 | 0x10)  # PRESENT | DEVICEINTERFACE
    if not info or info == C.c_void_p(-1).value:
        return []
    want = f"vid_{VID:04x}&pid_{PID:04x}"
    paths = []
    try:
        i = 0
        while True:
            d = IFDATA()
            d.cbSize = C.sizeof(IFDATA)
            if not setup.SetupDiEnumDeviceInterfaces(info, None, C.byref(guid), i, C.byref(d)):
                break
            i += 1
            need = W.DWORD()
            setup.SetupDiGetDeviceInterfaceDetailW(info, C.byref(d), None, 0, C.byref(need), None)
            if not need.value:
                continue
            buf = C.create_string_buffer(need.value)
            struct.pack_into("I", buf, 0, 8 if C.sizeof(C.c_void_p) == 8 else 6)  # cbSize detailu
            if setup.SetupDiGetDeviceInterfaceDetailW(info, C.byref(d), buf, need, None, None):
                path = C.wstring_at(C.addressof(buf) + 4)
                if want in path.lower():
                    paths.append(path)
    finally:
        setup.SetupDiDestroyDeviceInfoList(info)
    return paths


def present() -> bool:
    """Je připojený mikrofon Maono PD200X? (rychlé, nic nemění)"""
    if sys.platform != "win32":
        return False
    try:
        return bool(_hid_paths())
    except Exception:  # noqa: BLE001
        return False


def open_device():
    """Otevřené rozhraní mikrofonu, které přijímá příkazy (65bajtové zprávy), nebo None."""
    if sys.platform != "win32":
        return None
    try:
        paths = _hid_paths()
    except Exception:  # noqa: BLE001 – bez SetupAPI / HID prostě bez LED
        return None
    devs = []
    for path in paths:
        try:
            devs.append(_WinHid(path))
        except OSError:
            continue
    best = next((d for d in devs if d.out_len == 65), devs[0] if devs else None)  # rozhraní pro příkazy
    for d in devs:
        if d is not best:
            d.close()
    return best


class MicLed:
    """Ovládání LED na pozadí: show(stav) jen zařadí změnu, vlákno ji pošle do mikrofonu.

    Na začátku si přečte původní nastavení světla a close() ho vrátí."""

    def __init__(self, opener=open_device):
        self._q: queue.Queue = queue.Queue()
        self.found: bool | None = None  # None = ještě se hledá
        self.on_found = None  # volá se z vlákna na pozadí (bool)
        self.muted: bool | None = None  # tlačítko mute na mikrofonu (None = zatím nevíme)
        self.on_mute = None  # volá se z vlákna na pozadí (bool) při změně
        self._opener = opener
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def show_color(self, name: str):
        """Barva z ORDER; "off" = zhasnout."""
        self._q.put(("color", COLORS.get(name)))  # None = zhasnout

    def close(self):
        self._q.put(("close", None))

    def _query(self, dev, cmd: int) -> int | None:
        if not dev.write(query_packet(cmd)):
            return None
        for _ in range(40):  # mezi tím chodí i průběžná hlasitost – ta se přeskočí
            raw = dev.read(0.3)
            if raw is None:
                return None
            r = parse_response(raw)
            if r and r[0] == cmd:
                return r[1]
        return None

    RETRY_SECONDS = 2.0
    POLL_SECONDS = 0.3   # jak často se ptát na tlačítko mute (ovládá-li nahrávání, ať reaguje hned)

    def _poll_mute(self, dev):
        """Tlačítko mute: ztlumeno = LED zhasne, odtlumeno = zase barva podle stavu."""
        try:
            v = self._query(dev, MIC_MUTE)
        except Exception:  # noqa: BLE001
            v = None
        if v is None:
            return dev
        m = bool(v)
        if m == self.muted:
            return dev
        self.muted = m
        try:
            if m:
                self._write_color(dev, None)
            elif self._has_wanted:
                self._write_color(dev, self._wanted)
        except Exception:  # noqa: BLE001
            pass
        if self.on_mute:
            try:
                self.on_mute(m)
            except Exception:  # noqa: BLE001
                pass
        return dev

    @staticmethod
    def _take_over(dev) -> bool:
        try:
            return bool(dev.write(command_packet(LIGHTING_LINKAGE, 0))  # barvu neřídí ztlumení mikrofonu
                        and dev.write(command_packet(RGB_ENABLE, 1)))
        except Exception:  # noqa: BLE001
            return False

    def _write_color(self, dev, value) -> bool:
        if value is None:  # zhasnout
            self._lit = False
            return bool(dev.write(command_packet(RGB_ENABLE, 0)))
        if not getattr(self, "_lit", True):
            if not dev.write(command_packet(RGB_ENABLE, 1)):
                return False
            self._lit = True
        return bool(dev.write(command_packet(RGB_COLOR, value)))

    def _send_color(self, dev, value):
        """Pošle barvu (None = zhasnout); mikrofon odpojený za chodu → zkusí ho (nejvýš jednou za 2 s) znovu najít."""
        import time

        if dev is not None:
            try:
                if self._write_color(dev, value):
                    return dev
            except Exception:  # noqa: BLE001
                pass
            try:
                dev.close()
            except Exception:  # noqa: BLE001
                pass
            dev = None
        if not self.found or time.monotonic() - getattr(self, "_last_try", 0.0) < self.RETRY_SECONDS:
            return None  # mikrofon nebyl vůbec připojený, nebo se zkoušelo před chvílí
        self._last_try = time.monotonic()
        try:
            dev = self._opener()
        except Exception:  # noqa: BLE001
            dev = None
        if dev is None:
            return None
        if self._take_over(dev):  # znovu zapojený mikrofon
            self._lit = True
            try:
                self._write_color(dev, value)
            except Exception:  # noqa: BLE001
                pass
        return dev

    def _run(self):
        try:
            dev = self._opener()
        except Exception:  # noqa: BLE001
            dev = None
        self.found = dev is not None
        if self.on_found:
            try:
                self.on_found(self.found)
            except Exception:  # noqa: BLE001
                pass
        saved = {}
        if dev is not None:
            for cmd in (RGB_ENABLE, RGB_COLOR, LIGHTING_LINKAGE):
                try:
                    v = self._query(dev, cmd)
                except Exception:  # noqa: BLE001
                    v = None
                if v is not None:
                    saved[cmd] = v
            self._take_over(dev)
        self._lit = True
        self._wanted, self._has_wanted = None, False
        if dev is not None:
            dev = self._poll_mute(dev)
        while True:
            try:
                what, value = self._q.get(timeout=self.POLL_SECONDS)
            except queue.Empty:  # nic nového – podívat se na tlačítko mute
                if dev is not None:
                    dev = self._poll_mute(dev)
                continue
            if what == "close":
                break
            # stačí poslední barva ve frontě (rychlé přepínání)
            while not self._q.empty():
                nxt = self._q.get()
                if nxt[0] == "close":
                    what = "close"
                    break
                value = nxt[1]
            self._wanted, self._has_wanted = value, True
            if not self.muted:  # ztlumený mikrofon nesvítí
                dev = self._send_color(dev, value)
            if what == "close":
                break
        if dev is not None:
            try:
                for cmd in (RGB_COLOR, RGB_ENABLE, LIGHTING_LINKAGE):  # původní nastavení světla zpět
                    if cmd in saved:
                        dev.write(command_packet(cmd, saved[cmd]))
            except Exception:  # noqa: BLE001
                pass
            dev.close()
