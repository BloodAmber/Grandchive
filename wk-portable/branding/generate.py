"""Derive the web and Windows artwork from the supplied SVG. Build-time only."""
from pathlib import Path
from io import BytesIO
from xml.etree import ElementTree as ET
from PIL import Image, ImageDraw, ImageFilter
import fitz
import struct

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT.parent / 'wk-review' / 'frontend'
SOURCE = ROOT / 'branding' / 'Grandchive.svg'
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
ET.register_namespace('', 'http://www.w3.org/2000/svg')


def artwork(emblem):
    svg = ET.parse(SOURCE).getroot()
    if emblem:
        svg.remove(svg.find("./*[@id='wordmark']"))
    with fitz.open(stream=ET.tostring(svg), filetype='svg') as doc:
        px = doc[0].get_pixmap(matrix=fitz.Matrix(2, 2), alpha=True)
    alpha = Image.frombytes('RGBA', (px.width, px.height), px.samples).getchannel('A')
    left, top, right, bottom = alpha.getbbox()
    x, y = left // 2 - 3, top // 2 - 3
    w, h = (right + 1) // 2 - x + 3, (bottom + 1) // 2 - y + 3
    svg.attrib.update(width=str(w), height=str(h), viewBox=f'{x} {y} {w} {h}')
    filename = 'grandchive-emblem.svg' if emblem else 'grandchive.svg'
    (WEB / 'src/assets/img' / filename).write_bytes(ET.tostring(svg, encoding='utf-8'))
    return alpha.crop((left, top, right, bottom))


def tile(alpha, size):
    edge = size * 8
    image = Image.new('RGBA', (edge, edge))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, edge - 1, edge - 1), radius=round(edge * .21),
                           fill='#fafaf8', outline='#dededb', width=max(2, edge // 80))
    height = int(edge * (.92 if size <= 32 else .86))
    mask = alpha.resize((round(height * alpha.width / alpha.height), height), Image.Resampling.LANCZOS)
    if size <= 48:
        # Give fine strokes a fraction of a pixel of extra weight at tray sizes.
        mask = mask.filter(ImageFilter.MaxFilter(3))
    image.paste((0, 0, 0, 255), ((edge - mask.width)//2, (edge - height)//2,
                                (edge - mask.width)//2 + mask.width, (edge + height)//2), mask)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def letter_tile(size):
    # Use the original W's optical footprint, contrast and slant. Align the
    # crossbar and open the counter on low-DPI taskbars.
    svg = ET.parse(ROOT / 'branding/tray-A.svg').getroot()
    if size <= 24:
        svg.find('{http://www.w3.org/2000/svg}path').set(
            'd', 'M24 208 118 48H179L205 208H156L152 176H90L73 208Z M103 144H149L141 76Z')
    with fitz.open(stream=ET.tostring(svg), filetype='svg') as doc:
        px = doc[0].get_pixmap(matrix=fitz.Matrix(4, 4), alpha=True)
    image = Image.frombytes('RGBa', (px.width, px.height), px.samples).convert('RGBA')
    return image.resize((size, size), Image.Resampling.LANCZOS)


def write_icons(render, paths):
    # Store each independently rendered frame as PNG (Vista+).
    directory = bytearray(struct.pack('<HHH', 0, 1, len(SIZES)))
    frames = bytearray()
    for size in SIZES:
        buf = BytesIO()
        render(size).save(buf, 'PNG')
        frame = buf.getvalue()
        directory += struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32,
                                 len(frame), 6 + 16 * len(SIZES) + len(frames))
        frames += frame
    for icon in paths:
        icon.write_bytes(directory + frames)
        with Image.open(icon) as check:
            assert check.ico.sizes() == {(s, s) for s in SIZES}

def main():
    artwork(False)
    alpha = artwork(True)
    write_icons(lambda size: tile(alpha, size), (WEB / 'public/favicon.ico',))
    write_icons(letter_tile, (ROOT / 'launcher.ico', ROOT / 'tray.ico'))
    tile(alpha, 180).save(WEB / 'public/apple-touch-icon.png')
    print('Grandchive SVGs and Windows icons ready', SIZES)


if __name__ == '__main__':
    main()
