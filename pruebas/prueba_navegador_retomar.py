"""Prueba en navegador real (Edge, tamaño celular) de pausar y retomar.

Revisa que al recargar o al retomar con código NO se repitan el saludo de regreso ni la
tarjeta de la afirmación actual (bug visto en la captura del 7-dic).

Uso (con el servidor arriba):
  python prueba_navegador_retomar.py http://localhost:8765 <carpeta_capturas>
Requiere: pip install playwright (usa el Edge instalado: channel="msedge", no descarga navegadores).
"""

import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
URL, OUT = sys.argv[1], Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
CEL = dict(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
fallas = []


def check(nombre, ok, detalle=""):
    print(("PASA  " if ok else "FALLA ") + nombre + (f"  ({detalle})" if detalle else ""))
    if not ok:
        fallas.append(nombre)


def esperar_quieto(page):
    page.wait_for_function("() => !document.querySelector('.typing')")
    page.wait_for_timeout(300)


def conteos(page, numero):
    saludos = page.locator(".msg.agente", has_text="Qué bueno que regresaste").count()
    tarjetas = page.locator(".msg.pregunta .num", has_text=re.compile(rf"^Afirmación {numero} de 60$")).count()
    total_msgs = page.locator(".msg").count()
    return saludos, tarjetas, total_msgs


def boton(page, v):
    page.locator(".escala button").nth(v - 1).click()
    esperar_quieto(page)


def escribir(page, texto):
    page.fill("#input", texto)
    page.click("#send")
    esperar_quieto(page)


def capturar(page, nombre):
    page.evaluate("document.getElementById('chat').scrollTop = 1e9")
    page.wait_for_timeout(300)
    page.screenshot(path=str(OUT / nombre))


with sync_playwright() as p:
    nav = p.chromium.launch(channel="msedge", headless=True)

    # --- Celular A: empieza, contesta 4, recarga 2 veces (se retoma solo por localStorage) ---
    a = nav.new_context(**CEL).new_page()
    a.goto(URL)
    a.fill("#nombre", "Sofía")
    a.click("#empezar")
    a.wait_for_selector(".msg.pregunta")
    boton(a, 4)
    escribir(a, "3")
    escribir(a, "no entiendo")
    boton(a, 3)
    boton(a, 2)
    codigo = a.inner_text("#codigoTxt").strip()
    print("código de la sesión:", codigo)
    check("A: después de 4 respuestas muestra la afirmación 5 una vez", conteos(a, 5)[1] == 1, str(conteos(a, 5)))
    for i in (1, 2, 3):
        a.reload()
        a.wait_for_selector(".msg.pregunta")
        esperar_quieto(a)
        s, t, n = conteos(a, 5)
        check(f"A: recarga {i}: saludo 1 vez y afirmación 5 una vez", s == 1 and t == 1, f"saludos={s}, tarjetas={t}, mensajes={n}")
    capturar(a, "celular-test.png")

    # --- Celular A: contesta una más y pausa ---
    boton(a, 4)  # afirmación 5
    escribir(a, "luego sigo")
    check("A: al pausar muestra el código", codigo in a.inner_text("#log"))
    a.context.close()

    # --- Celular B (otro dispositivo, sin localStorage): retoma escribiendo el código ---
    b = nav.new_context(**CEL).new_page()
    b.goto(URL)
    b.fill("#codigoIn", codigo)
    b.click("#retomarBtn")
    b.wait_for_selector(".msg.pregunta")
    esperar_quieto(b)
    s, t, n = conteos(b, 6)
    # La 6 aparece 2 veces a propósito: antes del "luego sigo" y otra vez después del saludo de regreso.
    check("B: retomar con código: saludo 1 vez", s == 1, f"saludos={s}")
    check("B: afirmación 6: una antes de la pausa y una después del saludo (2), nunca seguidas", t == 2, f"tarjetas={t}")
    ultimos = b.locator(".msg").evaluate_all("els => els.slice(-2).map(e => e.className + '|' + e.innerText.slice(0, 40))")
    check("B: lo último es saludo y luego la afirmación 6", "agente" in ultimos[0] and "afirmación 6 de 60" in ultimos[1].lower(), str(ultimos))
    check("B: barra de avance 5 de 60", "5 de 60" in b.inner_text("#barraTxt"), b.inner_text("#barraTxt"))
    capturar(b, "celular-retomar-con-codigo.png")
    boton(b, 3)  # sigue contestando en el otro celular
    check("B: sigue contestando: ahora 6 de 60 y aparece la 7", "6 de 60" in b.inner_text("#barraTxt") and conteos(b, 7)[1] == 1)
    for i in (1, 2):
        b.reload()
        b.wait_for_selector(".msg.pregunta")
        esperar_quieto(b)
        s, t, n = conteos(b, 7)
        check(f"B: recarga {i}: saludo 1 vez y afirmación 7 una vez", s == 1 and t == 1, f"saludos={s}, tarjetas={t}")
    b.context.close()

    # --- Celular C: abre el enlace ?codigo= ---
    c = nav.new_context(**CEL).new_page()
    c.goto(f"{URL}/?codigo={codigo}")
    c.wait_for_selector(".msg.pregunta")
    esperar_quieto(c)
    s, t, n = conteos(c, 7)
    check("C: enlace con código: saludo 1 vez y afirmación 7 una vez", s == 1 and t == 1, f"saludos={s}, tarjetas={t}")
    c.context.close()

    # --- Celular D: doble clic rápido en Retomar (dos llamadas) ---
    d = nav.new_context(**CEL).new_page()
    d.goto(URL)
    d.fill("#codigoIn", codigo)
    d.evaluate("() => { const b = document.getElementById('retomarBtn'); b.click(); b.click(); }")
    d.wait_for_selector(".msg.pregunta")
    d.wait_for_timeout(1500)
    s, t, n = conteos(d, 7)
    check("D: doble clic en Retomar: se pinta una sola vez", s == 1 and t == 1, f"saludos={s}, tarjetas={t}")
    d.context.close()
    nav.close()

print("\nRESULTADO:", "TODO PASA" if not fallas else f"{len(fallas)} FALLA(S): {fallas}")
sys.exit(1 if fallas else 0)
