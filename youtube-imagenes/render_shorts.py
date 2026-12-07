import pathlib
from playwright.sync_api import sync_playwright
from PIL import Image
d = pathlib.Path(__file__).parent
(d/'png-shorts').mkdir(exist_ok=True)
ids=[]
with sync_playwright() as p:
    b = p.chromium.launch(channel='chrome')
    pg = b.new_page(viewport={'width':1100,'height':1960})
    msgs=[]
    pg.on('console', lambda m: msgs.append(m.text) if m.type=='error' else None)
    pg.on('pageerror', lambda e: msgs.append(str(e)))
    pg.goto((d/'shorts.html').as_uri())
    pg.wait_for_load_state('networkidle'); pg.evaluate('document.fonts.ready')
    pg.wait_for_function('[...document.images].every(i=>i.complete)')
    for el in pg.locator('.sh').all():
        i = el.get_attribute('id'); ids.append(i); el.screenshot(path=str(d/'png-shorts'/f'{i}.png'))
    print('ERRORES:', msgs)
    b.close()
ims=[Image.open(d/'png-shorts'/f'{i}.png').convert('RGB') for i in ids]
w,h=270,480
sheet=Image.new('RGB',(w*4+50,h*2+30),(30,30,30))
for k,im in enumerate(ims):
    sheet.paste(im.resize((w,h),Image.LANCZOS),(10+(k%4)*(w+10),10+(k//4)*(h+10)))
sheet.save(d/'hoja-shorts.png'); print(ids)
