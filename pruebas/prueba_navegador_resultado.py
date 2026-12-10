"""Prueba en navegador real (Edge) de la pantalla de resultado (fase 2).

1. Celular (390x844): contesta las 60 con botones (valores del guion cooperador), revisa la pantalla de resultado
   (6 intereses, 3 áreas, aviso, botón PDF), compara cada cifra/área contra /api/admin/resultado, prueba el botón
   de guardar (window.print) y toma capturas.
2. Otro celular: retoma con el código ya terminado -> ve su resultado una sola vez.
3. Alumno que terminó ANTES de la fase 2 (sesión vieja sin resultado): al volver con su código ve su resultado.
4. Escritorio (1280x900): captura de la misma pantalla y PDF de ejemplo (media print).

Uso: python prueba_navegador_resultado.py <url> <carpeta_capturas> <ADMIN_KEY> [codigo_sesion_vieja]
"""

import json
import sys
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")
URL, OUT, ADMIN = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
VIEJA = sys.argv[4] if len(sys.argv) > 4 else ""
OUT.mkdir(parents=True, exist_ok=True)
CEL = dict(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
GUION = json.loads((Path(__file__).parent / "guion-cooperador.json").read_text(encoding="utf-8"))
fallas = []
SIN_SCROLL = "html,body{height:auto!important} main{overflow:visible!important} footer{display:none!important}"


def check(nombre, ok, detalle=""):
    print(("PASA  " if ok else "FALLA ") + nombre + (f"  ({detalle})" if detalle else ""))
    if not ok:
        fallas.append(nombre)


def esperar_quieto(page):
    page.wait_for_function("() => !document.querySelector('.typing')")


def contestar_evaluacion(page):
    """10-dic: la evaluación del cliente desbloquea el PDF."""
    for preg in page.locator(".ev-preg[data-tipo='opcion']").all():
        preg.locator(".ev-op").first.click()
    for fila in page.locator(".ev-fila").all():
        fila.locator(".ev-sn").first.click()
    page.click("#evEnviar")
    page.wait_for_selector(".ev-gracias")
    page.wait_for_timeout(800)


def revisar_resultado(page, codigo, prefijo):
    adm = httpx.get(f"{URL}/api/admin/resultado/{codigo}", headers={"X-Admin-Key": ADMIN}).json()
    calc = adm["resultado"]["calculo"]
    sec = page.locator("#resultado")
    check(f"{prefijo}: hay UNA pantalla de resultado", page.locator("#resultado").count() == 1)
    check(f"{prefijo}: 6 intereses", sec.locator(".int").count() == 6)
    check(f"{prefijo}: 3 destacados", sec.locator(".int.destacado").count() == 3)
    check(f"{prefijo}: 3 áreas", sec.locator(".area").count() == 3)
    areas = sec.locator(".area h4").all_inner_texts()
    afin = sec.locator(".afin b").all_inner_texts()
    check(f"{prefijo}: áreas y orden = motor", areas == [t["area"] for t in calc["top3"]], f"{areas}")
    check(f"{prefijo}: afinidades = motor", afin == [t["afinidad_texto"] for t in calc["top3"]], f"{afin}")
    texto = sec.inner_text()
    for t in calc["top3"]:
        check(f"{prefijo}: carreras y oferta del área {t['lugar']}",
              t["carreras"] in texto and t["oferta_publica"] in texto and t["oferta_privada"] in texto)
    check(f"{prefijo}: aviso de orientación visible", sec.locator(".aviso-res").is_visible())
    prohibidas = [p for p in ("WAIS", "16PF", "Requiere Desarrollo", "Requiere desarrollo", "Alto / Superior", "CI ")
                  if p in texto]
    check(f"{prefijo}: sin etiquetas clínicas ni de prueba", not prohibidas, str(prohibidas))
    return calc


with sync_playwright() as p:
    nav = p.chromium.launch(channel="msedge", headless=True)

    # 1) celular: test completo con botones
    pg = nav.new_context(**CEL).new_page()
    pg.goto(URL)
    pg.fill("#nombre", GUION["nombre_alumno"])
    pg.click("#empezar")
    pg.wait_for_selector(".msg.pregunta")
    for i in range(1, 61):
        pg.locator(".escala button").nth(GUION["respaldo"][str(i)] - 1).click()
        esperar_quieto(pg)
    # 9-dic: al contestar la 60 aparece la revisión; el resultado sale al tocar "Enviar"
    pg.wait_for_selector("#revision")
    pg.once("dialog", lambda d: d.accept())
    pg.click("#btnEnviar")
    pg.wait_for_selector("#resultado")
    pg.wait_for_timeout(800)
    codigo = pg.inner_text("#codigoTxt").strip()
    print("código:", codigo)
    revisar_resultado(pg, codigo, "celular")
    check("celular: botones y caja de texto ocultos al terminar", not pg.locator(".escala").is_visible())
    pg.evaluate("window.__imprimio = false; window.print = () => { window.__imprimio = true; }")
    check("celular: el PDF está bloqueado hasta contestar la evaluación", pg.locator("#guardarPdf").is_disabled())
    contestar_evaluacion(pg)
    pg.evaluate("window.__imprimio = false")
    pg.click("#guardarPdf")
    check("celular: el botón 'Guardar mi resultado' abre imprimir/guardar PDF", pg.evaluate("window.__imprimio"))
    pg.evaluate("document.getElementById('resultado').scrollIntoView()")
    pg.wait_for_timeout(400)
    pg.screenshot(path=str(OUT / "celular-resultado.png"))  # lo que ve al terminar (primera pantalla)
    pg.add_style_tag(content=SIN_SCROLL)
    pg.locator("#resultado").screenshot(path=str(OUT / "celular-resultado-completo.png"))
    pg.context.close()

    # 2) otro celular: retoma con el código de un test terminado
    b = nav.new_context(**CEL).new_page()
    b.goto(URL)
    b.fill("#codigoIn", codigo)
    b.click("#retomarBtn")
    b.wait_for_selector("#resultado")
    b.wait_for_timeout(500)
    revisar_resultado(b, codigo, "retomar terminado")
    b.context.close()

    # 3) alumno que terminó antes de la fase 2
    if VIEJA:
        c = nav.new_context(**CEL).new_page()
        c.goto(f"{URL}/?codigo={VIEJA}")
        c.wait_for_selector("#resultado", timeout=15000)
        c.wait_for_timeout(500)
        revisar_resultado(c, VIEJA, "sesión vieja (fase 1)")
        c.context.close()

    # 4) escritorio + PDF de ejemplo
    d = nav.new_context(viewport={"width": 1280, "height": 900}).new_page()
    d.goto(f"{URL}/?codigo={codigo}")
    d.wait_for_selector("#resultado")
    d.wait_for_timeout(500)
    d.add_style_tag(content=SIN_SCROLL)
    d.locator("#resultado").screenshot(path=str(OUT / "escritorio-resultado.png"))
    d.emulate_media(media="print")
    d.pdf(path=str(OUT / "resultado-ejemplo.pdf"), format="Letter", print_background=True,
          margin={"top": "12mm", "bottom": "12mm", "left": "12mm", "right": "12mm"})
    check("escritorio: PDF de ejemplo generado", (OUT / "resultado-ejemplo.pdf").stat().st_size > 20000)
    d.context.close()
    nav.close()

print("\nRESULTADO:", "TODO PASA" if not fallas else f"{len(fallas)} FALLA(S): {fallas}")
sys.exit(1 if fallas else 0)
