"""状態別の LCD 画面（480×320、PRD 9.4）。すべて純粋関数で PIL Image を返す。"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageDraw

from .qr import make_qr
from .record import DIAMETER, record_disc
from .theme import BG, CYAN, FG, GROOVE, HEIGHT, MAGENTA, MUTED, WIDTH, Font, font

RECORD_MARGIN = 20  # レコードの左・右（右列との間）・下の余白
RECORD_XY = (RECORD_MARGIN, HEIGHT - DIAMETER - RECORD_MARGIN)  # 上に空いた所へ時刻を出す
# 時刻は 7 セグメント風に自前で描く（フォントに頼らないので、どの環境でも同じ形になる）
CLOCK_DIGIT = (28, 56)  # 1 桁の幅と高さ
CLOCK_STROKE = 5  # セグメントの太さ
CLOCK_GAP = 11  # 桁の間
CLOCK_COLON = 8  # コロンの幅
CLOCK_OFF = (0x12, 0x18, 0x1F)  # 消えているセグメント（背景よりわずかに明るい）
#   a
#  f b
#   g
#  e c
#   d
SEGMENTS = {
    "0": "abcdef",
    "1": "bc",
    "2": "abged",
    "3": "abgcd",
    "4": "fgbc",
    "5": "afgcd",
    "6": "afgecd",
    "7": "abc",
    "8": "abcdefg",
    "9": "abcdfg",
}


LIST_BOX = (0, 0, 230, HEIGHT)  # リスト表示で使う左側の領域（レコードの場所を含む）
MODE_BUTTON = (388, 230, 476, 308)  # QR の右。左側の表示モードを切り替えるボタン（枠 = タップ領域）
MODE_LABELS = {"disc": "レコード", "list": "リスト", "auto": "自動"}
# 音量ボタン: 左上の隅が ＋、左下の隅が −。絵は小さな三角だけにして、押せる範囲は広く取る
VOLUME_CORNER = 28  # 三角の辺。リストの見出し・時刻・レコードに当たらない大きさ
VOLUME_TAP = 56  # 押せる範囲（隅からの正方形の辺）
VOLUME_UP = (0, 0, VOLUME_TAP, VOLUME_TAP)
VOLUME_DOWN = (0, HEIGHT - VOLUME_TAP, VOLUME_TAP, HEIGHT)
VOLUME_BAR = (0, VOLUME_CORNER + 8, 2, HEIGHT - VOLUME_CORNER - 9)  # 押した直後だけ出す、左端の細いバー
TOP_Y = 14  # 画面上端の書き出し。リストの見出し「次に流れる曲」と再生中の右列で共通
MARQUEE_PAUSE_SEC = 4.0  # 先頭を見せて止まる時間
MARQUEE_SPEED = 20.0  # px/秒（8 FPS で 1 コマ 2〜3px。速いと読みにくい）
MARQUEE_GAP = 48  # 末尾と、続けて流れてくる先頭との間


@dataclass(frozen=True)
class Strip:
    """再生中の右列で、はみ出すと横に流す行（曲名・アーティスト）。

    コントローラはこの帯（box = x0, y0, x1, y1）だけを部分書き込みして流す。
    """

    box: tuple[int, int, int, int]
    size: int  # 文字の大きさ
    text_y: int | None = None  # 画面上の書き出し。None なら字面の上端をリストの見出し（16px）にそろえる

    @property
    def width(self) -> int:
        return self.box[2] - self.box[0]

    def y(self) -> int:
        if self.text_y is not None:
            return self.text_y
        return TOP_Y + int(font(16).getbbox("次")[1] - font(self.size).getbbox("次")[1])


TITLE = Strip((240, 4, 470, 46), 24)
ARTIST = Strip((240, 46, 470, 78), 18, text_y=48)


@dataclass(frozen=True)
class QueueRow:
    """リスト表示の 1 行。sub はゲストの追加者名（「＋ 名前」）かアーティスト。"""

    title: str
    sub: str = ""
    highlight: bool = False  # いま追加された曲


@dataclass(frozen=True)
class NowPlayingView:
    title: str
    artist: str = ""
    position: float | None = None
    duration: float | None = None
    next_title: str | None = None
    next_added_by: str = ""
    guest_qr: str = ""
    paused: bool = False
    notice: str = ""  # 例: 「音源側の変更で停止中」
    hint: str = ""  # 待機中だけ: ブラウザで開く URL（アーティスト行に出す）
    queue_rows: tuple[QueueRow, ...] | None = None  # None ならレコード、あれば左側に次の曲のリスト
    mode: str = "disc"  # ボタンで選んだ表示モード: disc / list / auto
    clock: str = ""  # レコード表示の左上に出す時刻（"21:05"）。時刻が合っていない間は空
    volume: int | None = None  # 音量ボタンを押した直後だけ値が入り、左端にバーを出す（0〜100）
    title_offset: int = 0  # 長い曲名を流している途中の位置（px）
    artist_offset: int = 0


def _canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (WIDTH, HEIGHT), BG)
    return img, ImageDraw.Draw(img)


def fit_text(text: str, f: Font, max_width: int) -> str:
    """幅に収まらなければ末尾を「…」で切る。"""
    if f.getlength(text) <= max_width:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if f.getlength(text[:mid] + ell) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ell


def _text_width(text: str, strip: Strip) -> float:
    return font(strip.size).getlength(text)


def overflows(text: str, strip: Strip = TITLE) -> bool:
    return _text_width(text, strip) > strip.width


def marquee_offset(text: str, elapsed: float, strip: Strip = TITLE) -> int:
    """表示されてから elapsed 秒後の位置。収まる文字は常に 0。

    先頭で止まる → 左へ流れる → 続けて流れてきた先頭がもとの位置に来たら、また止まる。
    """
    if not overflows(text, strip):
        return 0
    span = _text_width(text, strip) + MARQUEE_GAP
    phase = max(0.0, elapsed) % (MARQUEE_PAUSE_SEC + span / MARQUEE_SPEED)
    return 0 if phase < MARQUEE_PAUSE_SEC else int((phase - MARQUEE_PAUSE_SEC) * MARQUEE_SPEED)


def render_strip(
    text: str, offset: int = 0, strip: Strip = TITLE, fill: tuple[int, int, int] = FG
) -> Image.Image:
    """帯（strip.box の大きさ）。収まらない文字は offset だけ左へずらし、後ろに先頭を続ける。"""
    x0, y0, x1, y1 = strip.box
    img = Image.new("RGB", (x1 - x0, y1 - y0), BG)
    d = ImageDraw.Draw(img)
    ty, f = strip.y() - y0, font(strip.size)
    if not overflows(text, strip):
        d.text((0, ty), text, font=f, fill=fill)
        return img
    span = int(_text_width(text, strip)) + MARQUEE_GAP
    d.text((-offset, ty), text, font=f, fill=fill)
    d.text((span - offset, ty), text, font=f, fill=fill)
    return img


def _fmt(sec: float | None) -> str:
    if sec is None:
        return "--:--"
    s = int(sec)
    return f"{s // 60}:{s % 60:02d}"


def render_boot(progress: float) -> Image.Image:
    img, d = _canvas()
    d.text((WIDTH // 2, 130), "起動中…", font=font(32), fill=FG, anchor="mm")
    p = max(0.0, min(1.0, progress))
    x0, x1, y = 90, WIDTH - 90, 190
    d.rectangle([x0, y, x1, y + 8], outline=MUTED)
    d.rectangle([x0, y, x0 + int((x1 - x0) * p), y + 8], fill=CYAN)
    d.text((WIDTH // 2, 290), "SOIKAXA", font=font(16), fill=MUTED, anchor="mm")
    return img


def _draw_code(d: ImageDraw.ImageDraw, xy: tuple[int, int], code: str | None) -> None:
    """PIN 未設定のときだけ出す設定コード（本体の前にいる人だけが読める）。"""
    if not code:
        return
    x, y = xy
    d.text((x, y), "設定コード", font=font(14), fill=MUTED)
    d.text((x, y + 18), code, font=font(30), fill=MAGENTA)


def render_setup(qr_payload: str, url: str, code: str | None = None) -> Image.Image:
    """上流未接続: 左半分に大きく設定用 QR。"""
    img, d = _canvas()
    img.paste(make_qr(qr_payload, 220), (10, 50))
    x, w = 250, WIDTH - 260
    d.text((x, 60), "スマホでこの", font=font(24), fill=FG)
    d.text((x, 92), "QR を読んで", font=font(24), fill=FG)
    d.text((x, 124), "ください", font=font(24), fill=FG)
    # 読んでから画面が開くまで 5〜6 秒かかる（カメラ画面のままなので読み直さないよう伝える）
    d.text((x, 158), fit_text("開くまで 5 秒ほど待つ", font(16), w), font=font(16), fill=CYAN)
    d.text((x, 190), "開かないときは", font=font(16), fill=MUTED)
    d.text((x, 214), fit_text(url, font(18), w), font=font(18), fill=CYAN)
    _draw_code(d, (x, 248), code)
    return img


def artist_line(view: NowPlayingView) -> tuple[str, tuple[int, int, int]]:
    """アーティスト行の文字と色。待機中はオーナー画面の URL を出す。"""
    return (view.hint, CYAN) if view.hint else (view.artist, MUTED)


def render_now_playing(view: NowPlayingView, disc: Image.Image | None = None) -> Image.Image:
    img, d = _canvas()
    if view.queue_rows is None:
        img.paste(disc or record_disc(), RECORD_XY)
        if view.clock:
            # レコードの上の空きの中央（左右はレコードの中心）
            center = (RECORD_XY[0] + DIAMETER // 2, RECORD_XY[1] // 2)
            draw_clock(d, view.clock, center)
    else:
        _draw_queue(d, view.queue_rows)
    x, w = 240, WIDTH - 250
    img.paste(render_strip(view.title or "—", view.title_offset), TITLE.box[:2])
    sub, sub_fill = artist_line(view)
    img.paste(render_strip(sub, view.artist_offset, ARTIST, sub_fill), ARTIST.box[:2])
    # 進捗
    y = 82
    d.rectangle([x, y, x + w, y + 4], fill=(0x1C, 0x24, 0x2C))
    if view.position is not None and view.duration:
        ratio = max(0.0, min(1.0, view.position / view.duration))
        d.rectangle([x, y, x + int(w * ratio), y + 4], fill=CYAN)
    status = "II" if view.paused else ""
    d.text((x, 92), f"{_fmt(view.position)} / {_fmt(view.duration)} {status}", font=font(14), fill=MUTED)
    # 次の曲
    d.text((x, 118), "次:", font=font(16), fill=MAGENTA)
    nxt = view.next_title or "—"
    if view.next_added_by:
        nxt = f"{nxt}（{view.next_added_by}）"
    d.text((x + 30, 118), fit_text(nxt, font(16), w - 30), font=font(16), fill=FG)
    if view.notice:
        d.text((x, 144), fit_text(view.notice, font(14), w), font=font(14), fill=MAGENTA)
    # ゲスト QR（静止）
    if view.guest_qr:
        qr_y = 166
        img.paste(make_qr(view.guest_qr, 140), (x, qr_y))
        # 案内の字面の上端を QR の上辺にそろえる（フォントごとの上の余白を差し引く）
        ty = qr_y - font(16).getbbox("曲")[1]
        d.text((x + 150, ty), "曲を追加", font=font(16), fill=CYAN)
        d.text((x + 150, ty + 18), "QR を読んで", font=font(14), fill=MUTED)
        # 読んでから専用ブラウザが開くまで 5〜6 秒かかり、その間カメラ画面のままなので何度も読み直されがち
        d.text((x + 150, ty + 34), "5 秒待つ", font=font(14), fill=MUTED)
    _draw_mode_button(d, view.mode)
    _draw_volume(d, view.volume)  # 最後に描く（リスト 5 行目の強調枠の角は三角で欠ける）
    return img


def _segment(horizontal: bool, x: int, y: int, length: int) -> list[tuple[int, int]]:
    """両端をとがらせた 1 本。(x, y) は左端（横）か上端（縦）の先。"""
    h = CLOCK_STROKE // 2
    if horizontal:
        return [
            (x, y),
            (x + h, y - h),
            (x + length - h, y - h),
            (x + length, y),
            (x + length - h, y + h),
            (x + h, y + h),
        ]
    return [
        (x, y),
        (x + h, y + h),
        (x + h, y + length - h),
        (x, y + length),
        (x - h, y + length - h),
        (x - h, y + h),
    ]


def draw_clock(d: ImageDraw.ImageDraw, text: str, center: tuple[int, int]) -> None:
    """ "21:05" を 7 セグメント風に描く。消えているセグメントも薄く見せる。"""
    w, h = CLOCK_DIGIT
    widths = [CLOCK_COLON if ch == ":" else w for ch in text]
    x = center[0] - (sum(widths) + CLOCK_GAP * (len(text) - 1)) // 2
    top = center[1] - h // 2
    s, mid, pad = CLOCK_STROKE // 2, h // 2, 1  # pad: セグメント同士のすき間
    for ch, cw in zip(text, widths, strict=True):
        if ch == ":":
            cx = x + cw // 2
            for cy in (top + h // 3, top + h - h // 3):
                d.rectangle([cx - s, cy - s, cx + s, cy + s], fill=CYAN)
        else:
            x0, x1, y0, y1, ym = x + s, x + cw - s, top + s, top + h - s, top + mid
            shapes = {
                "a": _segment(True, x0 + pad, y0, x1 - x0 - 2 * pad),
                "g": _segment(True, x0 + pad, ym, x1 - x0 - 2 * pad),
                "d": _segment(True, x0 + pad, y1, x1 - x0 - 2 * pad),
                "f": _segment(False, x0, y0 + pad, ym - y0 - 2 * pad),
                "b": _segment(False, x1, y0 + pad, ym - y0 - 2 * pad),
                "e": _segment(False, x0, ym + pad, y1 - ym - 2 * pad),
                "c": _segment(False, x1, ym + pad, y1 - ym - 2 * pad),
            }
            lit = SEGMENTS.get(ch, "")
            for name, shape in shapes.items():
                d.polygon(shape, fill=CYAN if name in lit else CLOCK_OFF)
        x += cw + CLOCK_GAP


def volume_step_at(pos: tuple[int, int] | None) -> int:
    """触れた位置が音量ボタンなら +1（上げる）/ -1（下げる）、それ以外は 0。"""
    if pos is None:
        return 0
    for (x0, y0, x1, y1), step in ((VOLUME_UP, 1), (VOLUME_DOWN, -1)):
        if x0 <= pos[0] < x1 and y0 <= pos[1] < y1:
            return step
    return 0


def _draw_volume(d: ImageDraw.ImageDraw, volume: int | None) -> None:
    """左上と左下の隅に、目立たない三角（＋ / −）。volume があれば左端に今の音量のバー。"""
    n, bottom = VOLUME_CORNER, HEIGHT - 1
    d.polygon([(0, 0), (n, 0), (0, n)], fill=GROOVE)
    d.polygon([(0, bottom), (n, bottom), (0, bottom - n)], fill=GROOVE)
    c, r = 8, 4  # 記号の中心（隅から）と腕の長さ
    d.line((c - r, c, c + r, c), fill=MUTED, width=2)
    d.line((c, c - r, c, c + r), fill=MUTED, width=2)
    d.line((c - r, bottom - c, c + r, bottom - c), fill=MUTED, width=2)
    if volume is None:
        return
    x0, y0, x1, y1 = VOLUME_BAR
    d.rectangle(VOLUME_BAR, fill=GROOVE)
    if volume > 0:
        top = y1 - round((y1 - y0) * min(100, volume) / 100)
        d.rectangle([x0, top, x1, y1], fill=CYAN)


def _draw_mode_button(d: ImageDraw.ImageDraw, mode: str) -> None:
    """押すたびに レコード → リスト → 自動。枠の中に、今のモードのアイコン（上）とモード名（下）。"""
    x0, y0, x1, y1 = MODE_BUTTON
    d.rounded_rectangle(MODE_BUTTON, radius=8, outline=CYAN, width=2)
    cx = (x0 + x1) // 2
    _draw_mode_icon(d, (cx, y0 + 24), mode)
    d.text((cx, y1 - 18), MODE_LABELS.get(mode, mode), font=font(14), fill=CYAN, anchor="mm")


def _draw_mode_icon(d: ImageDraw.ImageDraw, center: tuple[int, int], mode: str) -> None:
    """モードのアイコン（約 26px 四方）。レコード = 円盤、リスト = 行、自動 = 循環する矢印。"""
    x, y = center
    if mode == "list":
        for i, dy in enumerate((-8, 0, 8)):
            d.ellipse((x - 12, y + dy - 2, x - 8, y + dy + 2), fill=MAGENTA if i == 0 else CYAN)
            d.line((x - 4, y + dy, x + 12, y + dy), fill=CYAN, width=2)
    elif mode == "auto":
        r = 11
        d.arc((x - r, y - r, x + r, y + r), start=200, end=340, fill=CYAN, width=2)
        d.arc((x - r, y - r, x + r, y + r), start=20, end=160, fill=MAGENTA, width=2)
        d.polygon([(x + r - 4, y - 7), (x + r + 4, y - 7), (x + r, y - 1)], fill=CYAN)  # 右上の矢じり
        d.polygon([(x - r - 4, y + 7), (x - r + 4, y + 7), (x - r, y + 1)], fill=MAGENTA)  # 左下の矢じり
    else:
        r = 12
        d.ellipse((x - r, y - r, x + r, y + r), fill=(0x10, 0x15, 0x1B), outline=CYAN, width=2)
        d.arc((x - r + 3, y - r + 3, x + r - 3, y + r - 3), start=-60, end=-15, fill=MAGENTA, width=2)
        d.ellipse((x - 2, y - 2, x + 2, y + 2), fill=CYAN)


def _draw_queue(d: ImageDraw.ImageDraw, rows: tuple[QueueRow, ...]) -> None:
    """左側に次の曲を最大 5 曲。追加された曲はマゼンタの帯と文字で強調する。"""
    x0, _, x1, _ = LIST_BOX
    x, w, row_h = x0 + 14, x1 - x0 - 24, 54
    d.text((x, TOP_Y), "次に流れる曲", font=font(16), fill=CYAN)
    if not rows:
        d.text((x, 48), "次の曲はありません", font=font(16), fill=MUTED)
    for i, row in enumerate(rows[:5]):
        y = 44 + i * row_h
        if row.highlight:
            d.rectangle([x0 + 4, y - 4, x1 - 6, y + row_h - 10], outline=MAGENTA, width=2)
        d.text(
            (x, y),
            fit_text(f"{i + 1}. {row.title}", font(18), w),
            font=font(18),
            fill=MAGENTA if row.highlight else FG,
        )
        sub_color = MAGENTA if row.sub.startswith("＋") else MUTED
        d.text((x + 20, y + 24), fit_text(row.sub, font(14), w - 20), font=font(14), fill=sub_color)


def render_error(message: str, qr_payload: str, code: str | None = None) -> Image.Image:
    img, d = _canvas()
    d.text((20, 24), "!", font=font(40), fill=MAGENTA)
    d.text((60, 30), fit_text(message, font(22), WIDTH - 80), font=font(22), fill=FG)
    img.paste(make_qr(qr_payload, 200), (20, 100))
    d.text((240, 160), "設定はこの QR から", font=font(18), fill=MUTED)
    _draw_code(d, (240, 210), code)
    return img


def render_calibration(
    target: tuple[int, int] | None, step: int, total: int, message: str = ""
) -> Image.Image:
    """タッチの位置合わせ。target に＋印を出し、その中心を押してもらう。target が None なら完了表示。"""
    img, d = _canvas()
    if target is not None:
        x, y = target
        d.line((x - 18, y, x + 18, y), fill=MAGENTA, width=3)
        d.line((x, y - 18, x, y + 18), fill=MAGENTA, width=3)
        d.ellipse((x - 8, y - 8, x + 8, y + 8), outline=CYAN, width=2)
        d.text((WIDTH // 2, 130), "タッチの位置合わせ", font=font(22), fill=FG, anchor="mm")
        d.text(
            (WIDTH // 2, 166),
            f"＋ の中心を押してください（{step + 1}/{total}）",
            font=font(16),
            fill=CYAN,
            anchor="mm",
        )
    if message:
        color = CYAN if target is None else MAGENTA
        d.text(
            (WIDTH // 2, 210 if target is not None else HEIGHT // 2),
            fit_text(message, font(16), WIDTH - 40),
            font=font(16),
            fill=color,
            anchor="mm",
        )
    return img


def render_setup_full(qr_payload: str, caption: str = "設定用 QR", code: str | None = None) -> Image.Image:
    img, d = _canvas()
    img.paste(make_qr(qr_payload, 280), ((WIDTH - 280) // 2 - 60, 20))
    d.text((WIDTH - 110, HEIGHT // 2), caption, font=font(16), fill=FG, anchor="mm")
    _draw_code(d, (WIDTH - 150, HEIGHT // 2 + 30), code)
    return img
