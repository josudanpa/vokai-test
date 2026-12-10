# VOKai · test vocacional conversacional

Agente web que acompaña a un estudiante de prepa a contestar las 60 afirmaciones del test VOKai (escala 1 a 5), le explica las que no entiende, valida cada respuesta, permite pausar y retomar, y al final guarda un JSON con las 60 respuestas (fase 1). **Fase 2:** al terminar le muestra su resultado (intereses, Top 3 de áreas con carreras y dónde estudiarlas), calculado exactamente como el Excel del cliente.

Hecho con el mismo patrón que el asistente de soporte de Kommo (Luna) de Manu: FastAPI + una página de chat + `prompt.md` + API de Gemini, desplegable con Dockerfile en EasyPanel.

## Archivos

| Archivo | Para qué sirve |
|---|---|
| `preguntas-vocai.csv` | La "base": las 60 afirmaciones con su texto exacto, bloque, sub-clave, escala y una explicación sencilla de apoyo. Se puede reemplazar por un Google Sheet publicado como CSV (`PREGUNTAS_CSV_URL`). |
| `prompt.md` | Instrucciones de la IA: tono, cómo interpreta respuestas, cuándo explica, reglas de neutralidad. |
| `motor.py` | Orden de las afirmaciones, validación (solo 1-5), confirmaciones, correcciones, pausa/retomar, guardado y JSON final. Reglas de respaldo sin IA. |
| `ia.py` | Llamada a Gemini (`google-genai`), con salida JSON validada. |
| `app.py` | Servidor: `/` (chat), `/api/sesion`, `/api/retomar`, `/api/mensaje`, `/api/admin/resultado/{codigo}` y `/api/admin/exportar.csv` (con encabezado `X-Admin-Key`), `/health`. |
| `resultados.py` | **Fase 2.** Calcula el resultado igual que el Excel (promedios, RIASEC, 15 áreas ponderadas, desempate, Top 3). Verificado contra el Excel recalculado por LibreOffice (`pruebas/verificar_contra_excel.py`). |
| `panel.py`, `static/panel.html` | **Panel de resultados** en `/panel` (8-dic): resumen, intereses y áreas en conjunto, promedios con etiquetas del Excel, promedio por afirmación, alfa de Cronbach, tabla de alumnos con detalle, CSV, Excel del cliente por alumno y marca de pruebas. Acceso con `ADMIN_KEY` (cookie firmada de 12 h). |
| `plantillas/instrumento-vocacional-26.xlsx` | Excel original del cliente; el panel pega ahí las respuestas de un alumno para descargarlo. |
| `parametros/` | **Fase 2.** Matriz de carreras, dimensiones y textos para el alumno; se editan sin tocar código (ver `parametros/LEEME.md`). |
| `prompt-resultado.md` | **Fase 2.** Instrucciones para el mensaje corto de Kai sobre el resultado (sin números; se valida antes de mostrarse). |
| `static/index.html` | Página del chat (celular primero): botones 1-5, barra de avance, tarjeta por afirmación, código para retomar. |
| `herramientas/exportar_a_excel.py` | Pega las 60 respuestas de un alumno en una copia del Excel del cliente para que sus fórmulas calculen. |
| `herramientas/textos_para_validar.py` | Arma el Excel para que las psicólogas validen los textos (afirmaciones + explicación de apoyo, textos del resultado, áreas), leyendo los archivos en vivo. |
| `herramientas/extraer_parametros.py` | Saca de un Excel del cliente los parámetros a `parametros/` (lee las fórmulas). |
| `pruebas/` | Guiones de alumnos de prueba y el programa que los corre contra el servidor. |
| `sql/esquema-postgres.sql` | Propuesta de tablas para producción (no aplicada). |

## Cómo funciona un turno

1. El alumno toca un botón o escribe un número suelto ("4", "creo que 3") → se registra directo, sin IA, y aparece la siguiente afirmación.
2. Si escribe con sus palabras ("casi siempre", "no entiendo", "jaja qué eres") → el servidor manda a Gemini el prompt fijo + un bloque `<estado>` (afirmación actual con su explicación, la anterior, propuesta pendiente…) + los últimos mensajes. Gemini responde **solo JSON**: `{accion, valor, item, mensaje}`.
3. El servidor valida: solo guarda si `accion=registrar` y `valor` es 1-5. Con `confirmar` guarda la propuesta y espera un "sí"; con `aclarar`/`redirigir` no avanza; con `corregir` regresa a una anterior; con `pausar` da el código; con `apoyo` (riesgo) responde con la Línea de la Vida y deja una alerta en la sesión.
4. La afirmación siguiente la muestra el servidor con su **texto exacto** del CSV; la IA nunca la reescribe.
5. Si Gemini falla, el turno se resuelve con reglas (no se detiene el test).
6. Al contestar la 60, el servidor calcula el resultado con `resultados.py` y lo guarda en la sesión y en `data/resultados/<codigo>.json` (formato `vokai-respuestas-v2`). Gemini solo escribe el mensaje de bienvenida del resultado; si trae números, términos clínicos o un área fuera del Top 3, se descarta y se usa el texto fijo. El alumno puede guardar su resultado en PDF (botón que abre imprimir/guardar del celular) y volver a verlo con su código. Los que terminaron antes de la fase 2 ven su resultado al volver (se calcula en ese momento).

## Corregir respuestas y conexión (9-dic)

- **"↩ Regresar a la anterior"** en la tarjeta actual (desde la 2): vuelve a mostrar la anterior; al contestarla sigue en la primera pendiente. Se registra como corrección (`correcciones`, `valor_anterior`). `POST /api/anterior`.
- **Revisión antes del resultado:** al contestar la 60 la sesión queda en `estado = "revision"` (sin resultado). La página muestra las 60 por bloques con botones 1-5; cada toque se guarda al instante (`POST /api/revision/cambiar`, `como_se_obtuvo = "revision"`). **"Enviar y ver mi resultado"** (`POST /api/enviar`) calcula el resultado, Kai escribe su mensaje y el test queda `completo`; después ya no se cambia nada. En la revisión no hay caja de texto.
- **Conexión:** la página reintenta sola (4 intentos en ~7 s) si se cae la red o el servidor da 502/503/504, muestra "Reconectando…" y, si no sabe si se guardó, se pone al día con `/api/retomar` (`silencioso`). Cada toque manda `item_actual`: si el servidor ya va en otra afirmación, responde 409 sin aplicar nada (un toque nunca cae en una afirmación que el alumno no vio).
- **Gemini con límite de espera** (`GEMINI_TIMEOUT`, 18 s): después sigue con reglas; en el resultado, texto fijo.
- **Errores internos:** respuesta 500 con mensaje claro; la sesión queda como estaba guardada.
- **Registro técnico** en `DATA_DIR/logs/vokai.log` (1 MB × 5, hora de México): errores con traceback, tiempos de Gemini, timeouts, eventos, con el código de sesión y sin el texto del alumno. Se descarga en el panel ("Registro técnico", `GET /api/panel/registro`).

## Evaluación del cliente antes del PDF (10-dic)

- Las preguntas del Google Form "Evaluación del Instrumento Vocacional" (textos y opciones exactos) están en `parametros/evaluacion.json`; se editan sin tocar código. La 4 ("¿…las carreras sugeridas coinciden…?") se contesta Sí/No por cada una de las 3 áreas del Top 3 del alumno, con su nombre.
- Al enviar el test el alumno ve su resultado completo y, debajo, la evaluación. **El PDF se desbloquea al enviarla**: el botón queda desactivado y, si el alumno imprime desde el menú del navegador, la hoja sale solo con un aviso (sin resultado). Al enviarla se activa el botón, se resalta y se intenta abrir la descarga una vez.
- Obligatorias: 1, 2, 3 y las 3 filas de la 4. La 5 (texto) es opcional, hasta 1,000 caracteres. Se envía una sola vez (`POST /api/evaluacion`; la segunda vez responde 409 `ya_enviada`).
- Se guarda en la sesión y en el resultado (`evaluacion`: versión, `enviada_en`, p1-p3, p4 con lugar/clave/área/respuesta, p5). El registro técnico solo anota el evento, nunca el texto de la 5.
- Tests terminados antes de este cambio: al volver con su código ven su resultado y la evaluación pendiente.
- Panel: sección "Evaluación de los alumnos" (conteos por respuesta, % de Sí por lugar del Top 3 y comentarios), la evaluación en el detalle de cada alumno, columnas `eval_*` en el CSV y hoja "Evaluación VOKai" en el Excel por alumno (sin tocar las hojas del cliente).
- El botón al Google Form del 9-dic se quitó; `FORMULARIO_URL` y `FORMULARIO_CAMPO_CODIGO` ya no se usan.

## Panel de resultados (`/panel`)

- Abrir `https://<dominio>/panel` y escribir la `ADMIN_KEY`. Se entrega una cookie firmada (HttpOnly, SameSite=Strict, 12 h); la clave no queda en la URL ni en el navegador. Hay 10 intentos fallidos cada 10 minutos por IP.
- **Pruebas:** "Ocultar pruebas" (activado por defecto) saca las sesiones cuyo nombre empieza con "Prueba" y las que alguien marque con "Es prueba" en el detalle. No se borra nada.
- Lee el mismo `/data`. Cada sesión se resume una vez y queda en memoria; solo se vuelven a leer los archivos que cambian. Con 1,000 alumnos: 1.1 s la primera carga después de reiniciar, 0.3 s después; CSV de todos en 0.4 s.
- `pruebas/generar_datos_panel.py` crea alumnos sintéticos para probar (nunca en producción). `pruebas/verificar_panel.py` compara los números del panel contra un cálculo independiente. `pruebas/prueba_navegador_panel.py` lo prueba en navegador.

## Probar en tu computadora

```bash
pip install -r requirements.txt -r requirements-pruebas.txt
IA_MODO=reglas uvicorn app:app --port 8000                       # sin IA (no gasta)
GEMINI_API_KEY=tu_clave uvicorn app:app --port 8000              # con Gemini
# abrir http://localhost:8000
```

Pruebas automáticas (con el servidor arriba):
```bash
cd pruebas
python correr_prueba.py iniciar guion-cooperador.json salida-cooperador --url http://localhost:8000 --data ../data
python correr_prueba.py iniciar guion-vago.json      salida-vago      --url http://localhost:8000 --data ../data
```
Cada carpeta de salida queda con `conversacion.md` y `respuestas.json`.

## Desplegar en EasyPanel (cuando se apruebe)

1. Subir esta carpeta a un repo de GitHub (privado).
2. EasyPanel → proyecto `digital-crew` → **+ Servicio → App** → GitHub → el repo → construcción **Dockerfile**.
3. **Entorno**: `GEMINI_API_KEY`, `ADMIN_KEY` y opcionalmente las de `.env.example`.
4. **Montaje (volumen)** en `/data` para que las sesiones no se borren al redeployar (o cambiar a Postgres, ver `sql/`).
5. **Dominios**: subdominio → puerto 8000. Revisar `https://<dominio>/health`.

## Variables

| Variable | Por defecto | Notas |
|---|---|---|
| `GEMINI_API_KEY` | — | Sin llave arranca en modo `reglas` (sin IA). |
| `MODEL` | `gemini-3.8-flash` | El mismo de Luna. |
| `EFFORT` | `low` | Razonamiento de Gemini. |
| `IA_MODO` | `gemini` si hay llave, si no `reglas` | `externo` solo para pruebas. |
| `NOMBRE_AGENTE` | `Kai` | Nombre provisional. |
| `PREGUNTAS_CSV` / `PREGUNTAS_CSV_URL` | `preguntas-vocai.csv` | El URL gana si se define. |
| `DATA_DIR` | `./data` (`/data` en Docker) | Sesiones, códigos y resultados. |
| `RESPUESTA_DIRECTA` | `1` | Botones/números sin IA. |
| `RATE_LIMIT_PER_10MIN` | `200` | Mensajes por sesión (alumno). |
| `SESIONES_POR_IP_10MIN` | `300` | Tests nuevos/retomas por IP (un salón comparte el mismo internet). |
| `ADMIN_KEY` | vacío | Sin ella, `/api/admin/...` está apagado. |
| `MENSAJE_FINAL` | texto de cierre | `{codigo}` se reemplaza. |
| `ALLOWED_ORIGINS` | vacío | Si se llama la API desde otro dominio. |
| `GEMINI_TIMEOUT` | `18` | Segundos máximos esperando a Gemini; después sigue con reglas / texto fijo. |
