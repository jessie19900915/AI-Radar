"""将 UTF-8 JSON 表格渲染为 PNG，recommend / avoid 使用从 1 起的数据行号。"""
import argparse
import json
import os
import re
from math import ceil
from pathlib import Path
from tempfile import NamedTemporaryFile
from PIL import Image, ImageDraw, ImageFont
from hardrules import ws


def _font(text):
    roots = (Path("/usr/share/fonts"), Path("/usr/local/share/fonts"))
    patterns = ("NotoSansCJK*Regular*", "NotoSansSC*Regular*", "wqy-*.ttc")
    candidates = [p for pattern in patterns for root in roots for p in sorted(root.rglob(pattern))]
    if os.name == "nt":
        candidates.insert(0, Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts/msyh.ttc")
    for path in [*candidates, Path(__file__).with_name("NotoSansSC-R.otf"), "DejaVuSans.ttf"]:
        try:
            font = ImageFont.truetype(str(path), 34)
        except OSError:
            continue
        missing = bytes(font.getmask("\u0378"))  # 未分配码位用于检测缺字方框
        if all(bytes(font.getmask(ch)) != missing for ch in set(text) if not ch.isspace()):
            return font
    raise ValueError("字体无法覆盖表中文字，请检查 Noto Sans CJK / WenQuanYi / 微软雅黑，并移除罕见 Emoji")

def render_card(card_id, data):
    if not re.fullmatch(r"[\w-]+", card_id, re.ASCII):
        raise ValueError("id 仅接受英文字母、数字、下划线、连字符")
    title = " ".join(str(data.get("title", "")).splitlines())
    headers, rows = data["headers"], data["rows"]
    if not isinstance(headers, list) or not headers or not isinstance(rows, list) or not rows:
        raise ValueError("headers 与 rows 必须是非空数组")
    if any(not isinstance(row, list) or len(row) != len(headers) for row in rows):
        raise ValueError("每行列数须与 headers 一致")
    recommend, avoid = set(data.get("recommend", [])), set(data.get("avoid", []))
    if recommend & avoid or (recommend | avoid) - set(range(1, len(rows) + 1)):
        raise ValueError("recommend 与 avoid 须使用有效、互不重叠的行号")
    cells = [[str(cell).expandtabs().splitlines() or [""] for cell in row] for row in [headers, *rows]]
    font = _font(title + "".join(line for row in cells for cell in row for line in cell))
    title_font = font.font_variant(size=50)
    widths = [max(144, ceil(max(font.getlength(line) for cell in col for line in cell)) + 54)
              for col in zip(*cells)]
    heights = [max(len(cell) for cell in row) * 48 + 25 for row in cells]
    pad, table_y = 54, 142 if title else 54
    width = max(1080, sum(widths) + 2 * pad, ceil(title_font.getlength(title)) + 2 * pad)
    widths[-1] += width - 2 * pad - sum(widths)
    image = Image.new("RGB", (width, table_y + sum(heights) + pad), "#F3F6FA")
    draw = ImageDraw.Draw(image)
    if title:
        draw.text((pad, 41), title, font=title_font, fill="#192C43", anchor="lt")
    y = table_y
    for index, (row, height) in enumerate(zip(cells, heights)):
        background, foreground, stripe = ("#FFFFFF" if index % 2 else "#F8F9FC"), "#26394D", None
        if index == 0:
            background, foreground = "#203955", "#FFFFFF"
        elif index in recommend:
            background, foreground, stripe = "#E8F6EF", "#176039", "#198754"
        elif index in avoid:
            background, foreground, stripe = "#FDEDED", "#923737", "#C74949"
        draw.rectangle((pad, y, width - pad - 1, y + height - 1), fill=background)
        if stripe:
            draw.rectangle((pad, y, pad + 7, y + height - 1), fill=stripe)
        x = pad
        for cell, column_width in zip(row, widths):
            text_y = y + (height - len(cell) * 48) // 2 + 5
            for line in cell:
                draw.text((x + 27, text_y), line, font=font, fill=foreground)
                text_y += 48
            x += column_width
        y += height
    output = ws() / "work" / f"card_{card_id}.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, suffix=".png", delete=False) as file:
        pending = Path(file.name)
    try:
        image.save(pending)
        pending.replace(output)
    finally:
        pending.unlink(missing_ok=True)
    return output

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("id")
    parser.add_argument("json_file", type=Path)
    args = parser.parse_args()
    print(render_card(args.id, json.loads(args.json_file.read_text(encoding="utf-8"))))
