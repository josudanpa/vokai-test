"""Verifica los números del panel contra un cálculo INDEPENDIENTE hecho aquí desde los archivos crudos.

No usa panel.py: lee data/sesiones/*.json, recalcula promedios desde las 60 respuestas con los ítems de
cada versión (parametros/…/dimensiones.json), las etiquetas con los cortes, el alfa de Cronbach con
statistics.variance, y compara contra /api/panel/datos con varios filtros.

Uso: python verificar_panel.py <url> <ADMIN_KEY> <DATA_DIR> <salida.md>
"""

import json
import statistics
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

sys.stdout.reconfigure(encoding="utf-8")
URL, CLAVE, DATA, SALIDA = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
BASE = Path(__file__).resolve().parent.parent / "parametros"
MX = timezone(timedelta(hours=-6))
K = ["COG", "PER", "R", "I", "A", "S", "E", "C"]
NOMBRE = {"COG": "Cognitivo", "PER": "Personalidad", "R": "Realista", "I": "Investigador", "A": "Artístico",
          "S": "Social", "E": "Emprendedor", "C": "Convencional"}

DIMS = {}
for carpeta in [BASE, *[d for d in BASE.iterdir() if d.is_dir()]]:
    j = json.loads((carpeta / "dimensiones.json").read_text(encoding="utf-8"))
    DIMS[j.get("version", "excel-26")] = {d["clave"]: d for d in j["dimensiones"]}
ACTIVA = DIMS["excel-26"]  # el servidor de prueba corre con la versión del Excel


def norm(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn").strip()


def etiqueta(cortes, x):
    for c in cortes:
        if c["desde"] is None or x >= c["desde"]:
            return c["etiqueta"]


def alfa(filas):
    if len(filas) < 3:
        return None
    k = len(filas[0])
    vt = statistics.variance([sum(f) for f in filas])
    if vt == 0:
        return None
    return k / (k - 1) * (1 - sum(statistics.variance([f[j] for f in filas]) for j in range(k)) / vt)


alumnos = []
ahora = datetime.now(MX)
for ruta in (DATA / "sesiones").glob("*.json"):
    s = json.loads(ruta.read_text(encoding="utf-8"))
    nombre = s["alumno"].get("nombre") or ""
    prueba = s.get("es_prueba") if s.get("es_prueba") is not None else norm(nombre).startswith("prueba")
    vals = {int(k): v["valor"] for k, v in s["respuestas"].items()}
    if s["estado"] == "completo":
        estado = "terminado"
    else:
        ult = datetime.fromisoformat(s.get("actualizada") or s["creada"])
        estado = "en_curso" if ahora - ult <= timedelta(hours=24) else "abandonado"
    a = {"codigo": s["codigo"], "prueba": prueba, "estado": estado, "vals": vals, "creada": s["creada"],
         "alertas": len(s.get("alertas") or []), "version": None, "ev": s.get("evaluacion")}
    if estado == "terminado":
        calc = s["resultado"]["calculo"]
        version = calc.get("version_nombre", "excel-26")
        dims = DIMS[version]
        a["version"] = version
        a["prom"] = {k: sum(vals[i] for i in dims[k]["items"]) / len(dims[k]["items"]) for k in K}
        a["et"] = {k: etiqueta(dims[k]["interpretacion_excel"], a["prom"][k]) for k in K}
        rs = ["R", "I", "A", "S", "E", "C"]
        a["dom"] = max(rs, key=lambda k: (a["prom"][k], -rs.index(k)))  # primera con el máximo
        a["top"] = [t["area"] for t in calc["top3"]]
        a["min"] = (datetime.fromisoformat(s["completada"]) - datetime.fromisoformat(s["creada"])).total_seconds() / 60
    alumnos.append(a)


def esperado(ocultar=True, estado="", desde="", hasta="", version=""):
    f = [a for a in alumnos if not (ocultar and a["prueba"]) and (not estado or a["estado"] == estado)
         and (not desde or a["creada"][:10] >= desde) and (not hasta or a["creada"][:10] <= hasta)
         and (not version or a["version"] == version)]
    t = [a for a in f if a["estado"] == "terminado"]
    mins = [a["min"] for a in t]
    r = {"iniciados": len(f), "terminados": len(t), "en_curso": sum(a["estado"] == "en_curso" for a in f),
         "abandonados": sum(a["estado"] == "abandonado" for a in f),
         "porcentaje_terminacion": round(100 * len(t) / len(f), 1) if f else None,
         "tiempo_promedio_min": round(sum(mins) / len(mins), 1) if mins else None,
         "tiempo_mediana_min": round(statistics.median(mins), 1) if mins else None,
         "alumnos_con_alertas": sum(a["alertas"] > 0 for a in f), "alertas": sum(a["alertas"] for a in f)}
    c = {"dominante": dict(Counter(a["dom"] for a in t)), "top1": dict(Counter(a["top"][0] for a in t)),
         "top3": dict(Counter(x for a in t for x in a["top"])),
         "prom": {k: round(sum(a["prom"][k] for a in t) / len(t), 2) if t else None for k in K},
         "et": {k: dict(Counter(a["et"][k] for a in t)) for k in K},
         "items": {i: (round(statistics.mean(xs), 2) if (xs := [a["vals"][i] for a in f if i in a["vals"]]) else None)
                   for i in range(1, 61)},
         "alfa": {f"{NOMBRE[k]} ({len(ACTIVA[k]['items'])} ítems)":
                  (round(x, 3) if (x := alfa([[a["vals"][i] for i in ACTIVA[k]["items"]] for a in t])) is not None else None)
                  for k in K},
         "codigos": sorted(a["codigo"] for a in f)}
    con = [a for a in t if a["ev"]]
    c["ev"] = {"contestadas": len(con),
               "p1": dict(Counter(a["ev"]["p1"] for a in con)), "p2": dict(Counter(a["ev"]["p2"] for a in con)),
               "p3": dict(Counter(a["ev"]["p3"] for a in con)),
               "si": [sum(1 for a in con for x in a["ev"]["p4"] if x["lugar"] == L and x["respuesta"] == "Sí") for L in (1, 2, 3)],
               "comentarios": sorted(a["codigo"] for a in con if a["ev"].get("p5"))}
    return r, c


c = httpx.Client(base_url=URL, timeout=60)
c.post("/api/panel/entrar", json={"clave": CLAVE}).raise_for_status()
fechas = sorted(a["creada"][:10] for a in alumnos)
casos = [("Por defecto (ocultar pruebas)", {}), ("Con pruebas", {"pruebas": 1}),
         ("Solo terminados", {"estado": "terminado"}), ("Solo abandonados", {"estado": "abandonado"}),
         (f"Fechas {fechas[len(fechas) // 3]} a {fechas[2 * len(fechas) // 3]}",
          {"desde": fechas[len(fechas) // 3], "hasta": fechas[2 * len(fechas) // 3]}),
         ("Versión doc-v1", {"version": "doc-v1"})]
filas, total_ok = [], 0
for nombre, q in casos:
    d = c.get("/api/panel/datos", params=q).json()
    r, cj = esperado(ocultar=not q.get("pruebas"), estado=q.get("estado", ""), desde=q.get("desde", ""),
                     hasta=q.get("hasta", ""), version=q.get("version", ""))
    malos = [k for k in r if d["resumen"][k] != r[k]]
    dc = d["conjunto"]
    if {x["clave"]: x["n"] for x in dc["dominante"] if x["n"]} != {k: v for k, v in cj["dominante"].items() if v}:
        malos.append("dominante")
    if {x["area"]: x["n"] for x in dc["top1"]} != cj["top1"]:
        malos.append("top1")
    if {x["area"]: x["n"] for x in dc["top3"]} != cj["top3"]:
        malos.append("top3")
    for x in dc["dimensiones"]:
        if x["promedio"] != cj["prom"][x["clave"]]:
            malos.append(f"promedio {x['clave']}")
        if x["etiquetas"] != cj["et"][x["clave"]]:
            malos.append(f"etiquetas {x['clave']}")
    if {x["id"]: x["promedio"] for x in dc["por_item"]} != cj["items"]:
        malos.append("promedio por afirmación")
    if dc["alfa"] != cj["alfa"]:
        malos.append("alfa")
    if sorted(a["codigo"] for a in d["alumnos"]) != cj["codigos"]:
        malos.append("lista de alumnos")
    de = dc["evaluacion"]
    pq = {q["id"]: q for q in de["preguntas"]}
    if de["contestadas"] != cj["ev"]["contestadas"]:
        malos.append("evaluación: contestadas")
    for k in ("p1", "p2", "p3"):
        if {x["opcion"]: x["n"] for x in pq[k]["conteos"] if x["n"]} != cj["ev"][k]:
            malos.append(f"evaluación {k}")
    if [l["si"] for l in pq["p4"]["lugares"]] != cj["ev"]["si"]:
        malos.append("evaluación p4 (Sí por lugar)")
    if sorted(x["codigo"] for x in de["comentarios"]) != cj["ev"]["comentarios"]:
        malos.append("evaluación comentarios")
    ok = not malos
    total_ok += ok
    rr = d["resumen"]
    filas.append(f"| {nombre} | {rr['iniciados']} | {rr['terminados']} | {rr['en_curso']} | {rr['abandonados']} | "
                 f"{rr['porcentaje_terminacion']}% | {rr['tiempo_promedio_min']} | {rr['alumnos_con_alertas']} | "
                 f"{'✅ todo coincide' if ok else '❌ ' + ', '.join(malos)} |")
md = ["| Filtro | Iniciados | Terminados | En curso | Abandonados | % terminación | Min. promedio | Con alertas | Contra el cálculo independiente |",
      "|---|---|---|---|---|---|---|---|---|", *filas, "",
      f"**{total_ok} de {len(casos)} filtros coinciden en todo**: los 9 números del resumen, interés dominante, Top 1, "
      "Top 3, promedio y etiquetas de las 8 dimensiones, promedio de las 60 afirmaciones, alfa de las 8 escalas, "
      "la lista de alumnos y la evaluación (contestadas, conteos de la 1-3, Sí por lugar de la 4 y comentarios)."]
SALIDA.write_text("\n".join(md) + "\n", encoding="utf-8")
print("\n".join(md))
sys.exit(0 if total_ok == len(casos) else 1)
