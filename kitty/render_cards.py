#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
헬로키티 허브 카드뉴스 5장 → 1080×1350 JPEG 렌더러
====================================================
`data.json` 의 아이템 하나를 골라 인스타그램 캐러셀용 5장 카드를 **서버에서 직접** 그려
`assets/cards/YYYY-MM-DD/1.jpg ~ 5.jpg` 로 저장한다.

왜 굳이 서버 렌더링인가?
- Instagram Graph API 캐러셀은 **공개 HTTPS JPEG URL** 만 받는다(PNG·로컬 파일 불가).
  그래서 카드 파일을 GitHub Pages(=저장소에 커밋) 경로에 미리 만들어 두고, 그 URL 을 발행 스크립트에 넘긴다.
- 이 환경에는 Chromium/Playwright 가 없고 Pillow + 한글 폰트(Noto Sans CJK KR)가 있으므로
  card-generator.html 의 레이아웃·팔레트를 Pillow 로 그대로 옮겨 그린다(미리보기와 같은 디자인 언어).

사용법
------
    python3 render_cards.py --id seven-wreath-set
    python3 render_cards.py --latest --date 2026-12-12
    python3 render_cards.py --id seven-wreath-set --out assets/cards --quality 92 --json
    python3 render_cards.py --verify assets/cards/2026-12-12      # 기존 산출물 규격 검사만

옵션
----
    --id ID            data.json 아이템 id
    --latest           --id 대신 data.json 에서 date 가 가장 최근인 아이템 사용
    --date YYYY-MM-DD  출력 폴더 날짜 (기본: 오늘, Asia/Seoul)
    --out DIR          기준 폴더 (기본: 이 폴더의 assets/cards)
    --handle TEXT      카드 우상단 계정 핸들 (기본: @today.kitty.kr)
    --brand TEXT       카드 좌상단 브랜드 문구
    --accent HEX       강조색 (기본: #ff4d8d)
    --theme dark|light 배경 테마
    --hub URL          CTA 카드에 넣을 허브 주소
    --image PATH       표지·디테일 카드에 넣을 실물 컷(직접 찍은 사진/공식 제공 이미지)
    --quality N        JPEG 품질 (기본 92)
    --verify DIR       렌더 없이 해당 폴더의 카드 규격(1080×1350 JPEG)만 검사
    --json             결과를 JSON 한 줄로 출력(자동화용)

폰트
----
    기본: /usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf
    환경변수 HK_FONT_REGULAR / HK_FONT_BOLD 로 교체 가능(Pretendard 등).
    Bold 파일이 없으면 외곽선(stroke)으로 굵기를 흉내 낸다.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

HERE = pathlib.Path(__file__).resolve().parent
DATA_PATH = HERE / "data.json"
TZ = ZoneInfo("Asia/Seoul")

W, H = 1080, 1350
PAD = 72

DEFAULT_HANDLE = "@today.kitty.kr"
DEFAULT_BRAND = "HELLO KITTY 신상"
DEFAULT_ACCENT = "#ff4d8d"
DEFAULT_HUB = ""

# 공식 채널 (2026-12-12 확정) — 캡션·CTA 카드에 같은 값으로 들어간다.
PROFILE_LINK = "https://litt.ly/today.kitty.kr"
PROFILE_LINK_LABEL = "litt.ly/today.kitty.kr"
INSTAGRAM_URL = "https://www.instagram.com/today.kitty.kr/"
CONTACT_EMAIL = "todaykitty.kr@gmail.com"

FONT_CANDIDATES_REGULAR = [
    os.environ.get("HK_FONT_REGULAR", ""),
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
]
FONT_CANDIDATES_BOLD = [
    os.environ.get("HK_FONT_BOLD", ""),
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Bold.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
]
EMOJI_FONT = "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"

PAL = {
    "dark": {
        "bg": (22, 23, 27), "bg2": (33, 35, 44),
        "ink": (255, 255, 255), "sub": (183, 186, 199), "muted": (127, 132, 147),
        "line": (255, 255, 255, 26), "card": (255, 255, 255, 13), "dot": (255, 255, 255, 13),
    },
    "light": {
        "bg": (253, 247, 250), "bg2": (255, 230, 239),
        "ink": (26, 18, 25), "sub": (95, 88, 102), "muted": (139, 130, 144),
        "line": (20, 10, 15, 31), "card": (255, 255, 255, 184), "dot": (20, 10, 15, 18),
    },
}


# ---------------------------------------------------------------------------
# 색 / 폰트 유틸
# ---------------------------------------------------------------------------
def hex_rgb(value: str):
    value = (value or DEFAULT_ACCENT).lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return hex_rgb(DEFAULT_ACCENT)


def rgba(color, alpha: float):
    r, g, b = color[:3]
    return (r, g, b, max(0, min(255, int(round(alpha * 255)))))


def first_existing(paths):
    for path in paths:
        if path and pathlib.Path(path).exists():
            return path
    return None


class Fonts:
    def __init__(self):
        self.regular_path = first_existing(FONT_CANDIDATES_REGULAR)
        self.bold_path = first_existing(FONT_CANDIDATES_BOLD)
        if not self.regular_path:
            raise SystemExit("[x] 한글 폰트를 찾을 수 없습니다. HK_FONT_REGULAR 환경변수로 지정하세요.")
        self._cache = {}

    def get(self, size: int, weight: int = 500):
        size = max(8, int(round(size)))
        bold = weight >= 700 and bool(self.bold_path)
        key = (size, bold)
        if key not in self._cache:
            path = self.bold_path if bold else self.regular_path
            self._cache[key] = ImageFont.truetype(path, size)
        return self._cache[key]

    @staticmethod
    def stroke_for(size: int, weight: int) -> int:
        """Bold 폰트가 없을 때 굵기를 흉내 내는 외곽선 두께."""
        if weight >= 900:
            return max(1, int(round(size * 0.035)))
        if weight >= 700:
            return max(1, int(round(size * 0.022)))
        return 0


FONTS: Fonts | None = None


def get_fonts():
    global FONTS
    if FONTS is None:
        FONTS = Fonts()
    return FONTS


# ---------------------------------------------------------------------------
# 텍스트 배치
# ---------------------------------------------------------------------------
def text_width(draw, txt: str, size: int, weight: int = 500) -> float:
    font = get_fonts().get(size, weight)
    return draw.textlength(txt, font=font)


def wrap_text(draw, txt: str, max_w: float, size: int, weight: int = 500):
    """한글 위주 줄바꿈: 공백 단위로 붙여 보고, 넘치면 글자 단위로 자른다."""
    txt = (txt or "").replace("\n", " ")
    lines, cur = [], ""
    for word in txt.split(" "):
        candidate = word if not cur else cur + " " + word
        if text_width(draw, candidate, size, weight) <= max_w:
            cur = candidate
            continue
        if cur:
            lines.append(cur)
            cur = ""
        # 단어 하나가 폭을 넘는 경우 글자 단위로 자른다
        buf = ""
        for ch in word:
            if text_width(draw, buf + ch, size, weight) <= max_w:
                buf += ch
            else:
                if buf:
                    lines.append(buf)
                buf = ch
        cur = buf
    if cur:
        lines.append(cur)
    return lines or [""]


def fit_text(draw, txt: str, max_w: float, max_lines: int, max_size: int,
             min_size: int, weight: int = 500):
    """폭·줄수에 맞는 가장 큰 글자 크기와 줄 목록을 돌려준다."""
    size = max_size
    while size > min_size:
        lines = wrap_text(draw, txt, max_w, size, weight)
        if len(lines) <= max_lines:
            return lines, size
        size -= 2
    return wrap_text(draw, txt, max_w, min_size, weight)[:max_lines], min_size


def draw_lines(draw, lines, x: float, y_top: float, line_h: float, color,
               size: int, weight: int = 500, align: str = "left", max_w: float = 0):
    """줄 목록을 그리고 다음 y 를 돌려준다. align: left|center|right"""
    font = get_fonts().get(size, weight)
    stroke = Fonts.stroke_for(size, weight)
    y = y_top
    for line in lines:
        if align == "center":
            draw.text((x, y), line, font=font, fill=color, anchor="ma",
                      stroke_width=stroke, stroke_fill=color)
        elif align == "right":
            draw.text((x, y), line, font=font, fill=color, anchor="ra",
                      stroke_width=stroke, stroke_fill=color)
        else:
            draw.text((x, y), line, font=font, fill=color, anchor="la",
                      stroke_width=stroke, stroke_fill=color)
        y += line_h
    return y


def pill(draw, txt: str, x: float, y: float, *, size: int = 24, weight: int = 800,
         fill=None, stroke=None, color=None, pad_x: int = 20, align: str = "left",
         pad_y: int = 12):
    font = get_fonts().get(size, weight)
    width = draw.textlength(txt, font=font)
    box_w = width + pad_x * 2
    box_h = size + pad_y * 2
    left = x if align == "left" else x - box_w
    top = y
    draw.rounded_rectangle([left, top, left + box_w, top + box_h], radius=box_h / 2,
                           fill=fill, outline=stroke, width=2 if stroke else 0)
    draw.text((left + box_w / 2, top + box_h / 2 - size * 0.04), txt, font=font,
              fill=color, anchor="mm",
              stroke_width=Fonts.stroke_for(size, weight), stroke_fill=color)
    return box_h


# ---------------------------------------------------------------------------
# 배경 / 공통 프레임
# ---------------------------------------------------------------------------
def paint_base(theme: str, accent):
    """배경(RGB)을 만든다. 이후 모든 그리기는 ImageDraw.Draw(img, "RGBA") 로 알파 합성한다."""
    p = PAL[theme]
    img = Image.new("RGB", (W, H), p["bg"])
    draw = ImageDraw.Draw(img)
    for y in range(H):
        t = y / (H - 1)
        col = tuple(int(p["bg"][i] + (p["bg2"][i] - p["bg"][i]) * t) for i in range(3))
        draw.line([(0, y), (W, y)], fill=col)

    # 우상단 강조색 글로우: 반지름에 따라 선형으로 사라지는 마스크(사각 경계 없음)
    cx, cy, radius = int(W * 0.86), -110, 900
    gradient = Image.radial_gradient("L").resize((radius * 2, radius * 2))
    lut = [max(0, min(255, int(255 * 0.42 * (1 - 1.41421356 * (v / 255))))) for v in range(256)]
    mask = gradient.point(lut)
    patch = Image.new("RGBA", (radius * 2, radius * 2), rgba(accent, 255))
    patch.putalpha(mask)
    glow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    glow_layer.alpha_composite(patch, (cx - radius, cy - radius))
    img = Image.alpha_composite(img.convert("RGBA"), glow_layer).convert("RGB")

    # 도트 그리드
    draw = ImageDraw.Draw(img, "RGBA")
    dot = p["dot"]
    y = 44
    while y < H:
        x = 44
        while x < W:
            draw.ellipse([x - 1.5, y - 1.5, x + 1.5, y + 1.5], fill=dot)
            x += 52
        y += 52
    return img


def draw_brand(draw, p, accent, brand: str, handle: str):
    draw.ellipse([80 - 7, 96 - 7, 80 + 7, 96 + 7], fill=accent)
    draw.text((100, 97), brand, font=get_fonts().get(26, 700), fill=p["sub"], anchor="lm")
    draw.text((W - PAD, 97), handle, font=get_fonts().get(24, 600), fill=p["muted"], anchor="rm")


def draw_footer(draw, p, item, page_no: int, total: int):
    draw.line([(PAD, H - 96), (W - PAD, H - 96)], fill=p["line"], width=1)
    src = "출처 · " + (item.get("store") or "판매처 확인")
    if item.get("date_label"):
        src += " / " + item["date_label"]
    draw.text((PAD, H - 58), src, font=get_fonts().get(21, 500), fill=p["muted"], anchor="lm")
    draw.text((W - PAD, H - 58), "%02d / %02d" % (page_no, total), font=get_fonts().get(22, 700),
              fill=p["muted"], anchor="rm")


def dday_text(item):
    dd = item.get("dday") or {}
    today = datetime.now(TZ).date()
    pre = (dd.get("label") + " ") if dd.get("label") else ""

    def parse(value):
        try:
            return date.fromisoformat(value)
        except (TypeError, ValueError):
            return None

    start, end = parse(dd.get("from")), parse(dd.get("to"))
    if dd.get("type") == "always" or (not start and not end):
        return "상시 판매" if dd.get("type") == "always" else "진행 중"
    if end:
        left = (end - today).days
        if left < 0:
            return "종료"
        if left == 0:
            return pre + "D-DAY"
        return pre + "D-" + str(left)
    since = (today - start).days
    if since < 0:
        return (pre if pre else "오픈 ") + "D" + str(since)
    if since == 0:
        return "오늘 시작"
    return "진행 중 D+" + str(since)


def channel_text(item):
    ct = item.get("channel_type")
    return "온라인+매장" if ct == "both" else "온라인" if ct == "online" else "매장"


def load_item(item_id: str | None, latest: bool):
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    items = data.get("items") or []
    if latest or not item_id:
        if not items:
            raise SystemExit("[x] data.json items 가 비어 있습니다")
        return max(items, key=lambda it: (it.get("date") or "", it.get("id") or ""))
    for item in items:
        if item.get("id") == item_id:
            return item
    raise SystemExit("[x] data.json 에 id=%s 아이템이 없습니다" % item_id)


def slide_for(item, index):
    slides = item.get("card_slides") or []
    defaults = [
        {"type": "cover", "layout": "cover", "tag": item.get("category", "신상"),
         "title": item.get("title", ""), "subtitle": item.get("subtitle", "")},
        {"type": "table", "layout": "table", "title": "가격표"},
        {"type": "detail", "layout": "detail", "title": "실물 포인트"},
        {"type": "guide", "layout": "guide", "title": "재고 확인 가이드"},
        {"type": "cta", "layout": "cta", "title": "댓글에 [키티] 남겨주세요"},
    ]
    base = defaults[index] if index < len(defaults) else {"layout": "detail"}
    if index < len(slides) and isinstance(slides[index], dict):
        merged = dict(base)
        merged.update(slides[index])
        return merged
    return base


# ---------------------------------------------------------------------------
# 레이아웃
# ---------------------------------------------------------------------------
def draw_slide_cover(img, draw, item, slide, p, accent, state):
    pill(draw, slide.get("tag") or item.get("category") or "신상", PAD, 158, size=24, weight=800,
         fill=rgba(accent, 0.16), stroke=rgba(accent, 0.5), color=accent)
    pill(draw, dday_text(item), W - PAD, 158, size=26, weight=900, fill=accent,
         color=(255, 255, 255), align="right")

    # 비주얼: 실물 컷이 있으면 사진, 없으면 이모지 원
    if state.get("photo") is not None:
        box = (PAD, 262, W - PAD, 262 + 492)
        draw_photo(img, state["photo"], box, radius=26, accent=accent)
        draw = ImageDraw.Draw(img, "RGBA")
        text_top = 804
    else:
        cx, cy, r = W // 2, 508, 98
        for i in range(28, 0, -1):
            ratio = i / 28
            draw.ellipse([cx - r * ratio, cy - r * ratio, cx + r * ratio, cy + r * ratio],
                         fill=rgba(accent, 0.10 * (1 - ratio) + 0.02))
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=rgba(accent, 0.55), width=3)
        draw.text((cx, cy), item.get("icon") or "🎀", font=emoji_font(92), anchor="mm",
                  embedded_color=True)
        text_top = 804

    lines, size = fit_text(draw, slide.get("title") or item.get("title") or "", 936, 2, 96, 56, 900)
    after = draw_lines(draw, lines, PAD, text_top, size * 1.14, p["ink"], size, 900, "left")

    sub = slide.get("subtitle") or item.get("subtitle") or ""
    if sub:
        s_lines, s_size = fit_text(draw, sub, 900, 2, 32, 24, 500)
        draw_lines(draw, s_lines, PAD, after + 20, s_size * 1.36, p["sub"], s_size, 500, "left")

    price = item.get("price") or "가격 미확인"
    draw.text((PAD, 1132), price, font=get_fonts().get(58, 900), fill=accent, anchor="la",
              stroke_width=Fonts.stroke_for(58, 900), stroke_fill=accent)
    if item.get("store"):
        store_txt = item["store"] + ((" · " + item["sale_method"]) if item.get("sale_method") else "")
        draw.text((W - PAD, 1152), store_txt, font=get_fonts().get(23, 700), fill=p["muted"], anchor="ra")


def draw_slide_table(img, draw, item, slide, p, accent, state):
    lines, size = fit_text(draw, slide.get("title") or "한눈에 보는 가격표", 880, 2, 62, 42, 900)
    y = draw_lines(draw, lines, PAD, 178, size * 1.16, p["ink"], size, 900, "left")

    note = slide.get("note") or " · ".join(x for x in [item.get("date_label"), item.get("store")] if x)
    if note:
        n_lines, _ = fit_text(draw, note, 900, 1, 25, 19, 500)
        draw.text((PAD, y + 12), n_lines[0], font=get_fonts().get(25, 500), fill=p["muted"], anchor="la")

    rows = (item.get("price_table") or [])[:7]
    if not rows:
        rows = [{"name": r[0], "released": "", "price": r[1], "channel": ""} for r in (item.get("specs") or [])]
        if not rows:
            rows = [{"name": item.get("title", ""), "released": "", "price": item.get("price") or "가격 미확인",
                     "channel": ""}]

    top = 386
    col_x = [PAD, 492, 648, 836]
    col_w = [400, 140, 172, 172]
    for label, x in zip(["품명", "발매일", "정가", "온·오프라인"], col_x):
        draw.text((x, top), label, font=get_fonts().get(21, 700), fill=p["muted"], anchor="lm")

    draw.line([(PAD, top + 30), (W - PAD, top + 30)], fill=p["line"], width=2)

    row_top = top + 46
    avail = H - 190 - row_top
    row_h = min(104, int(avail / max(len(rows), 1)))
    name_size = 25 if len(rows) > 5 else 28

    for i, row in enumerate(rows):
        ry = row_top + i * row_h
        if i % 2 == 1:
            fill = rgba((255, 255, 255), 0.028) if state["theme"] == "dark" else rgba(accent, 0.045)
            draw.rounded_rectangle([64, ry + 4, W - 64, ry + row_h - 4], radius=12, fill=fill)

        name_lines = wrap_text(draw, row.get("name", ""), col_w[0], name_size, 700)
        if len(name_lines) > 2:
            name_lines = [name_lines[0], name_lines[1][:-1] + "…"] if len(name_lines[1]) > 1 else [name_lines[0]]
        block_h = len(name_lines) * name_size * 1.25
        ny = ry + row_h / 2 - block_h / 2 + name_size * 0.9
        for line in name_lines:
            draw.text((col_x[0], ny), line, font=get_fonts().get(name_size, 700), fill=p["ink"], anchor="lm",
                      stroke_width=Fonts.stroke_for(name_size, 700), stroke_fill=p["ink"])
            ny += name_size * 1.25

        draw.text((col_x[1], ry + row_h / 2), row.get("released") or "-",
                  font=get_fonts().get(22, 600), fill=p["muted"], anchor="lm")
        draw.text((col_x[2], ry + row_h / 2), row.get("price") or "-",
                  font=get_fonts().get(24, 900), fill=accent, anchor="lm",
                  stroke_width=Fonts.stroke_for(24, 900), stroke_fill=accent)
        draw.text((col_x[3], ry + row_h / 2), row.get("channel") or "-",
                  font=get_fonts().get(21, 600), fill=p["sub"], anchor="lm")

    draw.text((PAD, H - 124), "가격은 확인 시점 기준 · 판매처 사정에 따라 달라질 수 있습니다",
              font=get_fonts().get(20, 500), fill=p["muted"], anchor="ls")

    row_end = row_top + len(rows) * row_h
    if row_end < H - 400:
        info_top = row_end + 34
        bw = (W - PAD * 2 - 32) / 3
        boxes = [
            ("판매 방식", item.get("sale_method") or "판매처 확인"),
            ("구매 채널", channel_text(item)),
            ("재고 확인", (item.get("stock_guide") or {}).get("app") or "매장 문의"),
        ]
        for i, (label, value) in enumerate(boxes):
            bx = PAD + i * (bw + 16)
            draw.rounded_rectangle([bx, info_top, bx + bw, info_top + 116], radius=16,
                                   fill=p["card"], outline=p["line"], width=2)
            draw.text((bx + 18, info_top + 18), label, font=get_fonts().get(19, 700),
                      fill=p["muted"], anchor="la")
            v_lines, v_size = fit_text(draw, value, bw - 36, 1, 27, 18, 800)
            draw.text((bx + 18, info_top + 52), v_lines[0], font=get_fonts().get(v_size, 800),
                      fill=p["ink"], anchor="la")


def draw_slide_detail(img, draw, item, slide, p, accent, state):
    lines, size = fit_text(draw, slide.get("title") or "실물 포인트", 900, 2, 62, 42, 900)
    draw_lines(draw, lines, PAD, 178, size * 1.16, p["ink"], size, 900, "left")

    bullets = slide.get("bullets") or [("%s · %s" % (r[0], r[1])) for r in (item.get("specs") or [])[:3]]
    bullets = bullets[:5]
    start_y = 330
    if state.get("photo") is not None:
        draw_photo(img, state["photo"], (PAD, 320, W - PAD, 320 + 400), radius=24, accent=accent)
        draw = ImageDraw.Draw(img, "RGBA")
        start_y = 780

    avail = H - 180 - start_y
    count = max(len(bullets), 1)
    text_w = 780
    base_size = 36 if len(bullets) > 3 else 40

    prepared = []
    for bullet in bullets:
        b_lines, b_size = fit_text(draw, bullet, text_w, 3, base_size, 26, 600)
        prepared.append({"lines": b_lines, "size": b_size, "block_h": len(b_lines) * b_size * 1.3})
    total_h = sum(x["block_h"] for x in prepared)
    gap = min(90, max(26, (avail - total_h) / count))
    content_h = total_h + gap * max(count - 1, 0)
    # 내용이 적으면 위쪽에 붙이고, 넘칠 때만 중앙 정렬
    cy = start_y + min(48, max(0, (avail - content_h) / 2))

    for i, block in enumerate(prepared):
        draw.ellipse([106 - 27, cy + 30 - 27, 106 + 27, cy + 30 + 27],
                     fill=rgba(accent, 0.16), outline=rgba(accent, 0.55), width=2)
        draw.text((106, cy + 31), "%02d" % (i + 1), font=get_fonts().get(23, 900),
                  fill=accent, anchor="mm",
                  stroke_width=Fonts.stroke_for(23, 900), stroke_fill=accent)
        draw_lines(draw, block["lines"], 156, cy + 30 - block["block_h"] / 2 + block["size"] * 0.12,
                   block["size"] * 1.3, p["ink"], block["size"], 600, "left")
        cy += block["block_h"] + gap


def draw_slide_guide(img, draw, item, slide, p, accent, state):
    lines, size = fit_text(draw, slide.get("title") or "재고 확인 가이드", 900, 2, 62, 42, 900)
    y = draw_lines(draw, lines, PAD, 178, size * 1.16, p["ink"], size, 900, "left")

    sg = item.get("stock_guide") or {}
    app = slide.get("app") or sg.get("app") or "판매처 앱"
    pill(draw, "앱 · " + app, PAD, y + 34, size=24, weight=800,
         fill=rgba(accent, 0.16), stroke=rgba(accent, 0.5), color=accent)

    steps = (slide.get("steps") or sg.get("steps") or [])[:4]
    box_top = max(y + 100, 400)
    tip = slide.get("tip") or sg.get("tip") or ""
    tip_h = 118 if tip else 0
    avail = H - 190 - tip_h - box_top
    step_h = min(150, int(avail / max(len(steps), 1)) - 14)

    for i, step in enumerate(steps):
        by = box_top + i * (step_h + 16)
        draw.rounded_rectangle([PAD, by, W - PAD, by + step_h], radius=18,
                               fill=p["card"], outline=p["line"], width=2)
        draw.text((104, by + step_h / 2), str(i + 1), font=get_fonts().get(30, 900),
                  fill=rgba(accent, 0.9), anchor="lm",
                  stroke_width=Fonts.stroke_for(30, 900), stroke_fill=rgba(accent, 0.9))
        s_lines, s_size = fit_text(draw, step, 800, 2, 31, 24, 600)
        block_h = len(s_lines) * s_size * 1.3
        draw_lines(draw, s_lines, 156, by + step_h / 2 - block_h / 2 + s_size * 0.1,
                   s_size * 1.3, p["ink"], s_size, 600, "left")

    if tip:
        ty = H - 190 - 118
        draw.rounded_rectangle([PAD, ty, W - PAD, ty + 112], radius=16, fill=rgba(accent, 0.07))
        draw.rounded_rectangle([PAD, ty, PAD + 6, ty + 112], radius=3, fill=accent)
        draw.text((96, ty + 16), "TIP", font=get_fonts().get(20, 800), fill=accent, anchor="la",
                  stroke_width=Fonts.stroke_for(20, 800), stroke_fill=accent)
        t_lines, t_size = fit_text(draw, tip, 840, 2, 25, 19, 500)
        draw_lines(draw, t_lines, 96, ty + 46, t_size * 1.35, p["sub"], t_size, 500, "left")


def draw_slide_cta(img, draw, item, slide, p, accent, state):
    # 배경 이모지 워터마크 (작은 컬러 이모지를 키워서 은은하게)
    try:
        tile = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((100, 100), item.get("icon") or "🎀", font=emoji_font(120),
                                  anchor="mm", embedded_color=True)
        tile = tile.resize((430, 430), Image.LANCZOS)
        alpha = tile.split()[3].point(lambda v: int(v * (0.10 if state["theme"] == "dark" else 0.16)))
        tile.putalpha(alpha)
        watermark = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        watermark.alpha_composite(tile, (W // 2 - 215, 1090 - 215))
        img.paste(Image.alpha_composite(img.convert("RGBA"), watermark).convert("RGB"), (0, 0))
        draw = ImageDraw.Draw(img, "RGBA")
    except Exception:  # noqa: BLE001 - 이모지 폰트가 없으면 워터마크만 생략
        pass

    lines, size = fit_text(draw, slide.get("title") or "댓글에 [키티] 남겨주세요", 900, 3, 88, 52, 900)
    after = draw_lines(draw, lines, W / 2, 300, size * 1.2, p["ink"], size, 900, "center")

    body = slide.get("body") or "재고 조회 링크와 판매처 바로가기를 DM으로 보내드려요"
    b_lines, b_size = fit_text(draw, body, 840, 3, 36, 26, 500)
    by = after + 36
    draw_lines(draw, b_lines, W / 2, by, b_size * 1.42, p["sub"], b_size, 500, "center")

    box_y = max(by + len(b_lines) * b_size * 1.42 + 54, 800)
    box_w, box_h = 620, 104
    box_x = (W - box_w) / 2
    draw.rounded_rectangle([box_x, box_y, box_x + box_w, box_y + box_h], radius=52,
                           fill=rgba(accent, 0.14), outline=rgba(accent, 0.6), width=2)
    draw.text((W / 2, box_y + box_h / 2 + 2), "댓글에 [키티] 남기기", font=get_fonts().get(38, 900),
              fill=accent, anchor="mm",
              stroke_width=Fonts.stroke_for(38, 900), stroke_fill=accent)

    draw.text((W / 2, box_y + box_h + 92), state["handle"], font=get_fonts().get(52, 900),
              fill=p["ink"], anchor="mm",
              stroke_width=Fonts.stroke_for(52, 900), stroke_fill=p["ink"])

    # 프로필 링크(리틀리) — 워터마크 위에 겹치므로 얇은 알약 배경을 깔아 가독성을 확보한다.
    link_font = get_fonts().get(26, 600)
    link_y = box_y + box_h + 150
    link_w = draw.textlength(PROFILE_LINK_LABEL, font=link_font)
    pill = (0, 0, 0, 96) if state["theme"] == "dark" else (255, 255, 255, 168)
    draw.rounded_rectangle([W / 2 - link_w / 2 - 26, link_y - 30, W / 2 + link_w / 2 + 26, link_y + 30],
                           radius=30, fill=pill)
    draw.text((W / 2, link_y + 1), PROFILE_LINK_LABEL, font=link_font, fill=p["sub"], anchor="mm")

    if state.get("hub"):
        draw.text((W / 2, box_y + box_h + 194), state["hub"], font=get_fonts().get(22, 500),
                  fill=p["muted"], anchor="mm")


def draw_photo(img, photo, box, radius: int, accent):
    x1, y1, x2, y2 = [int(v) for v in box]
    bw, bh = x2 - x1, y2 - y1
    ph = photo.copy()
    ratio = max(bw / ph.width, bh / ph.height)
    ph = ph.resize((max(1, int(ph.width * ratio)), max(1, int(ph.height * ratio))), Image.LANCZOS)
    left = (ph.width - bw) // 2
    top = (ph.height - bh) // 2
    ph = ph.crop((left, top, left + bw, top + bh)).convert("RGB")
    mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, bw - 1, bh - 1], radius=radius, fill=255)
    img.paste(ph, (x1, y1), mask)
    ImageDraw.Draw(img, "RGBA").rounded_rectangle([x1, y1, x2, y2], radius=radius,
                                                 outline=rgba(accent, 0.35), width=2)


def emoji_font(size: int):
    """컬러 이모지 폰트는 비트맵 크기가 고정(136px)이라 요청 크기와 무관하게 로드한다."""
    try:
        return ImageFont.truetype(EMOJI_FONT, 109)
    except Exception:  # noqa: BLE001
        return get_fonts().get(max(24, size // 2), 900)


LAYOUTS = {
    "cover": draw_slide_cover,
    "table": draw_slide_table,
    "detail": draw_slide_detail,
    "guide": draw_slide_guide,
    "cta": draw_slide_cta,
}


# ---------------------------------------------------------------------------
# 캡션
# ---------------------------------------------------------------------------
DISCLOSURE = ("본 게시물은 제휴(어필리에이트) 링크를 포함할 수 있으며, "
              "이를 통한 구매 시 일정 수수료를 받을 수 있습니다.")


def build_caption(item, hub: str = ""):
    lines = []
    title = item.get("title") or ""
    price = item.get("price") or ""
    lines.append(("%s %s" % (title, price)).strip())
    if item.get("subtitle"):
        lines.append(item["subtitle"])
    lines.append("")

    table = (item.get("price_table") or [])[:4]
    if table:
        lines.append("[가격/구성]")
        for row in table:
            parts = [row.get("name", "")]
            if row.get("price"):
                parts.append(row["price"])
            if row.get("released"):
                parts.append(row["released"])
            lines.append("· " + " / ".join(p for p in parts if p))
        lines.append("")

    guide = (item.get("stock_guide") or {})
    if guide.get("steps"):
        lines.append("[재고 확인]")
        for i, step in enumerate(guide["steps"][:3], 1):
            lines.append("%d. %s" % (i, step))
        lines.append("")

    if item.get("sale_note"):
        lines.append("· " + item["sale_note"])
    if hub:
        lines.append("자세한 정보와 판매처 링크: " + hub)
    lines.append("")
    lines.append("댓글에 [키티] 남겨주시면 재고 조회 링크를 DM으로 보내드려요.")
    lines.append("프로필 링크: %s (판매처 링크 모음)" % PROFILE_LINK_LABEL)
    lines.append("제휴·문의: %s" % CONTACT_EMAIL)
    lines.append("")
    lines.append("#헬로키티 #산리오 #신상 #굿즈 #콜라보")
    lines.append(DISCLOSURE)
    return "\n".join(lines)[:2200]


# ---------------------------------------------------------------------------
# 렌더 / 검증
# ---------------------------------------------------------------------------
def render(item, out_dir: pathlib.Path, opts):
    fonts = get_fonts()
    theme = opts.theme
    accent = hex_rgb(opts.accent)
    p = PAL[theme]
    state = {
        "theme": theme, "handle": opts.handle, "hub": opts.hub or "",
        "photo": None,
    }
    if opts.image:
        path = pathlib.Path(opts.image)
        if not path.exists():
            raise SystemExit("[x] 이미지 없음: %s" % path)
        state["photo"] = Image.open(path).convert("RGB")

    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for index in range(5):
        slide = slide_for(item, index)
        layout = slide.get("layout") or slide.get("type") or "detail"
        painter = LAYOUTS.get(layout, draw_slide_detail)

        img = paint_base(theme, accent)
        draw = ImageDraw.Draw(img, "RGBA")
        draw_brand(draw, p, accent, opts.brand, opts.handle)
        painter(img, draw, item, slide, p, accent, state)
        draw = ImageDraw.Draw(img, "RGBA")
        draw_footer(draw, p, item, index + 1, 5)

        path = out_dir / ("%d.jpg" % (index + 1))
        img.convert("RGB").save(path, "JPEG", quality=opts.quality, optimize=True,
                                subsampling=1, dpi=(72, 72))
        written.append(path)

    meta = {
        "item_id": item.get("id"),
        "title": item.get("title"),
        "date": opts.date,
        "generated_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "size": [W, H],
        "format": "JPEG",
        "handle": opts.handle,
        "theme": theme,
        "accent": opts.accent,
        "hub": opts.hub or "",
        "files": [rel_path(pth) for pth in written],
        "caption": build_caption(item, opts.hub or ""),
        "disclosure": DISCLOSURE,
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "caption.txt").write_text(meta["caption"], encoding="utf-8")
    return written, meta


def rel_path(path: pathlib.Path) -> str:
    """허브 폴더 기준 상대 경로(배포 후 URL 경로와 같게)."""
    try:
        return str(path.resolve().relative_to(HERE))
    except ValueError:
        return str(path)


def verify_dir(target: pathlib.Path):
    report = []
    ok = True
    for i in range(1, 6):
        path = target / ("%d.jpg" % i)
        if not path.exists():
            report.append({"file": str(path), "ok": False, "error": "파일 없음"})
            ok = False
            continue
        with Image.open(path) as img:
            entry = {
                "file": str(path), "ok": img.size == (W, H) and img.format == "JPEG",
                "size": list(img.size), "format": img.format,
                "mode": img.mode, "bytes": path.stat().st_size,
            }
            if not entry["ok"]:
                ok = False
            report.append(entry)
    return ok, report


def main(argv=None):
    parser = argparse.ArgumentParser(description="헬로키티 카드뉴스 5장 JPEG 렌더러")
    parser.add_argument("--id", help="data.json 아이템 id")
    parser.add_argument("--latest", action="store_true", help="가장 최근 date 아이템 사용")
    parser.add_argument("--date", help="출력 폴더 날짜 (기본: 오늘)")
    parser.add_argument("--out", default=str(HERE / "assets" / "cards"), help="기준 폴더")
    parser.add_argument("--handle", default=DEFAULT_HANDLE)
    parser.add_argument("--brand", default=DEFAULT_BRAND)
    parser.add_argument("--accent", default=DEFAULT_ACCENT)
    parser.add_argument("--theme", default="dark", choices=["dark", "light"])
    parser.add_argument("--hub", default=DEFAULT_HUB)
    parser.add_argument("--image", help="실물 컷 이미지 경로(선택)")
    parser.add_argument("--quality", type=int, default=92)
    parser.add_argument("--verify", help="렌더 없이 해당 폴더 규격 검사")
    parser.add_argument("--json", action="store_true", help="결과 JSON 출력")
    opts = parser.parse_args(argv)

    if opts.verify:
        target = pathlib.Path(opts.verify)
        ok, report = verify_dir(target)
        if opts.json:
            print(json.dumps({"ok": ok, "files": report}, ensure_ascii=False))
        else:
            for entry in report:
                print("%-40s %s %s %s" % (pathlib.Path(entry["file"]).name,
                                          "OK" if entry["ok"] else "FAIL",
                                          entry.get("size"), entry.get("format")))
            print("검증:", "통과" if ok else "실패")
        return 0 if ok else 1

    opts.date = opts.date or datetime.now(TZ).date().isoformat()
    if not opts.hub:
        opts.hub = os.environ.get("GITHUB_PAGES_BASE_URL", "")
    item = load_item(opts.id, opts.latest)
    out_dir = pathlib.Path(opts.out) / opts.date
    written, meta = render(item, out_dir, opts)
    ok, report = verify_dir(out_dir)

    if opts.json:
        print(json.dumps({"ok": ok, "item": item.get("id"), "dir": str(out_dir),
                          "files": [str(p) for p in written], "caption_chars": len(meta["caption"]),
                          "verify": report}, ensure_ascii=False))
    else:
        print("=" * 74)
        print("카드 렌더 · %s · %s" % (item.get("id"), item.get("title")))
        print("=" * 74)
        for entry in report:
            print("%-8s %s  %s  %6.1f KB  %s" % (
                pathlib.Path(entry["file"]).name,
                "OK  " if entry["ok"] else "FAIL",
                "%dx%d" % tuple(entry["size"]) if entry.get("size") else "-",
                entry.get("bytes", 0) / 1024,
                pathlib.Path(entry["file"]).parent.name))
        print("-" * 74)
        print("출력: %s" % out_dir)
        print("메타: %s · 캡션 %d자" % (out_dir / "meta.json", len(meta["caption"])))
        print("검증:", "통과 (1080x1350 JPEG × 5)" if ok else "실패")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
