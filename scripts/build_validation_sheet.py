"""Compose existing test renders for inspection; does not generate scene imagery."""
import json
from pathlib import Path
import sys
from PIL import Image, ImageDraw


def main():
    root=Path(sys.argv[1])
    report=json.loads((root/'report.json').read_text(encoding='utf-8'))
    for page in range(2):
        rows=report['cases'][page*5:page*5+5]
        sheet=Image.new('RGB',(3*216, len(rows)*260+35),'#242A30')
        draw=ImageDraw.Draw(sheet)
        for column,label in enumerate(('Controlled baseline','Subject framing','Diagnostic side')):
            draw.text((column*216+5,8),label,fill='white')
        for row,item in enumerate(rows):
            for column,name in enumerate(('before.png','after.png','after-side.png')):
                with Image.open(root/item['name']/name) as source:
                    source=source.convert('RGB');source.thumbnail((210,230))
                    sheet.paste(source,(column*216+(216-source.width)//2,35+row*260))
            draw.text((5,35+row*260+234),item['name'],fill='white')
        target=root/f'comparison-{page+1}.jpg'
        sheet.save(target,quality=92)
        print(target)


if __name__=='__main__':
    main()
