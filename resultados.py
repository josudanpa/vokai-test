"""Motor de resultados de VOKai (fase 2): calcula EXACTAMENTE lo mismo que el Excel del cliente.

Todos los números salen de parametros/dimensiones.json y parametros/matriz-carreras.csv (extraídos del
Excel con herramientas/extraer_parametros.py). Para cambiar la matriz (oferta por ciudad, pesos, textos)
se edita el CSV; no hay que tocar este archivo.

Réplica del Excel, hoja por hoja:
- 'Resultados y Perfil'!C5:C15  promedio de los ítems de cada dimensión (AVERAGE), D = C/5, E = cortes >=4 / >=3.
- 'Matriz Carreras'!F  = IFERROR(suma peso × promedio, 0); G = F/5; H = F + (100 - fila)×0.00001; I = RANK(H).
- 'Resultados y Perfil'!A19:E21  top 3 con LARGE(H,k) + MATCH(…,0) (primera fila con ese valor) y los
  textos "k° Opción Más Afín [clave]: área" y "Afinidad: 0.0% (0.00/5) — justificación".
- 'Control Piloteo'!B16  código RIASEC dominante = primera dimensión con el promedio máximo (orden R,I,A,S,E,C).
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

RIASEC = ["R", "I", "A", "S", "E", "C"]
ORDINAL = {1: "1°", 2: "2°", 3: "3°"}


def _redondeo_excel(x: float, decimales: int) -> str:
    """Como TEXT() de Excel: 15 cifras significativas y redondeo 'mitad hacia arriba'."""
    d = Decimal(f"{x:.15g}")
    return str(d.quantize(Decimal(1).scaleb(-decimales), rounding=ROUND_HALF_UP))


def texto_porcentaje(x: float) -> str:  # TEXT(x, "0.0%")
    return _redondeo_excel(x * 100, 1) + "%"


def texto_2dec(x: float) -> str:  # TEXT(x, "0.00")
    return _redondeo_excel(x, 2)


def sin_claves_tecnicas(texto: str) -> str:
    """Quita '(WAIS)', '(16PF)', '(I)', '(R)'… de la justificación para mostrársela al alumno."""
    t = re.sub(r"\s*\((?:WAIS|16PF|[RIASEC])\)", "", texto or "")
    return re.sub(r"\s+([,.])", r"\1", t).strip()


class Parametros:
    def __init__(self, carpeta: Path):
        self.carpeta = carpeta
        self.dim = json.loads((carpeta / "dimensiones.json").read_text(encoding="utf-8"))
        self.textos = json.loads((carpeta / "textos-alumno.json").read_text(encoding="utf-8"))
        with open(carpeta / "matriz-carreras.csv", encoding="utf-8-sig", newline="") as f:
            self.areas = [dict(r) for r in csv.DictReader(f)]
        for a in self.areas:
            a["orden"] = int(a["orden"])
            for k in list(a):
                if k.startswith("peso_"):
                    a[k] = float(a[k] or 0)
        self.areas.sort(key=lambda a: a["orden"])
        self.dimensiones = {d["clave"]: d for d in self.dim["dimensiones"]}
        crudo = b"".join((carpeta / n).read_bytes() for n in ("dimensiones.json", "matriz-carreras.csv"))
        self.version = hashlib.sha256(crudo).hexdigest()[:12]
        self._validar()

    def _validar(self) -> None:
        faltan = [k for k in ["COG", "PER", *RIASEC] if k not in self.dimensiones]
        if faltan:
            raise ValueError(f"dimensiones.json: faltan {faltan}")
        for a in self.areas:
            suma = sum(v for k, v in a.items() if k.startswith("peso_"))
            if abs(suma - 1) > 1e-9:
                raise ValueError(f"matriz-carreras.csv, área {a['orden']}: los pesos suman {suma}, no 1")

    def interpretar(self, clave: str, promedio: float) -> str:
        for corte in self.dimensiones[clave]["interpretacion_excel"]:
            if corte["desde"] is None or promedio >= corte["desde"]:
                return corte["etiqueta"]
        return ""


def _terminos(area: dict) -> list[tuple[str, float]]:
    """Orden de la suma igual que en la fórmula del Excel: RIASEC de mayor peso, luego COG y PER."""
    riasec = sorted(((k, area[f"peso_{k}"]) for k in RIASEC if area[f"peso_{k}"]), key=lambda t: -t[1])
    return riasec + [(k, area[f"peso_{k}"]) for k in ("COG", "PER") if area[f"peso_{k}"]]


def calcular(valores: dict, p: Parametros) -> dict:
    """valores: {id (int o str): 1..5}. Requiere las respuestas de todos los ítems que entran al cálculo."""
    v = {int(k): int(x) for k, x in valores.items() if x is not None}
    dims = {}
    for clave, d in p.dimensiones.items():
        xs = [v[i] for i in d["items"] if i in v]
        if len(xs) != len(d["items"]):
            raise ValueError(f"faltan respuestas de {clave}")
        prom = sum(xs) / len(xs)
        dims[clave] = {"promedio": prom, "porcentaje": prom / 5, "interpretacion_excel": p.interpretar(clave, prom)}

    matriz = []
    for a in p.areas:
        fila_excel = a["orden"] + 4
        puntaje = 0.0
        for k, w in _terminos(a):
            puntaje = puntaje + w * dims[k]["promedio"]
        matriz.append({"orden": a["orden"], "clave": a["clave_riasec"], "area": a["area"],
                       "puntaje": puntaje, "afinidad": puntaje / 5,
                       "desempate": puntaje + (100 - fila_excel) * 0.00001})
    for m in matriz:  # RANK(H, $H$5:$H$19): 1 + cuántos son mayores
        m["ranking"] = 1 + sum(1 for o in matriz if o["desempate"] > m["desempate"])

    hs = sorted((m["desempate"] for m in matriz), reverse=True)
    top = []
    for k in (1, 2, 3):  # INDEX(…, MATCH(LARGE(H, k), H, 0)): primera fila con ese valor
        m = next(x for x in matriz if x["desempate"] == hs[k - 1])
        a = next(x for x in p.areas if x["orden"] == m["orden"])
        top.append({
            "lugar": k, "orden": a["orden"], "clave": a["clave_riasec"], "area": a["area"],
            "carreras": a["carreras"], "oferta_publica": a["oferta_publica"], "oferta_privada": a["oferta_privada"],
            "afinidad": m["afinidad"], "puntaje": m["puntaje"],
            "afinidad_texto": texto_porcentaje(m["afinidad"]),
            "justificacion": a["justificacion"],
            "justificacion_alumno": sin_claves_tecnicas(a["justificacion"]),
            "excel_lugar": f"{ORDINAL[k]} Opción Más Afín [{a['clave_riasec']}]: {a['area']}",
            "excel_afinidad": f"Afinidad: {texto_porcentaje(m['afinidad'])} ({texto_2dec(m['puntaje'])}/5) — {a['justificacion']}",
        })

    proms = [dims[k]["promedio"] for k in RIASEC]
    dominante = RIASEC[proms.index(max(proms))]  # MATCH(MAX(...)) = primera con el máximo
    orden_riasec = sorted(RIASEC, key=lambda k: (-dims[k]["promedio"], RIASEC.index(k)))
    return {
        "version_parametros": p.version,
        "dimensiones": dims,
        "riasec_dominante": dominante,
        "riasec_orden": orden_riasec,
        "codigo_holland": "-".join(orden_riasec[:3]),
        "matriz": matriz,
        "top3": top,
        "items_sin_calculo": p.dim.get("items_sin_calculo", []),
    }


def fortalezas(valores: dict, p: Parametros, maximo: int = 4) -> list[dict]:
    """Hasta 4 frases positivas de los ítems 1-40 que el alumno marcó con 4 o 5 (2 de cada bloque si se puede).
    Nunca se muestran promedios ni etiquetas de cognitivo/personalidad al alumno."""
    v = {int(k): int(x) for k, x in valores.items() if x is not None}
    frases = p.textos.get("fortalezas", {})
    bloques = []
    for clave in ("COG", "PER"):
        cands = [i for i in p.dimensiones[clave]["items"] if v.get(i, 0) >= 4 and str(i) in frases]
        bloques.append(sorted(cands, key=lambda i: (-v[i], i)))
    elegidos = []
    for i in range(maximo):  # alterna COG / PER
        for b in bloques:
            if len(elegidos) < maximo and i < len(b):
                elegidos.append(b[i])
    return [{"item": i, "valor": v[i], "frase": frases[str(i)]} for i in elegidos[:maximo]]


def vista_alumno(res: dict, valores: dict, p: Parametros, nombre: str | None) -> dict:
    """Lo que ve el alumno (sin cognitivo/personalidad como números ni etiquetas)."""
    t = p.textos
    riasec = []
    for k in RIASEC:
        d = res["dimensiones"][k]
        riasec.append({"clave": k, **t["riasec"][k], "promedio": round(d["promedio"], 2),
                       "porcentaje": round(d["porcentaje"] * 100),
                       "nivel": t["nivel_interes"].get(d["interpretacion_excel"], d["interpretacion_excel"]),
                       "destacado": k in res["riasec_orden"][:3]})
    msg = t["mensaje_fijo"].replace(", {nombre}", f", {nombre}" if nombre else "").replace("{nombre}", nombre or "")
    return {
        "mensaje": msg,
        "riasec": riasec,
        "top_intereses": [t["riasec"][k]["nombre"] for k in res["riasec_orden"][:3]],
        "top3": [{k: a[k] for k in ("lugar", "area", "carreras", "oferta_publica", "oferta_privada",
                                    "afinidad_texto", "justificacion_alumno")} for a in res["top3"]],
        "fortalezas_titulo": t["fortalezas_titulo"],
        "fortalezas_intro": t["fortalezas_intro"],
        "fortalezas": [f["frase"] for f in fortalezas(valores, p)],
        "aviso": t["aviso"],
    }
