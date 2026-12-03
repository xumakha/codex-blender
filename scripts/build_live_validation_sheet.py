"""Compare actual initial and last bounded-repair renders from the live planner."""
import json
from pathlib import Path
import sys
from PIL import Image,ImageDraw


def main():
    root=Path(sys.argv[1])
    review=json.loads((root/'vision-review-repair-2.json').read_text(encoding='utf-8'))
    for page in range(2):
        rows=review['scenes'][page*5:page*5+5]
        sheet=Image.new('RGB',(216*3,5*290+35),'#232A30');draw=ImageDraw.Draw(sheet)
        for column,title in enumerate(('Initial AI render','After bounded repair','Final diagnostic view')):
            draw.text((column*216+4,8),title,fill='white')
        for index,row in enumerate(rows):
            folder=root/row['case'];latest=folder
            for attempt in (1,2):
                if (folder/f'repair-{attempt}'/'frame-090.png').exists():latest=folder/f'repair-{attempt}'
            for column,path in enumerate((folder/'frame-090.png',latest/'frame-090.png',latest/'side.png')):
                with Image.open(path) as image:
                    image=image.convert('RGB');image.thumbnail((210,260))
                    sheet.paste(image,(column*216+(216-image.width)//2,35+index*290))
            state='BLOCKED' if row['issues'] else 'No blocking finding in sampled images'
            draw.text((5,35+index*290+263),row['case']+' | '+state,
                      fill='#FF8979' if row['issues'] else '#C9E5BD')
        target=root/f'live-comparison-{page+1}.jpg';sheet.save(target,quality=94)
        print(target)


if __name__=='__main__':main()
