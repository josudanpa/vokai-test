"""Prueba del panel /panel en navegador real (Edge), escritorio y celular, con capturas.

Uso: python prueba_navegador_panel.py <url> <ADMIN_KEY> <carpeta_capturas>
(usar con datos sintéticos de generar_datos_panel.py; la prueba marca y desmarca un alumno como prueba)
"""

import sys
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
URL, CLAVE, OUT = sys.argv[1], sys.argv[2], Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
fallas = []


def check(nombre, ok, detalle=""):
    print(("PASA  " if ok else "FALLA ") + nombre + (f"  ({detalle})" if detalle else ""))
    if not ok:
        fallas.append(nombre)


def api_datos(**q):
    c = httpx.Client(base_url=URL)
    c.post("/api/panel/entrar", json={"clave": CLAVE})
    return c.get("/api/panel/datos", params=q).json()


def tarjeta(page, i):
    return page.locator("#tarjetas .tarjeta .n").nth(i).inner_text().strip()


def entrar(page):
    page.goto(f"{URL}/panel")
    page.wait_for_selector("#clave")
    page.fill("#clave", CLAVE)
    page.click("#fLogin button")
    page.wait_for_selector("#tarjetas .tarjeta")
    page.wait_for_timeout(300)


with sync_playwright() as p:
    nav = p.chromium.launch(channel="msedge", headless=True)

    # ---------------- escritorio ----------------
    ctx = nav.new_context(viewport={"width": 1366, "height": 900})
    pg = ctx.new_page()
    pg.goto(f"{URL}/panel")
    pg.wait_for_selector("#clave")
    check("sin sesión muestra la pantalla de acceso", pg.locator("#vLogin").is_visible())
    pg.screenshot(path=str(OUT / "panel-acceso.png"))
    pg.fill("#clave", "clave-equivocada")
    pg.click("#fLogin button")
    pg.wait_for_timeout(500)
    check("clave incorrecta: mensaje y no entra", "incorrecta" in pg.inner_text("#eLogin") and not pg.locator("#vApp").is_visible())
    entrar(pg)
    check("con la clave correcta entra al panel", pg.locator("#vApp").is_visible())
    check("la cookie no se puede leer desde la página (HttpOnly)", "vokai_panel" not in pg.evaluate("document.cookie"))
    check("la clave no queda en la URL", CLAVE not in pg.url)
    d = api_datos()
    r = d["resumen"]
    check("tarjetas = API (iniciados, terminados, en curso, abandonados)",
          [tarjeta(pg, i) for i in range(4)] == [str(r["iniciados"]), str(r["terminados"]), str(r["en_curso"]), str(r["abandonados"])],
          str([tarjeta(pg, i) for i in range(4)]))
    check("tabla con un renglón por alumno", pg.locator("tr.fila").count() == len(d["alumnos"]), str(pg.locator("tr.fila").count()))
    check("60 afirmaciones en el promedio por afirmación", pg.locator("#gItems .item").count() == 60)
    check("alfa por escala (8)", pg.locator("#gAlfa > div").count() == 8)
    pg.screenshot(path=str(OUT / "panel-escritorio-resumen.png"))
    pg.locator("section.caja").nth(1).screenshot(path=str(OUT / "panel-escritorio-dimensiones.png"))
    pg.select_option("#fOrdenItems", "alto")
    pg.locator("section.caja").nth(2).screenshot(path=str(OUT / "panel-escritorio-afirmaciones.png"))
    # pruebas visibles / ocultas
    pg.uncheck("#fPruebas")
    pg.wait_for_timeout(700)
    d2 = api_datos(pruebas=1)
    check("al mostrar pruebas sube el total", tarjeta(pg, 0) == str(d2["resumen"]["iniciados"]) and d2["resumen"]["iniciados"] > r["iniciados"],
          f"{tarjeta(pg, 0)} vs {r['iniciados']}")
    pg.fill("#fBuscar", "prueba")
    pg.wait_for_timeout(900)
    n_pruebas = pg.locator("tr.fila").count()
    check("buscar 'prueba' con pruebas visibles encuentra las de prueba", n_pruebas >= 6, str(n_pruebas))
    pg.fill("#fBuscar", "")
    pg.check("#fPruebas")
    pg.wait_for_timeout(700)
    # filtros de estado
    pg.select_option("#fEstado", "abandonado")
    pg.wait_for_timeout(700)
    check("filtro 'Abandonados' = API", tarjeta(pg, 0) == str(api_datos(estado="abandonado")["resumen"]["iniciados"]))
    pg.select_option("#fEstado", "")
    pg.wait_for_timeout(700)
    pg.locator("section.caja").nth(4).screenshot(path=str(OUT / "panel-escritorio-tabla.png"))
    # detalle de un alumno con alerta
    con_alerta = pg.locator("tr.fila", has=pg.locator(".alerta-mini")).first
    con_alerta.click()
    pg.wait_for_selector("#vDetalle:not(.oculto)")
    pg.wait_for_timeout(400)
    check("detalle: recuadro de alertas visible", pg.locator(".alertas").is_visible())
    check("detalle: 60 respuestas", pg.locator("table.resp tbody tr").count() == 60)
    pg.locator("#bCerrar").click()
    # detalle de un terminado con texto escrito
    term = pg.locator("tr.fila", has=pg.locator(".estado.terminado")).first
    codigo = term.get_attribute("data-c")
    term.click()
    pg.wait_for_selector("#vDetalle:not(.oculto)")
    pg.wait_for_timeout(400)
    check("detalle: lo que vio el alumno + 8 dimensiones con etiqueta del Excel + 15 áreas",
          pg.locator(".hoja .area").count() == 3 and pg.locator(".hoja table").first.locator("tbody tr").count() == 8
          and pg.locator(".hoja table").nth(1).locator("tbody tr").count() == 15)
    pg.screenshot(path=str(OUT / "panel-escritorio-detalle.png"))
    xls = pg.request.get(f"{URL}/api/panel/excel/{codigo}")
    check("botón Excel del cliente descarga un .xlsx", xls.status == 200 and xls.body()[:2] == b"PK", f"{xls.status}")
    csvr = pg.request.get(f"{URL}/api/panel/exportar.csv")
    check("CSV de la tabla descarga", csvr.status == 200 and csvr.text().count("\n") == len(d["alumnos"]) + 1)
    # marcar como prueba y desmarcar
    pg.check("#dPrueba")
    pg.wait_for_timeout(900)
    check("marcar 'Es prueba' lo saca de los números", tarjeta(pg, 0) == str(r["iniciados"] - 1), tarjeta(pg, 0))
    pg.uncheck("#dPrueba")
    pg.wait_for_timeout(900)
    check("desmarcarlo lo regresa", tarjeta(pg, 0) == str(r["iniciados"]), tarjeta(pg, 0))
    pg.locator("#bCerrar").click()
    pg.click("#bSalir")
    pg.wait_for_selector("#vLogin:not(.oculto)")
    check("Salir: regresa a la pantalla de acceso y la API ya no responde",
          pg.request.get(f"{URL}/api/panel/datos").status == 401)
    ctx.close()

    # ---------------- celular ----------------
    ctx = nav.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
    pg = ctx.new_page()
    entrar(pg)
    pg.screenshot(path=str(OUT / "panel-celular-resumen.png"))
    pg.locator("section.caja").nth(0).screenshot(path=str(OUT / "panel-celular-conjunto.png"))
    pg.locator("section.caja").nth(4).scroll_into_view_if_needed()
    pg.wait_for_timeout(300)
    pg.screenshot(path=str(OUT / "panel-celular-tabla.png"))
    pg.locator("tr.fila", has=pg.locator(".estado.terminado")).first.click()
    pg.wait_for_selector("#vDetalle:not(.oculto)")
    pg.wait_for_timeout(400)
    pg.screenshot(path=str(OUT / "panel-celular-detalle.png"))
    ancho = pg.evaluate("document.documentElement.scrollWidth")
    check("celular: sin desbordamiento horizontal", ancho <= 392, str(ancho))
    ctx.close()
    nav.close()

print("\nRESULTADO:", "TODO PASA" if not fallas else f"{len(fallas)} FALLA(S): {fallas}")
sys.exit(1 if fallas else 0)
