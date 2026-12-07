"""Traders Nova: reseña de cada trader y sus estrategias descargables (solo alumnos de paga).

  GET /api/v1/traders-nova                 → {traders: {slug: {nombre, resena, estrategias[{id,titulo,descripcion}]}}, paga}
                                             (la reseña la ve cualquier alumno con sesión; `paga` solo habilita los botones)
  GET /api/v1/traders-nova/descargar?id=X  → archivo de la estrategia; 401 sin sesión, 402 sin membresía

Fuente: traders_nova/catalogo.json + traders_nova/archivos/ (ver traders_nova/README.md). La API valida
todo; el front solo deshabilita botones.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

CAMPOS = ("nombre", "foto", "especialidad", "lema", "resena", "anos", "rentable_anos", "rentable_nota", "porque")
RAIZ = Path(__file__).resolve().parent.parent / "traders_nova"


def _catalogo() -> dict:
    return json.loads((RAIZ / "catalogo.json").read_text(encoding="utf-8"))


def _paga(alumno: dict) -> bool:
    from api.alumnos import _nivel

    return _nivel(alumno["correo"], datetime.now(timezone.utc)) is not None


def procesar_lista(headers: dict) -> tuple[int, dict]:
    from api.alumnos import _alumno

    alumno = _alumno(headers)
    if not alumno:
        return 401, {"error": "sesion"}
    traders = {
        slug: {**{k: t.get(k, "") for k in CAMPOS}, "rentables": t.get("rentables", []),
               "estrategias": [{k: e.get(k, "") for k in ("id", "titulo", "descripcion")} for e in t.get("estrategias", [])]}
        for slug, t in _catalogo().items()
    }
    return 200, {"traders": traders, "paga": _paga(alumno)}


def procesar_descarga(qs: dict, headers: dict) -> tuple[int, dict]:
    """200 → {"archivo": bytes, "nombre": str}."""
    from api.alumnos import _alumno

    alumno = _alumno(headers)
    if not alumno:
        return 401, {"error": "sesion"}
    if not _paga(alumno):
        return 402, {"error": "membresia_requerida"}
    quiero = str(qs.get("id") or "")
    est = next((e for t in _catalogo().values() for e in t.get("estrategias", []) if e.get("id") == quiero), None)
    if not est:
        return 404, {"error": "estrategia_no_existe"}
    ruta = (RAIZ / "archivos" / Path(est["archivo"]).name)  # .name: el catálogo nunca saca de la carpeta
    if not ruta.is_file():
        return 404, {"error": "archivo_no_disponible"}
    return 200, {"archivo": ruta.read_bytes(), "nombre": ruta.name}


def _autoprueba() -> None:
    import tempfile
    from unittest import mock

    with tempfile.TemporaryDirectory() as d:
        global RAIZ
        antes, RAIZ = RAIZ, Path(d)
        try:
            (RAIZ / "archivos").mkdir()
            (RAIZ / "archivos" / "a.ex5").write_bytes(b"x")
            (RAIZ / "catalogo.json").write_text(json.dumps({"t": {"nombre": "T", "estrategias": [
                {"id": "a", "titulo": "A", "archivo": "a.ex5"}, {"id": "mal", "archivo": "../../etc/passwd"}]}}))
            alumno = {"correo": "x@y.z", "nombre": "X"}
            with mock.patch("api.alumnos._alumno", return_value=None):
                assert procesar_descarga({"id": "a"}, {})[0] == 401
            with mock.patch("api.alumnos._alumno", return_value=alumno), mock.patch("api.alumnos._nivel", return_value=None):
                assert procesar_descarga({"id": "a"}, {})[0] == 402
                assert procesar_lista({})[1]["paga"] is False
            with mock.patch("api.alumnos._alumno", return_value=alumno), mock.patch("api.alumnos._nivel", return_value="trader"):
                assert procesar_descarga({"id": "a"}, {})[1]["nombre"] == "a.ex5"
                assert procesar_descarga({"id": "zzz"}, {})[0] == 404
                assert procesar_descarga({"id": "mal"}, {})[0] == 404  # passwd → solo busca "passwd" dentro de archivos/
        finally:
            RAIZ = antes
    print("traders_nova OK")


if __name__ == "__main__":
    _autoprueba()
