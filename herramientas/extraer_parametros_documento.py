"""Saca del documento del cliente ("Especificación Técnica y Código - Test Vocacional 60 Ítems (Versión MX)",
recibido el 2026-12-08) un SEGUNDO juego de parámetros: parametros/doc-v1/. No retipea nada: lee los bloques
JSON del documento (reactivos y catálogo de 15 áreas) y su código Python de referencia (ítems por dimensión).

Uso:
  python extraer_parametros_documento.py <documento.md> <preguntas-vocai.csv> <carpeta parametros/doc-v1>
Escribe: dimensiones.json, matriz-carreras.csv, preguntas-cambios.json (textos que difieren del CSV en vivo).
"""

import csv
import json
import re
import sys
from pathlib import Path

doc_p, preguntas_p, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
crudo = doc_p.read_text(encoding="utf-8")
# El .md viene "escapado" (\[ \_ \* \# …) y con espacios duros: lo regresamos a texto plano.
texto = re.sub(r"\\([\\`*_{}\[\]()#+\-.!<>|&$])", r"\1", crudo).replace(" ", " ").replace("&nbsp;", " ")


def bloques_json(t: str) -> list:
    res = []
    for m in re.finditer(r"```json\s*(\[.*?\])\s*```", t, flags=re.S):
        res.append(json.loads(m.group(1)))
    return res


reactivos, catalogo = bloques_json(texto)
assert len(reactivos) == 60 and [r["id"] for r in reactivos] == list(range(1, 61)), "reactivos"
assert len(catalogo) == 15 and [a["id"] for a in catalogo] == list(range(1, 16)), "catálogo"

# Ítems por dimensión: del código Python de referencia del documento (función evaluar_test_vocacional)
py = re.search(r"```py\s*(.*?)```", texto, flags=re.S).group(1)
cog = re.search(r"cog = promedio\(list\(range\((\d+), (\d+)\)\)", py)
per = re.search(r"per = promedio\(list\(range\((\d+), (\d+)\)\) \+ \[([\d, ]+)\]", py)
riasec = dict(re.findall(r'"([RIASEC])": promedio\(\[([\d, ]+)\]', py))
items = {
    "COG": list(range(int(cog.group(1)), int(cog.group(2)))),
    "PER": list(range(int(per.group(1)), int(per.group(2)))) + [int(x) for x in per.group(3).split(",")],
}
for k in "RIASEC":
    items[k] = [int(x) for x in riasec[k].split(",")]
pesos_riasec = re.search(r"indice_afinidad = \(([\d.]+) \* puntaje_r1\) \+ \(([\d.]+) \* puntaje_r2\) \+ \(([\d.]+) \* factor_cog_per\)", py)
w1, w2, wf = (float(x) for x in pesos_riasec.groups())

# Los cortes de interpretación NO vienen en el documento: se reutilizan los del Excel para que el panel
# del equipo pueda mostrar etiquetas (anotado en el archivo).
base = json.loads((out.parent / "dimensiones.json").read_text(encoding="utf-8"))
cortes = {d["clave"]: d["interpretacion_excel"] for d in base["dimensiones"]}
nombres = {d["clave"]: d["nombre_excel"] for d in base["dimensiones"]}
dimensiones = {
    "fuente": f"{doc_p.name} (documento del cliente, 2026-12-08), extraído con herramientas/extraer_parametros_documento.py",
    "version": "doc-v1",
    "modelo": "doc-v1",
    "escala": {"min": 1, "max": 5},
    "dimensiones": [{"clave": k, "nombre_excel": nombres[k], "items": items[k],
                     "interpretacion_excel": cortes[k],
                     "nota": "cortes tomados del Excel; el documento no define cortes"} for k in
                    ["COG", "PER", *"RIASEC"]],
    "items_sin_calculo": sorted(set(range(1, 61)) - {i for v in items.values() for i in v}),
    "nota_items_59_60": "En el documento el 59 (I-S) suma a I y a S; el 60 (E-AUT) suma a E y a PER.",
    "matriz": {
        "puntaje": f"{w1}·RIASEC1 + {w2}·RIASEC2 + {wf}·(peso_cog·COG + peso_per·PER)",
        "pesos_riasec": [w1, w2], "peso_factor": wf,
        "afinidad": "puntaje / 5",
        "desempate": "como la hoja descrita en el documento: M = H − fila×0.00001 (a igual puntaje gana el área de id menor)",
        "top": 3,
    },
}
(out / "dimensiones.json").write_text(json.dumps(dimensiones, ensure_ascii=False, indent=1), encoding="utf-8")

with open(out / "matriz-carreras.csv", "w", encoding="utf-8-sig", newline="") as fh:
    campos = ["orden", "clave_riasec", "area", "carreras", "oferta_publica", "oferta_privada", "r1", "r2",
              "peso_cog", "peso_per", "justificacion"]
    w = csv.DictWriter(fh, fieldnames=campos)
    w.writeheader()
    for a in catalogo:
        assert a["clave"] == f"{a['r1']}-{a['r2']}", a
        w.writerow({"orden": a["id"], "clave_riasec": a["clave"], "area": a["area"], "carreras": a["carreras"],
                    "oferta_publica": a["publica"], "oferta_privada": a["privada"], "r1": a["r1"], "r2": a["r2"],
                    "peso_cog": a["peso_cog"], "peso_per": a["peso_per"], "justificacion": a["justificacion"]})

vivo = {int(r["id"]): r for r in csv.DictReader(open(preguntas_p, encoding="utf-8-sig"))}
cambios = {str(r["id"]): r["texto"] for r in reactivos if r["texto"].strip() != vivo[r["id"]]["texto_exacto"].strip()}
(out / "preguntas-cambios.json").write_text(json.dumps(
    {"nota": "Textos del documento que difieren de preguntas-vocai.csv (Excel). Se aplican solo si esta versión está activa.",
     "textos": cambios, "claves_documento": {str(r["id"]): r["clave"] for r in reactivos}},
    ensure_ascii=False, indent=1), encoding="utf-8")
print("ítems:", {k: len(v) for k, v in items.items()}, "| sin cálculo:", dimensiones["items_sin_calculo"])
print("pesos:", w1, w2, wf, "| áreas:", [a["clave"] for a in catalogo])
print("textos distintos al Excel:", sorted(int(k) for k in cambios))
