"""LED mikrofonu Maono PD200X: zprávy pro USB HID a řízení barvy podle stavu nahrávání."""
import threading

import mic_led


def test_command_packet_layout_and_checksum():
    p = mic_led.command_packet(mic_led.RGB_COLOR, 1)
    assert len(p) == 65 and p[:6] == bytes([0x4B, 0xC4, 0x0B, 0x00, 0x00, 0x03])
    assert p[6:8] == bytes([0x38, 0x20]) and p[8:10] == bytes([1, 0])
    assert (sum(p[1:10]) + int.from_bytes(p[10:12], "little")) & 0xFFFF == 0   # součet i s kontrolou = 0
    q = mic_led.query_packet(mic_led.RGB_COLOR)
    assert q[2] == 0x09 and q[5] == 0x04 and (sum(q[1:8]) + int.from_bytes(q[8:10], "little")) & 0xFFFF == 0


def test_parse_response():
    raw = bytearray(mic_led.command_packet(mic_led.RGB_COLOR, 6)[:64])
    assert mic_led.parse_response(bytes(raw)) == (mic_led.RGB_COLOR, 6)
    raw[10] ^= 0xFF
    assert mic_led.parse_response(bytes(raw)) is None                         # špatný kontrolní součet
    assert mic_led.parse_response(b"\x00" * 64) is None


def test_no_mic_outside_windows():
    import sys
    if sys.platform != "win32":
        assert mic_led.open_device() is None and not mic_led.present()


class FakeDev:
    """Mikrofon: odpovídá na dotazy, zapamatuje si poslané příkazy."""

    def __init__(self):
        self.state = {mic_led.RGB_ENABLE: 1, mic_led.RGB_COLOR: 7, mic_led.LIGHTING_LINKAGE: 1}
        self.sent, self.pending, self.closed = [], [], threading.Event()

    def write(self, data):
        if data[5] == 0x04:                                                    # dotaz
            cmd = int.from_bytes(data[6:8], "little")
            self.pending.append(mic_led.command_packet(0x2034, 5)[:64])        # průběžná hlasitost – přeskočí se
            self.pending.append(mic_led.command_packet(cmd, self.state[cmd])[:64])
        else:
            cmd, v = int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
            self.sent.append((cmd, v))
        return True

    def read(self, timeout=0.5):
        return self.pending.pop(0) if self.pending else None

    def close(self):
        self.closed.set()


def test_led_follows_state_and_restores_original():
    dev = FakeDev()
    led = mic_led.MicLed(opener=lambda: dev)
    for s in ("idle", "rec", "saved", "neznámý"):
        led.show(s)
    led.close()
    assert dev.closed.wait(5)
    c = mic_led.RGB_COLOR
    colors = [v for k, v in dev.sent if k == c]
    assert (mic_led.LIGHTING_LINKAGE, 0) in dev.sent and (mic_led.RGB_ENABLE, 1) in dev.sent
    assert colors[-1] == 7 and colors[:-1] and colors[-2] == mic_led.COLORS["blue"]   # nakonec původní barva
    assert dev.sent[-3:] == [(c, 7), (mic_led.RGB_ENABLE, 1), (mic_led.LIGHTING_LINKAGE, 1)]
    assert led.found


def test_led_without_mic_does_nothing():
    led = mic_led.MicLed(opener=lambda: None)
    led.show("rec")
    led.close()
    led._t.join(5)
    assert led.found is False


def test_led_survives_unplug_and_replug(monkeypatch):
    """Mikrofon odpojený za chodu: nic nespadne; po znovuzapojení se najde a barva se zase posílá."""
    monkeypatch.setattr(mic_led.MicLed, "RETRY_SECONDS", 0.0)
    first, second = FakeDev(), FakeDev()
    devs = [first]
    led = mic_led.MicLed(opener=lambda: devs.pop(0) if devs else None)
    led.show("idle")
    import time
    for _ in range(100):
        if (mic_led.RGB_COLOR, mic_led.COLORS["green"]) in first.sent:
            break
        time.sleep(0.01)
    first.write = lambda data: False                         # odpojeno
    led.show("rec")                                         # chyba zápisu → hledá znovu, zatím nic
    time.sleep(0.1)
    assert first.closed.is_set()
    devs.append(second)                                     # zase zapojeno
    led.show("saved")
    led.close()
    assert second.closed.wait(5)
    assert (mic_led.LIGHTING_LINKAGE, 0) in second.sent
    assert (mic_led.RGB_COLOR, mic_led.COLORS["blue"]) in second.sent
