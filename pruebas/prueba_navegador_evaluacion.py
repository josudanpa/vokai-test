"""10-dic · Evaluación del cliente antes del PDF, en navegador real (Edge, celular 390x844).

Termina un test, ve el resultado completo, comprueba que el PDF está bloqueado (botón e impresión), que no se
puede enviar la evaluación incompleta, la contesta, comprueba que el PDF se activa (y que intenta abrirse solo),
retoma con y sin evaluación, y una sesión vieja ya terminada. Revisa panel, CSV, JSON, Excel por alumno y que el
comentario no llegue al registro técnico. Toma capturas.

Uso: python prueba_navegador_evaluacion.py <url> <ADMIN_KEY> <DATA_DIR> <carpeta_capturas> [codigo_sesion_vieja]
"""

import csv
import io
import json
import sys
from pathlib import Path

import httpx
import openpyxl
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
URL, CLAVE, DATA, OUT = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
VIEJA = sys.argv[5] if len(sys.argv) > 5 else ""
OUT.mkdir(parents=True, exist_ok=True)
CEL = dict(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
COMENTARIO = "Agregaría preguntas sobre deportes (PRUEBA-EVAL-789)"
fallas = []


def check(nombre, ok, detalle=""):
    print(("PASA  " if ok else "FALLA ") + nombre + (f"  ({detalle})" if detalle else ""))
    if not ok:
        fallas.append(nombre)


def terminado_por_api(nombre: str) -> str:
    """Un test terminado (60 respuestas + revisión + enviar) por la API; regresa el código."""
    c = httpx.Client(base_url=URL, timeout=60)
    e = c.post("/api/sesion", json={"nombre": nombre}).json()["estado"]
    sid, codigo = e["sesion_id"], e["codigo"]
    v = 0
    while e["estado"] == "en_curso":
        v = v % 5 + 1
        e = c.post("/api/mensaje", json={"sesion_id": sid, "valor": v, "item_actual": e["actual"]["item"]}).json()["estado"]
    c.post("/api/enviar", json={"sesion_id": sid}).raise_for_status()
    return codigo


def impresion_muestra_resultado(pg) -> bool:
    """¿La versión impresa mostraría el resultado? (estilos de impresión aplicados)"""
    pg.emulate_media(media="print")
    vis = pg.evaluate("getComputedStyle(document.getElementById('resultado')).display !== 'none'")
    aviso = pg.evaluate("getComputedStyle(document.getElementById('avisoImpresion')).display !== 'none'")
    pg.emulate_media(media="screen")
    return vis and not aviso


def abrir(nav, codigo):
    pg = nav.new_context(**CEL).new_page()
    pg.goto(f"{URL}/?codigo={codigo}")
    pg.wait_for_selector("#resultado")
    pg.wait_for_timeout(600)
    pg.evaluate("window.__impresiones = 0; window.print = () => { window.__impresiones++; }; 0")
    return pg


codigo = terminado_por_api("Ximena")
otro = terminado_por_api("Diego")
with sync_playwright() as p:
    nav = p.chromium.launch(channel="msedge", headless=True)
    pg = abrir(nav, codigo)
    check("ve su resultado completo (intereses y 3 áreas)", pg.locator(".int").count() == 6 and pg.locator(".area").count() == 3)
    check("debajo, la evaluación", pg.locator("#evaluacion").is_visible() and pg.locator(".ev-preg").count() == 5)
    areas = pg.locator(".area h4").all_inner_texts()
    filas = [t.split(".", 1)[1].strip() for t in pg.locator(".ev-fila span").all_inner_texts()]
    check("la pregunta 4 tiene una fila por cada una de sus 3 áreas, con su nombre (sin 'Cuarta')", filas == areas, str(filas))
    check("PDF bloqueado, con el aviso", pg.locator("#guardarPdf").is_disabled() and "Contesta estas preguntas" in pg.inner_text("#pdfNota"))
    check("la impresión del navegador sale SIN resultado mientras no haya evaluación", not impresion_muestra_resultado(pg))
    pg.locator("#evaluacion").scroll_into_view_if_needed()
    pg.wait_for_timeout(300)
    pg.screenshot(path=str(OUT / "celular-evaluacion-pendiente.png"))
    # incompleta: no se puede enviar
    preg = pg.locator(".ev-preg[data-tipo='opcion']")
    preg.nth(0).locator(".ev-op").nth(1).click()
    preg.nth(1).locator(".ev-op").nth(0).click()
    preg.nth(2).locator(".ev-op").nth(1).click()
    pg.locator(".ev-fila").nth(0).locator(".ev-sn").nth(0).click()
    pg.locator(".ev-fila").nth(1).locator(".ev-sn").nth(1).click()
    check("con una fila de la 4 sin contestar, 'Enviar mi evaluación' sigue desactivado", pg.locator("#evEnviar").is_disabled())
    pg.locator(".ev-fila").nth(2).locator(".ev-sn").nth(0).click()
    check("con 1, 2, 3 y las 3 filas de la 4, se activa (la 5 es opcional)", not pg.locator("#evEnviar").is_disabled())
    pg.fill("#evP5", COMENTARIO)
    pg.locator("#evEnviar").scroll_into_view_if_needed()
    pg.screenshot(path=str(OUT / "celular-evaluacion-contestada.png"))
    pg.click("#evEnviar")
    pg.wait_for_selector(".ev-gracias")
    pg.wait_for_timeout(1000)
    check("al enviarla: gracias + PDF activo y resaltado", not pg.locator("#guardarPdf").is_disabled()
          and "resaltado" in pg.get_attribute("#guardarPdf", "class") and pg.locator("#pdfNota").count() == 0)
    check("intenta abrir la descarga del PDF una vez", pg.evaluate("window.__impresiones") == 1, str(pg.evaluate("window.__impresiones")))
    check("ahora la impresión sí lleva el resultado", impresion_muestra_resultado(pg))
    pg.screenshot(path=str(OUT / "celular-evaluacion-gracias.png"))
    pg.click("#guardarPdf")
    check("el botón del PDF funciona", pg.evaluate("window.__impresiones") == 2)
    pg.context.close()

    # retomar CON evaluación: resultado y PDF directo
    pg = abrir(nav, codigo)
    check("retomar con evaluación: sin evaluación pendiente y PDF directo",
          pg.locator("#evaluacion").count() == 0 and not pg.locator("#guardarPdf").is_disabled() and impresion_muestra_resultado(pg))
    pg.context.close()
    # retomar SIN evaluación
    pg = abrir(nav, otro)
    check("retomar sin evaluación: resultado visible y evaluación pendiente",
          pg.locator(".area").count() == 3 and pg.locator("#evaluacion").is_visible() and pg.locator("#guardarPdf").is_disabled())
    pg.context.close()
    # sesión vieja (terminada antes de este cambio)
    if VIEJA:
        pg = abrir(nav, VIEJA)
        check("sesión vieja ya terminada: ve su resultado y la evaluación pendiente",
              pg.locator(".area").count() == 3 and pg.locator("#evaluacion").is_visible() and pg.locator("#guardarPdf").is_disabled())
        pg.locator(".ev-preg[data-tipo='opcion'] .ev-op:first-child").all()
        for q in pg.locator(".ev-preg[data-tipo='opcion']").all():
            q.locator(".ev-op").first.click()
        for f in pg.locator(".ev-fila").all():
            f.locator(".ev-sn").first.click()
        pg.click("#evEnviar")
        pg.wait_for_selector(".ev-gracias")
        check("…y puede contestarla y descargar", not pg.locator("#guardarPdf").is_disabled())
        pg.context.close()

    # panel: resumen de la evaluación (captura)
    pg = nav.new_context(viewport={"width": 1280, "height": 900}).new_page()
    pg.goto(f"{URL}/panel")
    pg.fill("#clave", CLAVE)
    pg.click("#fLogin button")
    pg.wait_for_selector("#gEval")
    pg.uncheck("#fPruebas")
    pg.wait_for_timeout(800)
    pg.locator("#secEval").screenshot(path=str(OUT / "panel-evaluacion.png"))
    check("panel: sección de evaluación con el comentario", COMENTARIO in pg.inner_text("#secEval"))
    nav.close()

# ---- lo guardado ----
c = httpx.Client(base_url=URL, timeout=60, headers={"X-Admin-Key": CLAVE})
j = c.get(f"/api/admin/resultado/{codigo}").json()
ev = j["evaluacion"]
check("JSON: evaluación con sus respuestas y fecha", ev and ev["p1"] == "Fáciles" and ev["p2"] == "Sí, mucho"
      and ev["p3"] == "Adecuado" and [x["respuesta"] for x in ev["p4"]] == ["Sí", "No", "Sí"] and ev["p5"] == COMENTARIO and ev["enviada_en"])
check("JSON: la 4 guarda el nombre del área tal como lo vio", [x["area"] for x in ev["p4"]] == areas)
d = c.get(f"/api/panel/alumno/{codigo}").json()
check("panel: el detalle trae la evaluación", d["evaluacion"]["p5"] == COMENTARIO)
dat = c.get("/api/panel/datos", params={"pruebas": 1}).json()["conjunto"]["evaluacion"]
check("panel: resumen cuenta la evaluación", dat["contestadas"] >= 1 and any(x["codigo"] == codigo for x in dat["comentarios"]))
fila = next(x for x in csv.DictReader(io.StringIO(c.get("/api/admin/exportar.csv").text.lstrip("﻿"))) if x["codigo"] == codigo)
check("CSV: columnas de la evaluación", fila["eval_p1"] == "Fáciles" and fila["eval_p4_lugar2_respuesta"] == "No"
      and fila["eval_p4_lugar1_area"] == areas[0] and fila["eval_p5"] == COMENTARIO)
wb = openpyxl.load_workbook(io.BytesIO(c.get(f"/api/panel/excel/{codigo}").content))
check("Excel por alumno: hoja 'Evaluación VOKai' al final, con sus respuestas, y las hojas del cliente intactas",
      wb.sheetnames[-1] == "Evaluación VOKai" and wb.sheetnames[:-1] == ["Cuestionario", "Resultados y Perfil", "Control Piloteo", "Matriz Carreras"]
      and COMENTARIO in [x.value for x in wb["Evaluación VOKai"]["B"]], str(wb.sheetnames))
log = (DATA / "logs" / "vokai.log").read_text(encoding="utf-8")
check("registro técnico: el evento sí, el comentario NO", '"evento": "evaluacion"' in log and "PRUEBA-EVAL-789" not in log)
print("\nRESULTADO:", "TODO PASA" if not fallas else f"{len(fallas)} FALLA(S): {fallas}")
sys.exit(1 if fallas else 0)
