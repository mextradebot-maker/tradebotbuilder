import pathlib
from playwright.sync_api import sync_playwright
d = pathlib.Path(__file__).parent
with sync_playwright() as p:
    b = p.chromium.launch(channel='chrome')
    pg = b.new_page(viewport={'width':1100,'height':1100})
    pg.goto((d/'tarjetas.html').as_uri())
    pg.wait_for_load_state('networkidle'); pg.evaluate('document.fonts.ready')
    pg.wait_for_function('[...document.images].every(i=>i.complete)')
    for el in pg.locator('.card').all():
        i = el.get_attribute('id'); el.screenshot(path=str(d/'png'/f'{i}.png')); print(i)
    b.close()
