"""9-dic · Corregir respuestas antes de enviar, en navegador real (Edge, celular 390x844).

Contesta las 60, cambia una con "Regresar a la anterior", cambia otra en la revisión, sale y vuelve (retomar en
revisión), envía y comprueba que el resultado, el JSON, el CSV y el Excel del cliente salgan con los valores
cambiados y que después de enviar ya no se pueda cambiar nada. Toma capturas.

Uso (servidor con ADMIN_KEY y, para ver el botón del formulario, FORMULARIO_URL + FORMULARIO_CAMPO_CODIGO):
  python prueba_navegador_corregir.py <url> <ADMIN_KEY> <carpeta_capturas>
"""

import csv
import io
import json
import sys
from pathlib import Path

import httpx
import openpyxl
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import resultados as R  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
URL, CLAVE, OUT = sys.argv[1], sys.argv[2], Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
CEL = dict(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
GUION = json.loads((Path(__file__).parent / "guion-cooperador.json").read_text(encoding="utf-8"))
VAL = {int(k): v for k, v in GUION["respaldo"].items()}
CON_BOTON, NUEVO_BOTON = 5, (4 if VAL[5] != 4 else 2)  # la 5 se cambia con "Regresar a la anterior"
EN_REVISION, NUEVO_REV = 12, 5 if VAL[12] != 5 else 1                                    # la 12 se cambia en la revisión
fallas = []


def check(nombre, ok, detalle=""):
    print(("PASA  " if ok else "FALLA ") + nombre + (f"  ({detalle})" if detalle else ""))
    if not ok:
        fallas.append(nombre)


def quieto(pg):
    pg.wait_for_function("() => !document.querySelector('.typing') && !document.querySelector('.escala button:disabled')")


def ultima_tarjeta(pg):
    return int(pg.locator(".msg.pregunta").last.get_attribute("data-item"))


def tocar(pg, v):
    pg.locator(".escala button").nth(v - 1).click()
    quieto(pg)


with sync_playwright() as p:
    nav = p.chromium.launch(channel="msedge", headless=True)
    ctx = nav.new_context(**CEL)
    pg = ctx.new_page()
    pg.goto(URL)
    pg.fill("#nombre", "Citlali")
    pg.click("#empezar")
    pg.wait_for_selector(".msg.pregunta")
    check("en la afirmación 1 no hay botón de regresar", pg.locator(".btn-regresar").count() == 0)
    for i in range(1, 6):
        tocar(pg, VAL[i])
    check("en la tarjeta 6 aparece el botón, una sola vez", pg.locator(".btn-regresar").count() == 1 and ultima_tarjeta(pg) == 6)
    pg.locator(".msg.pregunta").last.scroll_into_view_if_needed()
    pg.screenshot(path=str(OUT / "celular-regresar.png"))
    pg.click(".btn-regresar")
    quieto(pg)
    check("'Regresar' muestra otra vez la 5", ultima_tarjeta(pg) == CON_BOTON)
    tocar(pg, NUEVO_BOTON)
    check("después de cambiarla sigue en la 6 (no se salta ninguna)", ultima_tarjeta(pg) == 6, str(ultima_tarjeta(pg)))
    codigo = pg.inner_text("#codigoTxt").strip()
    for i in range(6, 61):
        check_item = ultima_tarjeta(pg)
        if check_item != i:
            check(f"la tarjeta en pantalla es la {i}", False, str(check_item))
            break
        tocar(pg, VAL[i])
    pg.wait_for_selector("#revision")
    pg.wait_for_timeout(500)
    check("al contestar la 60 aparece la revisión (no el resultado)", pg.locator("#resultado").count() == 0 and pg.locator(".rev-item").count() == 60)
    check("en la revisión no está la caja de texto ni los botones del chat", not pg.locator("#input").is_visible() and not pg.locator(".escala").is_visible())
    check("la revisión muestra la 5 con el valor corregido",
          pg.locator(f'.rev-item[data-item="{CON_BOTON}"] .chip-v[aria-pressed="true"]').inner_text() == str(NUEVO_BOTON))
    pg.locator("#revision").scroll_into_view_if_needed()
    pg.evaluate("document.getElementById('revision').scrollIntoView()")
    pg.wait_for_timeout(300)
    pg.screenshot(path=str(OUT / "celular-revision.png"))
    fila = pg.locator(f'.rev-item[data-item="{EN_REVISION}"]')
    fila.scroll_into_view_if_needed()
    fila.locator(f'.chip-v[data-v="{NUEVO_REV}"]').click()
    pg.wait_for_function(f"() => document.querySelector('.rev-item[data-item=\"{EN_REVISION}\"] .rev-ok').textContent.includes('Guardado')")
    pg.screenshot(path=str(OUT / "celular-revision-cambio.png"))
    # salir y volver estando en revisión (mismo celular: se retoma solo)
    pg.reload()
    pg.wait_for_selector("#revision")
    pg.wait_for_timeout(400)
    check("al volver sigue en la revisión", pg.locator("#resultado").count() == 0 and pg.locator(".rev-item").count() == 60)
    check("al volver, la 12 conserva el cambio de la revisión",
          pg.locator(f'.rev-item[data-item="{EN_REVISION}"] .chip-v[aria-pressed="true"]').inner_text() == str(NUEVO_REV))
    pg.evaluate("window.scrollTo(0, 0); document.getElementById('chat').scrollTop = 1e9")
    pg.wait_for_timeout(300)
    pg.screenshot(path=str(OUT / "celular-revision-enviar.png"))
    # otro celular con el código: también cae en la revisión
    otro = nav.new_context(**CEL).new_page()
    otro.goto(f"{URL}/?codigo={codigo}")
    otro.wait_for_selector("#revision")
    check("con el código en otro celular también cae en la revisión", otro.locator(".rev-item").count() == 60)
    otro.context.close()
    # enviar
    pg.once("dialog", lambda d: d.accept())
    pg.click("#btnEnviar")
    pg.wait_for_selector("#resultado")
    pg.wait_for_timeout(600)
    check("al enviar sale el resultado y desaparece la revisión", pg.locator("#revision").count() == 0)
    form = pg.locator("#btnFormulario")
    if form.count():
        href = form.get_attribute("href")
        check("botón del formulario con el código prellenado", codigo in href and "usp=pp_url" in href, href)
        check("el botón del formulario abre en otra pestaña", form.get_attribute("target") == "_blank")
        form.scroll_into_view_if_needed()
        pg.wait_for_timeout(300)
        pg.screenshot(path=str(OUT / "celular-resultado-formulario.png"))
    else:
        check("botón del formulario (servidor sin FORMULARIO_URL)", False)
    pg.evaluate("document.getElementById('resultado').scrollIntoView()")
    pg.wait_for_timeout(300)
    pg.screenshot(path=str(OUT / "celular-resultado-9dic.png"))
    ctx.close()
    nav.close()

# ---- lo guardado ----
c = httpx.Client(base_url=URL, timeout=60, headers={"X-Admin-Key": CLAVE})
j = c.get(f"/api/admin/resultado/{codigo}").json()
r5, r12 = j["respuestas"][str(CON_BOTON)], j["respuestas"][str(EN_REVISION)]
check("JSON: la 5 quedó con el valor del botón 'Regresar', como corrección",
      r5["valor"] == NUEVO_BOTON and r5["correcciones"] == 1 and r5["valor_anterior"] == VAL[CON_BOTON],
      f"{r5['valor']}, correcciones {r5['correcciones']}, antes {r5['valor_anterior']}")
check("JSON: la 12 quedó con el valor de la revisión, como corrección",
      r12["valor"] == NUEVO_REV and r12["como_se_obtuvo"] == "revision" and r12["valor_anterior"] == VAL[EN_REVISION])
finales = dict(VAL)
finales[CON_BOTON], finales[EN_REVISION] = NUEVO_BOTON, NUEVO_REV
check("JSON: las otras 58 iguales a lo que se tocó", j["valores_en_orden"] == [finales[i] for i in range(1, 61)])
esperado = R.calcular(finales, R.Parametros(Path(__file__).resolve().parent.parent / "parametros"))
calc = j["resultado"]["calculo"]
check("el resultado se calculó con los valores cambiados",
      [t["area"] for t in calc["top3"]] == [t["area"] for t in esperado["top3"]]
      and all(abs(calc["dimensiones"][k]["promedio"] - esperado["dimensiones"][k]["promedio"]) < 1e-12 for k in esperado["dimensiones"]))
check("estado completo con fecha de envío", j["estado"] == "completo" and j["fin"])
fila = next(x for x in csv.DictReader(io.StringIO(c.get("/api/admin/exportar.csv").text.lstrip("﻿"))) if x["codigo"] == codigo)
check("CSV con los valores cambiados", fila[f"r{CON_BOTON}"] == str(NUEVO_BOTON) and fila[f"r{EN_REVISION}"] == str(NUEVO_REV))
xls = c.get(f"/api/panel/excel/{codigo}")
ws = openpyxl.load_workbook(io.BytesIO(xls.content))["Cuestionario"]
check("Excel del cliente con los valores cambiados",
      ws.cell(CON_BOTON + 4, 5).value == NUEVO_BOTON and ws.cell(EN_REVISION + 4, 5).value == NUEVO_REV)
sid = j["sesion_id"]
r = httpx.post(f"{URL}/api/revision/cambiar", json={"sesion_id": sid, "item": 1, "valor": 1})
check("después de enviar ya no se puede cambiar (409)", r.status_code == 409, str(r.status_code))
r = httpx.post(f"{URL}/api/anterior", json={"sesion_id": sid})
check("después de enviar no se puede regresar (409)", r.status_code == 409, str(r.status_code))
r = httpx.post(f"{URL}/api/mensaje", json={"sesion_id": sid, "valor": 1})
check("después de enviar un mensaje no cambia nada", c.get(f"/api/admin/resultado/{codigo}").json()["valores_en_orden"] == j["valores_en_orden"])
print(f"código: {codigo}")
print("\nRESULTADO:", "TODO PASA" if not fallas else f"{len(fallas)} FALLA(S): {fallas}")
sys.exit(1 if fallas else 0)
