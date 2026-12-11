"""✂ Střih filmu myší: náhled snímku s políčky (FrameView) a časová osa celého filmu (Timeline).

Časová osa ukazuje kapitoly za sebou v původní délce; vystřižená místa jsou přeškrtnutá. Tažením se označí úsek,
Delete ho vystřihne, pravé tlačítko nabídne titulky, políčka s textem nebo obrázkem, zvuky, přechod a filtr.
Všechny změny jdou přes EditBox (qt_video_edit), který je uloží do strih.json.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

import film
import media
import sounds
import video_edit as ve
from i18n import tr
from qt_common import run_bg


def fmt_time(t: float) -> str:
    t = max(0.0, t)
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:04.1f}".replace(".", ",")


def grab_frame(ff: str, path: Path, t: float, height: int) -> bytes:
    """Jeden snímek videa v čase t (JPEG)."""
    r = subprocess.run([ff, "-loglevel", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-frames:v", "1",
                        "-vf", f"scale=-2:{height}", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "-"],
                       capture_output=True, timeout=30, creationflags=film._NO_WINDOW)
    return r.stdout


def _image(data: bytes) -> QtGui.QImage | None:
    im = QtGui.QImage.fromData(data) if data else QtGui.QImage()
    return None if im.isNull() else im


# ====================================================================== náhled snímku
class FrameView(QtWidgets.QWidget):
    """Snímek filmu v místě kurzoru časové osy; políčka jdou myší posouvat a zvětšovat, dvojklik je upraví."""

    HANDLE = 10

    def __init__(self, box):
        super().__init__()
        self.box = box
        self.image: QtGui.QImage | None = None
        self.sel: int | None = None               # vybrané políčko (index v boxes aktuální kapitoly)
        self._drag = None                         # (režim, index, výchozí bod, původní políčko)
        self._pics: dict[str, QtGui.QImage | None] = {}
        self.setMinimumHeight(120)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.setFixedHeight(200)
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.ClickFocus)
        self.setToolTip(tr("Políčko chyťte myší a posuňte, za roh zvětšíte; dvojklik upraví text nebo obrázek; "
                           "pravé tlačítko = nabídka"))

    # ---------------------------------------------------------------- geometrie
    def img_rect(self) -> QtCore.QRectF:
        w, h = (self.image.width(), self.image.height()) if self.image else (16, 9)
        k = min(self.width() / w, self.height() / h)
        return QtCore.QRectF((self.width() - w * k) / 2, (self.height() - h * k) / 2, w * k, h * k)

    def box_rect(self, b: dict) -> QtCore.QRectF:
        r = self.img_rect()
        return QtCore.QRectF(r.x() + b["x"] * r.width(), r.y() + b["y"] * r.height(), b["w"] * r.width(),
                             b["h"] * r.height())

    def active(self) -> list[int]:
        """Políčka viditelná v místě kurzoru."""
        i, t = self.box.timeline.playhead
        e = self.box.edit_at(i)
        if e is None:
            return []
        return [n for n, b in enumerate(e.boxes) if b["start"] <= t + 0.001 <= b["start"] + b["dur"]]

    def box_at(self, pos: QtCore.QPointF) -> tuple[int | None, bool]:
        e = self.box.edit_at(self.box.timeline.playhead[0])
        for n in reversed(self.active()):
            r = self.box_rect(e.boxes[n])
            corner = QtCore.QRectF(r.right() - self.HANDLE, r.bottom() - self.HANDLE, self.HANDLE * 2,
                                   self.HANDLE * 2)
            if corner.contains(pos):
                return n, True
            if r.contains(pos):
                return n, False
        return None, False

    # ---------------------------------------------------------------- kreslení
    def _pic(self, image: str) -> QtGui.QImage | None:
        t = self.box.track_at(self.box.timeline.playhead[0])
        path = str(ve.resolve_image(image, t.path.parent if t else None))
        if path not in self._pics:
            im = QtGui.QImage(path)
            self._pics[path] = None if im.isNull() else im
        return self._pics[path]

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.fillRect(self.rect(), QtGui.QColor(20, 20, 24))
        r = self.img_rect()
        if self.image is not None:
            p.drawImage(r, self.image)
        else:
            p.fillRect(r, QtGui.QColor(40, 40, 46))
            p.setPen(QtGui.QColor(170, 170, 170))
            p.drawText(r, QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap, self.box.frame_note())
        i, t = self.box.timeline.playhead
        e = self.box.edit_at(i)
        if e is None:
            return
        for n in self.active():
            b = e.boxes[n]
            br = self.box_rect(b)
            if b.get("bg"):
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(0, 0, 0, 140))
                p.drawRoundedRect(br, 4, 4)
            if b["kind"] == "image":
                pic = self._pic(b["image"])
                if pic is not None:
                    s = pic.size().scaled(br.size().toSize(), QtCore.Qt.KeepAspectRatio)
                    p.drawImage(QtCore.QRectF(br.center().x() - s.width() / 2, br.center().y() - s.height() / 2,
                                              s.width(), s.height()), pic)
                else:
                    p.setPen(QtGui.QColor(230, 230, 230))
                    p.drawText(br, QtCore.Qt.AlignCenter, "🖼")
            else:
                self._fit_text(p, br, b["text"] or tr("(dvojklikem napište text)"))
            p.setBrush(QtCore.Qt.NoBrush)
            pen = QtGui.QPen(QtGui.QColor(255, 200, 0) if n == self.sel else QtGui.QColor(255, 255, 255, 120))
            pen.setStyle(QtCore.Qt.SolidLine if n == self.sel else QtCore.Qt.DashLine)
            p.setPen(pen)
            p.drawRect(br)
            if n == self.sel:
                p.fillRect(QtCore.QRectF(br.right() - 5, br.bottom() - 5, 10, 10), QtGui.QColor(255, 200, 0))
        # titulky v tomto místě (z knihy i vlastní)
        subs = [s["text"] for s in e.subs if s["start"] <= t <= s["start"] + s["dur"]]
        subs += [c for a, b, c in self.box.file_subs(i) if a <= t <= b]
        if subs:
            f = p.font()
            f.setPixelSize(max(10, int(r.height() / 14)))
            p.setFont(f)
            tr_ = QtCore.QRectF(r.x() + 8, r.bottom() - r.height() * 0.3, r.width() - 16, r.height() * 0.27)
            p.setPen(QtGui.QColor(0, 0, 0))
            p.drawText(tr_.translated(1, 1), QtCore.Qt.AlignHCenter | QtCore.Qt.AlignBottom | QtCore.Qt.TextWordWrap,
                       "\n".join(subs))
            p.setPen(QtGui.QColor(255, 255, 255))
            p.drawText(tr_, QtCore.Qt.AlignHCenter | QtCore.Qt.AlignBottom | QtCore.Qt.TextWordWrap, "\n".join(subs))

    @staticmethod
    def _fit_text(p: QtGui.QPainter, r: QtCore.QRectF, text: str):
        f = p.font()
        size = max(6, int(r.height() * 0.7))
        flags = QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap
        while size > 6:
            f.setPixelSize(size)
            br = QtGui.QFontMetricsF(f).boundingRect(r.adjusted(4, 2, -4, -2), flags, text)
            if br.height() <= r.height() - 2 and br.width() <= r.width() - 4:
                break
            size = int(size * 0.88)
        f.setPixelSize(size)
        p.setFont(f)
        p.setPen(QtGui.QColor(255, 255, 255))
        p.drawText(r.adjusted(4, 2, -4, -2), flags, text)

    # ---------------------------------------------------------------- myš
    def mousePressEvent(self, ev):
        n, corner = self.box_at(ev.position())
        self.sel = n
        if n is not None:
            self.box.timeline.select_item("boxes", self.box.timeline.playhead[0], n)
        if n is not None and ev.button() == QtCore.Qt.LeftButton:
            b = dict(self.box.edit_at(self.box.timeline.playhead[0]).boxes[n])
            self._drag = ("size" if corner else "move", n, ev.position(), b)
        self.update()

    def mouseMoveEvent(self, ev):
        if self._drag is None:
            n, corner = self.box_at(ev.position())
            self.setCursor(QtCore.Qt.SizeFDiagCursor if corner else QtCore.Qt.SizeAllCursor if n is not None
                           else QtCore.Qt.ArrowCursor)
            return
        mode, n, start, b0 = self._drag
        r = self.img_rect()
        dx, dy = (ev.position().x() - start.x()) / r.width(), (ev.position().y() - start.y()) / r.height()
        e = self.box.edit_at(self.box.timeline.playhead[0])
        b = e.boxes[n]
        if mode == "move":
            b["x"] = min(1 - b0["w"], max(0.0, b0["x"] + dx))
            b["y"] = min(1 - b0["h"], max(0.0, b0["y"] + dy))
        else:
            b["w"] = min(1 - b0["x"], max(0.03, b0["w"] + dx))
            b["h"] = min(1 - b0["y"], max(0.03, b0["h"] + dy))
        self.update()

    def mouseReleaseEvent(self, ev):
        if self._drag is None:
            return
        _mode, n, _start, b0 = self._drag
        self._drag = None
        i = self.box.timeline.playhead[0]
        b = self.box.edit_at(i).boxes[n]
        new = {k: round(b[k], 4) for k in ("x", "y", "w", "h")}
        b.update({k: b0[k] for k in ("x", "y", "w", "h")})       # změnu zapíše EditBox (kvůli „Zpět“)
        if any(abs(new[k] - b0[k]) > 1e-4 for k in new):
            self.box.update_item(i, "boxes", n, **new)

    def mouseDoubleClickEvent(self, ev):
        n, _ = self.box_at(ev.position())
        if n is not None:
            self.box.edit_item(self.box.timeline.playhead[0], "boxes", n)

    def contextMenuEvent(self, ev):
        m = self.menu_at(ev.pos())
        if m is not None:
            m.exec(ev.globalPos())

    def menu_at(self, pos: QtCore.QPoint) -> QtWidgets.QMenu | None:
        i, t = self.box.timeline.playhead
        if self.box.track_at(i) is None or not self.box.isEnabled():
            return None
        n, _ = self.box_at(QtCore.QPointF(pos))
        m = QtWidgets.QMenu(self)
        if n is not None:
            self.sel = n
            self.box.timeline.box_item_menu(m, i, n)
            return m
        r = self.img_rect()
        cx = (pos.x() - r.x()) / r.width() if r.width() else 0.5
        cy = (pos.y() - r.y()) / r.height() if r.height() else 0.5
        rect = {"x": cx - 0.2, "y": cy - 0.09, "w": 0.4, "h": 0.18}
        m.addAction(tr("▭ Vložit políčko s textem sem…"), lambda: self.box.ask_text_box(i, t, 4.0, rect))
        m.addAction(tr("🖼 Vložit obrázek sem…"), lambda: self.box.ask_image_box(i, t, 4.0, dict(rect, h=0.3)))
        m.addAction(tr("💬 Vložit titulek…"), lambda: self.box.ask_sub(i, t, 3.0))
        return m


# ====================================================================== časová osa
class Timeline(QtWidgets.QWidget):
    """Kapitoly za sebou; pruhy: obraz (náhledy, vystřižená místa), titulky, políčka, zvuky."""

    RULER, VIDEO, LANE, GAP = 16, 46, 20, 4
    LANES = ("subs", "boxes", "sounds")
    COLORS = {"subs": QtGui.QColor(80, 140, 230), "boxes": QtGui.QColor(230, 160, 40),
              "sounds": QtGui.QColor(70, 170, 110), "file": QtGui.QColor(120, 120, 130)}

    def __init__(self, box):
        super().__init__()
        self.box = box
        self.scale = 0.0                              # px na sekundu (0 = podle šířky)
        self.playhead: tuple[int, float] = (0, 0.0)
        self.selection: tuple[int, float, float] | None = None
        self.item: tuple[str, int, int] | None = None  # vybraná položka (pruh, kapitola, index)
        self._drag = None
        self.thumbs: dict[str, list[tuple[float, QtGui.QImage]]] = {}
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setFixedHeight(self.RULER + self.VIDEO + self.LANE * len(self.LANES) + 2)

    # ---------------------------------------------------------------- geometrie
    def seconds(self, i: int) -> float:
        t = self.box.track_at(i)
        return max(0.5, t.seconds if t and t.seconds else 10.0)

    def fit_scale(self) -> float:
        n = len(self.box.panel.tracks)
        total = sum(self.seconds(i) for i in range(n)) or 10.0
        avail = max(200, (self.parentWidget().width() if self.parentWidget() else 600) - self.GAP * n - 4)
        return avail / total

    def px(self) -> float:
        return self.scale or self.fit_scale()

    def relayout(self):
        n = len(self.box.panel.tracks)
        w = int(sum(self.seconds(i) for i in range(n)) * self.px() + self.GAP * n + 4)
        self.setMinimumWidth(w)
        self.resize(max(w, self.parentWidget().width() if self.parentWidget() else w), self.height())
        self.update()

    def x0(self, i: int) -> float:
        return 2 + sum(self.seconds(k) for k in range(i)) * self.px() + self.GAP * i

    def x_of(self, i: int, t: float) -> float:
        return self.x0(i) + t * self.px()

    def at(self, x: float, clamp_to: int | None = None) -> tuple[int, float]:
        n = len(self.box.panel.tracks)
        if clamp_to is not None:
            i = clamp_to
        else:
            i = 0
            for k in range(n):
                if x >= self.x0(k) - self.GAP / 2:
                    i = k
        t = (x - self.x0(i)) / self.px()
        return i, min(self.seconds(i), max(0.0, t))

    def lane_y(self, lane: str) -> int:
        return self.RULER + self.VIDEO + self.LANES.index(lane) * self.LANE

    def lane_at(self, y: float) -> str | None:
        if y < self.RULER:
            return "ruler"
        if y < self.RULER + self.VIDEO:
            return "video"
        k = int((y - self.RULER - self.VIDEO) // self.LANE)
        return self.LANES[k] if 0 <= k < len(self.LANES) else None

    def items(self, lane: str, i: int) -> list[tuple[int, float, float, str]]:
        """Položky pruhu v kapitole: (index, od, do v originálu, popis); index −1 = titulky z knihy."""
        e = self.box.edit_at(i)
        if e is None:
            return []
        if lane == "subs":
            out = [(-1, a, b, c) for a, b, c in self.box.file_subs(i)]
            return out + [(n, s["start"], s["start"] + s["dur"], s["text"]) for n, s in enumerate(e.subs)]
        if lane == "boxes":
            return [(n, b["start"], b["start"] + b["dur"],
                     ("🖼 " + Path(b["image"]).name) if b["kind"] == "image" else b["text"])
                    for n, b in enumerate(e.boxes)]
        rg = ve.keep_ranges(self.seconds(i), e)
        lib = sounds.library()
        out = []
        for n, s in enumerate(e.sounds):
            a = ve.src_time(rg, s["start"])
            b = ve.src_time(rg, s["start"] + s["dur"]) if s["dur"] else rg[-1][1]
            name = lib.get(s["key"], s["key"])
            out.append((n, a, b, name if s["key"].startswith("own:") else tr(name)))
        return out

    def item_at(self, pos: QtCore.QPointF) -> tuple[str, int, int, str] | None:
        """(pruh, kapitola, index, část: body/left/right) pod myší."""
        lane = self.lane_at(pos.y())
        if lane not in self.LANES:
            return None
        i, _t = self.at(pos.x())
        for n, a, b, _c in reversed(self.items(lane, i)):
            xa, xb = self.x_of(i, a), self.x_of(i, b)
            if xa - 3 <= pos.x() <= xb + 3:
                part = "left" if pos.x() - xa < 5 and n >= 0 else "right" if xb - pos.x() < 5 and n >= 0 else "body"
                return lane, i, n, part
        return None

    # ---------------------------------------------------------------- kreslení
    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        pal = self.palette()
        p.fillRect(self.rect(), pal.color(QtGui.QPalette.Base))
        tracks = self.box.panel.tracks
        f = p.font()
        f.setPixelSize(10)
        p.setFont(f)
        cur = self.box.panel.row()
        for i, t in enumerate(tracks):
            x0, w = self.x0(i), self.seconds(i) * self.px()
            e = self.box.edit_at(i)
            # pravítko
            p.setPen(pal.color(QtGui.QPalette.Text))
            step = next(s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1e9) if s * self.px() >= 50)
            k = 0.0
            while k <= self.seconds(i):
                x = x0 + k * self.px()
                p.drawLine(QtCore.QPointF(x, self.RULER - 4), QtCore.QPointF(x, self.RULER))
                if k == 0:
                    p.drawText(QtCore.QPointF(x + 2, 11), f"{i + 1}. {t.title}"[:40])
                elif x - x0 > 60 and x0 + w - x > 40:
                    p.drawText(QtCore.QPointF(x + 2, 11), fmt_time(k))
                k += step
            # obraz
            vr = QtCore.QRectF(x0, self.RULER, w, self.VIDEO)
            p.fillRect(vr, QtGui.QColor(60, 64, 80))
            p.save()
            p.setClipRect(vr)
            for tt, im in self.thumbs.get(t.path.name, []):
                tw = im.width() * self.VIDEO / max(1, im.height())
                x = x0 + tt * self.px()
                p.drawImage(QtCore.QRectF(x, self.RULER, tw, self.VIDEO), im)
            p.restore()
            if e is not None:
                for a, b in ve.removed(self.seconds(i), e):
                    rr = QtCore.QRectF(self.x_of(i, a), self.RULER, (b - a) * self.px(), self.VIDEO)
                    p.fillRect(rr, QtGui.QColor(0, 0, 0, 150))
                    p.fillRect(rr, QtGui.QBrush(QtGui.QColor(230, 60, 60), QtCore.Qt.BDiagPattern))
                badges = [tr(ve.FILTERS[e.filter][0])] if e.filter != "none" else []
                if e.volume != 100:
                    badges.append(f"🔊 {e.volume} %")
                if badges:
                    p.setPen(QtGui.QColor(255, 255, 255))
                    p.drawText(QtCore.QRectF(x0 + 3, self.RULER + self.VIDEO - 14, w - 6, 13),
                               QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, " · ".join(badges))
                if e.transition != "none" and i < len(tracks) - 1:
                    p.setPen(QtCore.Qt.NoPen)
                    p.setBrush(QtGui.QColor(255, 200, 0))
                    xr = x0 + w + self.GAP / 2
                    p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(xr - 6, self.RULER + 4),
                                                   QtCore.QPointF(xr + 6, self.RULER + self.VIDEO / 2),
                                                   QtCore.QPointF(xr - 6, self.RULER + self.VIDEO - 4)]))
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(pal.color(QtGui.QPalette.Highlight), 2) if i == cur
                     else QtGui.QPen(QtGui.QColor(0, 0, 0, 90)))
            p.drawRect(vr)
            # pruhy
            for lane in self.LANES:
                y = self.lane_y(lane)
                p.fillRect(QtCore.QRectF(x0, y + 1, w, self.LANE - 2), pal.color(QtGui.QPalette.AlternateBase))
                for n, a, b, c in self.items(lane, i):
                    if self._drag and self._drag[0] == "item" and self._drag[1:4] == (lane, i, n):
                        a, b = self._drag[6], self._drag[7]
                    rr = QtCore.QRectF(self.x_of(i, a), y + 2, max(3.0, (b - a) * self.px()), self.LANE - 4)
                    col = QtGui.QColor(self.COLORS["file" if n < 0 else lane])
                    if self.item == (lane, i, n):
                        col = col.lighter(140)
                    p.fillRect(rr, col)
                    if self.item == (lane, i, n):
                        p.setPen(QtGui.QPen(QtGui.QColor(255, 200, 0), 2))
                        p.drawRect(rr)
                    p.setPen(QtGui.QColor(255, 255, 255))
                    p.drawText(rr.adjusted(3, 0, -2, 0), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                               c.replace("\n", " "))
        # výběr a kurzor
        if self.selection:
            i, a, b = self.selection
            rr = QtCore.QRectF(self.x_of(i, a), self.RULER, (b - a) * self.px(), self.height() - self.RULER)
            p.fillRect(rr, QtGui.QColor(80, 160, 255, 70))
            p.setPen(QtGui.QPen(QtGui.QColor(80, 160, 255), 1))
            p.drawRect(rr)
        if tracks:
            i, t = self.playhead
            x = self.x_of(i, t)
            p.setPen(QtGui.QPen(QtGui.QColor(230, 40, 40), 2))
            p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, self.height()))

    # ---------------------------------------------------------------- ovládání
    def set_playhead(self, i: int, t: float, scroll: bool = False):
        self.playhead = (i, min(self.seconds(i), max(0.0, t)))
        self.box.playhead_moved(i, scroll)
        self.update()

    def select_item(self, lane: str, i: int, n: int | None):
        self.item = (lane, i, n) if n is not None else None
        self.update()

    def mousePressEvent(self, ev):
        self.setFocus()
        if not self.box.panel.tracks or ev.button() != QtCore.Qt.LeftButton:
            return
        pos = ev.position()
        hit = self.item_at(pos)
        i, t = self.at(pos.x())
        if hit:
            lane, i, n, part = hit
            self.item = (lane, i, n)
            self.selection = None
            if n >= 0:
                a, b = next((a, b) for k, a, b, _c in self.items(lane, i) if k == n)
                self._drag = ("item", lane, i, n, part, pos.x(), a, b, a, b)
            self.set_playhead(i, t)
            if lane == "boxes":
                self.box.frame.sel = n
            return
        self.item = None
        if self.lane_at(pos.y()) == "ruler":
            self._drag = ("scrub",)
        else:
            self._drag = ("select", i, t, pos.x())
        self.selection = None
        self.set_playhead(i, t)

    def mouseMoveEvent(self, ev):
        pos = ev.position()
        if self._drag is None:
            hit = self.item_at(pos)
            self.setCursor(QtCore.Qt.SizeHorCursor if hit and hit[3] != "body"
                           else QtCore.Qt.OpenHandCursor if hit and hit[2] >= 0 else QtCore.Qt.IBeamCursor)
            if hit:
                self.setToolTip(next((c for k, a, b, c in self.items(hit[0], hit[1]) if k == hit[2]), "")
                                + ("" if hit[2] >= 0 else "\n" + tr("(titulky z knihy)")))
            else:
                self.setToolTip(tr("Táhnutím označte úsek · Delete vystřihne · pravé tlačítko = nabídka"))
            return
        kind = self._drag[0]
        if kind == "scrub":
            self.set_playhead(*self.at(pos.x()))
        elif kind == "select":
            _k, i, t0, x0 = self._drag
            if abs(pos.x() - x0) >= 4:
                _i, t = self.at(pos.x(), clamp_to=i)
                self.selection = (i, min(t0, t), max(t0, t))
                self.set_playhead(i, t)
        elif kind == "item":
            _k, lane, i, n, part, x0, a0, b0, _a, _b = self._drag
            d = (pos.x() - x0) / self.px()
            L = self.seconds(i)
            if part == "body":
                d = min(max(d, -a0), L - b0)
                a, b = a0 + d, b0 + d
            elif part == "left":
                a, b = min(max(0.0, a0 + d), b0 - 0.2), b0
            else:
                a, b = a0, max(min(L, b0 + d), a0 + 0.2)
            self._drag = (kind, lane, i, n, part, x0, a0, b0, a, b)
            self.set_playhead(i, a if part != "right" else b)
        self.update()

    def mouseReleaseEvent(self, ev):
        drag, self._drag = self._drag, None
        if drag and drag[0] == "item":
            _k, lane, i, n, _part, _x0, a0, b0, a, b = drag
            if abs(a - a0) > 0.01 or abs(b - b0) > 0.01:
                self.box.move_item(i, lane, n, a, b)
        self.update()

    def mouseDoubleClickEvent(self, ev):
        hit = self.item_at(ev.position())
        if hit and hit[2] >= 0:
            self.box.edit_item(hit[1], hit[0], hit[2])

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
            if self.selection:
                i, a, b = self.selection
                self.selection = None
                self.box.cut(i, a, b)
            elif self.item and self.item[2] >= 0:
                lane, i, n = self.item
                self.item = None
                self.box.remove_item(i, lane, n)
            return
        if k in (QtCore.Qt.Key_Left, QtCore.Qt.Key_Right):
            step = 1 / ve.FPS if ev.modifiers() & QtCore.Qt.ShiftModifier else 1.0
            i, t = self.playhead
            t += step if k == QtCore.Qt.Key_Right else -step
            if t < 0 and i > 0:
                i, t = i - 1, self.seconds(i - 1) + t
            elif t > self.seconds(i) and i < len(self.box.panel.tracks) - 1:
                i, t = i + 1, t - self.seconds(i)
            self.set_playhead(i, t, scroll=True)
            return
        if k == QtCore.Qt.Key_Escape:
            self.selection = self.item = None
            self.update()
            return
        super().keyPressEvent(ev)

    def wheelEvent(self, ev):
        if ev.modifiers() & QtCore.Qt.ControlModifier:
            self.zoom(1.25 if ev.angleDelta().y() > 0 else 0.8)
            ev.accept()
        else:
            super().wheelEvent(ev)

    def zoom(self, k: float | None):
        """k=None: celý film na šířku."""
        self.scale = 0.0 if k is None else min(400.0, max(0.5, self.px() * k))
        if self.scale and self.scale <= self.fit_scale():
            self.scale = 0.0
        self.relayout()
        self.box.scroll_to_playhead()

    # ---------------------------------------------------------------- nabídka
    def contextMenuEvent(self, ev):
        m = self.menu_at(ev.pos())
        if m is not None:
            m.exec(ev.globalPos())

    def menu_at(self, pos: QtCore.QPoint) -> QtWidgets.QMenu | None:
        if not self.box.panel.tracks or not self.box.isEnabled():
            return None
        posf = QtCore.QPointF(pos)
        m = QtWidgets.QMenu(self)
        hit = self.item_at(posf)
        if hit:
            lane, i, n, _part = hit
            self.item = (lane, i, n)
            self.update()
            if n < 0:
                a = m.addAction(tr("Titulky z knihy – upravte je v knize a film vytvořte znovu"))
                a.setEnabled(False)
            elif lane == "boxes":
                self.box_item_menu(m, i, n)
            elif lane == "sounds":
                self.sound_item_menu(m, i, n)
            else:
                m.addAction(tr("✏ Upravit…"), lambda: self.box.edit_item(i, lane, n))
                m.addAction(tr("🗑 Smazat"), lambda: self.box.remove_item(i, lane, n))
            return m
        i, t = self.at(pos.x())
        sel = self.selection
        if sel and not (sel[0] == i and sel[1] <= t <= sel[2]):
            sel = None
            self.selection = None
        if not sel:
            self.set_playhead(i, t)
        a, dur = (sel[1], sel[2] - sel[1]) if sel else (t, 0.0)
        if sel:
            m.addAction(tr("✂ Vystřihnout úsek ({} s)").format(f"{dur:.1f}".replace(".", ",")) + "\tDelete",
                        lambda: self.box.cut(i, sel[1], sel[2]))
        e = self.box.edit_at(i)
        L = self.seconds(i)
        if e is not None and any(x <= t <= y for x, y in ve.removed(L, e)) and not sel:
            m.addAction(tr("↩ Vrátit vystřižené místo"), lambda: self.box.uncut(i, t))
        m.addSeparator()
        m.addAction(tr("💬 Vložit titulek…"), lambda: self.box.ask_sub(i, a, dur or 3.0))
        m.addAction(tr("▭ Vložit políčko s textem…"), lambda: self.box.ask_text_box(i, a, dur or 4.0))
        m.addAction(tr("🖼 Vložit obrázek…"), lambda: self.box.ask_image_box(i, a, dur or 4.0))
        sm = m.addMenu(tr("🔉 Vložit zvuk"))
        lib = sounds.library()
        for key, name in lib.items():
            label = name if key.startswith("own:") else tr(name)
            sm.addAction(label, lambda k=key: self.box.add_sound(i, k, a, dur))
        sm.addSeparator()
        sm.addAction(tr("🎵 Vlastní zvuk ze souboru…"), lambda: self.box.add_own_sound(i, a, dur))
        sm.addAction(tr("📂 Složka vlastních zvuků"), self._open_sounds_dir)
        m.addSeparator()
        self.chapter_menu(m, i)
        m.addSeparator()
        self.film_menu(m)
        return m

    @staticmethod
    def _open_sounds_dir():
        from qt_media import _open_path

        _open_path(sounds.own_dir())

    def sound_item_menu(self, m: QtWidgets.QMenu, i: int, n: int):
        s = self.box.edit_at(i).sounds[n]
        m.addAction(tr("🔊 Hlasitost zvuku… ({} %)").format(s["vol"]), lambda: self.box.edit_item(i, "sounds", n))
        m.addAction(tr("▶ Poslech"), lambda: self.box.listen(s["key"]))
        lp = m.addAction(tr("⟳ Hrát dokola"))
        lp.setCheckable(True)
        lp.setChecked(bool(s["loop"]))
        lp.toggled.connect(lambda on: self.box.update_item(i, "sounds", n, loop=on))
        m.addAction(tr("🗑 Smazat zvuk"), lambda: self.box.remove_item(i, "sounds", n))

    def film_menu(self, m: QtWidgets.QMenu):
        """🎬 Celý film: hudba, začátek a konec z černé, jazyk a další jazykové stopy."""
        b = self.box
        fm = m.addMenu(tr("🎬 Celý film"))
        mm = fm.addMenu(tr("🎵 Hudba pod celým filmem"))
        g = QtGui.QActionGroup(mm)
        cur = b.music.get("music") or ""
        items = [("", tr("— bez hudby —"))] + [(k, v if k.startswith("own:") else tr(v))
                                               for k, v in sounds.library().items()]
        for key, name in items:
            a = mm.addAction(name, lambda k=key: b.set_film(music=k))
            a.setCheckable(True)
            a.setChecked(key == cur)
            g.addAction(a)
        mm.addSeparator()
        a = mm.addAction(tr("Hlasitost hudby… ({} %)").format(int(b.music.get("music_vol") or 15)), b.ask_music_vol)
        a.setEnabled(bool(cur))
        d = mm.addAction(tr("ztišit, když se mluví"))
        d.setCheckable(True)
        d.setChecked(bool(b.music.get("duck", True)))
        d.setEnabled(bool(cur))
        d.toggled.connect(lambda on: b.set_film(duck=on))
        f = fm.addAction(tr("⬛ Začít z černé a skončit do černé (i zvuk)"))
        f.setCheckable(True)
        f.setChecked(b.fade_ends)
        f.toggled.connect(lambda on: b.set_film(fade_ends=on))
        fm.addSeparator()
        lm = fm.addMenu(tr("🌐 Jazyk tohoto filmu"))
        g2 = QtGui.QActionGroup(lm)
        for code, name in ve.LANGUAGES.items():
            a = lm.addAction(tr(name), lambda c=code: b.set_film(main_lang=c))
            a.setCheckable(True)
            a.setChecked(code == b.main_lang)
            g2.addAction(a)
        a = fm.addAction(tr("🌐 Přidat jazykovou stopu z jiné složky…"), b.choose_language)
        fm.setToolTipsVisible(True)
        a.setToolTip(tr("Přidejte stejný film v jiném jazyce (složku se stejnými kapitolami, např. vytvořenou "
                        "z přeložené knihy) – do filmu se přidá jeho zvuk a titulky jako další stopy, mezi "
                        "kterými se v přehrávači přepíná."))
        if b.langs:
            rm = fm.addMenu(tr("🗑 Odebrat jazykovou stopu"))
            for k, lt in enumerate(b.langs):
                rm.addAction(b.lang_desc(lt), lambda k=k: b.remove_language(k))

    def box_item_menu(self, m: QtWidgets.QMenu, i: int, n: int):
        e = self.box.edit_at(i)
        b = e.boxes[n]
        if b["kind"] == "image":
            m.addAction(tr("🖼 Změnit obrázek…"), lambda: self.box.edit_item(i, "boxes", n))
        else:
            m.addAction(tr("✏ Upravit text…"), lambda: self.box.edit_item(i, "boxes", n))
        bg = m.addAction(tr("▢ Tmavý podklad"))
        bg.setCheckable(True)
        bg.setChecked(bool(b.get("bg")))
        bg.toggled.connect(lambda on: self.box.update_item(i, "boxes", n, bg=on))
        pm = m.addMenu(tr("📐 Umístit"))
        for name, rect in ((tr("dole přes celou šířku"), {"x": 0.07, "y": 0.75, "w": 0.86, "h": 0.2}),
                           (tr("nahoře přes celou šířku"), {"x": 0.07, "y": 0.05, "w": 0.86, "h": 0.2}),
                           (tr("uprostřed"), {"x": 0.2, "y": 0.35, "w": 0.6, "h": 0.3}),
                           (tr("vpravo nahoře (malé)"), {"x": 0.68, "y": 0.04, "w": 0.28, "h": 0.25}),
                           (tr("celý obraz"), {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0})):
            pm.addAction(name, lambda r=rect: self.box.update_item(i, "boxes", n, **r))
        m.addAction(tr("🗑 Smazat políčko"), lambda: self.box.remove_item(i, "boxes", n))

    def chapter_menu(self, m: QtWidgets.QMenu, i: int):
        e = self.box.edit_at(i) or ve.ClipEdit()
        last = i >= len(self.box.panel.tracks) - 1
        tm = m.addMenu(tr("⇢ Přechod do další kapitoly"))
        tm.setEnabled(not last)
        g = QtGui.QActionGroup(tm)
        for key, desc in ve.TRANSITIONS.items():
            a = tm.addAction(tr(desc), lambda k=key: self.box.set_chapter(i, transition=k))
            a.setCheckable(True)
            a.setChecked(key == e.transition)
            g.addAction(a)
        tm.addSeparator()
        tm.addAction(tr("Délka přechodu… ({} s)").format(f"{e.trans_dur:g}".replace(".", ",")),
                     lambda: self.box.ask_trans_dur(i))
        fm = m.addMenu(tr("🎨 Filtr obrazu"))
        g2 = QtGui.QActionGroup(fm)
        for key, (desc, _fx) in ve.FILTERS.items():
            a = fm.addAction(tr(desc), lambda k=key: self.box.set_chapter(i, filter=k))
            a.setCheckable(True)
            a.setChecked(key == e.filter)
            g2.addAction(a)
        m.addAction(tr("🔊 Hlasitost kapitoly… ({} %)").format(e.volume), lambda: self.box.ask_volume(i))
        m.addSeparator()
        m.addAction(tr("📋 Přechod a filtr všem kapitolám"), lambda: self.box.apply_to_all(i))
        m.addAction(tr("▶ Náhled kapitoly s úpravami"), lambda: self.box.preview(i))
        m.addAction(tr("↺ Zrušit všechny úpravy kapitoly"), lambda: self.box.reset(i))


def load_thumbs(ff: str, tracks: list[media.Track], height: int = 46) -> dict[str, list[tuple[float, bytes]]]:
    """Náhledy na časovou osu: několik snímků z každé kapitoly (ve vlákně)."""
    out: dict[str, list[tuple[float, bytes]]] = {}
    for t in tracks:
        if not t.seconds:
            t.seconds, t.meta = media.probe(ff, t.path)
        n = int(min(12, max(2, (t.seconds or 4) / 5)))
        step = (t.seconds or 4) / n
        out[t.path.name] = [(k * step, grab_frame(ff, t.path, k * step + min(0.2, step / 2), height))
                            for k in range(n)]
    return out


def start_thumbs(box, ff: str, tracks: list[media.Track]):
    def done(res, err):
        if err or not res:
            return
        box.timeline.thumbs = {name: [(t, im) for t, data in items if (im := _image(data)) is not None]
                               for name, items in res.items()}
        box.timeline.relayout()

    run_bg(lambda: load_thumbs(ff, list(tracks)), done, owner=box)
