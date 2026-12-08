"""Compara el resultado con los parámetros del Excel (excel-26, en vivo) y con los del documento (doc-v1).

Además valida la implementación de doc-v1 contra una SEGUNDA implementación, transcrita a mano del código
Python de referencia que viene en el documento del cliente (sección 6, función evaluar_test_vocacional).
El código del documento no se ejecuta: se reescribió aquí línea por línea, incluido su detalle de ordenar
por el puntaje ya redondeado a 2 decimales y luego por id.

Uso:
  python comparar_versiones.py <documento.md> <salida.md> <respuestas.json ...>
"""

import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import resultados as R  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
doc_md, salida = Path(sys.argv[1]), Path(sys.argv[2])
pruebas = [Path(x) for x in sys.argv[3:]]
BASE = Path(__file__).resolve().parent.parent / "parametros"
EXCEL, DOC = R.Parametros(BASE), R.Parametros(BASE / "doc-v1")

# --- transcripción del código de referencia del documento (sección 6, "Opción A: Motor Completo en Python") ---
CATALOGO_DOC = [{"id": a["orden"], "clave": a["clave_riasec"], "area": a["area"], "r1": a["r1"], "r2": a["r2"],
                 "peso_cog": a["peso_cog"], "peso_per": a["peso_per"]} for a in DOC.areas]


def evaluar_doc(respuestas: list) -> dict:
    def promedio(indices, rs):
        valores = [rs[i - 1] for i in indices]
        return sum(valores) / len(valores)
    cog = promedio(list(range(1, 21)), respuestas)
    per = promedio(list(range(21, 41)) + [60], respuestas)
    riasec = {"R": promedio([41, 42, 53], respuestas), "I": promedio([43, 44, 54, 59], respuestas),
              "A": promedio([45, 46, 55], respuestas), "S": promedio([47, 48, 56, 59], respuestas),
              "E": promedio([49, 50, 57, 60], respuestas), "C": promedio([51, 52, 58], respuestas)}
    ranking = []
    for item in CATALOGO_DOC:
        factor = (item["peso_cog"] * cog) + (item["peso_per"] * per)
        indice = (0.35 * riasec[item["r1"]]) + (0.25 * riasec[item["r2"]]) + (0.40 * factor)
        ranking.append({"id": item["id"], "area": item["area"], "puntaje_5": round(indice, 2)})
    ranking.sort(key=lambda x: (-x["puntaje_5"], x["id"]))
    return {"top_3_carreras": ranking[:3]}


def casos():
    cs = []
    for pr in pruebas:
        j = json.loads(pr.read_text(encoding="utf-8"))
        cs.append((f"prueba {pr.parent.parent.name}/{pr.parent.name}", j["valores_en_orden"]))
    rnd = random.Random(20261207)  # misma semilla y forma que verificar_contra_excel.py
    for n in range(1, 21):
        if n <= 10:
            vals = [rnd.randint(1, 5) for _ in range(60)]
        else:
            alto = rnd.sample(["R", "I", "A", "S", "E", "C"], 2)
            vals = [rnd.randint(2, 5) for _ in range(40)]
            for i in range(41, 61):
                sub = next((k for k, d in EXCEL.dimensiones.items() if i in d["items"]), None)
                vals.append(rnd.randint(4, 5) if sub in alto else rnd.randint(1, 3))
        cs.append((f"azar {n:02d}", vals))
    return cs


def corto(area: str) -> str:
    return area.split(",")[0].split(" y ")[0]


filas, n_top1, n_top3set, n_ref_ok, n_ref_redondeo = [], 0, 0, 0, 0
detalle_ref = []
for nombre, vals in casos():
    v = {i + 1: x for i, x in enumerate(vals)}
    rx, rd = R.calcular(v, EXCEL), R.calcular(v, DOC)
    ref = evaluar_doc(list(vals))
    top_x = [t["area"] for t in rx["top3"]]
    top_d = [t["area"] for t in rd["top3"]]
    top_ref = [t["area"] for t in ref["top_3_carreras"]]
    # 1) doc-v1 (nuestro) vs código del documento: mismas áreas, mismo orden y mismo puntaje a 2 decimales
    pts_ok = all(R.texto_2dec(t["puntaje"]) == f"{r['puntaje_5']:.2f}" for t, r in zip(rd["top3"], ref["top_3_carreras"]))
    if top_d == top_ref and pts_ok:
        n_ref_ok += 1
    else:
        # el código del documento ordena por el puntaje YA redondeado a 2 decimales (y luego por id);
        # la hoja descrita en el mismo documento ordena con el valor completo. Lo reportamos.
        n_ref_redondeo += 1
        detalle_ref.append(f"- {nombre}: nuestro doc-v1 = {' · '.join(top_d)} | código del documento = {' · '.join(top_ref)}")
    cambia1 = rx["top3"][0]["clave"] != rd["top3"][0]["clave"]
    claves_x = {t["clave"] for t in rx["top3"]}
    claves_d = {t["clave"] for t in rd["top3"]}
    n_top1 += cambia1
    n_top3set += claves_x != claves_d
    filas.append(
        f"| {nombre} | " + " · ".join(f"{t['clave']} {corto(t['area'])} {t['afinidad_texto']}" for t in rx["top3"])
        + " | " + " · ".join(f"{t['clave']} {corto(t['area'])} {t['afinidad_texto']}" for t in rd["top3"])
        + f" | {'**sí**' if cambia1 else 'no'} | {len(claves_x & claves_d)} de 3 |")

total = len(filas)
md = [
    "| Caso | Top 3 con el Excel (en vivo) | Top 3 con el documento (doc-v1) | ¿Cambia el Top 1? | Claves RIASEC del Top 3 en común |",
    "|---|---|---|---|---|",
    *filas,
    "",
    f"**El Top 1 cambia de clave RIASEC en {n_top1} de {total} casos; el conjunto de claves del Top 3 cambia en {n_top3set} de {total}.** "
    "Ojo: aunque la clave sea la misma (p. ej. S-I), el área, las carreras y la oferta son otras en cada catálogo, así que "
    "lo que ve el alumno cambia en todos los casos.",
    "",
    f"**Validación de doc-v1 contra el algoritmo del código Python del documento (transcrito):** {n_ref_ok} de {total} casos dan las mismas 3 áreas, "
    "en el mismo orden y con el mismo puntaje a 2 decimales.",
]
if detalle_ref:
    md += ["Casos distintos (por el redondeo antes de ordenar que usa el código del documento):", *detalle_ref]
salida.write_text("\n".join(md) + "\n", encoding="utf-8")
print(f"top1 cambia {n_top1}/{total}; top3 (claves) cambia {n_top3set}/{total}; doc-v1 = código del documento {n_ref_ok}/{total}")
