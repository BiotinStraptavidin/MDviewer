"""Draws mdviewer.ico (and a preview PNG). Run again after tweaking the design."""
import os

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
S = 1024  # draw large, scale down for crisp small sizes


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def draw():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # Rounded tile with a diagonal blue gradient.
    grad = Image.new("RGBA", (S, S))
    top, bottom = (72, 132, 255), (30, 64, 175)
    px = grad.load()
    for y in range(S):
        for x in range(S):
            px[x, y] = lerp(top, bottom, (x * 0.35 + y * 0.65) / S) + (255,)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((40, 40, S - 40, S - 40), radius=220, fill=255)
    img.paste(grad, (0, 0), mask)

    # Soft shadow under the page.
    page = (250, 190, 774, 870)
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((page[0] + 10, page[1] + 26, page[2] + 10, page[3] + 26), radius=48, fill=(10, 25, 80, 110))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(26)))

    d = ImageDraw.Draw(img)
    fold = 150
    x0, y0, x1, y1 = page
    # Page with a folded top-right corner.
    d.rounded_rectangle(page, radius=48, fill=(255, 255, 255, 255))
    d.polygon([(x1 - fold, y0 - 1), (x1 + 1, y0 - 1), (x1 + 1, y0 + fold)], fill=(0, 0, 0, 0))
    img_px = img.load()
    for y in range(y0, y0 + fold + 1):  # re-fill the cut corner from the tile gradient
        for x in range(x1 - fold, x1 + 2):
            if (x - (x1 - fold)) > (y - y0) and mask.getpixel((x, y)):
                img_px[x, y] = grad.getpixel((x, y))
    d.polygon([(x1 - fold, y0), (x1 - fold, y0 + fold - 24), (x1 - fold + 24, y0 + fold), (x1, y0 + fold)], fill=(205, 219, 250, 255))

    # Line-number gutter dots, text lines, and the amber "changed" bar.
    gutter_x = x0 + 70
    rows = [(330, 0.62), (420, 0.86), (510, 0.74), (600, 0.86), (690, 0.55)]
    for i, (y, w) in enumerate(rows):
        d.ellipse((gutter_x - 16, y - 16, gutter_x + 16, y + 16), fill=(176, 190, 214, 255))
        lx0 = x0 + 140
        lx1 = lx0 + (x1 - 60 - lx0) * w
        color = (36, 48, 72, 255) if i == 0 else (120, 134, 160, 255)
        d.rounded_rectangle((lx0, y - 20, lx1, y + 20), radius=20, fill=color)
    d.rounded_rectangle((x0 + 104, 470, x0 + 122, 650), radius=9, fill=(240, 170, 20, 255))
    return img


def main():
    big = draw()
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(HERE, "mdviewer.png"))
    sizes = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)]
    big.save(os.path.join(HERE, "mdviewer.ico"), sizes=sizes)
    print("wrote mdviewer.ico")


if __name__ == "__main__":
    main()
