"""Motor del test VOKai: orden de las afirmaciones, validación, retomar y guardado.

La IA NO decide el orden ni guarda nada: solo interpreta lo que escribe el alumno y
redacta el mensaje. Todo lo que queda registrado pasa por este archivo, que valida
que cada respuesta sea un entero del 1 al 5 y que se conteste cada afirmación.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import secrets
import time
import unicodedata
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import resultados as RES

MX = timezone(timedelta(hours=-6))  # hora de México (sin horario de verano)

# Etiquetas para el adolescente: hoja "Control Piloteo" del Excel original (B6:B10).
ESCALA = {
    1: "Totalmente en desacuerdo (Nada que ver conmigo)",
    2: "En desacuerdo (Casi no va conmigo)",
    3: "Ni de acuerdo ni en desacuerdo (A veces / Neutral)",
    4: "De acuerdo (Sí va conmigo)",
    5: "Totalmente de acuerdo (Totalmente yo)",
}
ESCALA_CORTA = {1: "Nada que ver conmigo", 2: "Casi no va conmigo", 3: "A veces / Neutral",
                4: "Sí va conmigo", 5: "Totalmente yo"}

# Cambios de sección (nombres amigables; los nombres técnicos no se le muestran al alumno).
SECCIONES = {
    1: "Primera parte: **cómo piensas y aprendes** (20 afirmaciones).",
    21: "¡Llevas un tercio! 🙌 Segunda parte: **cómo eres y cómo reaccionas** (20 afirmaciones).",
    41: "¡Ya vas en la última parte! 🚀 Ahora: **qué te gusta y qué te interesa** (20 afirmaciones).",
}



def ahora() -> str:
    return datetime.now(MX).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Afirmaciones (la "base", como la base de conocimiento de Luna)
# --------------------------------------------------------------------------- #
def cargar_preguntas(ruta_csv: Path, url_csv: str = "") -> list[dict]:
    """Lee las afirmaciones del CSV local o de un Google Sheet publicado como CSV."""
    if url_csv:
        with urllib.request.urlopen(url_csv, timeout=20) as r:
            texto = r.read().decode("utf-8-sig")
    else:
        texto = ruta_csv.read_text(encoding="utf-8-sig")
    filas = list(csv.DictReader(io.StringIO(texto)))
    preguntas = []
    for f in filas:
        if not (f.get("id") or "").strip():
            continue
        p = {
            "id": int(f["id"]),
            "orden": int(f.get("orden") or f["id"]),
            "bloque": f.get("bloque", "").strip(),
            "sub_clave": f.get("sub_clave", "").strip(),
            "texto": f["texto_exacto"].strip(),
            "tipo": (f.get("tipo_respuesta") or "likert_1_5").strip(),
            "explicacion": (f.get("explicacion_apoyo") or "").strip(),
        }
        if p["tipo"] != "likert_1_5":
            raise ValueError(f"Afirmación {p['id']}: tipo de respuesta no soportado ({p['tipo']})")
        preguntas.append(p)
    preguntas.sort(key=lambda p: p["orden"])
    ids = [p["id"] for p in preguntas]
    if len(ids) != len(set(ids)):
        raise ValueError("Hay ids de afirmación repetidos en la base")
    if not preguntas:
        raise ValueError("La base de afirmaciones está vacía")
    return preguntas


# --------------------------------------------------------------------------- #
# Almacén: un JSON por sesión (local). En producción: Postgres (ver sql/).
# --------------------------------------------------------------------------- #
ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sin 0/O ni 1/I


class Almacen:
    def __init__(self, carpeta: Path):
        self.dir_s = carpeta / "sesiones"
        self.dir_c = carpeta / "codigos"
        self.dir_r = carpeta / "resultados"
        for d in (self.dir_s, self.dir_c, self.dir_r):
            d.mkdir(parents=True, exist_ok=True)

    def _escribir(self, ruta: Path, datos) -> None:
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, ruta)

    def nuevo_codigo(self) -> str:
        while True:
            c = "VK-" + "".join(secrets.choice(ALFABETO) for _ in range(6))
            if not (self.dir_c / c).exists():
                return c

    def guardar(self, s: dict) -> None:
        s["actualizada"] = ahora()
        self._escribir(self.dir_s / f"{s['sesion_id']}.json", s)
        cod = self.dir_c / s["codigo"]
        if not cod.exists():
            cod.write_text(s["sesion_id"], encoding="utf-8")

    def cargar(self, sesion_id: str) -> Optional[dict]:
        if not re.fullmatch(r"[0-9a-f]{32}", sesion_id or ""):
            return None
        ruta = self.dir_s / f"{sesion_id}.json"
        return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else None

    def por_codigo(self, codigo: str) -> Optional[dict]:
        # Acepta "VK-ABC123", "VKABC123", "vk abc123" o solo "ABC123" (sin guion, espacios ni minúsculas).
        codigo = re.sub(r"[^A-Z0-9]", "", (codigo or "").upper())
        if len(codigo) == 8 and codigo.startswith("VK"):
            codigo = codigo[2:]
        codigo = "VK-" + codigo
        if not re.fullmatch(r"VK-[A-Z0-9]{6}", codigo):
            return None
        ruta = self.dir_c / codigo
        return self.cargar(ruta.read_text(encoding="utf-8").strip()) if ruta.exists() else None

    def todas(self):
        """Todas las sesiones guardadas (para el reporte del admin)."""
        for ruta in sorted(self.dir_s.glob("*.json")):
            try:
                yield json.loads(ruta.read_text(encoding="utf-8"))
            except Exception:
                continue

    def guardar_resultado(self, s: dict, resultado: dict) -> Path:
        ruta = self.dir_r / f"{s['codigo']}.json"
        self._escribir(ruta, resultado)
        return ruta


# --------------------------------------------------------------------------- #
# Reglas sin IA: respuestas claras (atajo) y modo de respaldo si la IA falla
# --------------------------------------------------------------------------- #
def normalizar(t: str) -> str:
    t = unicodedata.normalize("NFD", (t or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^a-z0-9%/?ñ ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _tiene(t: str, frases) -> bool:
    return any(re.search(r"(^| )" + re.escape(f) + r"($| )", t) for f in frases)


PALABRAS_RELLENO = {"un", "el", "la", "creo", "que", "como", "pues", "mmm", "mm", "eh", "le", "pongo", "seria",
                    "es", "yo", "digo", "mi", "respuesta", "numero", "opcion", "ponle", "dale", "va", "ok", "sale",
                    "si", "ah", "ahh", "aja", "ps", "entonces", "mejor", "ya"}
AFIRMATIVOS = {"si", "sip", "sii", "siii", "simon", "aja", "exacto", "eso", "correcto", "asi es", "ok", "va",
               "sale", "dale", "claro", "si asi", "si eso", "yes", "afirmativo", "esa", "ese", "ajam"}
NEGATIVOS_CONF = {"no", "nel", "nop", "nope", "no asi no", "no es asi"}

FRASES = [  # el orden importa: lo más específico primero ("casi nunca" antes que "nunca", etc.)
    (3, ["ni de acuerdo ni en desacuerdo", "ni de acuerdo ni desacuerdo"]),
    (2, ["casi nunca", "casi no va conmigo", "casi no"]),
    (4, ["casi siempre"]),
    (1, ["totalmente en desacuerdo", "nada que ver conmigo", "nada que ver", "para nada", "en lo absoluto",
         "nunca", "jamas", "cero"]),
    (3, ["ni de acuerdo ni en desacuerdo", "ni de acuerdo ni desacuerdo", "a veces", "aveces", "neutral",
         "mas o menos", "masomenos", "maso", "regular", "ni si ni no", "50/50", "depende", "algunas veces"]),
    (2, ["en desacuerdo", "casi no va conmigo", "casi no", "casi nunca", "no mucho", "no tanto", "pocas veces",
         "no muy"]),
    (5, ["totalmente de acuerdo", "totalmente yo", "totalmente", "completamente", "siempre", "definitivamente",
         "al cien", "100%", "muchisimo", "soy yo", "me describe perfecto"]),
    (4, ["de acuerdo", "si va conmigo", "casi siempre", "bastante", "seguido", "la mayoria de las veces",
         "frecuentemente", "si mucho"]),
]
DUDA = ["no se", "nose", "ni idea", "no entiendo", "no entendi", "no le entiendo", "que significa", "que quiere decir", "a que se refiere",
        "como que", "explica", "explicame", "no se que", "que es eso", "no capto", "ejemplo", "a que te refieres"]
PAUSA = ["luego sigo", "despues sigo", "me tengo que ir", "pausa", "pausar", "mas tarde", "al rato sigo",
         "luego le sigo", "ya me voy", "otro dia", "manana sigo"]
ANTERIOR = ["anterior", "me equivoque", "la de antes", "cambiar la ultima", "corregir", "regresar"]
RIESGO = ["suicid", "matarme", "me quiero morir", "quiero morir", "no quiero vivir", "cortarme", "me corto",
          "hacerme dano", "me pegan", "abusan de mi", "abuso de mi", "me violaron", "me acosan"]


NUMEROS_PALABRA = {"uno": "1", "dos": "2", "tres": "3", "cuatro": "4", "cinco": "5"}


def _digitos(t: str) -> str:
    return " ".join(NUMEROS_PALABRA.get(w, w) for w in t.split())


def numero_suelto(texto: str) -> Optional[int]:
    """'4', 'un 4', 'creo que 4', 'cinco' -> 4/5. Si hay otras palabras con contenido, None."""
    t = _digitos(normalizar(texto))
    nums = re.findall(r"(?<![0-9])([1-5])(?![0-9])", t)
    if len(set(nums)) != 1:
        return None
    resto = [w for w in re.sub(r"[1-5]", " ", t).split() if w not in PALABRAS_RELLENO]
    return int(nums[0]) if not resto else None


def interpretar_reglas(texto: str) -> dict:
    """Interpretación sin IA. Devuelve el mismo formato que la IA."""
    t = normalizar(texto)
    if any(r in t for r in RIESGO):
        return {"accion": "apoyo", "valor": None, "item": None, "mensaje": ""}
    n = numero_suelto(texto)
    if n:
        return {"accion": "registrar", "valor": n, "item": None, "mensaje": ""}
    nums = set(re.findall(r"(?<![0-9])([1-5])(?![0-9])", t))  # solo dígitos: "tres dimensiones" no es un 3
    if len(nums) > 1:
        return {"accion": "aclarar", "valor": None, "item": None,
                "mensaje": "Me diste más de un número 🙂 ¿Con cuál te quedas? Elige solo uno."}
    if len(nums) == 1 and len(t) <= 80 and not _tiene(t, ANTERIOR):
        return {"accion": "registrar", "valor": int(nums.pop()), "item": None, "mensaje": ""}
    if _tiene(t, PAUSA):
        return {"accion": "pausar", "valor": None, "item": None, "mensaje": ""}
    if _tiene(t, ANTERIOR):
        return {"accion": "corregir", "valor": None, "item": None, "mensaje": ""}
    if _tiene(t, DUDA) or t.endswith("?") or t == "?":
        return {"accion": "aclarar", "valor": None, "item": None, "mensaje": ""}
    for valor, frases in FRASES:
        if _tiene(t, frases):
            return {"accion": "confirmar", "valor": valor, "item": None, "mensaje": ""}
    if t in {"si", "sip", "simon", "claro", "obvio", "aja"}:
        return {"accion": "aclarar", "valor": None, "item": None,
                "mensaje": "¿Qué tanto? ¿**4 · Sí va conmigo** o **5 · Totalmente yo**?"}
    if t in {"no", "nel", "nop"}:
        return {"accion": "aclarar", "valor": None, "item": None,
                "mensaje": "¿Qué tanto? ¿**1 · Nada que ver conmigo** o **2 · Casi no va conmigo**?"}
    return {"accion": "no_entendi", "valor": None, "item": None, "mensaje": ""}


# --------------------------------------------------------------------------- #
# Sesión
# --------------------------------------------------------------------------- #
class Motor:
    def __init__(self, preguntas: list[dict], almacen: Almacen, instrumento: dict, nombre_agente: str,
                 mensaje_final: str, respuesta_directa: bool = True, parametros: "RES.Parametros | None" = None,
                 evaluacion: Optional[dict] = None):
        self.preguntas = preguntas
        self.por_id = {p["id"]: p for p in preguntas}
        self.almacen = almacen
        self.instrumento = instrumento
        self.nombre_agente = nombre_agente
        self.mensaje_final = mensaje_final
        self.respuesta_directa = respuesta_directa
        self.parametros = parametros
        self.evaluacion = evaluacion  # parametros/evaluacion.json (preguntas del Form del cliente)

    # ---- utilidades ----
    @property
    def total(self) -> int:
        return len(self.preguntas)

    def siguiente_pendiente(self, s: dict) -> Optional[int]:
        for p in self.preguntas:
            if str(p["id"]) not in s["respuestas"]:
                return p["id"]
        return None

    def numero(self, item_id: int) -> int:
        return next(i for i, p in enumerate(self.preguntas, 1) if p["id"] == item_id)

    def _msg(self, s: dict, rol: str, texto: str, **extra) -> dict:
        m = {"rol": rol, "texto": texto, "t": ahora(), **extra}
        s["mensajes"].append(m)
        return m

    def tarjeta(self, s: dict, item_id: int) -> dict:
        p = self.por_id[item_id]
        return self._msg(s, "pregunta", p["texto"], item=item_id, numero=self.numero(item_id), total=self.total)

    def estado_publico(self, s: dict) -> dict:
        actual = s.get("actual")
        return {
            "sesion_id": s["sesion_id"],
            "codigo": s["codigo"],
            "estado": s["estado"],
            "contestadas": len(s["respuestas"]),
            "respondidas": sorted(int(x) for x in s["respuestas"]),
            "total": self.total,
            "actual": ({"item": actual, "numero": self.numero(actual), "texto": self.por_id[actual]["texto"]}
                       if actual else None),
            "escala": [{"valor": v, "etiqueta": ESCALA_CORTA[v]} for v in range(1, 6)],
            "corrigiendo": s.get("corrigiendo"),
            "puede_regresar": bool(s["estado"] == "en_curso" and actual and self.numero(actual) > 1),
            "revision": self.lista_revision(s) if s["estado"] == "revision" else None,
            "resultado": self.vista_resultado(s),
        }

    # ---- revisión antes de enviar (9-dic) ----
    def lista_revision(self, s: dict) -> list:
        """Las 60 con su respuesta actual, para la pantalla de revisión."""
        return [{"item": p["id"], "numero": n, "texto": p["texto"],
                 "bloque": 1 if n <= 20 else (2 if n <= 40 else 3),
                 "valor": (s["respuestas"].get(str(p["id"])) or {}).get("valor")}
                for n, p in enumerate(self.preguntas, 1)]

    def anterior(self, s: dict) -> list:
        """Botón "Regresar a la anterior": muestra otra vez la afirmación previa a la que está en pantalla.
        Igual que la corrección por chat (acción corregir): al contestarla, sigue en la primera pendiente."""
        if s["estado"] != "en_curso" or not s.get("actual"):
            raise ValueError("solo se puede regresar mientras se contesta el test")
        num = self.numero(s["actual"])
        if num <= 1:
            raise ValueError("no hay afirmación anterior")
        objetivo = self.preguntas[num - 2]["id"]
        if str(objetivo) not in s["respuestas"]:
            raise ValueError("la anterior todavía no tiene respuesta")
        self._msg(s, "alumno", "↩ Regresar a la anterior", item=None, boton=True, accion="anterior")
        s["corrigiendo"] = objetivo
        s["actual"] = objetivo
        s["pendiente"] = None
        nuevos = [self._msg(s, "agente", "Va, aquí está otra vez. Elige el número que va contigo y seguimos donde ibas.")]
        nuevos.append(self.tarjeta(s, objetivo))
        return nuevos

    def cambiar(self, s: dict, item: int, valor: int) -> bool:
        """Cambia una respuesta desde la pantalla de revisión. Cuenta como corrección. Devuelve si cambió."""
        if s["estado"] != "revision":
            raise ValueError("solo se puede cambiar en la revisión, antes de enviar")
        if item not in self.por_id or valor not in ESCALA:
            raise ValueError("afirmación o valor inválido")
        previo = s["respuestas"].get(str(item))
        if previo and previo["valor"] == valor:
            return False
        s["actual"] = item
        self._registrar(s, valor, "revision", f"{valor} · {ESCALA_CORTA[valor]}")
        s["actual"] = None
        return True

    def enviar(self, s: dict) -> list:
        """"Enviar y ver mi resultado": aquí (y ya no al contestar la 60) se calcula el resultado y el test
        queda completo. Después ya no se puede cambiar nada."""
        if s["estado"] == "completo":
            return []
        if s["estado"] != "revision" or self.siguiente_pendiente(s) is not None:
            raise ValueError("todavía faltan afirmaciones por contestar")
        s["estado"] = "completo"
        s["actual"] = None
        s["pendiente"] = None
        s["corrigiendo"] = None
        s["completada"] = ahora()
        self.asegurar_resultado(s)
        self.almacen.guardar_resultado(s, self.resultado(s))
        return [self._msg(s, "agente", self.mensaje_final.replace("{codigo}", s["codigo"]))]

    # ---- evaluación del cliente, antes de descargar el PDF (10-dic) ----
    def preguntas_evaluacion(self, s: dict) -> Optional[dict]:
        """Las preguntas para ESTE alumno: en la 4, una fila por cada área de su Top 3, con su nombre."""
        if not self.evaluacion or not s.get("resultado"):
            return None
        top = s["resultado"]["calculo"]["top3"]
        preguntas = []
        for q in self.evaluacion["preguntas"]:
            q = {k: v for k, v in q.items() if k != "nota"}
            if q["tipo"] == "areas_si_no":
                q["filas"] = [{"lugar": t["lugar"], "clave": t["clave"], "area": t["area"]} for t in top]
            preguntas.append(q)
        return {"version": self.evaluacion["version"], "titulo": self.evaluacion["titulo"],
                "intro": self.evaluacion["intro"], "preguntas": preguntas}

    def guardar_evaluacion(self, s: dict, datos: dict) -> dict:
        """Valida y guarda la evaluación (una sola vez, con el test completo). Lanza ValueError si algo no cuadra."""
        if s.get("estado") != "completo":
            raise ValueError("primero hay que terminar el test")
        if s.get("evaluacion"):
            raise ValueError("ya_enviada")
        defin = self.preguntas_evaluacion(s)
        if not defin:
            raise ValueError("no hay evaluación configurada")
        ev = {"version": defin["version"], "enviada_en": ahora()}
        for q in defin["preguntas"]:
            v = datos.get(q["id"])
            if q["tipo"] == "opcion":
                if v not in q["opciones"]:
                    raise ValueError(f"falta o no es válida la respuesta de la pregunta {q['id'][1:]}")
                ev[q["id"]] = v
            elif q["tipo"] == "areas_si_no":
                if not isinstance(v, list) or len(v) != len(q["filas"]) or any(x not in q["opciones"] for x in v):
                    raise ValueError(f"contesta Sí o No en cada área de la pregunta {q['id'][1:]}")
                ev[q["id"]] = [{**f, "respuesta": x} for f, x in zip(q["filas"], v)]
            else:
                texto = (v or "").strip()
                if len(texto) > q.get("max", 1000):
                    raise ValueError(f"la respuesta de la pregunta {q['id'][1:]} es demasiado larga")
                ev[q["id"]] = texto
        s["evaluacion"] = ev
        self.almacen.guardar_resultado(s, self.resultado(s))
        return ev

    def valores(self, s: dict) -> dict:
        return {int(k): r["valor"] for k, r in s["respuestas"].items()}

    def asegurar_resultado(self, s: dict) -> Optional[dict]:
        """Calcula y guarda el resultado si el test está completo y todavía no lo tiene
        (también sirve para alumnos que terminaron antes de la fase 2)."""
        if s.get("estado") != "completo" or not self.parametros:
            return None
        if not s.get("resultado"):
            calc = RES.calcular(self.valores(s), self.parametros)
            s["resultado"] = {"calculado_en": ahora(), "version_parametros": calc["version_parametros"],
                              "calculo": calc, "mensaje_ia": None}
        return s["resultado"]

    def vista_resultado(self, s: dict) -> Optional[dict]:
        r = self.asegurar_resultado(s)
        if not r:
            return None
        v = RES.vista_alumno(r["calculo"], self.valores(s), self.parametros, s["alumno"].get("nombre"))
        if r.get("mensaje_ia"):
            v["mensaje"] = r["mensaje_ia"]
        v["evaluacion_enviada"] = bool(s.get("evaluacion"))
        v["evaluacion"] = None if s.get("evaluacion") else self.preguntas_evaluacion(s)
        return v

    def contexto_resultado_ia(self, s: dict) -> str:
        """Lo que recibe la IA para escribir el mensaje del resultado: solo nombres, sin cifras."""
        v = self.vista_resultado(s)
        datos = {
            "nombre_alumno": s["alumno"].get("nombre"),
            # de mayor a menor (el mismo orden de "Los 3 más fuertes" en pantalla)
            "intereses_mas_altos_en_orden": [
                next(f"{r['nombre']} ({r['lema']})" for r in v["riasec"] if r["clave"] == k)
                for k in s["resultado"]["calculo"]["riasec_orden"][:3]],
            "areas_top3_en_orden": [a["area"] for a in v["top3"]],
            "fortalezas_que_dijo": v["fortalezas"],
        }
        return "<resultado>\n" + json.dumps(datos, ensure_ascii=False, indent=1) + "\n</resultado>"

    # ---- inicio / retomar ----
    def nueva(self, nombre: str = "") -> tuple[dict, list]:
        nombre = re.sub(r"\s+", " ", (nombre or "").strip())[:40]
        s = {
            "sesion_id": uuid.uuid4().hex, "codigo": self.almacen.nuevo_codigo(),
            "instrumento": self.instrumento, "creada": ahora(), "actualizada": None, "completada": None,
            "estado": "en_curso", "alumno": {"nombre": nombre or None}, "actual": None, "pendiente": None,
            "corrigiendo": None, "aclaraciones": {}, "correcciones": {}, "respuestas": {}, "alertas": [],
            "mensajes": [], "uso_ia": {"llamadas": 0, "tokens_entrada": 0, "tokens_salida": 0},
        }
        hola = f"¡Hola, {nombre}! 👋" if nombre else "¡Hola! 👋"
        nuevos = [
            self._msg(s, "agente",
                      f"{hola} Soy {self.nombre_agente} y te voy a acompañar en tu test vocacional.\n\n"
                      f"Son **{self.total} afirmaciones** cortas. En cada una dime qué tanto va contigo, del **1** "
                      "(nada que ver conmigo) al **5** (totalmente yo). Puedes tocar un botón o escribirme con tus "
                      "palabras.\n\n"
                      "No hay respuestas buenas ni malas: contesta pensando en cómo eres hoy, no en cómo te "
                      "gustaría ser. Si una afirmación no se entiende, pregúntame y te la explico.\n\n"
                      f"Si necesitas parar, tu código para retomar es **{s['codigo']}** (guárdalo)."),
        ]
        s["actual"] = self.siguiente_pendiente(s)
        nuevos.append(self._msg(s, "sistema", SECCIONES.get(1, "")))
        nuevos.append(self.tarjeta(s, s["actual"]))
        self.almacen.guardar(s)
        return s, nuevos

    def retomar(self, s: dict) -> list:
        """Mensajes de bienvenida al regresar. No se guardan en el historial (si no, se
        repetirían cada vez que el alumno recarga la página)."""
        if s["estado"] == "completo":
            nombre = s["alumno"].get("nombre")
            self.asegurar_resultado(s)  # alumnos que terminaron antes de la fase 2: se calcula al volver
            self.almacen.guardar(s)
            return [{"rol": "agente", "t": ahora(),
                     "texto": f"¡Hola de nuevo{', ' + nombre if nombre else ''}! 👋 Tu test ya está terminado. "
                              "Aquí abajo está tu resultado 👇"}]
        nombre = s["alumno"].get("nombre")
        if s["estado"] == "revision":
            self.almacen.guardar(s)
            return [{"rol": "agente", "t": ahora(),
                     "texto": f"¡Qué bueno que regresaste{', ' + nombre if nombre else ''}! 🙌 Ya contestaste las "
                              f"{self.total}. Revisa tus respuestas abajo y, cuando estés listo, toca "
                              "**Enviar y ver mi resultado**."}]
        s["actual"] = s.get("corrigiendo") or self.siguiente_pendiente(s)
        s["pendiente"] = None
        n = len(s["respuestas"])
        nuevos = [{"rol": "agente", "t": ahora(),
                   "texto": f"¡Qué bueno que regresaste{', ' + nombre if nombre else ''}! 🙌 Llevas **{n} de "
                            f"{self.total}**. Seguimos donde te quedaste."}]
        p = self.por_id[s["actual"]]
        nuevos.append({"rol": "pregunta", "texto": p["texto"], "item": p["id"], "numero": self.numero(p["id"]),
                       "total": self.total, "t": ahora()})
        self.almacen.guardar(s)
        return nuevos

    # ---- registrar ----
    def _registrar(self, s: dict, valor: int, como: str, texto_literal: str) -> None:
        item = s["actual"]
        k = str(item)
        p = self.por_id[item]
        previo = s["respuestas"].get(k)
        intercambio = [m["texto"] for m in s["mensajes"]
                       if m["rol"] == "alumno" and m.get("item") == item][-6:]
        s["respuestas"][k] = {
            "valor": valor,
            "etiqueta": ESCALA[valor],
            "texto_literal": texto_literal,
            "intercambio": intercambio,
            "como_se_obtuvo": como,
            "aclaraciones": s["aclaraciones"].get(k, 0),
            "correcciones": s["correcciones"].get(k, 0) + (1 if previo else 0),
            "valor_anterior": previo["valor"] if previo else None,
            "sub_clave": p["sub_clave"],
            "bloque": p["bloque"],
            "respondido_en": ahora(),
        }
        if previo:
            s["correcciones"][k] = s["correcciones"].get(k, 0) + 1
        s["pendiente"] = None
        s["corrigiendo"] = None

    def _avanzar(self, s: dict, acuse: str) -> list:
        nuevos = []
        sig = self.siguiente_pendiente(s)
        n = len(s["respuestas"])
        if acuse:
            nuevos.append(self._msg(s, "agente", acuse))
        if sig is None:
            # 9-dic: ya no se calcula aquí. Primero la pantalla de revisión; el resultado se calcula en enviar().
            s["estado"] = "revision"
            s["actual"] = None
            s["pendiente"] = None
            s["corrigiendo"] = None
            nuevos.append(self._msg(s, "agente",
                                    f"¡Llegaste al final! 🎉 Antes de ver tu resultado, revisa tus {self.total} "
                                    "respuestas: si quieres cambiar alguna, toca otro número en la lista. Cuando "
                                    "estés listo, toca **Enviar y ver mi resultado**."))
            return nuevos
        num = self.numero(sig)
        if num in SECCIONES and num != 1:
            nuevos.append(self._msg(s, "sistema", SECCIONES[num]))
        elif n and n % 10 == 0 and num not in SECCIONES:
            nuevos.append(self._msg(s, "sistema", f"Llevas **{n} de {self.total}** 💪"))
        s["actual"] = sig
        nuevos.append(self.tarjeta(s, sig))
        return nuevos

    def _acuse(self, valor: int, como: str, texto_ia: str = "") -> str:
        if como in ("boton", "directo"):
            return ""  # el botón/número ya es claro; no repetimos nada
        linea = f"Anotado: **{valor} · {ESCALA_CORTA[valor]}**"
        if como == "confirmacion":
            return linea
        base = texto_ia.strip()
        # Si la IA solo dijo "Anotado"/"Va, gracias", no lo repetimos: la línea de abajo ya lo dice.
        if base and set(normalizar(base).split()) <= {"anotado", "va", "gracias", "listo", "ok", "perfecto", "sale"}:
            base = ""
        return (base + "\n\n" if base else "") + linea + " (si no es así, dime y lo cambio)."

    # ---- turno ----
    def turno(self, s: dict, texto: str, valor_boton: Optional[int] = None) -> dict:
        """Primer paso del turno. Devuelve {'nuevos': [...]} o {'necesita_ia': True}."""
        if s["estado"] == "completo":
            return {"nuevos": [self._msg(s, "agente", "Tu test ya está terminado ✅. ¡Gracias!")]}
        if s["estado"] == "revision":
            return {"nuevos": [{"rol": "agente", "t": ahora(),
                                "texto": "Estás en la revisión: cambia tus respuestas tocando otro número en la "
                                         "lista y, cuando estés listo, toca **Enviar y ver mi resultado**."}]}
        item = s["actual"]
        if valor_boton is not None:
            if valor_boton not in ESCALA:
                raise ValueError("valor fuera de escala")
            texto = f"{valor_boton} · {ESCALA_CORTA[valor_boton]}"
        texto = (texto or "").strip()[:1000]
        self._msg(s, "alumno", texto, item=item, boton=valor_boton is not None)
        if valor_boton is not None:
            self._registrar(s, valor_boton, "boton", texto)
            return {"nuevos": self._avanzar(s, "")}
        if self.respuesta_directa:
            n = numero_suelto(texto)
            if n:
                self._registrar(s, n, "directo", texto)
                return {"nuevos": self._avanzar(s, "")}
            if s.get("pendiente") and normalizar(texto) in AFIRMATIVOS:
                literal = s["pendiente"].get("texto_literal") or texto
                v = s["pendiente"]["valor"]
                self._registrar(s, v, "confirmacion", literal)
                return {"nuevos": self._avanzar(s, self._acuse(v, "confirmacion"))}
            if s.get("pendiente") and normalizar(texto) in NEGATIVOS_CONF:
                s["pendiente"] = None
                return {"nuevos": [self._msg(s, "agente", "Va 🙂 Entonces, ¿qué número del 1 al 5 le pones?")]}
        return {"necesita_ia": True}

    def contexto_ia(self, s: dict) -> str:
        """Lo que recibe la IA en cada turno (además del prompt fijo)."""
        item = s["actual"]
        p = self.por_id[item]
        k = str(item)
        num = self.numero(item)
        anterior = None
        if num > 1:
            pa = self.preguntas[num - 2]
            ra = s["respuestas"].get(str(pa["id"]))
            anterior = {"id": pa["id"], "texto": pa["texto"], "valor_registrado": ra["valor"] if ra else None}
        recientes = []
        for m in s["mensajes"][-10:]:
            if m["rol"] == "pregunta":
                recientes.append(f"[Afirmación {m['numero']} de {m['total']} mostrada]: {m['texto']}")
            elif m["rol"] in ("agente", "sistema"):
                recientes.append(f"{self.nombre_agente}: {m['texto']}")
            else:
                recientes.append(f"Alumno: {m['texto']}")
        mensaje = recientes.pop() if recientes and recientes[-1].startswith("Alumno: ") else ""
        estado = {
            "progreso": f"{len(s['respuestas'])} de {self.total} contestadas",
            "nombre_alumno": s["alumno"].get("nombre"),
            "afirmacion_actual": {"id": item, "numero": num, "texto_exacto": p["texto"],
                                  "explicacion_apoyo": p["explicacion"]},
            "afirmacion_anterior": anterior,
            "corrigiendo_una_anterior": bool(s.get("corrigiendo")),
            "propuesta_pendiente_de_confirmar": s.get("pendiente"),
            "aclaraciones_en_esta_afirmacion": s["aclaraciones"].get(k, 0),
            "afirmaciones_ya_contestadas": sorted(int(x) for x in s["respuestas"]),
        }
        if len(estado["afirmaciones_ya_contestadas"]) > 12:
            ids = estado["afirmaciones_ya_contestadas"]
            estado["afirmaciones_ya_contestadas"] = f"{ids[0]} a {ids[-1]} ({len(ids)} en total)"
        return ("<estado>\n" + json.dumps(estado, ensure_ascii=False, indent=1) + "\n</estado>\n\n"
                "<conversacion_reciente>\n" + "\n".join(recientes) + "\n</conversacion_reciente>\n\n"
                "<mensaje_del_alumno>\n" + mensaje.removeprefix("Alumno: ") + "\n</mensaje_del_alumno>")

    def aplicar(self, s: dict, r: dict, origen: str = "ia") -> list:
        """Segundo paso: aplica la interpretación (de la IA o de las reglas) con validación."""
        item = s["actual"]
        k = str(item)
        p = self.por_id[item]
        accion = r.get("accion")
        valor = r.get("valor")
        msg = (r.get("mensaje") or "").strip()
        texto_alumno = next((m["texto"] for m in reversed(s["mensajes"]) if m["rol"] == "alumno"), "")
        valido = isinstance(valor, int) and not isinstance(valor, bool) and valor in ESCALA

        if accion == "registrar" and valido:
            literal = texto_alumno
            if s.get("pendiente") and s["pendiente"].get("valor") == valor:
                literal = s["pendiente"].get("texto_literal") or texto_alumno
            self._registrar(s, valor, origen, literal)
            return self._avanzar(s, self._acuse(valor, origen, msg))

        if accion == "confirmar" and valido:
            s["pendiente"] = {"valor": valor, "texto_literal": texto_alumno}
            if not msg:
                msg = (f"Entonces, ¿te pongo **{valor} · {ESCALA_CORTA[valor]}**? Si sí, dime \"sí\" o toca el "
                       "botón; si no, elige otro número.")
            return [self._msg(s, "agente", msg)]

        if accion == "corregir":
            objetivo = r.get("item")
            if not isinstance(objetivo, int) or str(objetivo) not in s["respuestas"]:
                num = self.numero(item)
                objetivo = self.preguntas[num - 2]["id"] if num > 1 else None
            if objetivo is None or str(objetivo) not in s["respuestas"]:
                return [self._msg(s, "agente", msg or "Todavía no hay una respuesta anterior que cambiar 🙂")]
            s["corrigiendo"] = objetivo
            s["actual"] = objetivo
            s["pendiente"] = None
            nuevos = [self._msg(s, "agente", msg or "Va, cambiemos esa. ¿Qué número le pones ahora?")]
            nuevos.append(self.tarjeta(s, objetivo))
            return nuevos

        if accion == "pausar":
            n = len(s["respuestas"])
            texto = (msg + "\n\n" if msg else "") + (
                f"Sin problema 🙂 Llevas **{n} de {self.total}**. Para seguir después abre esta misma página "
                f"(en este celular te reconoce solo) o escribe tu código **{s['codigo']}** en \"Retomar\".")
            return [self._msg(s, "agente", texto)]

        if accion == "apoyo":
            s["alertas"].append({"item": item, "texto": texto_alumno, "t": ahora()})
            texto = msg or ("Gracias por contármelo. Lo que sientes importa 💛. Si estás pasando por algo difícil, "
                            "habla hoy con un adulto de confianza o con tu orientador. En México puedes llamar gratis "
                            "a la **Línea de la Vida: 800 911 2000** (24 horas). Si estás en peligro ahora, marca "
                            "al **911**. Cuando te sientas listo, podemos seguir con el test.")
            return [self._msg(s, "agente", texto)]

        if accion in ("aclarar", "redirigir", "no_entendi") or not valido:
            if accion == "aclarar":
                s["aclaraciones"][k] = s["aclaraciones"].get(k, 0) + 1
            if not msg:
                if accion == "aclarar":
                    msg = (p["explicacion"] or "Piensa en tu día a día.") + \
                          "\n\nNo hay respuesta buena ni mala. ¿Qué número del 1 al 5 va más contigo?"
                elif accion == "redirigir":
                    msg = "Volvamos al test 🙂 ¿Qué número del 1 al 5 va más contigo en esta afirmación?"
                else:
                    msg = ("No te entendí del todo 🙂 Contéstame con un número del **1** (nada que ver conmigo) al "
                           "**5** (totalmente yo), o pregúntame si la afirmación no se entiende.")
            nuevos = [self._msg(s, "agente", msg)]
            if accion == "redirigir":
                nuevos.append(self.tarjeta(s, item))
            return nuevos

        return [self._msg(s, "agente", "¿Qué número del 1 al 5 va más contigo en esta afirmación?")]

    # ---- salida estructurada para la fase 2 ----
    def resultado(self, s: dict) -> dict:
        valores = [s["respuestas"].get(str(p["id"]), {}).get("valor") for p in self.preguntas]
        ini = datetime.fromisoformat(s["creada"])
        fin = datetime.fromisoformat(s["completada"]) if s.get("completada") else None
        return {
            "formato": "vokai-respuestas-v2",
            "sesion_id": s["sesion_id"],
            "codigo": s["codigo"],
            "instrumento": s["instrumento"],
            "alumno": s["alumno"],
            "inicio": s["creada"],
            "fin": s.get("completada"),
            "duracion_minutos": round((fin - ini).total_seconds() / 60, 1) if fin else None,
            "estado": s.get("estado"),
            "completo": all(v is not None for v in valores),
            "contestadas": sum(v is not None for v in valores),
            "escala": {str(k): v for k, v in ESCALA.items()},
            "respuestas": {str(p["id"]): s["respuestas"].get(str(p["id"])) for p in self.preguntas},
            "valores_en_orden": valores,
            "nota_valores_en_orden": "Posición 1..60 = ID 1..60 = celdas E5:E64 de la hoja 'Cuestionario' del Excel original.",
            "alertas": s["alertas"],
            "uso_ia": s.get("uso_ia"),
            # v2 (fase 2): lo mismo de v1 + el resultado calculado igual que el Excel (null si no está completo)
            "resultado": self.asegurar_resultado(s),
            # 10-dic: evaluación del cliente (null si no la ha contestado); compatible con v2
            "evaluacion": s.get("evaluacion"),
        }
