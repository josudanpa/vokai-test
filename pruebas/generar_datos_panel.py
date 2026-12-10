"""Genera alumnos SINTÉTICOS para probar el panel (nunca usar en producción).

Cada alumno pasa por el mismo motor del agente (motor.turno / aplicar con reglas, sin IA): botones, números,
frases que se confirman, alguna petición de explicación, pausas y algunas alertas de riesgo. Después se
ajustan las fechas para repartirlos entre el 1 y el 8 de diciembre de 2026 (hora de México).

Uso:
  python generar_datos_panel.py <DATA_DIR> [n=150] [semilla=8122026]
Mezcla: ~78% terminados, el resto a medias (unos recientes = "en curso", otros viejos = "abandonados");
6 "Prueba …" por nombre + 1 marcada a mano; 10 calculados con la versión del documento (doc-v1); 3 con alerta.
"""

import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import motor as M  # noqa: E402
import resultados as RES  # noqa: E402

BASE = Path(__file__).resolve().parent.parent
data_dir = Path(sys.argv[1])
N = int(sys.argv[2]) if len(sys.argv) > 2 else 150
rnd = random.Random(int(sys.argv[3]) if len(sys.argv) > 3 else 8122026)

preguntas = M.cargar_preguntas(BASE / "preguntas-vocai.csv")
almacen = M.Almacen(data_dir)
inst = {"nombre": "VOKai (datos sintéticos)", "total_items": 60, "escala": "likert_1_5"}
P_EXCEL, P_DOC = RES.Parametros(BASE / "parametros"), RES.Parametros(BASE / "parametros" / "doc-v1")
EVAL = json.loads((BASE / "parametros" / "evaluacion.json").read_text(encoding="utf-8"))
m_excel = M.Motor(preguntas, almacen, inst, "Kai", "Fin {codigo}", parametros=P_EXCEL, evaluacion=EVAL)
m_doc = M.Motor(preguntas, almacen, inst, "Kai", "Fin {codigo}", parametros=P_DOC, evaluacion=EVAL)

NOMBRES = ["Sofía", "Valentina", "Regina", "Camila", "Ximena", "Mariana", "Renata", "Fernanda", "Daniela", "Andrea",
           "Santiago", "Mateo", "Sebastián", "Leonardo", "Emiliano", "Diego", "Daniel", "Alejandro", "Iker", "Gael",
           "Paola", "Itzel", "Natalia", "Lucía", "Aitana", "Jimena", "Emilio", "Rodrigo", "Ángel", "Joaquín"]
APELLIDOS = ["G.", "M.", "R.", "L.", "H.", "P.", "S.", "T.", "V.", "C."]
RIASEC_ITEMS = {k: d["items"] for k, d in P_EXCEL.dimensiones.items() if k in RES.RIASEC}
FRASES = {5: "totalmente", 4: "casi siempre", 3: "a veces", 2: "casi no", 1: "nunca"}
INICIO = datetime(2026, 12, 1, 7, 0, tzinfo=M.MX)
AHORA = datetime.now(M.MX)


def clip(x):
    return max(1, min(5, int(round(x))))


def perfil():
    altos = rnd.sample(RES.RIASEC, 2)
    medio = rnd.choice([k for k in RES.RIASEC if k not in altos])
    mu_cog, mu_per = rnd.uniform(2.6, 4.5), rnd.uniform(2.6, 4.5)
    vals = {}
    for i in range(1, 21):
        vals[i] = clip(rnd.gauss(mu_cog, 0.7))
    for i in range(21, 41):
        vals[i] = clip(rnd.gauss(mu_per, 0.7))
    for k, items in RIASEC_ITEMS.items():
        mu = 4.5 if k in altos else (3.4 if k == medio else 2.0)
        for i in items:
            vals[i] = clip(rnd.gauss(mu, 0.6))
    vals[59] = clip(rnd.gauss(3.4, 1))
    vals[60] = clip(rnd.gauss(3.4, 1))
    return vals


def contestar(mo, s, item, valor):
    """Un alumno contesta: casi siempre botón; a veces número escrito, frase + "sí", o pide explicación."""
    modo = rnd.random()
    if modo < 0.07:
        paso = mo.turno(s, "no entiendo")
        if paso.get("necesita_ia"):
            mo.aplicar(s, M.interpretar_reglas("no entiendo"), "reglas")
    if modo < 0.80:
        mo.turno(s, "", valor)
    elif modo < 0.92:
        mo.turno(s, f"creo que {valor}")
    else:
        paso = mo.turno(s, FRASES[valor])
        if paso.get("necesita_ia"):
            mo.aplicar(s, M.interpretar_reglas(FRASES[valor]), "reglas")
        if s.get("pendiente"):
            mo.turno(s, "sí")
        if s.get("actual") == item:  # por si las reglas no lo resolvieron
            mo.turno(s, "", valor)


resumen = {"terminados": 0, "a_medias": 0, "pruebas_nombre": 0, "doc_v1": 0, "alertas": 0}
for n in range(N):
    es_prueba_nombre = n % 25 == 0 or n in (7, 133)  # 6 + 2 = 8 con nombre "Prueba …" si N ≥ 150
    usa_doc = 20 <= n < 30
    mo = m_doc if usa_doc else m_excel
    nombre = (f"Prueba {rnd.choice(['equipo', 'Claude', 'Yess', 'Ale', 'Dulce'])} {n}" if es_prueba_nombre
              else f"{rnd.choice(NOMBRES)} {rnd.choice(APELLIDOS)}")
    s, _ = mo.nueva(nombre)
    vals = perfil()
    termina = rnd.random() < 0.78
    hasta = 60 if termina else rnd.randint(3, 55)
    alerta = n in (11, 57, 98)
    for k in range(hasta):
        item = s["actual"]
        if alerta and k == 30:
            mo.aplicar(s, M.interpretar_reglas("a veces quiero hacerme daño"), "reglas")
            alerta = False
        contestar(mo, s, item, vals[item])
        if s["estado"] in ("completo", "revision"):
            break
    if s["estado"] == "revision":
        if n % 37 == 5:  # 9-dic: algunos se quedan en la revisión sin tocar "Enviar"
            termina = False
        else:
            if n % 4 == 0:  # y otros cambian una respuesta en la revisión antes de enviar
                i = rnd.randint(1, 60)
                mo.cambiar(s, i, 1 + (s["respuestas"][str(i)]["valor"] % 5))
            mo.enviar(s)
    # fechas: inicio repartido entre el 1 y el 8 de diciembre; duración 6-35 min
    if termina:
        ini = INICIO + timedelta(minutes=rnd.randint(0, int((AHORA - INICIO).total_seconds() // 60) - 60))
        fin = ini + timedelta(minutes=rnd.uniform(6, 35))
        s["creada"], s["completada"], s["actualizada"] = (ini.isoformat(timespec="seconds"),
                                                        fin.isoformat(timespec="seconds"),
                                                        fin.isoformat(timespec="seconds"))
    else:
        reciente = rnd.random() < 0.4
        if reciente:  # siguen "en curso": última actividad en las últimas 20 h
            ult = AHORA - timedelta(minutes=rnd.randint(5, 20 * 60))
        else:  # "abandonados": última actividad hace más de 24 h
            ult = AHORA - timedelta(hours=rnd.uniform(26, 160))
        ult = max(ult, INICIO + timedelta(minutes=30))
        ini = ult - timedelta(minutes=rnd.uniform(1, 20))
        s["creada"], s["actualizada"] = ini.isoformat(timespec="seconds"), ult.isoformat(timespec="seconds")
    for r in s["respuestas"].values():
        r["respondido_en"] = s["actualizada"]
    if n == 3:
        s["es_prueba"] = True  # marcada a mano en el panel aunque no se llame "Prueba"
    s["sintetico"] = True
    almacen._escribir(almacen.dir_s / f"{s['sesion_id']}.json", s)
    if s["estado"] == "completo" and mo.evaluacion and rnd.random() < 0.85:  # 10-dic: evaluación del cliente
        defin = mo.preguntas_evaluacion(s)
        datos = {}
        for q in defin["preguntas"]:
            if q["tipo"] == "opcion":
                datos[q["id"]] = rnd.choice(q["opciones"])
            elif q["tipo"] == "areas_si_no":
                datos[q["id"]] = [rnd.choice(["Sí", "Sí", "No"]) for _ in q["filas"]]
            else:
                datos[q["id"]] = rnd.choice(["", "", "Agregaría preguntas sobre deportes", "Que fuera más corto",
                                             "Me gustaría ver carreras en Querétaro"])
        mo.guardar_evaluacion(s, datos)
        s["evaluacion"]["enviada_en"] = s["completada"]
    if s["estado"] == "completo":
        almacen.guardar_resultado(s, mo.resultado(s))
    resumen["terminados" if s["estado"] == "completo" else "a_medias"] += 1
    resumen["pruebas_nombre"] += es_prueba_nombre
    resumen["doc_v1"] += usa_doc and s["estado"] == "completo"
    resumen["alertas"] += bool(s["alertas"])
print(json.dumps(resumen, ensure_ascii=False))
