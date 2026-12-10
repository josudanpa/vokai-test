"""Corre una conversación de prueba completa contra el servidor local, como si fuera un alumno.

El alumno sigue un guion (guion-*.json): para cada afirmación tiene una lista de intentos
que se mandan en orden mientras el agente siga en esa afirmación. Si se acaban, manda el
número de "respaldo" con botón (queda marcado como forzado en el reporte).

Modos del servidor:
  gemini  -> todo automático (el servidor llama a Gemini).
  reglas  -> todo automático, sin IA.
  externo -> cuando el agente necesita a la IA, este programa se detiene y muestra el contexto;
             la interpretación (JSON) se entrega con:  correr_prueba.py responder <carpeta> <json|@archivo>

Uso:
  python correr_prueba.py iniciar <guion.json> <carpeta_salida> [--url http://localhost:8000]
  python correr_prueba.py responder <carpeta_salida> '<json>'
"""

import json
import sys
from pathlib import Path

import httpx

sys.stdout.reconfigure(encoding="utf-8")


def cargar_estado(carpeta: Path) -> dict:
    return json.loads((carpeta / "estado_driver.json").read_text(encoding="utf-8"))


def guardar_estado(carpeta: Path, st: dict) -> None:
    (carpeta / "estado_driver.json").write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def log(carpeta: Path, linea: str) -> None:
    with open(carpeta / "conversacion.md", "a", encoding="utf-8") as f:
        f.write(linea + "\n")


def mostrar(carpeta: Path, nuevos: list) -> None:
    for m in nuevos:
        if m["rol"] == "pregunta":
            log(carpeta, f"\n> **Afirmación {m['numero']} de {m['total']}** · {m['texto']}\n")
        elif m["rol"] == "sistema":
            log(carpeta, f"_{m['texto']}_\n")
        else:
            log(carpeta, "**Agente:** " + m["texto"].replace("\n\n", "\n\n    ") + "\n")


def siguiente_intento(st: dict, guion: dict, item: int, respondidas: list):
    k = str(item)
    usados = st["usados"].setdefault(k, 0)
    if item in respondidas:  # volvió a una afirmación ya contestada (corrección)
        cola = guion.get("correcciones", {}).get(k, [])
        u = st["usados_corr"].setdefault(k, 0)
        if u < len(cola):
            st["usados_corr"][k] += 1
            return cola[u], False
    else:
        cola = guion["por_item"].get(k, [{"valor": guion["respaldo"].get(k, guion["respaldo_general"])}])
        if usados < len(cola):
            st["usados"][k] += 1
            return cola[usados], False
    st["forzados"].append(item)
    return {"valor": guion["respaldo"].get(k, guion["respaldo_general"])}, True


def bucle(carpeta: Path, st: dict, data: dict) -> None:
    guion = json.loads(Path(st["guion"]).read_text(encoding="utf-8"))
    c = httpx.Client(base_url=st["url"], timeout=120)
    while True:
        e = data["estado"]
        if data.get("esperando_ia"):
            (carpeta / "pendiente_ia.txt").write_text(data["contexto"], encoding="utf-8")
            st["tipo_ia"] = data.get("tipo_ia", "turno")
            guardar_estado(carpeta, st)
            if st["tipo_ia"] == "resultado":
                print('=== ESPERANDO IA: MENSAJE DEL RESULTADO (formato {"mensaje": "..."}; reglas en '
                      "prompt-resultado.md). Responde con: responder <carpeta> '<json>' ===")
            else:
                print("=== ESPERANDO IA (contexto abajo). Responde con: responder <carpeta> '<json>' ===")
            print(data["contexto"])
            return
        if e["estado"] == "completo":
            st["terminado"] = True
            guardar_estado(carpeta, st)
            res = Path(st["data_dir"]) / "resultados" / f"{e['codigo']}.json"
            if res.exists():
                (carpeta / "respuestas.json").write_text(res.read_text(encoding="utf-8"), encoding="utf-8")
            if e.get("resultado"):
                mostrar_resultado(carpeta, e["resultado"])
            print(f"=== TERMINADO: {e['contestadas']} de {e['total']}. Forzados: {st['forzados']} ===")
            return
        if e["estado"] == "revision":
            # 9-dic: al contestar la 60 se abre la revisión. El guion puede cambiar respuestas aquí
            # ("revision_cambios": {"12": 2}) y después toca "Enviar y ver mi resultado".
            if not st.get("en_revision"):
                st["en_revision"] = True
                log(carpeta, f"\n_(Pantalla de revisión: las {e['total']} afirmaciones con su respuesta y botones 1-5.)_\n")
                for k, v in guion.get("revision_cambios", {}).items():
                    rc = c.post("/api/revision/cambiar", json={"sesion_id": st["sesion_id"], "item": int(k), "valor": v})
                    rc.raise_for_status()
                    log(carpeta, f"**Alumno (revisión):** cambia la afirmación {k} a {v}\n")
            log(carpeta, "**Alumno:** [Enviar y ver mi resultado]\n")
            r = c.post("/api/enviar", json={"sesion_id": st["sesion_id"]})
            r.raise_for_status()
            data = r.json()
            mostrar(carpeta, data["nuevos"])
            continue
        item = e["actual"]["item"]
        # pausa programada: el alumno se va y regresa con su código
        pausa = guion.get("pausa")
        if pausa and not st.get("pauso") and item == pausa["item"]:
            st["pauso"] = True
            log(carpeta, f"**Alumno:** {pausa['mensaje']}\n")
            st["turnos"] += 1
            data = c.post("/api/mensaje", json={"sesion_id": st["sesion_id"], "texto": pausa["mensaje"]}).json()
            mostrar(carpeta, data["nuevos"])
            if data.get("esperando_ia"):
                st["retomar_despues"] = True
                continue
            data = retomar(carpeta, st, c)
            continue
        if st.pop("retomar_despues", False):
            data = retomar(carpeta, st, c)
            continue
        intento, forzado = siguiente_intento(st, guion, item, e.get("respondidas", []))
        if isinstance(intento, dict):
            cuerpo = {"sesion_id": st["sesion_id"], "valor": intento["valor"], "item_actual": item}
            visible = f"[botón {intento['valor']}]" + (" (respaldo: el guion se quedó sin intentos)" if forzado else "")
        else:
            cuerpo = {"sesion_id": st["sesion_id"], "texto": intento, "item_actual": item}
            visible = intento
        log(carpeta, f"**Alumno:** {visible}\n")
        st["turnos"] += 1
        r = c.post("/api/mensaje", json=cuerpo)
        r.raise_for_status()
        data = r.json()
        mostrar(carpeta, data["nuevos"])


def mostrar_resultado(carpeta: Path, r: dict) -> None:
    """Lo que ve el alumno en la pantalla de resultado (texto plano para el reporte)."""
    log(carpeta, "\n---\n## Pantalla de resultado\n")
    log(carpeta, "**Mensaje de Kai:** " + r["mensaje"] + "\n")
    log(carpeta, "**Intereses** (los 3 más fuertes: " + " · ".join(r["top_intereses"]) + ")\n")
    for i in sorted(r["riasec"], key=lambda x: -x["promedio"]):
        marca = "**" if i["destacado"] else ""
        log(carpeta, f"- {marca}{i['nombre']}{marca} ({i['lema']}): {i['nivel']}, barra {i['porcentaje']}%")
    log(carpeta, "\n**Top 3 áreas**\n")
    for a in r["top3"]:
        log(carpeta, f"{a['lugar']}. **{a['area']}** · afinidad {a['afinidad_texto']}  \n"
                     f"   Carreras: {a['carreras']}  \n"
                     f"   Pública: {a['oferta_publica']} · Privada: {a['oferta_privada']}  \n"
                     f"   Por qué: {a['justificacion_alumno']}\n")
    if r["fortalezas"]:
        log(carpeta, "**" + r["fortalezas_titulo"] + ":** " + " / ".join(r["fortalezas"]) + "\n")
    log(carpeta, "_Aviso: " + r["aviso"] + "_\n")


def retomar(carpeta: Path, st: dict, c: httpx.Client) -> dict:
    log(carpeta, f"\n---\n_(El alumno cerró la página. Más tarde abre el test en otro dispositivo y escribe su código {st['codigo']} en \"Retomar\".)_\n")
    data = c.post("/api/retomar", json={"codigo": st["codigo"]}).json()
    mostrar(carpeta, data["nuevos"])
    return data


def main():
    cmd = sys.argv[1]
    if cmd == "iniciar":
        guion_p, carpeta = Path(sys.argv[2]).resolve(), Path(sys.argv[3])
        url = sys.argv[sys.argv.index("--url") + 1] if "--url" in sys.argv else "http://localhost:8000"
        data_dir = sys.argv[sys.argv.index("--data") + 1] if "--data" in sys.argv else "data"
        carpeta.mkdir(parents=True, exist_ok=True)
        (carpeta / "conversacion.md").write_text("", encoding="utf-8")
        guion = json.loads(guion_p.read_text(encoding="utf-8"))
        c = httpx.Client(base_url=url, timeout=60)
        salud = c.get("/health").json()
        data = c.post("/api/sesion", json={"nombre": guion.get("nombre_alumno", "")}).json()
        e = data["estado"]
        st = {"guion": str(guion_p), "url": url, "data_dir": data_dir, "sesion_id": e["sesion_id"],
              "codigo": e["codigo"], "usados": {}, "usados_corr": {},
              "forzados": [], "turnos": 0, "modo_ia": salud["ia"], "modelo": salud.get("modelo")}
        log(carpeta, f"# Prueba: {guion['titulo']}\n\nModo de IA del servidor: **{salud['ia']}**"
                     f"{' · modelo ' + salud['modelo'] if salud.get('modelo') else ''} · código {e['codigo']}\n\n"
                     f"_El alumno empieza escribiendo su nombre en la pantalla de inicio: {guion.get('nombre_alumno') or '(vacío)'}_\n")
        mostrar(carpeta, data["nuevos"])
        bucle(carpeta, st, data)
    elif cmd == "responder":
        carpeta = Path(sys.argv[2])
        st = cargar_estado(carpeta)
        crudo = sys.argv[3]
        if crudo.startswith("@"):
            crudo = Path(crudo[1:]).read_text(encoding="utf-8")
        c = httpx.Client(base_url=st["url"], timeout=60)
        r = c.post("/api/_externo/responder", json={"sesion_id": st["sesion_id"], "respuesta": crudo})
        r.raise_for_status()
        data = r.json()
        interp = data.get("interpretacion", {})
        if st.get("tipo_ia") == "resultado":
            if interp.get("mensaje_resultado"):
                estado = "aceptado"
            else:
                estado = f"rechazado ({interp.get('rechazado')}), se usa el texto fijo"
            log(carpeta, f"<sub>IA → mensaje del resultado: {estado}</sub>\n")
        else:
            log(carpeta, f"<sub>IA → `{json.dumps({k: interp.get(k) for k in ('accion', 'valor', 'item')}, ensure_ascii=False)}`</sub>\n")
        mostrar(carpeta, data["nuevos"])
        bucle(carpeta, st, data)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
