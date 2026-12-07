"""Mayordomo MTB: cobro con Mercado Pago (aplicacion NUEVA, separada de Hotmart).

OPERACION (leer antes de tocar MTB_MAYORDOMO_PAQUETES):
- Los ids de paquete son INMUTABLES una vez vendidos. Cambiar el precio o los mensajes de un id existente rompe el cruce y la reversa
  de los pagos viejos (un pago de $200 contra un paquete que ahora cuesta $250 se ignora como monto_menor; la reversa restaria otra
  cantidad de mensajes). Para cambiar una oferta se crea un id NUEVO y el viejo se deja (o se retira solo cuando ya no haya pagos
  recientes que conciliar).
- Contracargo que el vendedor gana despues: el libro ya tiene la reversa (motivo `reversa`, ref = id del pago). No se re-acredita
  solo: se devuelve el saldo a mano con el ajuste de administracion (persistencia.mayordomo.ajuste, motivo que cite el id del pago).
- Dinero recibido sin credito (alumno inexistente, monto menor al precio, moneda/paquete desconocidos, reembolso parcial): se
  registra en el log y se avisa al dueno por Slack (solo id de pago y codigo del motivo, sin datos del pagador).
"""
import hashlib
import hmac
import json
import os
import re
import threading
import time

import logging
from decimal import Decimal, InvalidOperation

_log = logging.getLogger("mtb.mayordomo")

# Verificado contra la documentacion de Mercado Pago el 2026-12-05:
#  - https://www.mercadopago.com.mx/developers/en/docs/your-integrations/notifications/webhooks
#      cabecera x-signature = "ts=<ts>,v1=<hash>"; llegan tambien x-request-id y el query data.id; responder 200/201 en 22 s;
#      reintenta cada 15 min si no hay 200/201. Cuerpo: {"type": "payment", "action": ..., "data": {"id": ...}}.
#  - https://www.mercadopago.cl/developers/en/docs/checkout-pro-orders/notifications.md (manifiesto)
#      manifiesto = "id:[data.id];request-id:[x-request-id];ts:[ts];", HMAC-SHA256 hex con la clave secreta del webhook,
#      comparado con v1. data.id alfanumerico en MAYUSCULAS se pasa a minusculas; si falta id o request-id, ese segmento se quita.
#  - https://www.mercadopago.com.ar/developers/en/reference/online-payments/checkout-pro-preferences/create-preference/post.md
#      POST /checkout/preferences: items[].title/quantity/unit_price/currency_id, external_reference (MAX 64, SOLO letras, numeros,
#      guion y guion bajo: por eso NO se usan ":" como pedia el plan; ver REF_FORMATO), notification_url (https, <=248),
#      back_urls (https obligatorio), auto_return "approved", payer.email; la respuesta trae init_point.
#  - GET /v1/payments/{id}: status, status_detail, transaction_amount, transaction_amount_refunded, currency_id, external_reference.
#  - GET /v1/payments/search: sort=date_created, criteria=desc, range=date_last_updated (valores validos de range: date_created, date_last_updated, date_approved, money_release_date),
#      begin_date/end_date (relativos "NOW-2DAYS"),
#      external_reference (coincidencia exacta; NO hay busqueda por prefijo: se filtra "mtb" del lado del servidor), limit/offset
#      (offset max 10000), respuesta {"paging": {"total", "limit", "offset"}, "results": [...]}.
MP_API = "https://api.mercadopago.com"
RUTA_PREFERENCIA = "/checkout/preferences"
RUTA_PAGO = "/v1/payments/{id}"
RUTA_BUSQUEDA = "/v1/payments/search"
TIMEOUT = 10
MONEDA = "MXN"
REF_FORMATO = "mtb_{alumno_id}_{paquete}"  # el plan decia "mtb:{alumno_id}:{paquete}"; Mercado Pago no admite ":" en external_reference
_REF = re.compile(r"mtb(?::([0-9]+):|_([0-9]+)_)([A-Za-z0-9_]+)", re.ASCII)  # se aceptan ambas formas al LEER; solo se emite REF_FORMATO
_ID_PAGO = re.compile(r"[0-9]{1,20}", re.ASCII)
_INT4 = 2**31 - 1
_PAGINA = 50
VENTANA = "NOW-2DAYS"
EVENTO_ACREDITADO = "creditos_acreditados"  # clave de api.mayordomo_cuenta.AVISOS


def _dec(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def paquetes() -> dict:
    """MTB_MAYORDOMO_PAQUETES = {"p10": {"mensajes": N, "mxn": M}}. Entradas invalidas se descartan; {} si no hay.

    Los ids son INMUTABLES una vez vendidos: cambiar precio o mensajes de un id existente rompe el cruce y la reversa de pagos
    viejos. Para cambiar una oferta, crear un id nuevo."""
    try:
        crudo = json.loads(os.environ.get("MTB_MAYORDOMO_PAQUETES", "") or "{}")
    except ValueError:
        return {}
    if not isinstance(crudo, dict):
        return {}
    out = {}
    for pid, p in crudo.items():
        if not (isinstance(pid, str) and re.fullmatch(r"[A-Za-z0-9_]{1,20}", pid) and isinstance(p, dict)):
            continue
        m, mxn = p.get("mensajes"), _dec(p.get("mxn"))
        if isinstance(m, int) and not isinstance(m, bool) and 0 < m <= 1_000_000 and mxn is not None and 0 < mxn <= 1_000_000:
            out[pid] = {"mensajes": m, "mxn": p["mxn"]}
    return out


_notificar = None  # pruebas: funcion(texto, clave=, cada_s=); por defecto slack_avisos.avisar (hilo, sin token no hace nada, nunca lanza)


def _alertar(motivo: str, ref: str) -> None:
    """Aviso al dueno de dinero recibido sin credito. Solo id de pago y codigo; deduplicado por pago y motivo (conciliar repite)."""
    try:
        enviar = _notificar
        if enviar is None:
            from slack_avisos import avisar as enviar
        enviar(f"Mayordomo: pago {ref} sin acreditar (motivo={motivo}). Revisar en Mercado Pago.", clave=f"mayordomo:{ref}:{motivo}", cada_s=86400)
    except Exception as e:
        _log.error("mayordomo: no se pudo avisar al dueno del pago %s motivo=%s tipo=%s", ref, motivo, type(e).__name__)


def _ignorar(ref="") -> dict:
    return {"accion": "ignorar", "alumno_id": None, "paquete": None, "mensajes": 0, "ref": ref}


def _descartado(ref: str, status, motivo: str) -> dict:
    """Referencia `mtb` valida pero pago aprobado/reembolsado que no se procesa: aviso para revision manual (sin datos del pagador)."""
    if status in ("approved", "refunded", "charged_back"):
        _log.warning("mayordomo: pago %s con referencia mtb ignorado motivo=%s", ref, motivo)
    if status == "approved":  # dinero recibido que no se acredita
        _alertar(motivo, ref)
    return _ignorar(ref)


def interpretar_pago(pago: dict, paquetes: dict) -> dict:
    """Pago de Mercado Pago -> acreditar | revertir | ignorar. Puro y estricto: ante la duda, ignorar."""
    if not isinstance(pago, dict):
        return _ignorar()
    pid = pago.get("id")
    ref = str(pid) if isinstance(pid, (int, str)) and not isinstance(pid, bool) else ""
    if not _ID_PAGO.fullmatch(ref):
        return _ignorar()
    ext = pago.get("external_reference")
    m = _REF.fullmatch(ext) if isinstance(ext, str) else None
    if not m:
        return _ignorar(ref)
    alumno_id, paquete = int(m.group(1) or m.group(2)), m.group(3)
    paq = paquetes.get(paquete)
    status = pago.get("status")
    if paq is None or not 0 < alumno_id <= _INT4:
        return _descartado(ref, status, "paquete_desconocido")
    if pago.get("currency_id") != MONEDA:
        return _descartado(ref, status, "moneda")
    monto, precio = _dec(pago.get("transaction_amount")), _dec(paq["mxn"])
    if monto is None or monto <= 0 or monto < precio:  # nunca se acredita (ni se revierte) lo que no pago el precio
        return _descartado(ref, status, "monto_menor")
    if status == "approved":
        reembolsado = _dec(pago.get("transaction_amount_refunded")) or Decimal(0)
        if reembolsado >= monto:
            accion = "revertir"
        elif reembolsado > 0:  # reembolso parcial: el libro no puede revertir una parte; se deja como esta, pero el dueno lo decide
            _log.warning("mayordomo: pago %s con reembolso parcial ignorado", ref)
            _alertar("reembolso_parcial", ref)
            return _ignorar(ref)
        else:
            accion = "acreditar"
    elif status in ("refunded", "charged_back"):
        accion = "revertir"
    else:
        return _ignorar(ref)
    return {"accion": accion, "alumno_id": alumno_id, "paquete": paquete, "mensajes": paq["mensajes"], "ref": ref}


def _h(headers: dict, nombre: str) -> str:
    nombre = nombre.lower()
    return next((v for k, v in (headers or {}).items() if k.lower() == nombre), "") or ""


def _q(query: dict, clave: str) -> str:
    v = (query or {}).get(clave)
    if isinstance(v, (list, tuple)):
        v = v[0] if v else None
    return str(v) if v is not None else ""


def firma_valida(headers: dict, query: dict, secreto: str) -> bool:
    """x-signature "ts=..,v1=.." contra HMAC-SHA256 hex de "id:{data.id};request-id:{x-request-id};ts:{ts};"."""
    if not secreto:
        return False
    partes = dict(p.strip().split("=", 1) for p in _h(headers, "x-signature").split(",") if "=" in p)
    ts, v1 = partes.get("ts", ""), partes.get("v1", "")
    if not ts or not v1:
        return False
    data_id, req = _q(query, "data.id").lower(), _h(headers, "x-request-id")
    manifiesto = (f"id:{data_id};" if data_id else "") + (f"request-id:{req};" if req else "") + f"ts:{ts};"
    esperado = hmac.new(secreto.encode(), manifiesto.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado.encode(), v1.encode("utf-8"))


def _llamar(http, metodo: str, ruta: str, **kw) -> dict:
    if http is None:
        import requests as http
    token = os.environ.get("MTB_MP_ACCESS_TOKEN", "")
    r = getattr(http, metodo)(MP_API + ruta, headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT, **kw)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"mp_http_{r.status_code}")
    datos = r.json()
    if not isinstance(datos, dict):
        raise RuntimeError("mp_respuesta")
    return datos


def _alumno_por_id(alumno_id: int):
    from persistencia.conexion import get_conn

    with get_conn() as conn:
        row = conn.execute("SELECT id, correo, nombre_completo FROM alumnos WHERE id = %s", (alumno_id,)).fetchone()
    return {"id": row[0], "correo": (row[1] or "").strip().lower(), "nombre": row[2]} if row else None


def _aplicar(pago: dict, paq: dict, libro, avisador) -> str:
    """Un pago ya traido de la API -> libro. Idempotente por id de pago. Devuelve acreditado|revertido|duplicado|ignorar|alumno_desconocido."""
    r = interpretar_pago(pago, paq)
    if r["accion"] == "ignorar":
        return "ignorar"
    alumno = (getattr(libro, "alumno_por_id", None) or _alumno_por_id)(r["alumno_id"])
    if alumno is None:
        _log.error("mayordomo: pago %s para alumno inexistente %s; sin acreditar", r["ref"], r["alumno_id"])
        _alertar("alumno_desconocido", r["ref"])
        return "alumno_desconocido"
    if r["accion"] == "acreditar":
        if not libro.acreditar(r["alumno_id"], r["mensajes"], r["ref"]):
            return "duplicado"
        try:  # el aviso no puede tumbar un credito ya guardado (daria 502 y MP reintentaria)
            avisador(alumno, EVENTO_ACREDITADO)
        except Exception as e:
            _log.warning("mayordomo: aviso de compra fallo tipo=%s", type(e).__name__)
        return "acreditado"
    # revertir: si nunca se acredito (aviso perdido) se acredita primero para que el neto sea 0 y no un saldo negativo ajeno
    libro.acreditar(r["alumno_id"], r["mensajes"], r["ref"])
    return "revertido" if libro.revertir_compra(r["alumno_id"], r["mensajes"], r["ref"]) else "duplicado"


_ultimo_aviso: threading.Thread | None = None  # solo para que la autoprueba espere al hilo


def _avisar_en_hilo(alumno: dict, evento: str) -> None:
    """Correo/Telegram del aviso de compra (hasta 20 s): en un hilo daemon para no retener el webhook; el avisador inyectado sigue sincrono."""
    global _ultimo_aviso

    def _correr():
        try:
            from api import mayordomo_cuenta  # perezoso: evita el ciclo y deja parchear avisar en pruebas

            mayordomo_cuenta.avisar(alumno, evento)
        except Exception as e:
            _log.warning("mayordomo: aviso de compra en hilo fallo tipo=%s", type(e).__name__)

    _ultimo_aviso = threading.Thread(target=_correr, name="mayordomo-aviso-compra", daemon=True)
    _ultimo_aviso.start()


def _defaults(libro, avisador):
    if libro is None:
        from persistencia import mayordomo as libro
    if avisador is None:
        avisador = _avisar_en_hilo
    return libro, avisador


# Limite por alumno de comprar/verificar (cada llamada pega en la API de Mercado Pago; la cookie de sesion exime del limite por IP)
POR_MIN_ALUMNO = 6
_reloj = time.time  # pruebas: reloj inyectable
_lim: dict[tuple[str, int], list[float]] = {}
_lim_lock = threading.Lock()


def _excedido(accion: str, alumno_id: int, ahora: float) -> bool:
    """Ventana de 60 s por (accion, alumno), en memoria; la llamada rechazada no cuenta. ponytail: sin evicion (acotado por alumnos)."""
    with _lim_lock:
        marcas = [t for t in _lim.get((accion, alumno_id), ()) if ahora - t < 60]
        bloqueado = len(marcas) >= POR_MIN_ALUMNO
        if not bloqueado:
            marcas.append(ahora)
        _lim[(accion, alumno_id)] = marcas
    return bloqueado


def procesar_webhook(payload: dict, headers: dict, query: dict, http=None, libro=None, avisador=None) -> tuple[int, dict]:
    secreto = os.environ.get("MTB_MP_WEBHOOK_SECRET", "")
    if not secreto:
        return 503, {"error": "MTB_MP_WEBHOOK_SECRET no configurado en el servidor"}
    if not firma_valida(headers, query, secreto):
        return 401, {"error": "firma invalida"}
    payload = payload if isinstance(payload, dict) else {}
    tipo = _q(query, "type") or _q(query, "topic") or str(payload.get("type") or "")
    pid = _q(query, "data.id")  # el id firmado viaja en el query; el cuerpo no se usa para nada
    if tipo != "payment" or not _ID_PAGO.fullmatch(pid):
        return 200, {"ok": True, "accion": "ignorar"}
    paq = paquetes()
    if not paq or not os.environ.get("MTB_MP_ACCESS_TOKEN"):
        return 503, {"error": "cobro no configurado"}  # MP reintenta
    try:
        libro, avisador = _defaults(libro, avisador)
        pago = _llamar(http, "get", RUTA_PAGO.format(id=pid))
        if str(pago.get("id")) != pid:
            raise RuntimeError("mp_id_distinto")
        return 200, {"ok": True, "accion": _aplicar(pago, paq, libro, avisador)}
    except Exception as ex:  # nunca 200 si no se pudo acreditar: Mercado Pago reintenta
        _log.error("mayordomo: webhook de pago %s fallo tipo=%s", pid, type(ex).__name__)
        return 502, {"error": "no_disponible"}


def _base() -> str:
    return os.environ.get("MTB_BASE_URL", "https://mextradebot.com.mx").rstrip("/")


def procesar_comprar(datos: dict, headers: dict, http=None, sesion=None, ahora=None) -> tuple[int, dict]:
    """Crea la preferencia. De `datos` solo se lee el id del paquete: precio, moneda y titulo salen del servidor."""
    if sesion is None:
        from api.alumnos import _alumno as sesion
    alumno = sesion(headers)
    if not alumno:
        return 401, {"error": "sin_sesion"}
    if _excedido("comprar", alumno["id"], (ahora or _reloj)()):
        return 429, {"error": "demasiadas_solicitudes"}
    paq, url = paquetes(), os.environ.get("MTB_MAYORDOMO_WEBHOOK_URL", "")
    if not paq or not os.environ.get("MTB_MP_ACCESS_TOKEN") or not url.startswith("https://"):
        return 503, {"error": "cobro_no_disponible"}
    clave = datos.get("paquete") if isinstance(datos, dict) else None
    if not isinstance(clave, str) or clave not in paq:
        return 400, {"error": "paquete_invalido"}
    p = paq[clave]
    precio = _dec(p["mxn"])
    panel = _base() + "/alumnos"
    cuerpo = {
        "items": [{"title": f"Mensajes del Mayordomo MTB: {p['mensajes']}", "quantity": 1,
                   "unit_price": int(precio) if precio == precio.to_integral_value() else float(precio), "currency_id": MONEDA}],
        "external_reference": REF_FORMATO.format(alumno_id=alumno["id"], paquete=clave),
        "notification_url": url,
        "back_urls": {"success": panel, "pending": panel, "failure": panel},
        "auto_return": "approved",
        "payer": {"email": alumno["correo"]},
    }
    try:
        init = _llamar(http, "post", RUTA_PREFERENCIA, json=cuerpo).get("init_point")
    except Exception as ex:
        _log.error("mayordomo: crear preferencia fallo alumno=%s tipo=%s", alumno["id"], type(ex).__name__)
        return 502, {"error": "no_disponible"}
    if not isinstance(init, str) or not init.startswith("https://"):
        _log.error("mayordomo: preferencia sin init_point alumno=%s", alumno["id"])
        return 502, {"error": "no_disponible"}
    return 200, {"init_point": init}


def procesar_verificar(datos: dict, headers: dict, http=None, libro=None, sesion=None, avisador=None, ahora=None) -> tuple[int, dict]:
    """Boton "ya pague": busca los pagos de ESTE alumno y acredita los aprobados por el mismo camino del webhook."""
    if sesion is None:
        from api.alumnos import _alumno as sesion
    alumno = sesion(headers)
    if not alumno:
        return 401, {"error": "sin_sesion"}
    if _excedido("verificar", alumno["id"], (ahora or _reloj)()):
        return 429, {"error": "demasiadas_solicitudes"}
    paq = paquetes()
    if not paq or not os.environ.get("MTB_MP_ACCESS_TOKEN"):
        return 503, {"error": "cobro_no_disponible"}
    n = 0
    try:
        libro, avisador = _defaults(libro, avisador)
        for clave in paq:
            ref = REF_FORMATO.format(alumno_id=alumno["id"], paquete=clave)
            busqueda = _llamar(http, "get", RUTA_BUSQUEDA, params={
                "external_reference": ref, "sort": "date_created", "criteria": "desc", "limit": 20})
            for pago in busqueda.get("results") or []:
                m = _REF.fullmatch(str(pago.get("external_reference") or ""))
                if m and int(m.group(1) or m.group(2)) == alumno["id"] and _aplicar(pago, paq, libro, avisador) == "acreditado":
                    n += 1
    except Exception as ex:
        _log.error("mayordomo: verificar fallo alumno=%s tipo=%s", alumno["id"], type(ex).__name__)
        return 502, {"error": "no_disponible"}
    return 200, {"acreditados": n}


def conciliar(http=None, libro=None, avisador=None) -> int:
    """Pagos `mtb` de las ultimas 48 h: acredita los aprobados que falten. Devuelve cuantos acredito; lanza si Mercado Pago falla."""
    paq = paquetes()
    if not paq or not os.environ.get("MTB_MP_ACCESS_TOKEN"):
        return 0
    libro, avisador = _defaults(libro, avisador)
    n, offset = 0, 0
    while offset <= 10_000:
        pagina = _llamar(http, "get", RUTA_BUSQUEDA, params={
            "sort": "date_last_updated", "criteria": "desc", "range": "date_last_updated", "begin_date": VENTANA, "end_date": "NOW",
            "limit": _PAGINA, "offset": offset})
        resultados = pagina.get("results") or []
        for pago in resultados:
            if str(pago.get("external_reference") or "")[:4] in ("mtb:", "mtb_") and _aplicar(pago, paq, libro, avisador) == "acreditado":
                n += 1
        offset += len(resultados)
        if not resultados or offset >= int((pagina.get("paging") or {}).get("total") or 0):
            break
    return n


# ---- autoprueba ----

class _R:
    def __init__(self, status, datos):
        self.status_code, self._d = status, datos

    def json(self):
        return self._d


class _Http:
    """Mercado Pago falso: pagos por id, busqueda con paginacion y creacion de preferencias."""

    def __init__(self):
        self.pagos, self.gets, self.posts, self.falla = {}, [], [], None

    def get(self, url, headers=None, params=None, timeout=None):
        self.gets.append((url, params))
        assert timeout and timeout <= 10 and headers["Authorization"].startswith("Bearer ")
        if self.falla == "excepcion":
            raise ConnectionError("caido")
        if self.falla:
            return _R(self.falla, {})
        if url.endswith("/v1/payments/search"):
            lista = [p for p in self.pagos.values()
                     if ("external_reference" not in params or p.get("external_reference") == params["external_reference"])
                     and ("_edad" not in p or p["_edad"][params["range"]] <= 2)]  # _edad: dias desde cada fecha; ventana NOW-2DAYS
            o, l = params.get("offset", 0), params.get("limit", 30)
            return _R(200, {"paging": {"total": len(lista), "limit": l, "offset": o}, "results": lista[o:o + l]})
        pid = url.rsplit("/", 1)[1]
        return _R(200, self.pagos[pid]) if pid in self.pagos else _R(404, {})

    def post(self, url, headers=None, json=None, timeout=None):
        self.posts.append((url, json))
        assert timeout and timeout <= 10
        if self.falla == "excepcion":
            raise ConnectionError("caido")
        if self.falla == "sin_init":
            return _R(201, {"id": "x"})
        if self.falla:
            return _R(self.falla, {})
        return _R(201, {"id": "pref-1", "init_point": "https://www.mercadopago.com.mx/checkout/v1/redirect?pref_id=pref-1"})


class _Libro:
    def __init__(self):
        self.libro, self.alumnos, self.roto = {}, {482: {"id": 482, "correo": "a@x.com", "nombre": "Ana"}}, False

    def _mov(self, aid, motivo, ref, delta):
        if self.roto:
            raise RuntimeError("bd")
        if (aid, motivo, ref) in self.libro:
            return False
        self.libro[(aid, motivo, ref)] = delta
        return True

    def acreditar(self, aid, mensajes, ref):
        assert isinstance(mensajes, int) and mensajes > 0
        return self._mov(aid, "compra", ref, mensajes)

    def revertir_compra(self, aid, mensajes, ref):
        assert isinstance(mensajes, int) and mensajes > 0
        return self._mov(aid, "reversa", ref, -mensajes)

    def saldo(self, aid):
        return sum(v for (a, _, _), v in self.libro.items() if a == aid)

    def alumno_por_id(self, aid):
        return self.alumnos.get(aid)


def demo() -> None:
    global _PAGINA, _notificar, _reloj
    from types import SimpleNamespace as NS  # noqa: F401

    alertas = []
    _notificar = lambda texto, **kw: alertas.append((texto, kw))  # noqa: E731  (nunca el Slack real)
    paso = [0.0]

    def _avanza():  # reloj del limite por alumno: 20 s por llamada (la ventana es de 60 s, 6 llamadas)
        paso[0] += 20
        return paso[0]

    _reloj = _avanza

    PAQ = {"p10": {"mensajes": 100, "mxn": 200}}

    def pago(**kw):
        p = {"id": 9001, "status": "approved", "external_reference": "mtb:482:p10", "transaction_amount": 200, "currency_id": "MXN"}
        p.update(kw)
        return p

    # ---- interpretar_pago (puro) ----
    ok = {"accion": "acreditar", "alumno_id": 482, "paquete": "p10", "mensajes": 100, "ref": "9001"}
    assert interpretar_pago(pago(), PAQ) == ok
    assert interpretar_pago(pago(id="9001", external_reference="mtb_482_p10"), PAQ) == ok  # formato que si acepta Mercado Pago
    assert interpretar_pago(pago(transaction_amount="200.00"), PAQ) == ok
    assert interpretar_pago(pago(transaction_amount=250.5), PAQ)["accion"] == "acreditar"
    malos = [dict(transaction_amount=1), dict(transaction_amount="199.99"), dict(transaction_amount=0), dict(transaction_amount=-200),
             dict(transaction_amount="abc"), dict(transaction_amount=None), dict(transaction_amount=True), dict(transaction_amount="nan"),
             dict(currency_id="USD"), dict(currency_id=None), dict(external_reference="hotmart-123"), dict(external_reference=None),
             dict(external_reference=482), dict(external_reference="mtb:abc:p10"), dict(external_reference="mtb:482:"),
             dict(external_reference="xmtb:482:p10"), dict(external_reference="mtb:482:p10\n"), dict(external_reference="mtb:482_p10"),
             dict(external_reference="mtb:99999999999:p10"), dict(external_reference="mtb:482:p99"), dict(external_reference="mtb:482:p 10"),
             dict(status="pending"), dict(status="in_process"), dict(status="rejected"), dict(status="cancelled"),
             dict(status="authorized"), dict(status="in_mediation"), dict(status=None), dict(status="APPROVED"),
             dict(id=None), dict(id="abc"), dict(id="9 1"), dict(id=True)]
    malos += [dict(external_reference="mtb_\u0661_p10"), dict(external_reference="mtb:\u0661:p10"), dict(external_reference="mtb_1_p10_x"),
              dict(id="\u0669\u0660\u0660\u0661")]  # digitos arabes y paquete no configurado (p10_x)
    for m in malos:
        assert interpretar_pago(pago(**m), PAQ)["accion"] == "ignorar", m
    assert interpretar_pago("no es dict", PAQ)["accion"] == "ignorar" and interpretar_pago(pago(), {})["accion"] == "ignorar"
    for st in ("refunded", "charged_back"):
        assert interpretar_pago(pago(status=st), PAQ) == {**ok, "accion": "revertir"}, st
    assert interpretar_pago(pago(status="approved", transaction_amount_refunded=200), PAQ)["accion"] == "revertir"
    assert interpretar_pago(pago(status="approved", transaction_amount_refunded="200.00"), PAQ)["accion"] == "revertir"
    assert interpretar_pago(pago(status="approved", transaction_amount_refunded=50), PAQ)["accion"] == "ignorar"  # parcial
    assert interpretar_pago(pago(status="approved", transaction_amount_refunded=0), PAQ)["accion"] == "acreditar"
    assert interpretar_pago(pago(status="refunded", transaction_amount=1), PAQ)["accion"] == "ignorar"  # nunca pago el precio
    assert interpretar_pago(pago(status="refunded", currency_id="USD"), PAQ)["accion"] == "ignorar"
    assert interpretar_pago(pago(status="refunded", external_reference="hotmart-1"), PAQ)["accion"] == "ignorar"

    # aviso (WARNING) para pagos aprobados con referencia mtb que se descartan; sin datos del pagador
    import logging as _lg
    capt = []

    class _H(_lg.Handler):
        def emit(self, rec):
            capt.append(rec)

    h = _H()
    _log.addHandler(h)
    try:
        for kw, motivo in ((dict(transaction_amount=1), "monto_menor"), (dict(currency_id="USD"), "moneda"),
                           (dict(external_reference="mtb:482:p99"), "paquete_desconocido")):
            capt.clear()
            assert interpretar_pago(pago(**kw), PAQ)["accion"] == "ignorar"
            assert len(capt) == 1 and capt[0].levelno == _lg.WARNING and motivo in capt[0].getMessage(), (kw, capt)
        capt.clear()
        interpretar_pago(pago(status="pending", transaction_amount=1), PAQ)
        interpretar_pago(pago(external_reference="hotmart-1"), PAQ)
        assert capt == []
    finally:
        _log.removeHandler(h)

    # alerta al dueno: solo pagos APROBADOS que no se acreditan; solo id de pago + motivo, sin datos del pagador
    alertas.clear()
    for kw, motivo in ((dict(transaction_amount=1), "monto_menor"), (dict(currency_id="USD"), "moneda"),
                       (dict(external_reference="mtb:482:p99"), "paquete_desconocido"), (dict(transaction_amount_refunded=50), "reembolso_parcial")):
        alertas.clear()
        assert interpretar_pago(pago(**kw), PAQ)["accion"] == "ignorar"
        assert len(alertas) == 1, (kw, alertas)
        texto, ak = alertas[0]
        assert "9001" in texto and f"motivo={motivo}" in texto and "482" not in texto and "@" not in texto, texto
        assert ak == {"clave": f"mayordomo:9001:{motivo}", "cada_s": 86400}  # dedup por pago y motivo (conciliar repite cada ciclo)
    alertas.clear()
    for kw in (dict(status="pending", transaction_amount=1), dict(status="refunded", transaction_amount=1), dict(external_reference="hotmart-1"),
               dict(status="rejected", currency_id="USD"), dict()):
        interpretar_pago(pago(**kw), PAQ)
    assert alertas == []  # ni pendientes, ni reembolsos, ni pagos ajenos, ni un pago normal
    _notificar = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("slack caido"))  # noqa: E731
    assert interpretar_pago(pago(transaction_amount=1), PAQ)["accion"] == "ignorar"  # un notificador roto no tumba nada
    _notificar = lambda texto, **kw: alertas.append((texto, kw))  # noqa: E731

    # ---- paquetes() ----
    previos = {k: os.environ.get(k) for k in ("MTB_MAYORDOMO_PAQUETES", "MTB_MP_ACCESS_TOKEN", "MTB_MP_WEBHOOK_SECRET",
                                              "MTB_MAYORDOMO_WEBHOOK_URL", "MTB_BASE_URL")}
    try:
        for k in previos:
            os.environ.pop(k, None)
        assert paquetes() == {}
        os.environ["MTB_MAYORDOMO_PAQUETES"] = "no es json"
        assert paquetes() == {}
        os.environ["MTB_MAYORDOMO_PAQUETES"] = "[1]"
        assert paquetes() == {}
        os.environ["MTB_MAYORDOMO_PAQUETES"] = json.dumps({
            "p10": {"mensajes": 100, "mxn": 200}, "malo0": {"mensajes": 0, "mxn": 5}, "malo1": {"mensajes": 5, "mxn": -1},
            "malo2": {"mensajes": True, "mxn": 5}, "malo3": {"mensajes": 5, "mxn": "x"}, "mal id": {"mensajes": 5, "mxn": 5}, "malo4": 7})
        assert paquetes() == PAQ

        # ---- firma_valida ----
        def firmar(data_id, req, ts, secreto):
            manifiesto = (f"id:{data_id};" if data_id is not None else "") + f"request-id:{req};ts:{ts};"
            return hmac.new(secreto.encode(), manifiesto.encode(), hashlib.sha256).hexdigest()

        def firmado(data_id="9001", req="req-1", ts="1704908010", secreto="s3creto"):
            return {"x-signature": f"ts={ts},v1={firmar(data_id, req, ts, secreto)}", "x-request-id": req}

        q = {"data.id": "9001"}
        assert firma_valida(firmado(), q, "s3creto")
        assert firma_valida({k.title(): v for k, v in firmado().items()}, {"data.id": ["9001"]}, "s3creto")
        assert firma_valida(firmado("abc9"), {"data.id": "ABC9"}, "s3creto")  # data.id alfanumerico va en minusculas
        assert not firma_valida(firmado(), {"data.id": "9002"}, "s3creto")  # data.id cambiado
        assert not firma_valida({**firmado(), "x-signature": firmado()["x-signature"].replace("ts=1704908010", "ts=1704908011")}, q, "s3creto")
        assert not firma_valida({**firmado(), "x-request-id": "req-2"}, q, "s3creto")
        assert not firma_valida(firmado(), q, "otro") and not firma_valida(firmado(), q, "")
        assert not firma_valida({}, q, "s3creto") and not firma_valida({"x-signature": ""}, q, "s3creto")
        assert not firma_valida({"x-signature": "ts=1"}, q, "s3creto") and not firma_valida({"x-signature": "v1=ab"}, q, "s3creto")
        assert not firma_valida({"x-signature": "ts=1,v1=ñ"}, q, "s3creto") and not firma_valida({"x-signature": "basura"}, q, "s3creto")

        # ---- procesar_webhook ----
        http, lib, avisos = _Http(), _Libro(), []
        av = lambda alumno, ev: avisos.append((alumno["id"], ev))  # noqa: E731

        def hook(pid="9001", headers=None, query=None, payload=None, **kw):
            return procesar_webhook(payload if payload is not None else {"type": "payment", "data": {"id": pid}},
                                    headers if headers is not None else firmado(pid),
                                    query if query is not None else {"data.id": pid, "type": "payment"}, http=http, libro=lib, avisador=av, **kw)

        http.pagos["9001"] = pago()
        assert hook()[0] == 503  # sin MTB_MP_WEBHOOK_SECRET
        os.environ["MTB_MP_WEBHOOK_SECRET"] = "s3creto"
        assert hook(headers={})[0] == 401 and hook(headers=firmado(secreto="otro"))[0] == 401
        assert hook(query={"data.id": "9002", "type": "payment"}, headers=firmado("9001"))[0] == 401  # data.id manipulado
        assert http.gets == [] and lib.libro == {}  # la firma se verifica antes de tocar nada
        assert hook()[0] == 503  # falta token de acceso
        os.environ["MTB_MP_ACCESS_TOKEN"] = "TEST-token"
        os.environ.pop("MTB_MAYORDOMO_PAQUETES")
        assert hook()[0] == 503 and http.gets == []  # sin paquetes
        os.environ["MTB_MAYORDOMO_PAQUETES"] = json.dumps(PAQ)

        st, c = hook()  # aprobado: acredita una vez
        assert st == 200 and c["accion"] == "acreditado" and lib.saldo(482) == 100 and avisos == [(482, "creditos_acreditados")], (st, c)
        st, c = hook()  # aviso repetido
        assert st == 200 and c["accion"] == "duplicado" and lib.saldo(482) == 100 and len(avisos) == 1
        assert all(u.endswith("/v1/payments/9001") for u, _ in http.gets)  # siempre consulta la API, nunca el cuerpo

        # el cuerpo miente (dice aprobado) pero la API dice pendiente -> manda la API
        http.pagos["9002"] = pago(id=9002, status="pending", external_reference="mtb:482:p10")
        assert hook("9002", payload={"type": "payment", "status": "approved", "transaction_amount": 99999})[1]["accion"] == "ignorar"
        assert lib.saldo(482) == 100
        http.pagos["9002"]["status"] = "approved"  # pendiente que luego se aprueba
        assert hook("9002")[1]["accion"] == "acreditado" and lib.saldo(482) == 200
        assert hook("9002")[1]["accion"] == "duplicado" and lib.saldo(482) == 200

        http.pagos["9002"]["status"] = "refunded"  # reembolso posterior: resta una vez
        assert hook("9002")[1]["accion"] == "revertido" and lib.saldo(482) == 100
        assert hook("9002")[1]["accion"] == "duplicado" and lib.saldo(482) == 100
        http.pagos["9002"]["status"] = "approved"  # "aprobado" tras el reembolso no re-acredita ni avisa
        assert hook("9002")[1]["accion"] == "duplicado" and lib.saldo(482) == 100 and len(avisos) == 2
        http.pagos["9002"]["status"] = "charged_back"
        assert hook("9002")[1]["accion"] == "duplicado" and lib.saldo(482) == 100
        assert len(avisos) == 2

        http.pagos["9003"] = pago(id=9003, status="refunded")  # reembolso de algo nunca acreditado: neto 0
        assert hook("9003")[1]["accion"] == "revertido" and lib.saldo(482) == 100
        http.pagos["9004"] = pago(id=9004, transaction_amount_refunded=50)  # parcial: se ignora
        assert hook("9004")[1]["accion"] == "ignorar" and lib.saldo(482) == 100
        for i, p in enumerate((pago(id=9005, external_reference="hotmart-123"),  # Hotmart / sin prefijo
                               pago(id=9006, transaction_amount=1),  # monto menor
                               pago(id=9007, currency_id="USD"),
                               pago(id=9008, external_reference="mtb:482:p99"),
                               pago(id=9009, external_reference="mtb:482:p10", status="rejected"))):
            http.pagos[str(p["id"])] = p
            assert hook(str(p["id"]))[1]["accion"] == "ignorar", p
        assert lib.saldo(482) == 100
        http.pagos["9010"] = pago(id=9010, external_reference="mtb:777:p10")  # alumno inexistente
        alertas.clear()
        assert hook("9010")[1]["accion"] == "alumno_desconocido" and lib.saldo(777) == 0 and len(avisos) == 2
        assert len(alertas) == 1 and "9010" in alertas[0][0] and "motivo=alumno_desconocido" in alertas[0][0] and "777" not in alertas[0][0]

        n = len(http.gets)  # eventos validos que no son pagos
        assert hook(query={"data.id": "9001", "type": "merchant_order"}, headers=firmado("9001"), payload={"type": "payment"})[1]["accion"] == "ignorar"
        assert hook(query={"type": "payment"}, headers=firmado(None), payload={"type": "payment", "data": {"id": "9001"}})[1]["accion"] == "ignorar"
        assert hook(query={"data.id": "../x", "type": "payment"}, headers=firmado("../x"))[0] == 200
        assert len(http.gets) == n
        assert hook(query={"data.id": "9001"}, headers=firmado("9001"), payload={"action": "payment.updated"})[0] == 200  # sin type: se ignora
        assert hook("9001", query={"data.id": "9001", "topic": "payment"}, headers=firmado("9001"), payload={})[1]["accion"] == "duplicado"

        antes = dict(lib.libro)  # fallas de Mercado Pago o de la BD: nunca 200 (MP reintenta)
        http.pagos["9011"] = pago(id=9011)
        for falla in (500, 401, "excepcion", 404):
            http.falla = falla
            assert hook("9011")[0] == 502, falla
        http.falla = None
        assert hook("9999")[0] == 502  # no existe en MP (404)
        http.pagos["9012"] = pago(id=9012)
        http.pagos["9013"] = http.pagos["9012"]  # la API responde otro id: no se confia
        assert hook("9013")[0] == 502
        lib.roto = True
        assert hook("9011")[0] == 502
        lib.roto = False
        assert lib.libro == antes
        assert hook("9011")[1]["accion"] == "acreditado" and lib.saldo(482) == 200  # el reintento si acredita

        # el aviso de compra del webhook va en un hilo: el 200 no espera al correo/Telegram (hasta 20 s); el inyectado sigue sincrono
        from api import mayordomo_cuenta as cuenta

        libW, soltar, empezo, vistos = _Libro(), threading.Event(), threading.Event(), []

        def lento(al, ev):
            empezo.set()
            soltar.wait(5)
            vistos.append((al["id"], ev))

        real_avisar, cuenta.avisar = cuenta.avisar, lento
        try:
            http.pagos["9020"] = pago(id=9020)
            t0 = time.monotonic()
            st, cu = procesar_webhook({"type": "payment"}, firmado("9020"), {"data.id": "9020", "type": "payment"}, http=http, libro=libW)
            assert (st, cu["accion"]) == (200, "acreditado") and libW.saldo(482) == 100
            assert time.monotonic() - t0 < 2 and not soltar.is_set() and vistos == []
            assert empezo.wait(2) and _ultimo_aviso.is_alive()  # sigue corriendo despues de responder
            soltar.set()
            _ultimo_aviso.join(5)
            assert vistos == [(482, "creditos_acreditados")]

            def roto(al, ev): raise RuntimeError("correo caido")
            cuenta.avisar = roto  # un aviso que revienta en el hilo no cambia el 200
            http.pagos["9021"] = pago(id=9021)
            st, cu = procesar_webhook({"type": "payment"}, firmado("9021"), {"data.id": "9021", "type": "payment"}, http=http, libro=libW)
            assert (st, cu["accion"]) == (200, "acreditado") and libW.saldo(482) == 200
            _ultimo_aviso.join(5)
        finally:
            cuenta.avisar = real_avisar
        http.pagos["9022"] = pago(id=9022)  # avisador inyectado que revienta: el credito ya guardado no se convierte en 502
        st, cu = procesar_webhook({"type": "payment"}, firmado("9022"), {"data.id": "9022", "type": "payment"}, http=http, libro=libW,
                                  avisador=lambda a, e: 1 / 0)
        assert (st, cu["accion"]) == (200, "acreditado") and libW.saldo(482) == 300

        # ---- procesar_comprar ----
        A = {"id": 482, "correo": "ana@x.com", "nombre": "Ana"}
        ses = lambda h: A if h.get("Cookie") else None  # noqa: E731
        c = {"Cookie": "x"}
        http2 = _Http()
        datos = {"paquete": "p10", "mxn": 1, "precio": 1, "unit_price": 1, "currency_id": "USD", "title": "gratis",
                 "external_reference": "mtb_1_p10", "payer": {"email": "otro@x.com"}}
        os.environ.pop("MTB_MAYORDOMO_WEBHOOK_URL", None)
        assert procesar_comprar(datos, {}, http=http2, sesion=ses)[0] == 401
        assert procesar_comprar(datos, c, http=http2, sesion=ses)[0] == 503  # falta URL del webhook
        os.environ["MTB_MAYORDOMO_WEBHOOK_URL"] = "https://api.example.test/api/v1/mayordomo/mp"
        os.environ.pop("MTB_MAYORDOMO_PAQUETES")
        assert procesar_comprar(datos, c, http=http2, sesion=ses)[0] == 503  # sin paquetes
        os.environ["MTB_MAYORDOMO_PAQUETES"] = json.dumps(PAQ)
        os.environ.pop("MTB_MP_ACCESS_TOKEN")
        assert procesar_comprar(datos, c, http=http2, sesion=ses)[0] == 503  # sin token
        os.environ["MTB_MP_ACCESS_TOKEN"] = "TEST-token"
        for malo in ("p99", None, 5, ["p10"], {"a": 1}, "", "mtb"):
            assert procesar_comprar({**datos, "paquete": malo}, c, http=http2, sesion=ses)[0] == 400, malo
        assert procesar_comprar("no dict", c, http=http2, sesion=ses)[0] == 400 and http2.posts == []
        st, cu = procesar_comprar(datos, c, http=http2, sesion=ses)
        assert st == 200 and cu == {"init_point": "https://www.mercadopago.com.mx/checkout/v1/redirect?pref_id=pref-1"}, (st, cu)
        url, cuerpo = http2.posts[0]
        assert url == "https://api.mercadopago.com/checkout/preferences"
        assert cuerpo["external_reference"] == "mtb_482_p10" and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cuerpo["external_reference"])
        assert cuerpo["items"] == [{"title": "Mensajes del Mayordomo MTB: 100", "quantity": 1, "unit_price": 200, "currency_id": "MXN"}], cuerpo["items"]
        assert cuerpo["payer"] == {"email": "ana@x.com"} and cuerpo["notification_url"] == os.environ["MTB_MAYORDOMO_WEBHOOK_URL"]
        assert cuerpo["auto_return"] == "approved" and all(u.startswith("https://") for u in cuerpo["back_urls"].values())
        assert interpretar_pago(pago(external_reference=cuerpo["external_reference"]), PAQ)["alumno_id"] == 482  # lo que enviamos, lo entendemos
        os.environ["MTB_MAYORDOMO_PAQUETES"] = json.dumps({"p10": {"mensajes": 100, "mxn": 199.5}})
        assert http2.posts and procesar_comprar(datos, c, http=http2, sesion=ses)[0] == 200 and http2.posts[-1][1]["items"][0]["unit_price"] == 199.5
        os.environ["MTB_MAYORDOMO_PAQUETES"] = json.dumps(PAQ)
        for falla in (500, "excepcion"):
            http2.falla = falla
            assert procesar_comprar(datos, c, http=http2, sesion=ses)[0] == 502
        http2.falla = None
        http2.falla = "sin_init"
        assert procesar_comprar(datos, c, http=http2, sesion=ses)[0] == 502  # respuesta sin init_point

        # limite por alumno: 6 por minuto en comprar y en verificar (contadores separados); el 7o no llega a Mercado Pago
        http6, lib6 = _Http(), _Libro()
        fijo = lambda: 5000.0  # noqa: E731
        for _ in range(POR_MIN_ALUMNO):
            assert procesar_comprar(datos, c, http=http6, sesion=ses, ahora=fijo)[0] == 200
        assert procesar_comprar(datos, c, http=http6, sesion=ses, ahora=fijo) == (429, {"error": "demasiadas_solicitudes"})
        assert len(http6.posts) == POR_MIN_ALUMNO
        otra = lambda h: {"id": 483, "correo": "b@x.com", "nombre": "B"} if h.get("Cookie") else None  # noqa: E731
        assert procesar_comprar(datos, c, http=http6, sesion=otra, ahora=fijo)[0] == 200  # otro alumno, su propio contador
        assert procesar_comprar(datos, {}, http=http6, sesion=ses, ahora=fijo)[0] == 401  # sin sesion: 401, no cuenta
        for _ in range(POR_MIN_ALUMNO):  # verificar tiene su propio contador (el de comprar ya esta lleno)
            assert procesar_verificar({}, c, http=http6, libro=lib6, sesion=ses, avisador=lambda a, e: None, ahora=fijo)[0] == 200
        n_busquedas = len(http6.gets)
        assert procesar_verificar({}, c, http=http6, libro=lib6, sesion=ses, avisador=lambda a, e: None, ahora=fijo) == (429, {"error": "demasiadas_solicitudes"})
        assert len(http6.gets) == n_busquedas  # rechazado antes de buscar
        assert procesar_comprar(datos, c, http=http6, sesion=ses, ahora=lambda: 5061.0)[0] == 200  # pasados 60 s, vuelve a pasar
        assert procesar_verificar({}, c, http=http6, libro=lib6, sesion=ses, avisador=lambda a, e: None, ahora=lambda: 5061.0)[0] == 200

        # ---- procesar_verificar ("ya pague") ----
        http3, lib3, av3 = _Http(), _Libro(), []
        avs = lambda alumno, ev: av3.append(ev)  # noqa: E731
        http3.pagos = {"1": pago(id=1, external_reference="mtb_482_p10"), "2": pago(id=2, status="pending", external_reference="mtb_482_p10"),
                       "3": pago(id=3, external_reference="mtb_999_p10"),
                       "4": pago(id=4, external_reference="mtb_482_p10", transaction_amount=5), "5": pago(id=5, external_reference="hotmart-1")}
        lib3.alumnos[999] = {"id": 999, "correo": "o@x.com", "nombre": "O"}
        assert procesar_verificar({}, {}, http=http3, libro=lib3, sesion=ses, avisador=avs)[0] == 401
        assert procesar_verificar({}, c, http=http3, libro=lib3, sesion=ses, avisador=avs) == (200, {"acreditados": 1})
        assert lib3.saldo(482) == 100 and lib3.saldo(999) == 0 and av3 == ["creditos_acreditados"]  # solo los pagos de ESTE alumno
        assert {p["external_reference"] for _, p in http3.gets} == {"mtb_482_p10"} and all(p["sort"] == "date_created" for _, p in http3.gets)
        assert procesar_verificar({}, c, http=http3, libro=lib3, sesion=ses, avisador=avs) == (200, {"acreditados": 0})
        http3.pagos["2"]["status"] = "approved"
        assert procesar_verificar({}, c, http=http3, libro=lib3, sesion=ses, avisador=avs) == (200, {"acreditados": 1}) and lib3.saldo(482) == 200
        http3.falla = 500
        assert procesar_verificar({}, c, http=http3, libro=lib3, sesion=ses, avisador=avs)[0] == 502
        http3.falla = None
        os.environ.pop("MTB_MP_ACCESS_TOKEN")
        assert procesar_verificar({}, c, http=http3, libro=lib3, sesion=ses, avisador=avs)[0] == 503
        os.environ["MTB_MP_ACCESS_TOKEN"] = "TEST-token"

        # ---- conciliar ----
        http4, lib4, av4 = _Http(), _Libro(), []
        http4.pagos = {str(i): pago(id=i, external_reference=f"mtb_482_p10") for i in (11, 12)}
        http4.pagos["13"] = pago(id=13, status="pending")
        http4.pagos["14"] = pago(id=14, external_reference="otra-app-77")
        http4.pagos["15"] = pago(id=15, external_reference="mtb:482:p10", transaction_amount=3)
        http4.pagos["16"] = pago(id=16, external_reference=None)
        lib4.alumnos[482] = A
        _PAGINA = 2
        try:
            assert conciliar(http=http4, libro=lib4, avisador=lambda a, e: av4.append(e)) == 2
            assert lib4.saldo(482) == 200 and av4 == ["creditos_acreditados"] * 2
            assert len([g for g in http4.gets if g[0].endswith("/search")]) == 3  # 6 pagos / pagina de 2
            assert all(p["begin_date"] == "NOW-2DAYS" and p["range"] == "date_last_updated" for _, p in http4.gets)
            assert conciliar(http=http4, libro=lib4, avisador=lambda a, e: av4.append(e)) == 0 and lib4.saldo(482) == 200
        finally:
            _PAGINA = 50
        # creados hace 5 dias pero modificados dentro de la ventana: OXXO aprobado hoy y reembolso/contracargo de hoy
        http5, lib5, av5 = _Http(), _Libro(), []
        viejo = {"date_created": 5, "date_last_updated": 0}
        http5.pagos = {"20": pago(id=20, external_reference="mtb_482_p10", _edad=viejo),
                       "21": pago(id=21, external_reference="mtb_482_p10", status="refunded", _edad=viejo),
                       "22": pago(id=22, external_reference="mtb_482_p10", status="charged_back", _edad=viejo),
                       "23": pago(id=23, external_reference="mtb_482_p10", _edad={"date_created": 5, "date_last_updated": 4})}  # sin cambios recientes
        lib5.alumnos[482] = A
        for ref in ("21", "22"):
            assert lib5.acreditar(482, 100, ref)  # se acredito en su dia
        assert lib5.saldo(482) == 200
        assert conciliar(http=http5, libro=lib5, avisador=lambda a, e: av5.append(e)) == 1  # solo el 20 es acreditacion nueva
        assert lib5.saldo(482) == 100 and av5 == ["creditos_acreditados"]  # +100 (20) y -100 -100 (reversas de 21 y 22)
        assert {k[1:] for k in lib5.libro if k[1] == "reversa"} == {("reversa", "21"), ("reversa", "22")}
        assert all(p["range"] == "date_last_updated" for _, p in http5.gets)
        assert conciliar(http=http5, libro=lib5, avisador=lambda a, e: av5.append(e)) == 0 and lib5.saldo(482) == 100  # idempotente
        os.environ.pop("MTB_MP_ACCESS_TOKEN")
        assert conciliar(http=http4, libro=lib4) == 0
        os.environ["MTB_MP_ACCESS_TOKEN"] = "TEST-token"
        http4.falla = 500
        try:
            conciliar(http=http4, libro=lib4)
            raise AssertionError("debia fallar")
        except RuntimeError:
            pass
    finally:
        _notificar, _reloj = None, time.time
        for k, v in previos.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    print("api.mayordomo_pagos.demo() OK")


if __name__ == "__main__":
    demo()
