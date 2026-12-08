"""Conexión con la IA. Igual que el asistente de Manu: API de Gemini con google-genai.

Diferencia: aquí la IA no responde texto libre en streaming, sino un JSON corto
({accion, valor, item, mensaje}) que el motor valida antes de guardar nada.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Literal, Optional

from pydantic import BaseModel, Field

log = logging.getLogger("vocai")


class RespuestaIA(BaseModel):
    accion: Literal["registrar", "confirmar", "aclarar", "redirigir", "pausar", "corregir", "apoyo"]
    valor: Optional[int] = Field(default=None, description="1 a 5; solo con registrar o confirmar")
    item: Optional[int] = Field(default=None, description="id de la afirmación a corregir; solo con corregir")
    mensaje: str = Field(description="Lo que se le muestra al alumno. Breve. Sin repetir la afirmación siguiente.")


def validar_json(texto: str) -> dict:
    """Valida la salida de la IA. Si no cumple, devuelve una acción segura (no registra nada)."""
    try:
        datos = json.loads(texto)
        r = RespuestaIA.model_validate(datos).model_dump()
        if r["accion"] in ("registrar", "confirmar") and r["valor"] not in (1, 2, 3, 4, 5):
            return {"accion": "aclarar", "valor": None, "item": None, "mensaje": ""}
        return r
    except Exception as e:  # JSON roto o campos inválidos
        log.warning(json.dumps({"evento": "json_ia_invalido", "detalle": repr(e)[:200]}))
        return {"accion": "aclarar", "valor": None, "item": None, "mensaje": ""}


class ClienteGemini:
    def __init__(self, api_key: str, modelo: str, esfuerzo: str, prompt_sistema: str):
        from google import genai
        from google.genai import types

        self.types = types
        self.client = genai.Client(api_key=api_key)
        self.modelo = modelo
        # Prompt fijo (sin fechas ni ids) para que Gemini lo guarde en caché, como en Luna.
        self.config = types.GenerateContentConfig(
            system_instruction=prompt_sistema,
            max_output_tokens=2000,
            temperature=0.4,
            response_mime_type="application/json",
            response_schema=RespuestaIA,
            thinking_config=types.ThinkingConfig(thinking_level=esfuerzo),
        )

    async def interpretar(self, contexto: str) -> tuple[dict, dict]:
        t = self.types
        inicio = time.time()
        resp = await self.client.aio.models.generate_content(
            model=self.modelo,
            contents=[t.Content(role="user", parts=[t.Part(text=contexto)])],
            config=self.config,
        )
        uso = resp.usage_metadata
        meta = {
            "segundos": round(time.time() - inicio, 1),
            "tokens_entrada": getattr(uso, "prompt_token_count", None),
            "tokens_cache": getattr(uso, "cached_content_token_count", None),
            "tokens_razonamiento": getattr(uso, "thoughts_token_count", None),
            "tokens_salida": getattr(uso, "candidates_token_count", None),
        }
        return validar_json(resp.text or ""), meta


# --------------------------------------------------------------------------- #
# Fase 2: mensaje corto de Kai sobre el resultado (las cifras NO salen de aquí)
# --------------------------------------------------------------------------- #
class MensajeResultadoIA(BaseModel):
    mensaje: str = Field(description="2 a 4 oraciones cálidas, sin números ni carreras inventadas")


PROHIBIDAS = ["wais", "16pf", "coeficiente", "iq", "diagnost", "trastorno", "requiere desarrollo",
              "inteligencia superior", "deficien", "patolog"]


def _norm(t: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFD", (t or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def _fragmentos(area: str) -> list[str]:
    import re as _re
    partes = _re.split(r",| y | e ", _norm(area))
    return [p.strip() for p in partes if len(p.strip()) >= 5]


def validar_mensaje_resultado(texto: str, areas_top: list[str], areas_todas: list[str]) -> tuple[str | None, str]:
    """Devuelve (mensaje, '') si pasa los candados; (None, motivo) si no. Candados:
    sin dígitos (no puede poner cifras), largo razonable, sin etiquetas clínicas, y sin nombrar áreas que no
    estén en su top 3."""
    try:
        m = MensajeResultadoIA.model_validate(json.loads(texto)).mensaje.strip()
    except Exception as e:
        return None, f"json: {repr(e)[:80]}"
    if not 40 <= len(m) <= 600:
        return None, f"largo {len(m)}"
    if any(c.isdigit() for c in m):
        return None, "trae números"
    n = _norm(m)
    for p in PROHIBIDAS:
        if p in n:
            return None, f"palabra prohibida: {p}"
    import re as _re
    if _re.search(r"\bci\b", n):  # "CI" como palabra suelta (coeficiente intelectual)
        return None, "palabra prohibida: ci"
    permitidos = {f for a in areas_top for f in _fragmentos(a)}
    for a in areas_todas:
        for f in _fragmentos(a):
            if f not in permitidos and f in n:
                return None, f"menciona un área fuera de su top 3: {f}"
    return m, ""


class ClienteGeminiResultado:
    def __init__(self, cliente: "ClienteGemini", prompt_resultado: str):
        t = cliente.types
        self.c = cliente
        self.config = t.GenerateContentConfig(
            system_instruction=prompt_resultado,
            max_output_tokens=1500,
            temperature=0.6,
            response_mime_type="application/json",
            response_schema=MensajeResultadoIA,
            thinking_config=t.ThinkingConfig(thinking_level="low"),
        )

    async def escribir(self, contexto: str) -> str:
        t = self.c.types
        resp = await self.c.client.aio.models.generate_content(
            model=self.c.modelo, contents=[t.Content(role="user", parts=[t.Part(text=contexto)])],
            config=self.config)
        return resp.text or ""
