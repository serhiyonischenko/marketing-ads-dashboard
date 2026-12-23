#!/usr/bin/env python3
"""Рисует фон дашборда: градиент, неоновые рамки карточек и фигуры в шапке. Данных на картинке нет.

  pip install pillow
  python make_background.py        # перезаписывает background.png и correlation.png рядом со скриптом

Размеры карточек берутся из build_workbook.boxes(), поэтому рамки совпадают с листами Tableau.
"""
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter

import build_workbook as bw

S = 2  # запас чёткости
W, H = bw.WIDTH * S, bw.HEIGHT * S
NEON = ("#d04bff", "#ff4fb0", "#ff8a1f", "#ffe14d", "#39ffb0", "#1fb6ff")


def rgb(c):
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def vertical(size, top, bottom):
    line = Image.new("RGB", (1, size[1]))
    line.putdata([mix(top, bottom, y / max(1, size[1] - 1)) for y in range(size[1])])
    return line.resize(size)


def glow(img, blobs):
    """Мягкие цветные пятна: рисуются в 1/8 размера, поэтому быстро."""
    small = Image.new("RGB", (W // 8, H // 8))
    d = ImageDraw.Draw(small)
    for x, y, r, c, k in blobs:
        x, y, r = x * S / 8, y * S / 8, r * S / 8
        d.ellipse((x - r, y - r, x + r, y + r), fill=mix((0, 0, 0), rgb(c), k))
    return ImageChops.screen(img, small.filter(ImageFilter.GaussianBlur(26)).resize((W, H), Image.BICUBIC))


def neon(img, draw_shape, blur, strength=1.0):
    """Фигура со свечением: размытая копия под чёткой."""
    layer = Image.new("RGB", (W, H))
    draw_shape(ImageDraw.Draw(layer))
    half = layer.resize((W // 4, H // 4)).filter(ImageFilter.GaussianBlur(blur * S / 4)).resize((W, H), Image.BICUBIC)
    if strength != 1.0:
        half = half.point(lambda v: min(255, round(v * strength)))
    return ImageChops.lighter(ImageChops.screen(img, half), layer)


def rounded(box, pad):
    x, y, w, h = box
    return [round((x + pad) * S), round((y + pad) * S), round((x + w - pad) * S), round((y + h - pad) * S)]


def equalizer(d):
    """Слева в шапке: столбики вверх и отражение вниз."""
    heights = [8, 14, 21, 16, 26, 31, 23, 28, 18, 23, 13, 8]
    for i, h in enumerate(heights):
        x, c = 28 + i * 18, rgb(NEON[i * len(NEON) // len(heights)])
        d.rounded_rectangle([x * S, (40 - h) * S, (x + 9) * S, 39 * S], 4 * S, fill=c)
        d.rounded_rectangle([x * S, 43 * S, (x + 9) * S, (43 + h * 0.7) * S], 4 * S, fill=mix((15, 17, 26), c, 0.5))


def coins(d):
    """Справа в шапке: растущие стопки монет."""
    for i, c in enumerate(NEON):
        x, color = 1088 + i * 32, rgb(c)
        for n in range(i + 1):
            y = 58 - n * 7
            d.ellipse([x * S, (y - 4) * S, (x + 27) * S, (y + 6) * S], fill=mix((0, 0, 0), color, 0.55))
            d.ellipse([x * S, (y - 6) * S, (x + 27) * S, (y + 4) * S], fill=color)
            d.ellipse([(x + 9) * S, (y - 3) * S, (x + 18) * S, (y + 1) * S], fill=mix((0, 0, 0), color, 0.35))


def correlation():
    """Карточка корреляции: вокруг рамки цвет листа Spend vs Leads, поверх которого она лежит."""
    _, _, w, h, color = bw.boxes()[bw.CORR_SHEET]
    img = Image.new("RGB", (round(w * S), round(h * S)), bw.card_fill(bw.SPEND_LEADS))
    box = rounded((0, 0, w, h), 5)
    halo = Image.new("RGB", img.size)
    ImageDraw.Draw(halo).rounded_rectangle(box, 8 * S, outline=rgb(color), width=2 * S)
    img = ImageChops.screen(img, halo.filter(ImageFilter.GaussianBlur(1.6 * S)))
    ImageDraw.Draw(img).rounded_rectangle(box, 8 * S, fill=bw.card_fill(bw.CORR_SHEET), outline=rgb(color), width=round(1.6 * S))
    return img


def main():
    img = vertical((W, H), (13, 12, 34), (9, 14, 26))
    img = glow(img, [(80, 60, 230, "#8a2bff", 0.55), (1230, 90, 230, "#ff2ea6", 0.42), (650, 480, 300, "#0a4bff", 0.30),
                     (60, 860, 260, "#ff2ea6", 0.34), (1250, 900, 280, "#00b8a0", 0.34), (660, 1040, 220, "#ff8a1f", 0.20)])
    for name, (x, y, w, h, color) in bw.boxes().items():
        if name == bw.CORR_SHEET:  # лежит поверх графика, для неё отдельная картинка
            continue
        small = name.startswith("KPI")
        box, radius = rounded((x, y, w, h), 5), (8 if small else 16) * S
        size = (box[2] - box[0], box[3] - box[1])
        img = neon(img, lambda d: d.rounded_rectangle(box, radius, outline=rgb(color), width=round((1.6 if small else 1.3) * S)), 7, 1.3)
        # Заливка после свечения: внутри ровный цвет листа, иначе был бы виден его прямоугольник
        inner = round(2 * S)
        core = Image.new("L", size, 0)
        ImageDraw.Draw(core).rounded_rectangle([inner, inner, size[0] - 1 - inner, size[1] - 1 - inner], radius - inner, fill=255)
        img.paste(rgb(bw.card_fill(name)), (*box[:2], box[0] + size[0], box[1] + size[1]), core)
    img = neon(neon(img, equalizer, 4, 0.8), coins, 4, 0.6)
    folder = os.path.dirname(os.path.abspath(__file__))
    img.save(os.path.join(folder, "background.png"))
    correlation().save(os.path.join(folder, "correlation.png"))


if __name__ == "__main__":
    main()
