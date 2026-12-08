-- Propuesta para producción (NO aplicada): Postgres de la agencia (el mismo de n8n en EasyPanel),
-- esquema propio para no mezclar con las tablas de los agentes de WhatsApp.
CREATE SCHEMA IF NOT EXISTS vokai;

-- Una fila por alumno/intento. El JSON completo de la sesión (mensajes incluidos) va en "sesion".
CREATE TABLE IF NOT EXISTS vokai.sesiones (
  sesion_id     text PRIMARY KEY,                 -- uuid hex
  codigo        text UNIQUE NOT NULL,             -- VK-XXXXXX, para retomar
  alumno_nombre text,
  estado        text NOT NULL DEFAULT 'en_curso', -- en_curso | completo
  contestadas   int  NOT NULL DEFAULT 0,
  creada        timestamptz NOT NULL DEFAULT now(),
  actualizada   timestamptz NOT NULL DEFAULT now(),
  completada    timestamptz,
  sesion        jsonb NOT NULL                    -- estado completo (lo que hoy es data/sesiones/<id>.json)
);

-- Una fila por respuesta: es lo que la fase 2 lee para calcular el perfil.
CREATE TABLE IF NOT EXISTS vokai.respuestas (
  sesion_id     text REFERENCES vokai.sesiones(sesion_id) ON DELETE CASCADE,
  item_id       int  NOT NULL CHECK (item_id BETWEEN 1 AND 60),
  valor         int  NOT NULL CHECK (valor BETWEEN 1 AND 5),
  sub_clave     text,                             -- COG, PER, R, I, A, S, E, C, I-S, E-Autonomía
  texto_literal text,                             -- lo que escribió el alumno
  como          text,                             -- boton | directo | ia | reglas | confirmacion
  aclaraciones  int  NOT NULL DEFAULT 0,
  correcciones  int  NOT NULL DEFAULT 0,
  respondido_en timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (sesion_id, item_id)
);

-- Resultado final listo para la fase 2 (el mismo JSON vokai-respuestas-v1).
CREATE TABLE IF NOT EXISTS vokai.resultados (
  codigo        text PRIMARY KEY REFERENCES vokai.sesiones(codigo),
  resultado     jsonb NOT NULL,
  creado        timestamptz NOT NULL DEFAULT now()
);
