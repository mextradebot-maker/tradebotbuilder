import pathlib
from playwright.sync_api import sync_playwright
from PIL import Image
d = pathlib.Path(__file__).parent
with sync_playwright() as p:
    b = p.chromium.launch(channel='chrome')
    pg = b.new_page(viewport={'width':2560,'height':1440})
    msgs=[]
    pg.on('console', lambda m: msgs.append(m.text) if m.type=='error' else None)
    pg.on('pageerror', lambda e: msgs.append(str(e)))
    for name,hash_ in (('banner-mextradebot',''),('guia','#guia')):
        pg.goto((d/'banner.html').as_uri()+hash_)
        pg.reload()
        pg.wait_for_load_state('networkidle'); pg.evaluate('document.fonts.ready')
        pg.wait_for_function('[...document.images].every(i=>i.complete)')
        pg.locator('#b').screenshot(path=str(d/'banner'/f'{name}.png'))
    print('ERRORES:', msgs)
    b.close()
im=Image.open(d/'banner'/'banner-mextradebot.png').convert('RGB')
im.save(d/'banner'/'banner-mextradebot.jpg',quality=92,optimize=True)
print(im.size, (d/'banner'/'banner-mextradebot.png').stat().st_size//1024,'KB png', (d/'banner'/'banner-mextradebot.jpg').stat().st_size//1024,'KB jpg')
g=Image.open(d/'banner'/'guia.png').convert('RGB'); g.resize((1280,720)).save(d/'banner'/'guia-preview.png')
