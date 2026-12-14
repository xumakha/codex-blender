"""Previsualization storyboard: one row per shot from the actual low-cost renderer review frames.

Each row shows start / middle / end frames plus the shot's direction (shot kind, purpose, silent read)
so framing and the story read can be checked before the full video render.
"""
from pathlib import Path

THUMB = 180


def _font(size):
    from PIL import ImageFont
    from .fonts import caption_font
    try:
        return ImageFont.truetype(str(caption_font()), size)
    except (OSError, ValueError):
        return ImageFont.load_default()


def _frames(review, index):
    files = sorted(Path(review).glob(f'shot_{index+1:02d}_*.png'),
                   key=lambda f: float(f.stem.rsplit('_', 1)[1].replace(',', '.')))
    if not files:
        return []
    return [files[0], files[len(files)//2], files[-1]] if len(files) >= 3 else files


def _wrap(draw, text, font, width):
    words, lines, line = text.split(), [], ''
    for word in words:
        trial = (line + ' ' + word).strip()
        if draw.textlength(trial, font=font) <= width:
            line = trial
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def build(output, shots, target):
    """output: render folder with review/shot_NN_*.png; shots: scene shot dicts. Returns target or None."""
    from PIL import Image, ImageDraw
    review = Path(output)/'review'
    rows = [(i, shot, _frames(review, i)) for i, shot in enumerate(shots)]
    rows = [row for row in rows if row[2]]
    if not rows:
        return None
    with Image.open(rows[0][2][0]) as first:
        height = round(THUMB*first.height/first.width)
    text_width, gap = 360, 14
    width = gap + 3*(THUMB+gap) + text_width + gap
    sheet = Image.new('RGB', (width, gap + len(rows)*(height+gap)), '#1E1E1E')
    draw = ImageDraw.Draw(sheet)
    title, body = _font(20), _font(15)
    for row, (index, shot, files) in enumerate(rows):
        top = gap + row*(height+gap)
        for column, file in enumerate(files):
            with Image.open(file) as frame:
                sheet.paste(frame.convert('RGB').resize((THUMB, height)), (gap + column*(THUMB+gap), top))
        direction = shot.get('direction') or {}
        left = gap + 3*(THUMB+gap)
        heading = f"{index+1}. {direction.get('shot', '').replace('_', ' ').upper() or 'SHOT'}"
        draw.text((left, top), heading, fill='#F59E0B', font=title)
        lines = []
        for label, value in (('', shot.get('title', '')), ('Mục đích: ', direction.get('purpose', '')),
                             ('Hành động: ', direction.get('main_action', '')),
                             ('Đọc không lời: ', direction.get('silent_read', ''))):
            if value:
                lines += _wrap(draw, label + value, body, text_width)
        y = top + 30
        for line in lines:
            if y > top + height - 18:
                break
            draw.text((left, y), line, fill='#EDEDED', font=body)
            y += 20
    sheet.save(target, quality=90)
    return target
