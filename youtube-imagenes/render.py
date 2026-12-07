import pathlib
from playwright.sync_api import sync_playwright
from PIL import Image
d = pathlib.Path(__file__).parent
(d/'png').mkdir(exist_ok=True)
ids=[]
with sync_playwright() as p:
    b = p.chromium.launch(channel='chrome')
    pg = b.new_page(viewport={'width':1300,'height':740})
    msgs=[]
    pg.on('console', lambda m: msgs.append(m.text) if m.type=='error' else None)
    pg.on('pageerror', lambda e: msgs.append(str(e)))
    pg.goto((d/'miniaturas.html').as_uri())
    pg.wait_for_load_state('networkidle'); pg.evaluate('document.fonts.ready')
    pg.wait_for_function('[...document.images].every(i=>i.complete)')
    for el in pg.locator('.th').all():
        i = el.get_attribute('id'); ids.append(i); el.screenshot(path=str(d/'png'/f'{i}.png'))
    print('ERRORES:', msgs)
    b.close()
# hoja de contacto grande (2 columnas) y prueba de tamaño feed (320x180)
ims=[Image.open(d/'png'/f'{i}.png').convert('RGB') for i in ids]
w,h=640,360
sheet=Image.new('RGB',(w*2+30,(h+10)*4+10),(30,30,30))
for k,im in enumerate(ims):
    sheet.paste(im.resize((w,h),Image.LANCZOS),(10+(k%2)*(w+10),10+(k//2)*(h+10)))
sheet.save(d/'hoja-contacto.png')
fw,fh=320,180
feed=Image.new('RGB',(fw*4+50,fh*2+30),(255,255,255))
for k,im in enumerate(ims):
    feed.paste(im.resize((fw,fh),Image.LANCZOS),(10+(k%4)*(fw+10),10+(k//4)*(fh+10)))
feed.save(d/'prueba-feed.png')
print(ids)
