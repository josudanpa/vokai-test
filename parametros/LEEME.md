# Parámetros del resultado (se cambian aquí, sin tocar código)

Tres archivos. Al reiniciar el servicio se vuelven a leer; `/health` muestra `parametros` (una huella de 12 letras) para confirmar qué versión está corriendo.

| Archivo | Qué es | De dónde sale |
|---|---|---|
| `matriz-carreras.csv` | Las 15 áreas: clave RIASEC, área, carreras, **oferta pública**, **oferta privada**, los 8 pesos y la justificación. | Hoja "Matriz Carreras" del Excel del cliente, extraída con `herramientas/extraer_parametros.py` (lee las fórmulas, no se retipeó). |
| `dimensiones.json` | Qué ítems forman cada dimensión (COG 1-20, PER 21-40, R/I/A/S/E/C de 3 ítems) y los cortes de interpretación del Excel. | Hoja "Resultados y Perfil", con la misma herramienta. |
| `textos-alumno.json` | Lo que lee el alumno: nombre y frase de cada interés, frases de fortalezas (ítems 1-40), aviso y mensaje fijo. | Redacción de Digital Crew (no viene del Excel). Por validar con Dulce. |

## Cambios típicos

- **Oferta por ciudad (p. ej. Querétaro):** editar las columnas `oferta_publica` y `oferta_privada` del CSV (abrir en Excel o Google Sheets y guardar como CSV UTF-8). No cambia ningún cálculo.
- **Pesos de un área:** editar `peso_R … peso_PER`. Deben sumar 1 en cada fila (el servicio no arranca si no, para no mostrar algo mal calculado).
- **Agregar o quitar áreas:** agregar/quitar filas. `orden` decide el desempate: a igual puntaje gana el número menor (igual que en el Excel, donde gana la fila de más arriba).
- **Si el cliente manda un Excel nuevo:** `python herramientas/extraer_parametros.py "<Excel nuevo>.xlsx" parametros` (sobrescribe `dimensiones.json` y `matriz-carreras.csv`; no toca `textos-alumno.json`) y volver a correr `pruebas/verificar_contra_excel.py` contra ese Excel.

## Cuidado

- Los alumnos que ya terminaron guardan el resultado calculado con la versión de parámetros de ese momento (`version_parametros` en su JSON). Si se cambia la matriz después, su resultado guardado no cambia solo.
- Los ítems 59 y 60 no entran en ningún cálculo (así está el Excel; pendiente de confirmar con Dulce).
