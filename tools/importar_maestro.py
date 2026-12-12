"""Carga el conocimiento y las imagenes del Mentor en el servidor (POST /api/v1/maestro/admin). El contenido NO esta en git.

Uso:
  python tools/importar_maestro.py RUTA_MAESTRO                 # ensayo: cuenta y muestra, no envia nada
  MTB_ADMIN_KEY=... python tools/importar_maestro.py RUTA_MAESTRO --enviar [--url https://mextradebot.com.mx] [--solo-conocimiento]

RUTA_MAESTRO = carpeta `maestro/` con `conocimiento/capaN-{publico|privado}/*.md` (encabezado capa/nivel/fuente/modulo/tema),
`indexado/temas/*.md` (clases del Mentor), `apuntes/*.md` y `ilustraciones/`. Las imagenes salen del manifiesto `docs/maestro-ilustraciones.md`
(argumento --manifiesto): solo las marcadas OK; no se cargan las REV (revision legal pendiente) ni las marcadas NO citarlo.
Cada documento se parte en fragmentos de a lo mas ~2800 caracteres (por seccion `## `, luego por parrafo) para que la busqueda devuelva lo exacto.
"""
import argparse
import base64
import json
import os
import pathlib
import re
import sys
import urllib.request

MAX_CHUNK = 2800
FUENTE_CLASES = "Clases del Mentor (MexTradeBot)"
FUENTE_APUNTES = "Videos propios de MexTradeBot"
NIVEL_CLASE = re.compile(r"Nivel:\s*`(publico|privado)`")


def encabezado(texto: str) -> tuple[dict, str]:
    """(front matter simple clave: valor, cuerpo). Sin front matter -> ({}, texto)."""
    if not texto.startswith("---"):
        return {}, texto
    fin = texto.find("\n---", 3)
    if fin < 0:
        return {}, texto
    meta = {}
    for linea in texto[3:fin].strip().splitlines():
        if ":" in linea:
            k, v = linea.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, texto[fin + 4:].lstrip("\n")


def partir(cuerpo: str, titulo: str, n: int = MAX_CHUNK) -> list[tuple[str, str]]:
    """[(titulo_del_fragmento, texto)]: por secciones `## `; las secciones largas, por parrafos."""
    secciones, actual, nombre = [], [], ""
    for linea in cuerpo.splitlines():
        if linea.startswith("## "):
            if "".join(actual).strip():
                secciones.append((nombre, "\n".join(actual).strip()))
            nombre, actual = linea[3:].strip(), []
        else:
            actual.append(linea)
    if "".join(actual).strip():
        secciones.append((nombre, "\n".join(actual).strip()))
    out = []
    for nombre, texto in secciones:
        base = f"{titulo} — {nombre}" if nombre else titulo
        if len(texto) <= n:
            out.append((base, texto))
            continue
        parte, buf = 1, ""
        for p in re.split(r"\n\s*\n", texto):
            while len(p) > n:  # parrafo gigante: cortar en espacio
                corte = p.rfind(" ", 0, n)
                corte = corte if corte > n // 2 else n
                p, resto = p[:corte], p[corte:].lstrip()
                if buf:
                    out.append((f"{base} (parte {parte})", buf)); parte += 1; buf = ""
                out.append((f"{base} (parte {parte})", p)); parte += 1
                p = resto
            if len(buf) + len(p) + 2 > n and buf:
                out.append((f"{base} (parte {parte})", buf)); parte += 1; buf = ""
            buf = f"{buf}\n\n{p}".strip()
        if buf:
            out.append((f"{base} (parte {parte})" if parte > 1 else base, buf))
    return out


def conocimiento(raiz: pathlib.Path) -> list[dict]:
    filas = []
    for archivo in sorted((raiz / "conocimiento").glob("capa*/*.md")):
        meta, cuerpo = encabezado(archivo.read_text(encoding="utf-8"))
        capa, nivel = int(meta.get("capa", 0) or 0), meta.get("nivel", "")
        titulo = meta.get("tema") or archivo.stem
        for t, x in partir(cuerpo, titulo):
            filas.append({"capa": capa, "nivel": nivel, "fuente": meta.get("fuente", "sin fuente"), "tema": meta.get("modulo", ""),
                          "titulo": t, "texto": x, "etiquetas": f"capa{capa}"})
    for archivo in sorted((raiz / "indexado" / "temas").glob("*.md")):
        txt = archivo.read_text(encoding="utf-8")
        m = NIVEL_CLASE.search(txt)
        h1 = next((l[2:].strip() for l in txt.splitlines() if l.startswith("# ")), archivo.stem)
        cuerpo = "\n".join(l for l in txt.splitlines() if not l.startswith("# "))
        for t, x in partir(cuerpo, h1):
            filas.append({"capa": 1, "nivel": m.group(1) if m else "privado", "fuente": FUENTE_CLASES, "tema": h1, "titulo": t,
                          "texto": x, "etiquetas": "clase"})
    for archivo in sorted((raiz / "apuntes").glob("*.md")):
        meta, cuerpo = encabezado(archivo.read_text(encoding="utf-8"))
        h1 = next((l[2:].strip() for l in cuerpo.splitlines() if l.startswith("# ")), archivo.stem)
        for t, x in partir("\n".join(l for l in cuerpo.splitlines() if not l.startswith("# ")), h1):
            filas.append({"capa": 1, "nivel": meta.get("nivel", "privado"), "fuente": FUENTE_APUNTES, "tema": h1, "titulo": t, "texto": x,
                          "etiquetas": "apunte"})
    vistos, unicas = {}, []
    for f in filas:  # (fuente, titulo) es unico en la base
        k = (f["fuente"], f["titulo"])
        vistos[k] = vistos.get(k, 0) + 1
        if vistos[k] > 1:
            f["titulo"] += f" #{vistos[k]}"
        unicas.append(f)
    return unicas


def imagenes(raiz: pathlib.Path, manifiesto: pathlib.Path) -> tuple[list[dict], list[str]]:
    cargar, omitidas = [], []
    for linea in manifiesto.read_text(encoding="utf-8").splitlines():
        c = [x.strip() for x in linea.strip().strip("|").split("|")]
        if len(c) < 6 or not re.search(r"\.(png|jpg|jpeg)$", c[0]):
            continue
        archivo, nivel, que, estado = c[0], c[2], c[3], c[5]
        if not estado.startswith("OK") or "NO citarlo" in estado or nivel not in ("publico", "privado"):
            omitidas.append(f"{archivo} ({estado[:40]})")
            continue
        ruta = raiz / "ilustraciones" / archivo
        if not ruta.exists():
            omitidas.append(f"{archivo} (no existe)")
            continue
        cargar.append({"clave": ruta.stem.lower(), "nivel": nivel, "descripcion": que,
                       "mime": "image/png" if ruta.suffix.lower() == ".png" else "image/jpeg", "b64": base64.b64encode(ruta.read_bytes()).decode()})
    return cargar, omitidas


def enviar(url: str, clave: str, cuerpo: dict) -> dict:
    req = urllib.request.Request(url.rstrip("/") + "/api/v1/maestro/admin", data=json.dumps(cuerpo).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Admin-Key": clave, "User-Agent": "MexTradeBot-importador/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("raiz")
    ap.add_argument("--manifiesto", default="docs/maestro-ilustraciones.md")
    ap.add_argument("--url", default="https://mextradebot.com.mx")
    ap.add_argument("--enviar", action="store_true")
    ap.add_argument("--solo-conocimiento", action="store_true")
    a = ap.parse_args()
    raiz = pathlib.Path(a.raiz)
    filas = conocimiento(raiz)
    imgs, omitidas = ([], []) if a.solo_conocimiento else imagenes(raiz, pathlib.Path(a.manifiesto))
    por = {}
    for f in filas:
        por[(f["capa"], f["nivel"])] = por.get((f["capa"], f["nivel"]), 0) + 1
    print(f"fragmentos: {len(filas)}  por (capa, nivel): {dict(sorted(por.items()))}")
    print(f"imagenes a cargar: {[i['clave'] + ' [' + i['nivel'] + ']' for i in imgs]}")
    print(f"imagenes omitidas: {omitidas}")
    if not a.enviar:
        print("ensayo: no se envio nada (usa --enviar)")
        return
    clave = os.environ.get("MTB_ADMIN_KEY", "")
    if not clave:
        sys.exit("falta MTB_ADMIN_KEY en el entorno")
    lote, tam = [], 0
    for f in filas + [None]:
        if f is not None:
            lote.append(f); tam += len(f["texto"])
        if lote and (f is None or tam > 1_500_000 or len(lote) >= 200):
            r = enviar(a.url, clave, {"conocimiento": lote})
            print("conocimiento:", r["conocimiento"], "rechazadas:", r["rechazadas"][:5])
            lote, tam = [], 0
    for im in imgs:
        r = enviar(a.url, clave, {"imagenes": [im]})
        print("imagen", im["clave"], r["imagenes"], r["imagenes_rechazadas"])
    print("estado:", enviar(a.url, clave, {"accion": "estado"}))


if __name__ == "__main__":
    main()
