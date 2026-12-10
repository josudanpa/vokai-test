"""9-dic · Errores del lado del servidor, sin navegador (FastAPI TestClient, en el mismo proceso).

  1. Error interno a media respuesta: responde 500 con un mensaje claro, la sesión queda como estaba y la
     siguiente respuesta funciona.
  2. Gemini no contesta (se cuelga): a los GEMINI_TIMEOUT segundos sigue con las reglas; el candado no se queda
     tomado. Lo mismo con el mensaje del resultado: sale el texto fijo.
  3. Registro en DATA_DIR/logs/vokai.log: errores con traceback y código de sesión, tiempos de espera, y NUNCA el
     texto que escribió el alumno. Se descarga desde el panel (/api/panel/registro).
  4. Liga del formulario: sin URL no hay botón; con URL sin campo, sin prellenar; con campo, prellenada.

Uso: python prueba_errores_servidor.py <carpeta_datos_temporal>
"""

import asyncio
import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DATA = Path(sys.argv[1])
shutil.rmtree(DATA, ignore_errors=True)
os.environ.update({"DATA_DIR": str(DATA), "IA_MODO": "gemini", "GEMINI_API_KEY": "llave-falsa-de-prueba",
                   "GEMINI_TIMEOUT": "1.5", "ADMIN_KEY": "k", "RATE_LIMIT_PER_10MIN": "100000",
                   "FORMULARIO_URL": "https://docs.google.com/forms/d/e/ABC/viewform?usp=sf_link",
                   "FORMULARIO_CAMPO_CODIGO": "987654"})
APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR))
os.chdir(APP_DIR)
import app as A  # noqa: E402
import motor as M  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

fallas = []


def check(nombre, ok, detalle=""):
    print(("PASA  " if ok else "FALLA ") + nombre + (f"  ({detalle})" if detalle else ""))
    if not ok:
        fallas.append(nombre)


cli = TestClient(A.app, raise_server_exceptions=False)
s = cli.post("/api/sesion", json={"nombre": "Prueba errores"}).json()["estado"]
sid, codigo = s["sesion_id"], s["codigo"]


def guardado():
    return json.loads((DATA / "sesiones" / f"{sid}.json").read_text(encoding="utf-8"))


cli.post("/api/mensaje", json={"sesion_id": sid, "valor": 4, "item_actual": 1})

# 1) error interno a media respuesta
original = A.motor.turno
veces = {"n": 0}


def turno_que_truena(*a, **k):
    veces["n"] += 1
    if veces["n"] == 1:
        raise RuntimeError("falla simulada dentro de turno")
    return original(*a, **k)


A.motor.turno = turno_que_truena
antes = guardado()
r = cli.post("/api/mensaje", json={"sesion_id": sid, "texto": "SECRETO-DEL-ALUMNO-123", "item_actual": 2})
check("1) error interno: 500 con mensaje claro", r.status_code == 500 and "Vuelve a tocarla" in r.json()["detail"], str(r.status_code))
despues = guardado()
check("1) …la sesión quedó como estaba (mismas respuestas, misma afirmación)",
      despues["respuestas"] == antes["respuestas"] and despues["actual"] == antes["actual"] == 2)
r = cli.post("/api/mensaje", json={"sesion_id": sid, "valor": 3, "item_actual": 2})
check("1) …la siguiente respuesta funciona", r.status_code == 200 and r.json()["estado"]["actual"]["item"] == 3)
A.motor.turno = original

# 2) Gemini colgado: a los 1.5 s sigue con reglas
async def colgado(*a, **k):
    await asyncio.sleep(30)

A.gemini.interpretar = colgado
t0 = time.time()
r = cli.post("/api/mensaje", json={"sesion_id": sid, "texto": "casi siempre", "item_actual": 3})
dt = time.time() - t0
check("2) Gemini colgado: responde en ~1.5 s con las reglas (propone 4 y pide confirmar)",
      r.status_code == 200 and dt < 5 and "4" in r.json()["nuevos"][0]["texto"], f"{dt:.1f} s")
r = cli.post("/api/mensaje", json={"sesion_id": sid, "texto": "sí", "item_actual": 3})
check("2) …el candado no se quedó tomado: la siguiente pasa", r.status_code == 200 and r.json()["estado"]["actual"]["item"] == 4)

# 3) llegar a la revisión y enviar con el mensaje del resultado colgado
item = 4
while True:
    e = cli.post("/api/mensaje", json={"sesion_id": sid, "valor": 3, "item_actual": item}).json()["estado"]
    if e["estado"] != "en_curso":
        break
    item = e["actual"]["item"]
check("3) al contestar la 60 queda en revisión (sin resultado)", e["estado"] == "revision" and e["resultado"] is None and len(e["revision"]) == 60)
r = cli.post("/api/mensaje", json={"sesion_id": sid, "valor": 5, "item_actual": 60})
check("3) en revisión, un toque viejo del chat no cambia nada (409)", r.status_code == 409)
A.gemini_resultado.escribir = colgado
t0 = time.time()
r = cli.post("/api/enviar", json={"sesion_id": sid})
dt = time.time() - t0
fijo = A.PARAMETROS.textos["mensaje_fijo"].split(",")[0]  # "¡Listo" (luego va el nombre)
check("3) mensaje del resultado colgado: a los ~1.5 s sale el texto fijo", r.status_code == 200 and dt < 5
      and r.json()["estado"]["resultado"]["mensaje"].startswith(fijo), f"{dt:.1f} s")
r2 = cli.post("/api/enviar", json={"sesion_id": sid})
check("3) enviar dos veces no rompe nada (el segundo solo regresa el resultado)", r2.status_code == 200 and r2.json()["nuevos"] == [])

# 4) registro
log = (DATA / "logs" / "vokai.log").read_text(encoding="utf-8")
check("4) registro: error interno con traceback y código de sesión",
      '"evento": "error_interno"' in log and codigo in log and "falla simulada" in log and "turno_que_truena" in log)
check("4) registro: tiempos de espera de Gemini (respuesta y resultado)", "timeout_ia" in log and "timeout_ia_resultado" in log)
check("4) registro: NO guarda el texto del alumno", "SECRETO-DEL-ALUMNO-123" not in log and "casi siempre" not in log)
check("4) registro: hora de México", "(MX)" in log)
r = cli.get("/api/panel/registro")
check("4) descargar el registro sin sesión del panel: 401", r.status_code == 401)
r = cli.get("/api/panel/registro", headers={"X-Admin-Key": "k"})
check("4) descargar el registro con la clave", r.status_code == 200 and "error_interno" in r.text)

# 5) liga del formulario
vista = r2.json()["estado"]["resultado"]
check("5) con URL y campo: liga prellenada (y sin el usp viejo)",
      vista["formulario_url"] == f"https://docs.google.com/forms/d/e/ABC/viewform?usp=pp_url&entry.987654={codigo}", vista["formulario_url"])
m = M.Motor(A.PREGUNTAS, A.motor.almacen, {}, "Kai", "", formulario_url="https://x.test/form/viewform")
check("5) con URL sin campo: liga sin prellenar", m.url_formulario("VK-AAAAAA") == "https://x.test/form/viewform")
m = M.Motor(A.PREGUNTAS, A.motor.almacen, {}, "Kai", "")
check("5) sin URL: no hay botón", m.url_formulario("VK-AAAAAA") is None)

print("\nRESULTADO:", "TODO PASA" if not fallas else f"{len(fallas)} FALLA(S): {fallas}")
sys.exit(1 if fallas else 0)
