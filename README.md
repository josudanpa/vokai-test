# VOKai · test vocacional conversacional (fase 1: obtener respuestas)

Agente web que acompaña a un estudiante de prepa a contestar las 60 afirmaciones del test VOKai (escala 1 a 5), le explica las que no entiende, valida cada respuesta, permite pausar y retomar, y al final guarda un JSON con las 60 respuestas. **No calcula el perfil** (eso es la fase 2).

Hecho con el mismo patrón que el asistente de soporte de Kommo (Luna) de Manu: FastAPI + una página de chat + `prompt.md` + API de Gemini, desplegable con Dockerfile en EasyPanel.

## Archivos

| Archivo | Para qué sirve |
|---|---|
| `preguntas-vocai.csv` | La "base": las 60 afirmaciones con su texto exacto, bloque, sub-clave, escala y una explicación sencilla de apoyo. Se puede reemplazar por un Google Sheet publicado como CSV (`PREGUNTAS_CSV_URL`). |
| `prompt.md` | Instrucciones de la IA: tono, cómo interpreta respuestas, cuándo explica, reglas de neutralidad. |
| `motor.py` | Orden de las afirmaciones, validación (solo 1-5), confirmaciones, correcciones, pausa/retomar, guardado y JSON final. Reglas de respaldo sin IA. |
| `ia.py` | Llamada a Gemini (`google-genai`), con salida JSON validada. |
| `app.py` | Servidor: `/` (chat), `/api/sesion`, `/api/retomar`, `/api/mensaje`, `/api/admin/resultado/{codigo}` (con `ADMIN_KEY`), `/health`. |
| `static/index.html` | Página del chat (celular primero): botones 1-5, barra de avance, tarjeta por afirmación, código para retomar. |
| `herramientas/exportar_a_excel.py` | Pega las 60 respuestas de un alumno en una copia del Excel del cliente para que sus fórmulas calculen. |
| `pruebas/` | Guiones de alumnos de prueba y el programa que los corre contra el servidor. |
| `sql/esquema-postgres.sql` | Propuesta de tablas para producción (no aplicada). |

## Cómo funciona un turno

1. El alumno toca un botón o escribe un número suelto ("4", "creo que 3") → se registra directo, sin IA, y aparece la siguiente afirmación.
2. Si escribe con sus palabras ("casi siempre", "no entiendo", "jaja qué eres") → el servidor manda a Gemini el prompt fijo + un bloque `<estado>` (afirmación actual con su explicación, la anterior, propuesta pendiente…) + los últimos mensajes. Gemini responde **solo JSON**: `{accion, valor, item, mensaje}`.
3. El servidor valida: solo guarda si `accion=registrar` y `valor` es 1-5. Con `confirmar` guarda la propuesta y espera un "sí"; con `aclarar`/`redirigir` no avanza; con `corregir` regresa a una anterior; con `pausar` da el código; con `apoyo` (riesgo) responde con la Línea de la Vida y deja una alerta en la sesión.
4. La afirmación siguiente la muestra el servidor con su **texto exacto** del CSV; la IA nunca la reescribe.
5. Si Gemini falla, el turno se resuelve con reglas (no se detiene el test).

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
