import pathlib
from playwright.sync_api import sync_playwright
from PIL import Image
d = pathlib.Path(__file__).parent; out=d/'banner'
with sync_playwright() as p:
    b = p.chromium.launch(channel='chrome')
    pg = b.new_page(viewport={'width':2560,'height':1440})
    msgs=[]
    pg.on('pageerror', lambda e: msgs.append(str(e)))
    for name,h in (('banner-oso-toro',''),('guia-oso-toro','#guia')):
        pg.goto((d/'banner-ostoro.html').as_uri()+h); pg.reload()
        pg.wait_for_load_state('networkidle'); pg.evaluate('document.fonts.ready')
        pg.wait_for_function('[...document.images].every(i=>i.complete)')
        pg.locator('#b').screenshot(path=str(out/f'{name}.png'))
    print('ERRORES:', msgs); b.close()
im=Image.open(out/'banner-oso-toro.png').convert('RGB'); im.save(out/'banner-oso-toro.jpg',quality=93,optimize=True)
Image.open(out/'guia-oso-toro.png').convert('RGB').resize((1280,720)).save(out/'guia-oso-toro-preview.png')
print(im.size,(out/'banner-oso-toro.jpg').stat().st_size//1024,'KB')
