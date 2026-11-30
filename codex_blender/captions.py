"""Word timing sidecars and compact, animated ASS captions."""
import json
import math
from pathlib import Path
import re
import struct
import unicodedata
from difflib import SequenceMatcher
from .jobs import write_json


def timing_path(audio):
    return Path(str(audio) + '.words.json')


def save_words(audio, words):
    write_json(timing_path(audio), words)


def load_words(audio):
    try:
        words = json.loads(timing_path(audio).read_text(encoding='utf-8'))
        if not isinstance(words, list) or not all(
            isinstance(w['text'], str) and math.isfinite(w['start']) and math.isfinite(w['end'])
            and 0 <= w['start'] < w['end'] for w in words
        ):
            return []
        if any(b['start'] < a['start'] for a, b in zip(words,words[1:])):
            return []
        return words
    except (OSError, ValueError, KeyError, TypeError):
        return []


def alignment_words(alignment):
    chars = alignment.get('characters', [])
    starts = alignment.get('character_start_times_seconds', [])
    ends = alignment.get('character_end_times_seconds', [])
    if not (len(chars) == len(starts) == len(ends)):
        raise ValueError('Invalid ElevenLabs character alignment')
    words, text, start, end = [], '', 0, 0
    for char, a, b in zip(chars, starts, ends):
        if char.isspace():
            if text and end > start:
                words.append({'text': text, 'start': start, 'end': end})
            text = ''
        else:
            if not text:
                start = a
            text += char
            end = b
    if text and end > start:
        words.append({'text': text, 'start': start, 'end': end})
    return words


def retime_words(source, destination, speed):
    words = load_words(source)
    if words:
        save_words(destination, [{**w, 'start': w['start']/speed, 'end': w['end']/speed} for w in words])


def word_events(text, start, end, words=None):
    """Preserve measured anchors and label only interpolated words as estimated."""
    tokens = list(re.finditer(r'\S+', text))
    if not tokens or end <= start:
        return []
    expanded = []
    for word in words or []:
        if len(word['text'].split()) == 1:
            expanded.append({**word, 'timing': word.get('timing', 'provider')})
        else:
            expanded.extend(word_events(word['text'], word['start'], word['end']))
    words = expanded
    normalize = lambda value: re.sub(r'\W', '', unicodedata.normalize('NFC',value)).casefold()
    if words:
        anchors = {}
        matcher = SequenceMatcher(None, [normalize(t[0]) for t in tokens],
                                  [normalize(w['text']) for w in words], autojunk=False)
        for block in matcher.get_matching_blocks():
            for offset in range(block.size):
                index, source = block.a + offset, block.b + offset
                word = words[source]
                a = max(start, start + word['start'])
                b = min(end, start + word['end'])
                if source + 1 < len(words):
                    b = min(b, start + words[source+1]['start'])
                if b > a:
                    anchors[index] = {'text': tokens[index][0], 'start': a, 'end': b,
                                      'timing': word['timing']}
        if anchors:
            result, previous = [], 0
            for index in [*sorted(anchors), len(tokens)]:
                if index > previous:
                    left = result[-1]['end'] if result else start
                    right = anchors[index]['start'] if index in anchors else end
                    result.extend(word_events(' '.join(t[0] for t in tokens[previous:index]), left, right))
                if index in anchors:
                    result.append(anchors[index])
                previous = index + 1
            return result
    weights = [max(1, len(re.sub(r'\W', '', token[0]))) + (2 if token[0][-1:] in '.,!?;:' else 0) for token in tokens]
    total, cursor, result = sum(weights), start, []
    for token, weight in zip(tokens, weights):
        finish = cursor + (end-start)*weight/total
        result.append({'text': token[0], 'start': cursor, 'end': min(end, finish), 'timing': 'estimated'})
        cursor = finish
    return result


def font_family(path):
    """Read the font family from a TTF/OTF name table for libass font selection."""
    data = Path(path).read_bytes()
    count = struct.unpack_from('>H', data, 4)[0]
    for index in range(count):
        tag, _, offset, _ = struct.unpack_from('>4sIII', data, 12+16*index)
        if tag != b'name':
            continue
        _, entries, storage = struct.unpack_from('>HHH', data, offset)
        names = []
        for entry in range(entries):
            platform, _, language, name, length, relative = struct.unpack_from('>6H', data, offset+6+12*entry)
            if name == 1:
                value = data[offset+storage+relative:offset+storage+relative+length]
                family = value.decode('utf-16-be' if platform in (0, 3) else 'mac_roman', errors='replace')
                names.append((platform == 3 and language == 1033, family))
        if names:
            return max(names)[1].replace(',', ' ')
    return 'Arial'


def ass_time(seconds):
    value = max(0, round(seconds*100))
    hours, value = divmod(value, 360000)
    minutes, value = divmod(value, 6000)
    secs, cents = divmod(value, 100)
    return f'{hours}:{minutes:02d}:{secs:02d}.{cents:02d}'


def caption_groups(events, measure, max_width, max_words=4):
    """Keep short phrases intact while their active word changes."""
    groups,group=[],[]
    for event in events:
        if event['end']<=event['start']:continue
        previous=group[-1] if group else None
        boundary=previous and (len(group)>=max_words
            or event.get('cue')!=previous.get('cue')
            or event['start']-previous['end']>.45
            or bool(re.search(r'[.!?;:]$',previous['text']))
            or measure(' '.join(w['text'] for w in group+[event]))>max_width)
        if boundary:
            groups.append(group);group=[]
        group.append(event)
    if group:groups.append(group)
    return groups


def ass_text(text):
    return unicodedata.normalize('NFC',text).upper().replace('\\','\uFF3C').replace('{','\uFF5B').replace('}','\uFF5D')


def rounded_box(width,height,radius):
    w,h,r=width,height,min(radius,width/2,height/2)
    k=r*.552285
    return (f'm {r:.1f} 0 l {w-r:.1f} 0 b {w-r+k:.1f} 0 {w:.1f} {r-k:.1f} {w:.1f} {r:.1f} '
            f'l {w:.1f} {h-r:.1f} b {w:.1f} {h-r+k:.1f} {w-r+k:.1f} {h:.1f} {w-r:.1f} {h:.1f} '
            f'l {r:.1f} {h:.1f} b {r-k:.1f} {h:.1f} 0 {h-r+k:.1f} 0 {h-r:.1f} '
            f'l 0 {r:.1f} b 0 {r-k:.1f} {r-k:.1f} 0 {r:.1f} 0')


def write_ass(path, events, width, height, family, font_path=None):
    # Larger portrait text, with a height cap for landscape video.
    size = max(22, round(min(width / 13.5, height / 10)))
    if font_path:
        from PIL import ImageFont
        font=ImageFont.truetype(str(font_path),size)
        measure=lambda text:font.getlength(ass_text(text))
    else:
        measure=lambda text:len(ass_text(text))*size*.6
    header = f'''[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Word,{family},{size},&H00E0E0E0,&H00FFFFFF,&H00141414,&H80000000,-1,0,0,0,100,100,0,0,1,{max(1,width/650):.2f},0.6,5,20,20,20,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
'''
    lines = [header]
    def emit(layer,start,end,text):
        if ass_time(end) <= ass_time(start):
            return
        lines.append(f'Dialogue: {layer},{ass_time(start)},{ass_time(end)},Word,,0,0,0,,{text}\n')
    for group in caption_groups(events,measure,width*.78):
        # Separate word positions prevent layout jumps as highlighting moves.
        widths=[measure(w['text']) for w in group]
        gap=max(measure(' '),size*.23)+size*.15
        total=sum(widths)+gap*(len(group)-1)
        scale=min(1,width*.78/max(1,total))
        x=(width-total*scale)/2;y=height*.82
        for event,word_width in zip(group,widths):
            word_width*=scale
            center=x+word_width/2
            tags=f'{{\\an5\\pos({center:.1f},{y:.1f})\\fscx{scale*100:.2f}\\fscy{scale*100:.2f}}}'
            text=ass_text(event['text'])
            emit(1,group[0]['start'],group[-1]['end'],tags+text)
            padding=size*.15*scale;box_height=size*1.4*scale
            drawing=rounded_box(word_width+2*padding,box_height,size*.15*scale)
            box=(f'{{\\an7\\pos({x-padding:.1f},{y-box_height/2:.1f})\\bord0\\shad0'
                 f'\\1c&H288AF5&\\p1}}{drawing}{{\\p0}}')
            emit(0,event['start'],event['end'],box)
            emit(2,event['start'],event['end'],tags+'{\\1c&HFFFFFF&}'+text)
            x+=word_width+gap*scale
    Path(path).write_text(''.join(lines), encoding='utf-8')
