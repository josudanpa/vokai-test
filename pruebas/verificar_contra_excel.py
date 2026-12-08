"""Verifica que resultados.py calcule igual que el Excel del cliente, recalculado por una hoja de cálculo real.

1. Arma casos: las 4 pruebas (respuestas.json), 20 al azar (semilla fija) y casos borde.
2. Pega cada caso en una COPIA del Excel original (Cuestionario!E5:E64) y lo recalcula con LibreOffice headless
   (no hay Microsoft Excel en esta PC). LibreOffice escribe los valores calculados de todas las fórmulas.
3. Compara celda por celda contra el motor y escribe la tabla en Markdown.

Uso:
  python verificar_contra_excel.py "<Instrumento vocacional-26.xlsx>" <carpeta_trabajo> <salida.md> [respuestas.json ...]
"""

import json
import random
import shutil
import subprocess
import sys
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import resultados as R  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
SOFFICE = r"C:\Program Files\LibreOffice\program\soffice.exe"
original, trabajo, salida = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
pruebas = [Path(x) for x in sys.argv[4:]]
P = R.Parametros(Path(__file__).resolve().parent.parent / "parametros")


def casos() -> list[tuple[str, list[int]]]:
    cs = []
    for pr in pruebas:
        j = json.loads(pr.read_text(encoding="utf-8"))
        cs.append((f"prueba {pr.parent.parent.name}/{pr.parent.name}", j["valores_en_orden"]))
    rnd = random.Random(20261207)
    for n in range(1, 21):
        if n <= 10:
            vals = [rnd.randint(1, 5) for _ in range(60)]
        else:  # perfiles sesgados: un bloque alto y el resto bajo, más realistas
            alto = rnd.sample(["R", "I", "A", "S", "E", "C"], 2)
            vals = [rnd.randint(2, 5) for _ in range(40)]
            for i in range(41, 61):
                sub = next((k for k, d in P.dimensiones.items() if i in d["items"]), None)
                vals.append(rnd.randint(4, 5) if sub in alto else rnd.randint(1, 3))
        cs.append((f"azar {n:02d}", vals))
    for v in (1, 2, 3, 4, 5):
        cs.append((f"borde: todo {v}", [v] * 60))
    # Empate exacto I-S vs S-I: I = S y COG = PER -> mismo puntaje; debe ganar la fila de arriba (I-S).
    v = [3] * 60
    for i in P.dimensiones["I"]["items"] + P.dimensiones["S"]["items"]:
        v[i - 1] = 5
    cs.append(("borde: empate I-S / S-I", v))
    # Empate del RIASEC dominante (R = C = 5): debe ganar R (primero en orden)
    v = [3] * 60
    for i in P.dimensiones["R"]["items"] + P.dimensiones["C"]["items"]:
        v[i - 1] = 5
    cs.append(("borde: empate RIASEC R / C", v))
    # Promedios justo en los cortes (exactamente 4 y 3) y por debajo
    v = [4] * 20 + [3] * 20 + [2] * 20
    cs.append(("borde: cortes exactos 4 / 3 / 2", v))
    # Redondeo: afinidades con medio punto en el 1er decimal
    v = [5, 4] * 30
    cs.append(("borde: alterna 5/4", v))
    v = [1, 5, 3] * 20
    cs.append(("borde: patrón 1/5/3", v))
    return cs


def preparar(cs) -> None:
    ent, sal = trabajo / "entrada", trabajo / "recalculado"
    for d in (ent, sal):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    for n, (_, vals) in enumerate(cs):
        destino = ent / f"caso{n:02d}.xlsx"
        shutil.copyfile(original, destino)
        wb = openpyxl.load_workbook(destino)
        ws = wb["Cuestionario"]
        for i, x in enumerate(vals, start=1):
            assert ws.cell(i + 4, 1).value == i
            ws.cell(i + 4, 5).value = x
        wb.save(destino)  # openpyxl no guarda valores calculados: LibreOffice tiene que recalcular todo
    perfil = (trabajo / "perfil-lo").resolve().as_uri()
    archivos = sorted(str(p) for p in ent.glob("*.xlsx"))
    subprocess.run([SOFFICE, f"-env:UserInstallation={perfil}", "--headless", "--calc", "--convert-to", "xlsx",
                    "--outdir", str(sal), *archivos], check=True, capture_output=True, timeout=600)


def leer(n: int) -> dict:
    wb = openpyxl.load_workbook(trabajo / "recalculado" / f"caso{n:02d}.xlsx", data_only=True)
    rp, mc, cp = wb["Resultados y Perfil"], wb["Matriz Carreras"], wb["Control Piloteo"]
    filas = {"COG": 5, "PER": 6, "R": 10, "I": 11, "A": 12, "S": 13, "E": 14, "C": 15}
    return {
        "prom": {k: rp[f"C{f}"].value for k, f in filas.items()},
        "interp": {k: rp[f"E{f}"].value for k, f in filas.items()},
        "nombres": {k: rp[f"A{f}"].value for k, f in filas.items()},
        "F": [mc[f"F{f}"].value for f in range(5, 20)],
        "G": [mc[f"G{f}"].value for f in range(5, 20)],
        "I": [mc[f"I{f}"].value for f in range(5, 20)],
        "top": [[rp.cell(f, c).value for c in range(1, 6)] for f in (19, 20, 21)],
        "contestados": cp["B14"].value,
        "dominante": cp["B16"].value,
    }


MAX_DIF = [0.0]


def comparar(vals, xl) -> tuple[bool, list[str], dict]:
    res = R.calcular({i + 1: x for i, x in enumerate(vals)}, P)
    malos = []
    difs = [abs(d["promedio"] - xl["prom"][k]) for k, d in res["dimensiones"].items()]
    difs += [abs(m["puntaje"] - F) for m, F in zip(res["matriz"], xl["F"])]
    MAX_DIF[0] = max(MAX_DIF[0], *difs)
    for k, d in res["dimensiones"].items():
        if abs(d["promedio"] - xl["prom"][k]) > 1e-9 or R.texto_2dec(d["promedio"]) != R.texto_2dec(xl["prom"][k]):
            malos.append(f"promedio {k}")
        if d["interpretacion_excel"] != xl["interp"][k]:
            malos.append(f"interpretación {k}")
    for m, F, G, I in zip(res["matriz"], xl["F"], xl["G"], xl["I"]):
        # a 2 decimales con el redondeo de Excel/LibreOffice (15 cifras significativas): Python escribiría
        # 3.6149999999999998 como 3.61, la hoja como 3.62. La diferencia real es de ~4e-16.
        if abs(m["puntaje"] - F) > 1e-9 or R.texto_2dec(m["puntaje"]) != R.texto_2dec(F):
            malos.append(f"puntaje área {m['orden']}")
        if abs(m["afinidad"] - G) > 1e-9 or R.texto_porcentaje(m["afinidad"]) != R.texto_porcentaje(G):
            malos.append(f"afinidad área {m['orden']}")
        if m["ranking"] != int(I):
            malos.append(f"ranking área {m['orden']}")
    for t, fila in zip(res["top3"], xl["top"]):
        a = next(x for x in P.areas if x["orden"] == t["orden"])
        esperado = [t["excel_lugar"], a["carreras"], a["oferta_publica"], a["oferta_privada"], t["excel_afinidad"]]
        if esperado != fila:
            malos.append(f"top {t['lugar']} (textos A:E)")
    if xl["nombres"][res["riasec_dominante"]] != xl["dominante"]:
        malos.append("RIASEC dominante")
    if xl["contestados"] != 60:
        malos.append("contestados")
    return not malos, malos, res


def main():
    cs = casos()
    preparar(cs)
    filas, ok_total = [], 0
    for n, (nombre, vals) in enumerate(cs):
        xl = leer(n)
        ok, malos, res = comparar(vals, xl)
        ok_total += ok
        p = res["dimensiones"]
        top = " · ".join(f"{t['clave']} {t['afinidad_texto']}" for t in res["top3"])
        xtop = " · ".join(f.split("[")[1].split("]")[0] + " " + e.split(" ")[1] for f, *_, e in xl["top"])
        filas.append(
            f"| {n + 1} | {nombre} | {R.texto_2dec(p['COG']['promedio'])} / {R.texto_2dec(xl['prom']['COG'])} | "
            f"{R.texto_2dec(p['PER']['promedio'])} / {R.texto_2dec(xl['prom']['PER'])} | "
            + " ".join(R.texto_2dec(p[k]['promedio']) for k in R.RIASEC)
            + f" | {top} | {xtop} | {xl['dominante']} | {'✅ coincide' if ok else '❌ ' + ', '.join(malos)} |")
    md = [
        "| # | Caso | COG motor / hoja | PER motor / hoja | R I A S E C (motor) | Top 3 motor | Top 3 hoja de cálculo | Dominante (hoja) | Resultado |",
        "|---|---|---|---|---|---|---|---|---|",
        *filas,
        "",
        f"**{ok_total} de {len(cs)} casos coinciden en todo** (promedios de las 8 dimensiones, sus 8 interpretaciones, "
        "puntaje, afinidad y ranking de las 15 áreas, los 15 textos del Top 3 (A19:E21) y el RIASEC dominante). "
        f"Mayor diferencia numérica en todos los casos: {MAX_DIF[0]:.1e} (ruido de la última cifra binaria).",
    ]
    salida.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"{ok_total} de {len(cs)} casos coinciden")
    sys.exit(0 if ok_total == len(cs) else 1)


if __name__ == "__main__":
    main()
