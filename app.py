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
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import motor as M
from ia import ClienteGemini, validar_json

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
    "¡Terminaste! 🎉 Contestaste las 60 afirmaciones y tus respuestas quedaron guardadas. Gracias por tomarte "
    "el tiempo. El siguiente paso es el análisis de tus resultados. Tu código es **{codigo}**.",
)

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("vocai")

PREGUNTAS = M.cargar_preguntas(BASE_DIR / os.getenv("PREGUNTAS_CSV", "preguntas-vocai.csv"),
                               os.getenv("PREGUNTAS_CSV_URL", ""))
INSTRUMENTO = {
    "nombre": "VOKai · Test de perfil vocacional (60 ítems)",
    "fuente": "Instrumento vocacional-26.xlsx (grupo IH Querétaro, 2026-12-04)",
    "total_items": len(PREGUNTAS),
    "escala": "likert_1_5",
}
motor = M.Motor(PREGUNTAS, M.Almacen(DATA_DIR), INSTRUMENTO, NOMBRE_AGENTE, MENSAJE_FINAL,
                respuesta_directa=os.getenv("RESPUESTA_DIRECTA", "1") == "1")

PROMPT = (BASE_DIR / "prompt.md").read_text(encoding="utf-8").replace("{{NOMBRE_AGENTE}}", NOMBRE_AGENTE)
gemini = ClienteGemini(API_KEY, MODEL, EFFORT, PROMPT) if IA_MODO == "gemini" else None
if IA_MODO == "gemini" and not API_KEY:
    raise RuntimeError("IA_MODO=gemini requiere GEMINI_API_KEY")
log.info(json.dumps({"evento": "inicio", "ia": IA_MODO, "modelo": MODEL if gemini else None,
                     "afirmaciones": len(PREGUNTAS)}))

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


class Mensaje(BaseModel):
    sesion_id: str = Field(max_length=64)
    texto: str = Field(default="", max_length=1000)
    valor: Optional[int] = Field(default=None, ge=1, le=5)


class RespuestaExterna(BaseModel):
    sesion_id: str
    respuesta: str  # JSON tal como lo devolvería la IA


def _salida(s: dict, nuevos: list, **extra) -> dict:
    return {"estado": motor.estado_publico(s), "nuevos": nuevos, **extra}


@app.post("/api/sesion")
async def nueva(req: NuevaSesion, request: Request):
    _check_rate("ip:" + _ip(request), SESIONES_IP)
    s, nuevos = motor.nueva(req.nombre)
    log.info(json.dumps({"evento": "sesion_nueva", "codigo": s["codigo"]}))
    return _salida(s, nuevos)


@app.post("/api/retomar")
async def retomar(req: Retomar, request: Request):
    _check_rate("ip:" + _ip(request), SESIONES_IP)
    s = motor.almacen.cargar(req.sesion_id) if req.sesion_id else motor.almacen.por_codigo(req.codigo)
    if not s:
        raise HTTPException(404, "No encontré ese código. Revísalo o empieza un test nuevo.")
    async with _locks[s["sesion_id"]]:
        historial = [m for m in s["mensajes"]]
        nuevos = motor.retomar(s)
    # La tarjeta de la afirmación actual se muestra una sola vez: después del saludo de regreso.
    if (historial and nuevos and historial[-1]["rol"] == "pregunta" and nuevos[-1]["rol"] == "pregunta"
            and historial[-1].get("item") == nuevos[-1].get("item")):
        historial = historial[:-1]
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
        if s.get("esperando_ia"):
            raise HTTPException(409, "Todavía estoy procesando tu mensaje anterior.")
        paso = motor.turno(s, req.texto, req.valor)
        if "nuevos" in paso:
            motor.almacen.guardar(s)
            return _salida(s, paso["nuevos"])

        contexto = motor.contexto_ia(s)
        if IA_MODO == "externo":  # pruebas: la interpretación llega por /api/_externo/responder
            s["esperando_ia"] = True
            motor.almacen.guardar(s)
            return _salida(s, [], esperando_ia=True, contexto=contexto)

        origen = "reglas"
        r = None
        if gemini:
            try:
                r, meta = await gemini.interpretar(contexto)
                origen = "ia"
                u = s.setdefault("uso_ia", {"llamadas": 0, "tokens_entrada": 0, "tokens_salida": 0})
                u["llamadas"] += 1
                u["tokens_entrada"] += meta.get("tokens_entrada") or 0
                u["tokens_salida"] += meta.get("tokens_salida") or 0
                log.info(json.dumps({"evento": "ia", "codigo": s["codigo"], "item": s["actual"],
                                     "accion": r["accion"], **meta}, ensure_ascii=False))
            except Exception as e:  # sin IA no se detiene el test: seguimos con reglas
                log.error(json.dumps({"evento": "error_ia", "detalle": repr(e)[:300]}))
        if r is None:
            r = M.interpretar_reglas(req.texto)
        nuevos = motor.aplicar(s, r, origen)
        motor.almacen.guardar(s)
        return _salida(s, nuevos)


if IA_MODO == "externo":
    @app.post("/api/_externo/responder")
    async def responder_externo(req: RespuestaExterna):
        async with _locks[req.sesion_id]:
            s = motor.almacen.cargar(req.sesion_id)
            if not s or not s.get("esperando_ia"):
                raise HTTPException(409, "Esa sesión no está esperando a la IA.")
            s["esperando_ia"] = False
            r = validar_json(req.respuesta)
            s.setdefault("uso_ia", {"llamadas": 0, "tokens_entrada": 0, "tokens_salida": 0})["llamadas"] += 1
            nuevos = motor.aplicar(s, r, "ia")
            motor.almacen.guardar(s)
            return _salida(s, nuevos, interpretacion=r)


@app.get("/api/admin/resultado/{codigo}")
async def resultado(codigo: str, x_admin_key: str = Header(default="")):
    if not ADMIN_KEY or x_admin_key != ADMIN_KEY:
        raise HTTPException(403, "No autorizado.")
    s = motor.almacen.por_codigo(codigo)
    if not s:
        raise HTTPException(404, "No existe.")
    return motor.resultado(s)


@app.get("/health")
async def health():
    return {"ok": True, "ia": IA_MODO, "modelo": MODEL if gemini else None, "afirmaciones": len(PREGUNTAS)}


@app.get("/")
async def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
