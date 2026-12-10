"""Arma el Excel para que las psicólogas del cliente validen los textos de VOKai (10-dic).

Lee los archivos que usa el servicio (no se retipea nada):
  - preguntas-vocai.csv            → afirmaciones tal cual + explicación de apoyo que usa Kai
  - parametros/textos-alumno.json  → intereses, niveles, fortalezas, aviso, mensaje fijo
  - parametros/matriz-carreras.csv → las 15 áreas como las ve el alumno (vienen de su Excel)
  - app.py / motor.py / static/index.html → mensajes fijos (se comprueba que el texto siga ahí)

Uso: python herramientas/textos_para_validar.py <salida.xlsx> [ejemplo_mensaje_kai.txt]
"""

import csv
import json
import re
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
import resultados as R  # noqa: E402

SALIDA = Path(sys.argv[1])
EJEMPLO = Path(sys.argv[2]).read_text(encoding="utf-8").strip() if len(sys.argv) > 2 else ""

preguntas = list(csv.DictReader(open(RAIZ / "preguntas-vocai.csv", encoding="utf-8-sig")))
textos = json.loads((RAIZ / "parametros" / "textos-alumno.json").read_text(encoding="utf-8"))
matriz = list(csv.DictReader(open(RAIZ / "parametros" / "matriz-carreras.csv", encoding="utf-8-sig")))
src_app = (RAIZ / "app.py").read_text(encoding="utf-8")
src_motor = (RAIZ / "motor.py").read_text(encoding="utf-8")
src_html = (RAIZ / "static" / "index.html").read_text(encoding="utf-8")
assert len(preguntas) == 60 and len(matriz) == 15


def en_codigo(texto: str, fuente: str) -> str:
    """Comprueba que el texto fijo siga en el código (para que el Excel no quede viejo)."""
    for trozo in re.split(r"\*\*|\{[a-z]+\}", texto):
        assert trozo.strip()[:40] in fuente, trozo[:60]
    return texto


m = re.search(r'"MENSAJE_FINAL",\s*((?:"[^"]*"\s*)+),?\s*\)', src_app)
MENSAJE_FINAL = "".join(re.findall(r'"([^"]*)"', m.group(1)))
LLEGASTE = en_codigo("¡Llegaste al final! 🎉 Antes de ver tu resultado, revisa tus 60 respuestas: si quieres cambiar "
                     "alguna, toca otro número en la lista. Cuando estés listo, toca **Enviar y ver mi resultado**.",
                     src_motor.replace("{self.total}", "60").replace('"\n                                    "', ""))
import motor as M  # noqa: E402

BLOQUE = {"COG": "1. Cómo piensas y aprendes (Cognitivo)", "PER": "2. Cómo eres y cómo reaccionas (Personalidad)"}
RIASEC_NOMBRE = {k: v["nombre"] for k, v in textos["riasec"].items()}


def bloque(p):
    n = p["bloque"][:1]
    if n == "3":
        return f"3. Qué te gusta y qué te interesa (Intereses · {RIASEC_NOMBRE.get(p['sub_clave'], p['sub_clave'])})"
    return {"1": BLOQUE["COG"], "2": BLOQUE["PER"]}[n]


# ---------- estilo ----------
MORADO, GRIS, AMARILLO = "6D4AE8", "F3F1FB", "FFF6D6"
fino = Side(style="thin", color="D9D6EA")
BORDE = Border(left=fino, right=fino, top=fino, bottom=fino)
ENVOLVER = Alignment(wrap_text=True, vertical="top")


def encabezado(ws, fila, columnas, anchos):
    for i, (c, w) in enumerate(zip(columnas, anchos), start=1):
        cel = ws.cell(row=fila, column=i, value=c)
        cel.font = Font(bold=True, color="FFFFFF")
        cel.fill = PatternFill("solid", fgColor=MORADO)
        cel.alignment = Alignment(wrap_text=True, vertical="center")
        cel.border = BORDE
        ws.column_dimensions[cel.column_letter].width = w
    ws.row_dimensions[fila].height = 34


def fila_datos(ws, fila, valores, editables=()):
    for i, v in enumerate(valores, start=1):
        cel = ws.cell(row=fila, column=i, value=v)
        cel.alignment = ENVOLVER
        cel.border = BORDE
        if i in editables:
            cel.fill = PatternFill("solid", fgColor=AMARILLO)


def lista_si_no(ws, rango):
    dv = DataValidation(type="list", formula1='"Sí,No"', allow_blank=True, showDropDown=False)
    dv.error, dv.errorTitle = "Elige Sí o No", "Valor no válido"
    ws.add_data_validation(dv)
    dv.add(rango)


wb = Workbook()

# ---------- Cómo usar este archivo ----------
ws = wb.active
ws.title = "Cómo usar este archivo"
ws.column_dimensions["A"].width = 110
lineas = [
    ("VOKai · textos para validar", Font(bold=True, size=16, color=MORADO)),
    ("", None),
    ("1. En la hoja «Afirmaciones» están las 60 afirmaciones tal como las ve el alumno y, al lado, la explicación "
     "que usa Kai cuando un alumno pide ayuda con una afirmación.", None),
    ("2. En «Textos del resultado» están las frases que ve el alumno en su resultado (intereses, «Lo que dijiste de ti», "
     "el aviso) y los mensajes fijos de Kai.", None),
    ("3. En cada fila, en las columnas amarillas: marquen «¿Se pierde el sentido?» (Sí/No) y, si hace falta, escriban "
     "su «Propuesta de cambio». Lo que esté bien se puede dejar vacío.", None),
    ("4. La hoja «Áreas (de su Excel)» viene de su Excel; es solo para revisar cómo se ve en VOKai (sin claves técnicas). "
     "Si algo ahí se quiere cambiar, se cambia en su Excel.", None),
    ("5. Kai es una IA: al explicar parte de la explicación de esta hoja casi palabra por palabra y, a lo más, agrega un "
     "ejemplo cotidiano. Por eso esa columna es la que más importa validar.", None),
]
for i, (t, f) in enumerate(lineas, start=1):
    c = ws.cell(row=i, column=1, value=t)
    c.alignment = Alignment(wrap_text=True, vertical="top")
    if f:
        c.font = f
    ws.row_dimensions[i].height = 30 if i > 2 else 24

# ---------- Afirmaciones ----------
ws = wb.create_sheet("Afirmaciones")
cols = ["N.º", "Bloque", "Afirmación (tal cual en VOKai)", "Explicación que da Kai si el alumno pide ayuda",
        "¿Se pierde el sentido? (Sí/No)", "Propuesta de cambio"]
encabezado(ws, 1, cols, [6, 30, 55, 60, 16, 50])
for r, p in enumerate(sorted(preguntas, key=lambda x: int(x["orden"])), start=2):
    fila_datos(ws, r, [int(p["id"]), bloque(p), p["texto_exacto"].strip(), p["explicacion_apoyo"].strip(), None, None],
               editables=(5, 6))
lista_si_no(ws, "E2:E61")
ws.freeze_panes = "C2"
ws.auto_filter.ref = "A1:F61"

# ---------- Textos del resultado ----------
ws = wb.create_sheet("Textos del resultado")
cols = ["Parte", "Cuándo aparece / de dónde sale", "Texto que ve el alumno", "¿Se pierde el sentido? (Sí/No)",
        "Propuesta de cambio"]
encabezado(ws, 1, cols, [24, 45, 70, 16, 50])
filas = []
for k in R.RIASEC:
    d = textos["riasec"][k]
    filas.append(("Intereses", f"Interés {d['nombre']} ({k}): título y lema, al lado de su barra",
                  f"{d['nombre']} · {d['lema']}"))
    filas.append(("Intereses", f"Interés {d['nombre']} ({k}): frase que explica qué significa", d["frase"]))
for clave_excel, txt in textos["nivel_interes"].items():
    filas.append(("Nivel de cada interés", f"Etiqueta del Excel «{clave_excel}» (en la barra de cada interés)", txt))
filas.append(("Lo que dijiste de ti", "Título de la sección", textos["fortalezas_titulo"]))
filas.append(("Lo que dijiste de ti", "Texto debajo del título", textos["fortalezas_intro"]))
por_id = {p["id"]: p for p in preguntas}
for i in sorted(textos["fortalezas"], key=int):
    filas.append(("Lo que dijiste de ti",
                  f"Afirmación {i}: «{por_id[i]['texto_exacto'].strip()}» (sale si contestó 4 o 5; se muestran hasta 4, "
                  "de cognitivo y personalidad)", textos["fortalezas"][i]))
filas.append(("Aviso final", "Recuadro amarillo al final del resultado", textos["aviso"]))
for n, t in sorted(M.SECCIONES.items()):
    filas.append(("Mensajes de Kai", f"Al empezar la afirmación {n}", t.replace("**", "")))
filas.append(("Mensajes de Kai", "Al terminar la afirmación 60 (pantalla de revisión)", LLEGASTE.replace("**", "")))
filas.append(("Mensajes de Kai", "Al tocar «Enviar y ver mi resultado» ({codigo} = su código)",
              MENSAJE_FINAL.replace("**", "")))
filas.append(("Mensajes de Kai", "Mensaje arriba del resultado si la IA no responde (texto fijo; {nombre} = su nombre)",
              textos["mensaje_fijo"]))
filas.append(("Mensajes de Kai",
              "Mensaje arriba del resultado escrito por la IA (cambia en cada alumno). Reglas: 2 a 4 oraciones, sin "
              "números ni porcentajes, sin inventar ni reordenar intereses o áreas, presentado como un mapa para "
              "explorar (no un diagnóstico), sin términos clínicos, invitando a platicarlo con orientador o familia."
              + (" Ejemplo de una prueba →" if EJEMPLO else ""),
              EJEMPLO or "(varía en cada alumno)"))
for t in ["Contesta estas preguntas para descargar tu PDF.",
          "¡Gracias por tu evaluación! 🙌 Ya puedes descargar tu PDF.",
          "Para descargar tu resultado, primero contesta la breve evaluación en VOKai 🙂"]:
    assert t in src_html, t
filas.append(("Evaluación antes del PDF", "Nota junto al botón del PDF mientras no contesta la evaluación",
              "Contesta estas preguntas para descargar tu PDF."))
filas.append(("Evaluación antes del PDF", "Al enviar la evaluación", "¡Gracias por tu evaluación! 🙌 Ya puedes descargar tu PDF."))
filas.append(("Evaluación antes del PDF", "Si imprime desde el navegador sin haber contestado",
              "Para descargar tu resultado, primero contesta la breve evaluación en VOKai 🙂"))
for r, f in enumerate(filas, start=2):
    fila_datos(ws, r, list(f) + [None, None], editables=(4, 5))
lista_si_no(ws, f"D2:D{len(filas) + 1}")
ws.freeze_panes = "C2"
ws.auto_filter.ref = f"A1:E{len(filas) + 1}"

# ---------- Áreas (de su Excel) ----------
ws = wb.create_sheet("Áreas (de su Excel)")
c = ws.cell(row=1, column=1, value="Viene de su Excel; solo para revisar cómo se ve en VOKai. "
                                   "Si algo se quiere cambiar, se cambia en su Excel y nosotros lo cargamos.")
c.font = Font(bold=True, color="8A5A00")
c.fill = PatternFill("solid", fgColor=AMARILLO)
ws.merge_cells("A1:G1")
ws.row_dimensions[1].height = 22
cols = ["N.º", "Área", "Carreras", "Dónde estudiarla (pública)", "Dónde estudiarla (privada)",
        "Por qué (como lo lee el alumno)", "Comentario"]
encabezado(ws, 2, cols, [6, 34, 45, 38, 38, 55, 40])
for r, a in enumerate(sorted(matriz, key=lambda x: int(x["orden"])), start=3):
    fila_datos(ws, r, [int(a["orden"]), a["area"], a["carreras"], a["oferta_publica"], a["oferta_privada"],
                       R.sin_claves_tecnicas(a["justificacion"]), None], editables=(7,))
ws.freeze_panes = "C3"

for hoja in wb.worksheets:
    hoja.sheet_view.zoomScale = 110
    hoja.page_setup.orientation = "landscape"  # para imprimir: horizontal y a lo ancho de la hoja
    hoja.sheet_properties.pageSetUpPr.fitToPage = True
    hoja.page_setup.fitToWidth, hoja.page_setup.fitToHeight = 1, 0
SALIDA.parent.mkdir(parents=True, exist_ok=True)
wb.save(SALIDA)
print(f"{SALIDA}: 60 afirmaciones, {len(filas)} textos del resultado, 15 áreas")
