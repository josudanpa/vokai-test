"""9-dic · Cortes de conexión a media prueba (lo que vieron José Ignacio y Alejandra: "No pude conectarme").

Levanta su propio servidor (modo reglas) para poder tirarlo y volverlo a levantar, y en un celular (Edge 390x844):
  1. 502 pasajero (como un reinicio del contenedor): la página reintenta sola y sigue.
  2. Respuesta perdida: el servidor SÍ guardó la respuesta pero el navegador no se enteró. El reintento no debe
     contestar la siguiente afirmación sin que el alumno la vea: se pone al día y muestra la que sigue.
  3. Reinicio del servidor a media respuesta (se cae y vuelve en ~3 s): sigue sin salir y entrar.
  4. Servidor caído un rato largo: mensaje amable; cuando vuelve, el alumno toca otra vez y sigue.
  5. Error interno (500) en una respuesta: la página se pone al día y el alumno vuelve a tocar.
Al final compara lo guardado: cada afirmación tocada tiene exactamente el valor tocado y ninguna se contestó sola.

Uso: python prueba_navegador_conexion.py <carpeta_datos_temporal> <carpeta_capturas>
"""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
DATA, OUT = Path(sys.argv[1]), Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
PUERTO = 8781
URL = f"http://127.0.0.1:{PUERTO}"  # en Windows, localhost tarda el doble en fallar
APP_DIR = Path(__file__).resolve().parent.parent
CEL = dict(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
fallas = []
tocadas = {}  # afirmación -> valor que el alumno tocó (lo que debe quedar guardado)
servidor = None


def check(nombre, ok, detalle=""):
    print(("PASA  " if ok else "FALLA ") + nombre + (f"  ({detalle})" if detalle else ""))
    if not ok:
        fallas.append(nombre)


def levantar():
    global servidor
    env = {**os.environ, "IA_MODO": "reglas", "DATA_DIR": str(DATA), "RATE_LIMIT_PER_10MIN": "100000", "ADMIN_KEY": "k"}
    servidor = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--port", str(PUERTO)], cwd=APP_DIR, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        try:
            if httpx.get(URL + "/health", timeout=1).status_code == 200:
                return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError("no levantó el servidor")


def tirar():
    servidor.kill()
    servidor.wait()


def quieto(pg):
    pg.wait_for_function("() => !document.querySelector('.typing') && !document.querySelector('.escala button:disabled')", timeout=60000)


def tarjeta(pg):
    return int(pg.locator(".msg.pregunta").last.get_attribute("data-item"))


def guardadas(sid):
    s = json.loads((DATA / "sesiones" / f"{sid}.json").read_text(encoding="utf-8"))
    return {int(k): v["valor"] for k, v in s["respuestas"].items()}


def tocar(pg, v):
    item = tarjeta(pg)
    tocadas[item] = v
    pg.locator(".escala button").nth(v - 1).click()
    quieto(pg)
    return item


levantar()
try:
    with sync_playwright() as p:
        nav = p.chromium.launch(channel="msedge", headless=True)
        pg = nav.new_context(**CEL).new_page()
        pg.goto(URL)
        pg.fill("#nombre", "José Ignacio")
        pg.click("#empezar")
        pg.wait_for_selector(".msg.pregunta")
        sid = pg.evaluate("localStorage.getItem('vokai-sesion')")
        for v in (4, 3, 5):
            tocar(pg, v)

        # 1) 502 pasajero en la primera llamada
        n = {"c": 0}

        def un_502(route):
            n["c"] += 1
            if n["c"] == 1:
                route.fulfill(status=502, body="Bad Gateway")
            else:
                route.continue_()
        pg.route("**/api/mensaje", un_502)
        item = tocar(pg, 2)
        pg.unroute("**/api/mensaje")
        check("1) 502 pasajero: reintenta sola y sigue en la siguiente", tarjeta(pg) == item + 1 and pg.locator(".aviso-conexion").count() == 0,
              f"tarjeta {tarjeta(pg)}")

        # 2) respuesta perdida: el servidor guardó, el navegador no se enteró
        m = {"c": 0}

        def perdida(route):
            m["c"] += 1
            if m["c"] == 1:
                route.fetch()            # llega al servidor y se guarda…
                route.abort("connectionreset")  # …pero la respuesta se pierde
            else:
                route.continue_()
        pg.route("**/api/mensaje", perdida)
        item = tocar(pg, 5)
        pg.unroute("**/api/mensaje")
        g = guardadas(sid)
        check("2) respuesta perdida: la respuesta quedó guardada una sola vez", g.get(item) == 5, str(g.get(item)))
        check("2) …y la siguiente NO se contestó sola", (item + 1) not in g)
        check("2) …y en pantalla está la siguiente, con aviso de que ya estamos al día",
              tarjeta(pg) == item + 1 and pg.locator(".aviso-conexion").count() >= 1, f"tarjeta {tarjeta(pg)}")
        pg.screenshot(path=str(OUT / "celular-conexion-al-dia.png"))

        # 3) reinicio rápido del servidor (como al publicar)
        def reinicio():
            tirar()
            time.sleep(1.5)
            levantar()
        h = threading.Thread(target=reinicio)
        h.start()
        time.sleep(0.3)
        item = tocar(pg, 1)
        h.join()
        quieto(pg)
        g = guardadas(sid)
        check("3) reinicio del servidor a media respuesta: se guardó y sigue sin salir y entrar",
              g.get(item) == 1 and tarjeta(pg) == item + 1, f"guardado {g.get(item)}, tarjeta {tarjeta(pg)}")

        # 4) servidor caído un rato largo
        tirar()
        actual = tarjeta(pg)
        pegados = pg.evaluate("[...document.querySelectorAll('.aviso-conexion')].filter(e => e.innerText.includes('Reconectando')).length")
        check("no queda ningún 'Reconectando…' pegado de antes", pegados == 0, str(pegados))
        t0 = time.time()
        pg.locator(".escala button").nth(3).click()
        pg.wait_for_function("() => [...document.querySelectorAll('.aviso-conexion')].some(e => e.innerText.includes('Reconectando'))", timeout=15000)
        check("4) …mientras reintenta, se ve 'Reconectando…'", True)
        pg.wait_for_selector(".aviso-conexion.error", timeout=60000)
        print(f"     (el mensaje final apareció a los {time.time() - t0:.1f} s)")
        txt = pg.locator(".aviso-conexion.error").last.inner_text()
        check("4) caído: mensaje amable para volver a tocar", "vuelve a tocar" in txt.lower(), txt)
        pg.screenshot(path=str(OUT / "celular-conexion-caida.png"))
        levantar()
        check("4) …la afirmación sigue en pantalla (no se perdió ni se saltó)", tarjeta(pg) == actual)
        item = tocar(pg, 4)
        check("4) …al volver el servidor, toca otra vez y sigue", guardadas(sid).get(item) == 4 and tarjeta(pg) == item + 1)

        # 5) error interno 500 (con detail) en una respuesta
        e = {"c": 0}

        def un_500(route):
            e["c"] += 1
            if e["c"] == 1:
                route.fulfill(status=500, content_type="application/json",
                              body=json.dumps({"detail": "Tuvimos un problema al guardar tu respuesta. Vuelve a tocarla, por favor."}))
            else:
                route.continue_()
        pg.route("**/api/mensaje", un_500)
        actual = tarjeta(pg)
        pg.locator(".escala button").nth(2).click()
        quieto(pg)
        pg.unroute("**/api/mensaje")
        check("5) error 500: se pone al día y deja la misma afirmación para volver a tocar",
              tarjeta(pg) == actual and actual not in guardadas(sid))
        item = tocar(pg, 3)
        check("5) …al volver a tocar, se guarda y sigue", guardadas(sid).get(item) == 3 and tarjeta(pg) == item + 1)
        nav.close()

    g = guardadas(sid)
    check("al final: lo guardado es exactamente lo que se tocó (sin respuestas de más ni de menos)", g == tocadas,
          f"guardado {g} / tocado {tocadas}")
    log = (DATA / "logs" / "vokai.log").read_text(encoding="utf-8") if (DATA / "logs" / "vokai.log").exists() else ""
    check("el registro en /data/logs existe", bool(log))
finally:
    try:
        tirar()
    except Exception:
        pass

print("\nRESULTADO:", "TODO PASA" if not fallas else f"{len(fallas)} FALLA(S): {fallas}")
sys.exit(1 if fallas else 0)
