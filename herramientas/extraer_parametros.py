"""Saca del Excel del cliente los parámetros del cálculo y los deja en parametros/ (editables sin tocar código).

Lee las FÓRMULAS (no las retipea): qué ítems entran a cada dimensión, los cortes de interpretación,
los pesos de cada área de la matriz y los textos (carreras, oferta, justificación).

Uso:
  python extraer_parametros.py "<Instrumento vocacional-26.xlsx>" <carpeta parametros/>
Escribe: dimensiones.json y matriz-carreras.csv (no toca textos-alumno.json, que es redacción nuestra).
"""

import csv
import json
import re
import sys
from pathlib import Path

import openpyxl

xlsx, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
wb = openpyxl.load_workbook(xlsx)
cu, rp, mc = wb["Cuestionario"], wb["Resultados y Perfil"], wb["Matriz Carreras"]

# Ítem n está en la fila n+4 de "Cuestionario" (verificado: A5=1 … A64=60).
for fila in range(5, 65):
    assert cu.cell(fila, 1).value == fila - 4, f"Cuestionario!A{fila} no es el ítem {fila - 4}"


def items_de(formula: str) -> list[int]:
    """'=AVERAGE(Cuestionario!E5:E24)' o '=AVERAGE(Cuestionario!E45, Cuestionario!E46, …)' -> ids."""
    ids = []
    for a, b in re.findall(r"Cuestionario!E(\d+)(?::E(\d+))?", formula):
        a = int(a)
        b = int(b) if b else a
        ids += [f - 4 for f in range(a, b + 1)]
    return ids


def cortes(formula: str) -> list:
    """'=IF(C5>=4,"Alto / Superior",IF(C5>=3,"Promedio / Adecuado","Requiere Desarrollo"))'"""
    m = re.match(r'=IF\(C\d+>=([\d.]+),"([^"]+)",IF\(C\d+>=([\d.]+),"([^"]+)","([^"]+)"\)\)', formula)
    assert m, formula
    return [{"desde": float(m.group(1)), "etiqueta": m.group(2)},
            {"desde": float(m.group(3)), "etiqueta": m.group(4)},
            {"desde": None, "etiqueta": m.group(5)}]


CLAVES = {5: "COG", 6: "PER", 10: "R", 11: "I", 12: "A", 13: "S", 14: "E", 15: "C"}
dims = []
for fila, clave in CLAVES.items():
    f_prom, f_int = rp.cell(fila, 3).value, rp.cell(fila, 5).value
    assert rp.cell(fila, 4).value == f"=C{fila}/5", "el % debe ser promedio/5"
    dims.append({
        "clave": clave,
        "nombre_excel": rp.cell(fila, 1).value,
        "items": items_de(f_prom),
        "interpretacion_excel": cortes(f_int),
        "celda_excel": f"'Resultados y Perfil'!C{fila}",
    })
usados = sorted(i for d in dims for i in d["items"])
no_usados = sorted(set(range(1, 61)) - set(usados))

areas = []
for fila in range(5, 20):
    f = mc.cell(fila, 6).value
    terminos = re.findall(r"([0-9.]+)\*'Resultados y Perfil'!\$C\$(\d+)", f)
    assert f.startswith("=IFERROR(") and terminos, f
    pesos = {CLAVES[int(c)]: float(w) for w, c in terminos}
    assert mc.cell(fila, 7).value == f"=F{fila}/5"
    assert mc.cell(fila, 8).value == f"=F{fila}+(100-ROW())*0.00001"
    areas.append({
        "orden": fila - 4,
        "clave_riasec": mc.cell(fila, 1).value,
        "area": mc.cell(fila, 2).value,
        "carreras": mc.cell(fila, 3).value,
        "oferta_publica": mc.cell(fila, 4).value,
        "oferta_privada": mc.cell(fila, 5).value,
        **{f"peso_{k}": pesos.get(k, 0.0) for k in ("R", "I", "A", "S", "E", "C", "COG", "PER")},
        "justificacion": mc.cell(fila, 10).value,
    })

dimensiones = {
    "fuente": f"{xlsx.name} (hojas 'Resultados y Perfil' y 'Matriz Carreras'), extraído con herramientas/extraer_parametros.py",
    "escala": {"min": 1, "max": 5},
    "dimensiones": dims,
    "items_sin_calculo": no_usados,
    "nota_items_sin_calculo": "En el Excel estos ítems no entran en ningún cálculo (sub-claves I-S y E-Autonomía). Pendiente de confirmar con Dulce.",
    "matriz": {
        "puntaje": "suma de peso × promedio de la dimensión (columna F, envuelto en IFERROR → 0)",
        "afinidad": "puntaje / 5 (columna G)",
        "desempate": "puntaje + (100 - fila_excel) × 0.00001 (columna H): a igual puntaje gana el área que está más arriba; fila_excel = orden + 4",
        "top": 3,
    },
}
(out / "dimensiones.json").write_text(json.dumps(dimensiones, ensure_ascii=False, indent=1), encoding="utf-8")
with open(out / "matriz-carreras.csv", "w", encoding="utf-8-sig", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(areas[0].keys()))
    w.writeheader()
    w.writerows(areas)
print(f"dimensiones: {[(d['clave'], len(d['items'])) for d in dims]}")
print(f"ítems sin cálculo: {no_usados}")
print(f"áreas: {len(areas)}; pesos suman 1: {all(abs(sum(a[k] for k in a if k.startswith('peso_')) - 1) < 1e-9 for a in areas)}")
