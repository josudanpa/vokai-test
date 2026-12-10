"""VOKai - test vocacional conversacional (fase 1: obtener respuestas).

Mismo patrón que el asistente de soporte de Kommo (Luna) de Manu: FastAPI + una
página de chat estática + un prompt en Markdown + la API de Gemini, desplegable
con Dockerfile en EasyPanel. Diferencia principal: el avance del test vive en el
servidor (no en el navegador) para no perder respuestas y poder retomar.

Variables de entorno:
  GEMINI_API_KEY        clave de Gemini (si falta, el agente funciona en modo "reglas", sin IA)
  MODEL                 modelo de Gemini (por defecto el mismo de Luna: gemini-3.8-flash)
  EFFORT                razonamiento: low | medium | high (por defecto low: respuestas rápidas)
  IA_MODO               gemini | reglas | externo  (externo = solo para pruebas locales)
  NOMBRE_AGENTE         cómo se presenta el agente (por defecto "Kai")
  PREGUNTAS_CSV         ruta del CSV de afirmaciones (por defecto preguntas-vocai.csv)
  PREGUNTAS_CSV_URL     opcional: Google Sheet publicado como CSV (si se define, gana sobre el archivo)
  DATA_DIR              carpeta donde se guardan sesiones y resultados (por defecto ./data)
  RESPUESTA_DIRECTA     1 = los botones y los números sueltos se registran sin llamar a la IA (por defecto 1)
  RATE_LIMIT_PER_10MIN  mensajes por SESIÓN cada 10 minutos (por defecto 200: el test tiene 60 afirmaciones)
  SESIONES_POR_IP_10MIN sesiones nuevas/retomas por IP cada 10 minutos (por defecto 300: un salón comparte IP)
  ADMIN_KEY             clave para descargar resultados por /api/admin/... (si falta, esa ruta se apaga)
  ALLOWED_ORIGINS       dominios que pueden llamar la API desde otro sitio, separados por coma
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import hmac

import motor as M
import panel as PANEL
import resultados as RES
from ia import ClienteGemini, ClienteGeminiResultado, validar_json, validar_mensaje_resultado

BASE_DIR = Path(__file__).parent
MODEL = os.getenv("MODEL", "gemini-3.8-flash")
EFFORT = os.getenv("EFFORT", "low")
API_KEY = os.getenv("GEMINI_API_KEY", "")
IA_MODO = os.getenv("IA_MODO", "gemini" if API_KEY else "reglas")
NOMBRE_AGENTE = os.getenv("NOMBRE_AGENTE", "Kai")
RATE_LIMIT = int(os.getenv("RATE_LIMIT_PER_10MIN", "200"))
SESIONES_IP = int(os.getenv("SESIONES_POR_IP_10MIN", "300"))
ADMIN_KEY = os.getenv("ADMIN_KEY", "")
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
MENSAJE_FINAL = os.getenv(
    "MENSAJE_FINAL",
    "¡Terminaste! 🎉 Contestaste las 60 afirmaciones y tus respuestas quedaron guardadas. Tu código es "
    "**{codigo}**: con él puedes volver a ver tu resultado cuando quieras. Aquí abajo está 👇",
)
PARAMETROS_BASE = Path(os.getenv("PARAMETROS_DIR", str(BASE_DIR / "parametros")))
# Versión de parámetros: vacío = la del Excel (parametros/, "excel-26"); "doc-v1" = la del documento del cliente
# (parametros/doc-v1/). Cambiarla solo afecta los resultados nuevos; cada resultado guarda su versión.
PARAMETROS_VERSION = os.getenv("PARAMETROS_VERSION", "").strip()
PARAMETROS_DIR = PARAMETROS_BASE / PARAMETROS_VERSION if PARAMETROS_VERSION else PARAMETROS_BASE

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("vocai")
# Registro en el volumen (EasyPanel no guarda los logs del contenedor): /data/logs/vokai.log, 1 MB × 5 archivos.
# Solo eventos técnicos con el código de la sesión: nunca el texto que escribe el alumno.
LOG_DIR = DATA_DIR / "logs"
try:
    from logging.handlers import RotatingFileHandler

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _archivo_log = RotatingFileHandler(LOG_DIR / "vokai.log", maxBytes=1_000_000, backupCount=4, encoding="utf-8")
    _fmt = logging.Formatter("%(asctime)s (MX) %(levelname)s %(message)s")
    _fmt.converter = lambda t: time.gmtime(t - 6 * 3600)  # hora de México aunque el contenedor esté en UTC
    _archivo_log.setFormatter(_fmt)
    log.addHandler(_archivo_log)
except OSError as _e:  # sin volumen escribible el servicio sigue funcionando
    log.warning(json.dumps({"evento": "sin_registro_en_archivo", "detalle": repr(_e)[:200]}))
GEMINI_TIMEOUT = float(os.getenv("GEMINI_TIMEOUT", "18"))  # segundos; después se sigue con reglas / texto fijo

PREGUNTAS = M.cargar_preguntas(BASE_DIR / os.getenv("PREGUNTAS_CSV", "preguntas-vocai.csv"),
                               os.getenv("PREGUNTAS_CSV_URL", ""))
INSTRUMENTO = {
    "nombre": "VOKai · Test de perfil vocacional (60 ítems)",
    "fuente": "Instrumento vocacional-26.xlsx (grupo IH Querétaro, 2026-12-04)",
    "total_items": len(PREGUNTAS),
    "escala": "likert_1_5",
}
PARAMETROS = RES.Parametros(PARAMETROS_DIR)  # matriz y dimensiones activas (fase 2)
for _id, _texto in PARAMETROS.preguntas_cambios.items():  # textos propios de la versión activa (doc-v1: 27, 36, 40)
    for _p in PREGUNTAS:
        if _p["id"] == int(_id):
            _p["texto"] = _texto
# Todas las versiones disponibles, para que el panel muestre con cuál se calculó cada resultado.
VERSIONES = {RES.Parametros(PARAMETROS_BASE).version: "excel-26"}
for _d in sorted(x for x in PARAMETROS_BASE.iterdir() if x.is_dir() and (x / "dimensiones.json").exists()):
    _p = RES.Parametros(_d)
    VERSIONES[_p.version] = _p.nombre
motor = M.Motor(PREGUNTAS, M.Almacen(DATA_DIR), INSTRUMENTO, NOMBRE_AGENTE, MENSAJE_FINAL,
                respuesta_directa=os.getenv("RESPUESTA_DIRECTA", "1") == "1", parametros=PARAMETROS,
                evaluacion=json.loads((PARAMETROS_BASE / "evaluacion.json").read_text(encoding="utf-8"))
                if (PARAMETROS_BASE / "evaluacion.json").exists() else None)

PROMPT = (BASE_DIR / "prompt.md").read_text(encoding="utf-8").replace("{{NOMBRE_AGENTE}}", NOMBRE_AGENTE)
PROMPT_RESULTADO = (BASE_DIR / "prompt-resultado.md").read_text(encoding="utf-8").replace(
    "{{NOMBRE_AGENTE}}", NOMBRE_AGENTE)
gemini = ClienteGemini(API_KEY, MODEL, EFFORT, PROMPT) if IA_MODO == "gemini" else None
gemini_resultado = ClienteGeminiResultado(gemini, PROMPT_RESULTADO) if gemini else None
if IA_MODO == "gemini" and not API_KEY:
    raise RuntimeError("IA_MODO=gemini requiere GEMINI_API_KEY")
AREAS_TODAS = [a["area"] for a in PARAMETROS.areas]
log.info(json.dumps({"evento": "inicio", "ia": IA_MODO, "modelo": MODEL if gemini else None,
                     "afirmaciones": len(PREGUNTAS), "parametros": PARAMETROS.version}))

app = FastAPI(title="VOKai - test vocacional")
if ALLOWED_ORIGINS:
    app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_methods=["GET", "POST"],
                       allow_headers=["Content-Type"])

_locks: dict = defaultdict(asyncio.Lock)
_hits: dict = defaultdict(deque)


def _ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")


def _check_rate(llave: str, limite: int) -> None:
    """Límite simple en memoria. Mensajes: por sesión (en un salón todos comparten IP). Sesiones: por IP."""
    now, q = time.time(), _hits[llave]
    while q and now - q[0] > 600:
        q.popleft()
    if len(q) >= limite:
        raise HTTPException(429, "Enviaste muchos mensajes seguidos. Espera unos minutos.")
    q.append(now)


class NuevaSesion(BaseModel):
    nombre: str = Field(default="", max_length=60)


class Retomar(BaseModel):
    sesion_id: str = Field(default="", max_length=64)
    codigo: str = Field(default="", max_length=20)
    silencioso: bool = False  # puesta al día tras un corte: sin saludo de "qué bueno que regresaste"


class Mensaje(BaseModel):
    sesion_id: str = Field(max_length=64)
    texto: str = Field(default="", max_length=1000)
    valor: Optional[int] = Field(default=None, ge=1, le=5)
    # Afirmación que el alumno tiene en pantalla. Si el servidor ya va en otra (una respuesta se guardó pero
    # el navegador no se enteró por un corte), no se aplica nada: 409 y el navegador se pone al día.
    item_actual: Optional[int] = None


class Accion(BaseModel):
    sesion_id: str = Field(max_length=64)
    item_actual: Optional[int] = None


class EvaluacionIn(BaseModel):
    sesion_id: str = Field(max_length=64)
    p1: str = Field(default="", max_length=100)
    p2: str = Field(default="", max_length=100)
    p3: str = Field(default="", max_length=100)
    p4: list = Field(default_factory=list, max_length=5)
    p5: str = Field(default="", max_length=1000)


class Cambio(BaseModel):
    sesion_id: str = Field(max_length=64)
    item: int
    valor: int = Field(ge=1, le=5)


class RespuestaExterna(BaseModel):
    sesion_id: str
    respuesta: str  # JSON tal como lo devolvería la IA


def _salida(s: dict, nuevos: list, **extra) -> dict:
    return {"estado": motor.estado_publico(s), "nuevos": nuevos, **extra}


def _mensaje_resultado_pendiente(s: dict) -> bool:
    r = s.get("resultado")
    return bool(s.get("estado") == "completo" and r and r.get("mensaje_ia") is None
                and not r.get("mensaje_ia_intentado"))


def _guardar_mensaje_resultado(s: dict, crudo: str) -> None:
    """Valida el mensaje de la IA (sin números, sin términos clínicos, sin áreas fuera del top 3).
    Si no pasa, se queda el texto fijo de parametros/textos-alumno.json."""
    top = [a["area"] for a in s["resultado"]["calculo"]["top3"]]
    msg, motivo = validar_mensaje_resultado(crudo, top, AREAS_TODAS)
    s["resultado"]["mensaje_ia_intentado"] = True
    if msg:
        s["resultado"]["mensaje_ia"] = msg
    else:
        s["resultado"]["mensaje_ia_rechazado"] = motivo
    log.info(json.dumps({"evento": "mensaje_resultado", "codigo": s["codigo"], "ok": bool(msg),
                         "motivo": motivo}, ensure_ascii=False))


async def _cerrar(s: dict, nuevos: list, **extra) -> dict:
    """Guarda y responde. Si el test se acaba de terminar, la IA escribe el mensaje del resultado."""
    if _mensaje_resultado_pendiente(s):
        if IA_MODO == "externo":  # pruebas: el mensaje llega por /api/_externo/responder
            s["esperando_ia"] = "resultado"
            motor.almacen.guardar(s)
            return _salida(s, nuevos, esperando_ia=True, tipo_ia="resultado",
                           contexto=motor.contexto_resultado_ia(s), **extra)
        if gemini_resultado:
            inicio = time.time()
            try:
                crudo = await asyncio.wait_for(gemini_resultado.escribir(motor.contexto_resultado_ia(s)),
                                               timeout=GEMINI_TIMEOUT)
                _guardar_mensaje_resultado(s, crudo)
            except asyncio.TimeoutError:
                s["resultado"]["mensaje_ia_intentado"] = True
                log.warning(json.dumps({"evento": "timeout_ia_resultado", "codigo": s["codigo"],
                                        "segundos": round(time.time() - inicio, 1)}))
            except Exception as e:  # sin IA se muestra igual, con el texto fijo
                s["resultado"]["mensaje_ia_intentado"] = True
                log.error(json.dumps({"evento": "error_ia_resultado", "codigo": s["codigo"],
                                      "detalle": repr(e)[:300]}))
        else:
            s["resultado"]["mensaje_ia_intentado"] = True
        motor.almacen.guardar_resultado(s, motor.resultado(s))
    motor.almacen.guardar(s)
    return _salida(s, nuevos, **extra)


@app.post("/api/sesion")
async def nueva(req: NuevaSesion, request: Request):
    _check_rate("ip:" + _ip(request), SESIONES_IP)
    if not req.nombre.strip():
        raise HTTPException(400, "Escribe tu nombre para empezar.")
    s, nuevos = motor.nueva(req.nombre)
    log.info(json.dumps({"evento": "sesion_nueva", "codigo": s["codigo"]}))
    return _salida(s, nuevos)


@app.post("/api/retomar")
async def retomar(req: Retomar, request: Request):
    _check_rate("ip:" + _ip(request), SESIONES_IP)
    s = motor.almacen.cargar(req.sesion_id) if req.sesion_id else motor.almacen.por_codigo(req.codigo)
    if not s:
        raise HTTPException(404, "No encontré ese código. Revísalo o empieza un test nuevo.")
    request.state.codigo = s["codigo"]
    async with _locks[s["sesion_id"]]:
        historial = [m for m in s["mensajes"]]
        nuevos = motor.retomar(s)
        if req.silencioso:  # sin el saludo: solo lo necesario para seguir (la tarjeta actual)
            nuevos = [m for m in nuevos if m["rol"] == "pregunta"]
    # La tarjeta de la afirmación actual se muestra una sola vez: después del saludo de regreso.
    if (historial and nuevos and historial[-1]["rol"] == "pregunta" and nuevos[-1]["rol"] == "pregunta"
            and historial[-1].get("item") == nuevos[-1].get("item")):
        historial = historial[:-1]
    if IA_MODO == "gemini" and _mensaje_resultado_pendiente(s):
        # alumno que terminó antes de la fase 2: su resultado se calculó al volver; Kai le escribe el mensaje
        async with _locks[s["sesion_id"]]:
            return await _cerrar(s, nuevos, historial=historial)
    return _salida(s, nuevos, historial=historial)


@app.post("/api/mensaje")
async def mensaje(req: Mensaje, request: Request):
    _check_rate("s:" + req.sesion_id, RATE_LIMIT)
    if not req.texto.strip() and req.valor is None:
        raise HTTPException(400, "Mensaje vacío.")
    async with _locks[req.sesion_id]:
        s = motor.almacen.cargar(req.sesion_id)
        if not s:
            raise HTTPException(404, "Sesión no encontrada.")
        request.state.codigo = s["codigo"]
        if s.get("esperando_ia"):
            raise HTTPException(409, "Todavía estoy procesando tu mensaje anterior.")
        _comprobar_pantalla(s, req.item_actual)
        paso = motor.turno(s, req.texto, req.valor)
        if "nuevos" in paso:
            return await _cerrar(s, paso["nuevos"])

        contexto = motor.contexto_ia(s)
        if IA_MODO == "externo":  # pruebas: la interpretación llega por /api/_externo/responder
            s["esperando_ia"] = "turno"
            motor.almacen.guardar(s)
            return _salida(s, [], esperando_ia=True, tipo_ia="turno", contexto=contexto)

        origen = "reglas"
        r = None
        if gemini:
            inicio = time.time()
            try:
                r, meta = await asyncio.wait_for(gemini.interpretar(contexto), timeout=GEMINI_TIMEOUT)
                origen = "ia"
                u = s.setdefault("uso_ia", {"llamadas": 0, "tokens_entrada": 0, "tokens_salida": 0})
                u["llamadas"] += 1
                u["tokens_entrada"] += meta.get("tokens_entrada") or 0
                u["tokens_salida"] += meta.get("tokens_salida") or 0
                log.info(json.dumps({"evento": "ia", "codigo": s["codigo"], "item": s["actual"],
                                     "accion": r["accion"], **meta}, ensure_ascii=False))
            except asyncio.TimeoutError:  # Gemini no contestó a tiempo: seguimos con reglas
                r = None
                log.warning(json.dumps({"evento": "timeout_ia", "codigo": s["codigo"], "item": s["actual"],
                                        "segundos": round(time.time() - inicio, 1)}))
            except Exception as e:  # sin IA no se detiene el test: seguimos con reglas
                r = None
                log.error(json.dumps({"evento": "error_ia", "codigo": s["codigo"], "detalle": repr(e)[:300]}))
        if r is None:
            r = M.interpretar_reglas(req.texto)
        nuevos = motor.aplicar(s, r, origen)
        return await _cerrar(s, nuevos)


def _comprobar_pantalla(s: dict, item_actual: Optional[int]) -> None:
    """Si el alumno tiene en pantalla otra afirmación que la que espera el servidor, no se aplica nada."""
    if item_actual is None:  # páginas viejas que no mandan el dato: se comporta como antes
        return
    if s["estado"] != "en_curso" or s.get("actual") != item_actual:
        raise HTTPException(409, {"codigo": "desincronizado",
                                  "mensaje": "Tu respuesta anterior ya estaba guardada. Seguimos aquí."})


@app.post("/api/anterior")
async def regresar_anterior(req: Accion, request: Request):
    """Botón "Regresar a la anterior" de la tarjeta."""
    _check_rate("s:" + req.sesion_id, RATE_LIMIT)
    async with _locks[req.sesion_id]:
        s = motor.almacen.cargar(req.sesion_id)
        if not s:
            raise HTTPException(404, "Sesión no encontrada.")
        request.state.codigo = s["codigo"]
        _comprobar_pantalla(s, req.item_actual)
        try:
            nuevos = motor.anterior(s)
        except ValueError as e:
            raise HTTPException(409, str(e))
        motor.almacen.guardar(s)
        log.info(json.dumps({"evento": "regresar_anterior", "codigo": s["codigo"], "item": s["actual"]}))
        return _salida(s, nuevos)


@app.post("/api/revision/cambiar")
async def cambiar_en_revision(req: Cambio, request: Request):
    """Cambiar una respuesta en la pantalla de revisión (antes de enviar). Se guarda al instante."""
    _check_rate("s:" + req.sesion_id, RATE_LIMIT)
    async with _locks[req.sesion_id]:
        s = motor.almacen.cargar(req.sesion_id)
        if not s:
            raise HTTPException(404, "Sesión no encontrada.")
        request.state.codigo = s["codigo"]
        if s["estado"] == "completo":
            raise HTTPException(409, {"codigo": "ya_enviado", "mensaje": "Tu test ya se envió; ya no se puede cambiar."})
        try:
            cambio = motor.cambiar(s, req.item, req.valor)
        except ValueError as e:
            raise HTTPException(409, {"codigo": "desincronizado", "mensaje": str(e)})
        if cambio:
            motor.almacen.guardar(s)
            log.info(json.dumps({"evento": "cambio_en_revision", "codigo": s["codigo"], "item": req.item}))
        return {"estado": {"estado": s["estado"], "codigo": s["codigo"], "contestadas": len(s["respuestas"])},
                "item": req.item, "valor": req.valor, "cambio": cambio}


@app.post("/api/enviar")
async def enviar(req: Accion, request: Request):
    """"Enviar y ver mi resultado": se calcula el resultado y el test queda cerrado."""
    _check_rate("s:" + req.sesion_id, RATE_LIMIT)
    async with _locks[req.sesion_id]:
        s = motor.almacen.cargar(req.sesion_id)
        if not s:
            raise HTTPException(404, "Sesión no encontrada.")
        request.state.codigo = s["codigo"]
        try:
            nuevos = motor.enviar(s)  # si ya estaba enviado, no hace nada y regresa el resultado
        except ValueError as e:
            raise HTTPException(409, {"codigo": "desincronizado", "mensaje": str(e)})
        log.info(json.dumps({"evento": "enviar", "codigo": s["codigo"]}))
        return await _cerrar(s, nuevos)


@app.post("/api/evaluacion")
async def evaluacion(req: EvaluacionIn, request: Request):
    """Evaluación del cliente al final del resultado: al enviarla se desbloquea el PDF. Una sola vez."""
    _check_rate("s:" + req.sesion_id, RATE_LIMIT)
    async with _locks[req.sesion_id]:
        s = motor.almacen.cargar(req.sesion_id)
        if not s:
            raise HTTPException(404, "Sesión no encontrada.")
        request.state.codigo = s["codigo"]
        try:
            motor.guardar_evaluacion(s, req.model_dump())
        except ValueError as e:
            if str(e) == "ya_enviada":
                raise HTTPException(409, {"codigo": "ya_enviada", "mensaje": "Tu evaluación ya estaba guardada. ¡Gracias!"})
            raise HTTPException(409 if "terminar" in str(e) else 400, str(e))
        motor.almacen.guardar(s)
        log.info(json.dumps({"evento": "evaluacion", "codigo": s["codigo"]}))  # sin el contenido de las respuestas
        return _salida(s, [])


if IA_MODO == "externo":
    @app.post("/api/_externo/responder")
    async def responder_externo(req: RespuestaExterna):
        async with _locks[req.sesion_id]:
            s = motor.almacen.cargar(req.sesion_id)
            if not s or not s.get("esperando_ia"):
                raise HTTPException(409, "Esa sesión no está esperando a la IA.")
            tipo = s["esperando_ia"]
            s["esperando_ia"] = False
            s.setdefault("uso_ia", {"llamadas": 0, "tokens_entrada": 0, "tokens_salida": 0})["llamadas"] += 1
            if tipo == "resultado":
                _guardar_mensaje_resultado(s, req.respuesta)
                motor.almacen.guardar_resultado(s, motor.resultado(s))
                motor.almacen.guardar(s)
                r = s["resultado"]
                return _salida(s, [], interpretacion={"mensaje_resultado": r.get("mensaje_ia"),
                                                      "rechazado": r.get("mensaje_ia_rechazado")})
            r = validar_json(req.respuesta)
            nuevos = motor.aplicar(s, r, "ia")
            return await _cerrar(s, nuevos, interpretacion=r)


@app.get("/api/admin/resultado/{codigo}")
async def resultado(codigo: str, x_admin_key: str = Header(default="")):
    if not ADMIN_KEY or x_admin_key != ADMIN_KEY:
        raise HTTPException(403, "No autorizado.")
    s = motor.almacen.por_codigo(codigo)
    if not s:
        raise HTTPException(404, "No existe.")
    return motor.resultado(s)


@app.get("/api/admin/exportar.csv")
async def exportar_csv(x_admin_key: str = Header(default=""), incluir_incompletos: bool = False):
    """Una fila por alumno: datos, 60 respuestas, promedios (con las etiquetas del Excel) y top 3."""
    if not ADMIN_KEY or not hmac.compare_digest(x_admin_key, ADMIN_KEY):
        raise HTTPException(403, "No autorizado.")
    filas = await asyncio.to_thread(PANEL_OBJ.resumenes)
    filas = sorted((f for f in filas if f["estado_base"] == "completo" or incluir_incompletos),
                   key=lambda f: f["creada"] or "")
    texto = await asyncio.to_thread(PANEL_OBJ.csv, filas)
    return Response(texto, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=vokai-alumnos.csv"})


# --------------------------------------------------------------------------- #
# Panel de resultados (/panel): equipo de DC y cliente. Misma ADMIN_KEY, cookie firmada de 12 h.
# --------------------------------------------------------------------------- #
PANEL_OBJ = PANEL.Panel(motor, VERSIONES, BASE_DIR / "plantillas" / "instrumento-vocacional-26.xlsx",
                        float(os.getenv("PANEL_ABANDONO_HORAS", "24")))


class Entrar(BaseModel):
    clave: str = Field(max_length=200)


class MarcaPrueba(BaseModel):
    es_prueba: Optional[bool] = None  # None = automático (las que empiezan con "Prueba")


def _panel_ok(request: Request) -> bool:
    if not ADMIN_KEY:
        return False
    h = request.headers.get("x-admin-key", "")
    if h and hmac.compare_digest(h, ADMIN_KEY):
        return True
    return PANEL.token_valido(ADMIN_KEY, request.cookies.get(PANEL.COOKIE, ""))


def _exigir_panel(request: Request) -> None:
    if not ADMIN_KEY:
        raise HTTPException(503, "El panel está apagado: falta configurar ADMIN_KEY.")
    if not _panel_ok(request):
        raise HTTPException(401, "Tu sesión del panel venció. Vuelve a entrar.")


def _filtros(pruebas: int, estado: str, desde: str, hasta: str, version: str) -> dict:
    if estado not in ("", "terminado", "en_curso", "abandonado"):
        raise HTTPException(400, "Estado inválido.")
    return {"ocultar_pruebas": not pruebas, "estado": estado, "desde": desde[:10], "hasta": hasta[:10],
            "version": version[:40]}


@app.get("/panel")
async def panel_pagina():
    return FileResponse(BASE_DIR / "static" / "panel.html", headers={"Cache-Control": "no-store"})


@app.post("/api/panel/entrar")
async def panel_entrar(req: Entrar, request: Request):
    if not ADMIN_KEY:
        raise HTTPException(503, "El panel está apagado: falta configurar ADMIN_KEY.")
    fallos = _hits["login-fallido:" + _ip(request)]  # máx. 10 claves incorrectas cada 10 min por IP
    while fallos and time.time() - fallos[0] > 600:
        fallos.popleft()
    if len(fallos) >= 10:
        raise HTTPException(429, "Demasiados intentos con clave incorrecta. Espera unos minutos.")
    if not hmac.compare_digest(req.clave.strip(), ADMIN_KEY):
        fallos.append(time.time())
        log.warning(json.dumps({"evento": "panel_clave_incorrecta", "ip": _ip(request)}))
        raise HTTPException(401, "Clave incorrecta.")
    resp = JSONResponse({"ok": True})
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "") == "https"
    resp.set_cookie(PANEL.COOKIE, PANEL.emitir_token(ADMIN_KEY), max_age=PANEL.DURACION_COOKIE, httponly=True,
                    samesite="strict", secure=https, path="/")
    log.info(json.dumps({"evento": "panel_entrada", "ip": _ip(request)}))
    return resp


@app.post("/api/panel/salir")
async def panel_salir():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(PANEL.COOKIE, path="/")
    return resp


@app.get("/api/panel/sesion")
async def panel_sesion(request: Request):
    return {"ok": _panel_ok(request), "panel_activo": bool(ADMIN_KEY)}


@app.get("/api/panel/datos")
async def panel_datos(request: Request, pruebas: int = 0, estado: str = "", desde: str = "", hasta: str = "",
                      version: str = "", q: str = ""):
    _exigir_panel(request)
    d = await asyncio.to_thread(PANEL_OBJ.datos, **_filtros(pruebas, estado, desde, hasta, version), q=q[:60])
    d["parametros_activos"] = PARAMETROS.nombre
    return d


@app.get("/api/panel/alumno/{codigo}")
async def panel_alumno(codigo: str, request: Request):
    _exigir_panel(request)
    d = await asyncio.to_thread(PANEL_OBJ.detalle, codigo)
    if not d:
        raise HTTPException(404, "No existe ese código.")
    return d


@app.post("/api/panel/alumno/{codigo}/prueba")
async def panel_marcar_prueba(codigo: str, req: MarcaPrueba, request: Request):
    _exigir_panel(request)
    s = motor.almacen.por_codigo(codigo)
    if not s:
        raise HTTPException(404, "No existe ese código.")
    async with _locks[s["sesion_id"]]:
        PANEL_OBJ.marcar_prueba(codigo, req.es_prueba)
    log.info(json.dumps({"evento": "panel_marca_prueba", "codigo": codigo, "es_prueba": req.es_prueba}))
    return {"ok": True}


@app.get("/api/panel/exportar.csv")
async def panel_csv(request: Request, pruebas: int = 0, estado: str = "", desde: str = "", hasta: str = "",
                    version: str = "", q: str = ""):
    """El CSV de lo que se ve en la tabla (mismos filtros)."""
    _exigir_panel(request)
    d = await asyncio.to_thread(PANEL_OBJ.datos, **_filtros(pruebas, estado, desde, hasta, version), q=q[:60])
    filas = await asyncio.to_thread(PANEL_OBJ.filas_de, [a["codigo"] for a in d["alumnos"]])
    texto = await asyncio.to_thread(PANEL_OBJ.csv, filas)
    return Response(texto, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=vokai-panel.csv"})


@app.get("/api/panel/excel/{codigo}")
async def panel_excel(codigo: str, request: Request):
    _exigir_panel(request)
    datos = await asyncio.to_thread(PANEL_OBJ.excel, codigo)
    if datos is None:
        raise HTTPException(404, "No existe ese código o falta la plantilla de Excel.")
    nombre = f"VOKai-{codigo.upper()}-instrumento-vocacional-26.xlsx"
    return Response(datos, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename={nombre}"})


@app.get("/health")
async def health():
    return {"ok": True, "ia": IA_MODO, "modelo": MODEL if gemini else None, "afirmaciones": len(PREGUNTAS),
            "parametros": PARAMETROS.version, "parametros_version": PARAMETROS.nombre}


@app.exception_handler(Exception)
async def error_interno(request: Request, exc: Exception):
    """Cualquier error inesperado: se registra con su traceback y el código de la sesión, y el navegador
    recibe un mensaje claro. La sesión queda como estaba guardada (solo se escribe al final de cada paso),
    así que el navegador se pone al día con /api/retomar y el alumno sigue."""
    import traceback
    log.error(json.dumps({"evento": "error_interno", "ruta": request.url.path,
                          "codigo": getattr(request.state, "codigo", None),
                          "error": repr(exc)[:300],
                          "traceback": "".join(traceback.format_exception(exc))[-3000:]}, ensure_ascii=False))
    return JSONResponse({"detail": "Tuvimos un problema al guardar tu respuesta. Vuelve a tocarla, por favor."},
                        status_code=500)


@app.get("/api/panel/registro")
async def panel_registro(request: Request):
    """Descarga del registro técnico (/data/logs/vokai.log y sus anteriores), del más viejo al más nuevo."""
    _exigir_panel(request)
    partes = []
    for n in range(4, -1, -1):
        f = LOG_DIR / ("vokai.log" + (f".{n}" if n else ""))
        if f.exists():
            partes.append(f.read_text(encoding="utf-8", errors="replace"))
    return Response("".join(partes) or "(todavía no hay nada registrado)\n", media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=vokai-registro.log"})


@app.get("/")
async def index():
    # sin caché: después de publicar, el alumno debe recibir la página nueva (que entiende la revisión)
    return FileResponse(BASE_DIR / "static" / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
