"""Pega las 60 respuestas de un alumno en una COPIA del Excel original del cliente.

Escribe los valores en Cuestionario!E5:E64 (borra antes cualquier valor que hubiera, como
las respuestas de prueba de E6 y E7). Las fórmulas del Excel calculan el perfil al abrirlo.
No calcula nada por su cuenta: es solo el puente hacia la fase 2.

Uso:
  python exportar_a_excel.py <respuestas.json> <Instrumento vocacional-26.xlsx> <salida.xlsx>
"""

import json
import shutil
import sys
from pathlib import Path

import openpyxl


def main():
    resp_p, original, salida = map(Path, sys.argv[1:4])
    r = json.loads(resp_p.read_text(encoding="utf-8"))
    valores = r["valores_en_orden"]
    if len(valores) != 60:
        raise SystemExit(f"Se esperaban 60 valores y hay {len(valores)}")
    shutil.copyfile(original, salida)
    wb = openpyxl.load_workbook(salida)
    ws = wb["Cuestionario"]
    for i, v in enumerate(valores, start=1):
        fila = i + 4
        if ws.cell(fila, 1).value != i:
            raise SystemExit(f"La fila {fila} no corresponde al ID {i}; el Excel cambió de formato")
        ws.cell(fila, 5).value = v
    wb.save(salida)
    print(f"Listo: {salida} (alumno {r.get('alumno', {}).get('nombre') or '-'}, código {r['codigo']}, "
          f"{sum(v is not None for v in valores)} de 60 respuestas)")


if __name__ == "__main__":
    main()
