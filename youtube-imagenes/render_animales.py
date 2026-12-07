import pathlib
from playwright.sync_api import sync_playwright
from PIL import Image
d = pathlib.Path(__file__).parent
out = d/'banner'
with sync_playwright() as p:
    b = p.chromium.launch(channel='chrome')
    pg = b.new_page(viewport={'width':2560,'height':1440})
    msgs=[]
    pg.on('console', lambda m: msgs.append(m.text) if m.type=='error' else None)
    pg.on('pageerror', lambda e: msgs.append(str(e)))
    for name,h in (('banner-animales',''),('guia-animales','#guia'),('fondo-animales','#sin')):
        pg.goto((d/'animales.html').as_uri()+h); pg.reload()
        pg.wait_for_load_state('networkidle'); pg.evaluate('document.fonts.ready')
        pg.wait_for_function('[...document.images].every(i=>i.complete)')
        pg.locator('#b').screenshot(path=str(out/f'{name}.png'))
    print('ERRORES:', msgs); b.close()
for n in ('banner-animales','fondo-animales'):
    Image.open(out/f'{n}.png').convert('RGB').save(out/f'{n}.jpg',quality=92,optimize=True)
Image.open(out/'guia-animales.png').convert('RGB').resize((1280,720)).save(out/'guia-animales-preview.png')
print('ok')
