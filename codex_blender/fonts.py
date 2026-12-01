"""Bundled Montserrat Black for captions, with legacy scene font compatibility."""
import hashlib
from pathlib import Path
import shutil
import struct
import threading
import uuid

DEFAULT_PROJECT_FONT = 'fonts/Montserrat-Black.ttf'
LOCK = threading.Lock()
VIETNAMESE = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyzĂăÂâĐđÊêÔôƠơƯư' + ''.join(map(chr, range(0x1EA0, 0x1EFA)))


def caption_font():
    """The packaged static Black instance works identically in Pillow, libass and Blender."""
    path = Path(__file__).parent / 'resources' / 'fonts' / 'Montserrat-Black.ttf'
    if not path.is_file():
        raise RuntimeError('Thiếu font Montserrat Black đi kèm Studio. Cài lại bộ tool đầy đủ.')
    return path


def supports_vietnamese(path):
    try:
        data = Path(path).read_bytes()
        u16 = lambda offset: struct.unpack_from('>H', data, offset)[0]
        u32 = lambda offset: struct.unpack_from('>I', data, offset)[0]
        tables = {data[12+i*16:16+i*16]: u32(20+i*16) for i in range(u16(4))}
        cmap = tables[b'cmap']
        supported = set()
        needed = set(map(ord, VIETNAMESE))
        for index in range(u16(cmap+2)):
            platform, encoding, offset = struct.unpack_from('>HHI', data, cmap+4+index*8)
            if platform != 0 and (platform != 3 or encoding not in {1, 10}):
                continue
            start = cmap+offset
            fmt = u16(start)
            if fmt == 12:
                for group in range(u32(start+12)):
                    first, last, glyph = struct.unpack_from('>III', data, start+16+group*12)
                    supported.update(cp for cp in needed if first <= cp <= last and glyph+cp-first != 0)
            elif fmt == 4:
                count = u16(start+6)//2
                for segment in range(count):
                    last = u16(start+14+segment*2)
                    first = u16(start+16+count*2+segment*2)
                    delta = u16(start+16+count*4+segment*2)
                    address = start+16+count*6+segment*2
                    offset = u16(address)
                    for cp in needed:
                        if first <= cp <= last:
                            glyph = u16(address+offset+(cp-first)*2) if offset else cp
                            if glyph and (glyph+delta) % 65536:
                                supported.add(cp)
        return needed <= supported
    except (OSError, KeyError, IndexError, struct.error):
        return False


def ensure_font(root, preferred=None):
    root = Path(root).resolve()
    source = None
    target = None
    if preferred:
        target = (root / preferred).resolve()
        if not target.is_relative_to(root):
            raise ValueError('Assets must be inside the configured assets directory')
        if target.suffix.lower() not in {'.ttf', '.otf'}:
            raise ValueError('Font must be ttf or otf')
        if target.is_file():
            if not supports_vietnamese(target):
                raise ValueError('Font đã chọn thiếu ký tự tiếng Việt. Chọn font TTF/OTF hỗ trợ đầy đủ dấu.')
            return preferred
        # Restore shipped fonts on a fresh machine; missing custom fonts use Montserrat.
        bundled = Path(__file__).parent / 'resources' / 'fonts' / target.name
        if bundled.is_file():
            source = bundled
        else:
            source = caption_font()
            target = root / DEFAULT_PROJECT_FONT
    with LOCK:
        source = source or caption_font()
        checksum = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
        target = target or root / 'fonts' / f'Montserrat-Black-{checksum}.ttf'
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file():
            partial = target.with_name(target.name + '.' + uuid.uuid4().hex + '.partial')
            try:
                shutil.copyfile(source, partial)
                partial.replace(target)
            finally:
                partial.unlink(missing_ok=True)
        return target.relative_to(root).as_posix()
