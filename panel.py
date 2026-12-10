"""Panel de resultados de VOKai: lo que ve el equipo de DC y el cliente en /panel.

Lee las mismas sesiones que el agente (data/sesiones/*.json). Para no volverse lento con cientos de alumnos,
cada sesión se resume una sola vez y se guarda en memoria junto con la fecha de modificación de su archivo:
en cada consulta solo se vuelven a leer los archivos que cambiaron. Las sumas del conjunto se calculan sobre
esos resúmenes (no sobre los mensajes).

Acceso: la misma ADMIN_KEY. Al entrar se entrega una cookie firmada (HttpOnly, SameSite=Strict, 12 h);
la clave nunca viaja en la URL ni se guarda en el navegador.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import shutil
import tempfile
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import motor as M
import resultados as RES

COOKIE = "vokai_panel"
DURACION_COOKIE = 12 * 3600
CLAVES = ["COG", "PER", *RES.RIASEC]
NOMBRE_DIM = {"COG": "Cognitivo", "PER": "Personalidad", "R": "Realista", "I": "Investigador", "A": "Artístico",
              "S": "Social", "E": "Emprendedor", "C": "Convencional"}


# --------------------------------------------------------------------------- #
# Acceso
# --------------------------------------------------------------------------- #
def _secreto(admin_key: str) -> bytes:
    return hashlib.sha256(b"vokai-panel|" + admin_key.encode("utf-8")).digest()


def emitir_token(admin_key: str, ahora: Optional[float] = None) -> str:
    exp = int((ahora or time.time()) + DURACION_COOKIE)
    firma = hmac.new(_secreto(admin_key), str(exp).encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{firma}"


def token_valido(admin_key: str, token: str) -> bool:
    if not admin_key or not token or "." not in token:
        return False
    exp, firma = token.split(".", 1)
    if not exp.isdigit() or int(exp) < time.time():
        return False
    esperada = hmac.new(_secreto(admin_key), exp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(firma, esperada)


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
def _norm(t: str) -> str:
    t = unicodedata.normalize("NFD", (t or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn").strip()


def _fecha(iso: Optional[str]) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(iso) if iso else None
    except ValueError:
        return None


def alfa_cronbach(filas: list[list[int]]) -> Optional[float]:
    """Alfa de Cronbach con varianzas muestrales (n-1). filas = una lista de respuestas por alumno."""
    n = len(filas)
    if n < 3 or not filas or len(filas[0]) < 2:
        return None
    k = len(filas[0])

    def var(xs):
        m = sum(xs) / len(xs)
        return sum((x - m) ** 2 for x in xs) / (len(xs) - 1)

    var_items = sum(var([f[j] for f in filas]) for j in range(k))
    var_total = var([sum(f) for f in filas])
    if var_total == 0:
        return None
    return (k / (k - 1)) * (1 - var_items / var_total)


# --------------------------------------------------------------------------- #
# Panel
# --------------------------------------------------------------------------- #
class Panel:
    def __init__(self, motor: M.Motor, versiones: dict, plantilla_excel: Optional[Path], abandono_horas: float = 24):
        self.motor = motor
        self.versiones = versiones  # huella -> nombre ("0cf6c8a14fcb" -> "excel-26")
        self.plantilla_excel = plantilla_excel
        self.abandono = timedelta(hours=abandono_horas)
        self._cache: dict = {}  # ruta -> (mtime_ns, tamaño, resumen)

    # ---- resumen de una sesión ----
    def _resumen(self, s: dict) -> dict:
        res = None
        if s.get("estado") == "completo":
            r = self.motor.asegurar_resultado(s)  # alumnos de antes de la fase 2: se calcula aquí (sin guardar)
            res = r["calculo"] if r else None
        nombre = (s.get("alumno") or {}).get("nombre") or ""
        marca = s.get("es_prueba")  # None = automático por nombre; True/False = lo marcó alguien en el panel
        valores = {int(k): v["valor"] for k, v in s.get("respuestas", {}).items()}
        ini, fin = _fecha(s.get("creada")), _fecha(s.get("completada"))
        version = None
        if res:
            version = res.get("version_nombre") or self.versiones.get(res.get("version_parametros"),
                                                                       res.get("version_parametros"))
        return {
            "sesion_id": s["sesion_id"], "codigo": s["codigo"], "nombre": nombre,
            "es_prueba": bool(marca) if marca is not None else _norm(nombre).startswith("prueba"),
            "prueba_marcada": marca,
            "estado_base": s.get("estado"), "contestadas": len(valores),
            "creada": s.get("creada"), "actualizada": s.get("actualizada") or s.get("creada"),
            "completada": s.get("completada"),
            "duracion_min": round((fin - ini).total_seconds() / 60, 1) if (ini and fin) else None,
            "duracion_exacta": (fin - ini).total_seconds() / 60 if (ini and fin) else None,  # para promediar
            "valores": valores,
            "alertas": len(s.get("alertas") or []),
            "aclaraciones": sum((s.get("aclaraciones") or {}).values()),
            "version": version,
            "version_huella": res.get("version_parametros") if res else None,
            "evaluacion": s.get("evaluacion"),
            "dominante": res["riasec_dominante"] if res else None,
            "holland": res["codigo_holland"] if res else None,
            "promedios": {k: res["dimensiones"][k]["promedio"] for k in CLAVES} if res else None,
            "etiquetas": {k: res["dimensiones"][k]["interpretacion_excel"] for k in CLAVES} if res else None,
            "top3": [{"clave": t["clave"], "area": t["area"], "afinidad": t["afinidad"],
                      "afinidad_texto": t["afinidad_texto"]} for t in res["top3"]] if res else None,
        }

    def resumenes(self) -> list[dict]:
        vistos = set()
        filas = []
        for ruta in self.motor.almacen.dir_s.glob("*.json"):
            try:
                st = ruta.stat()
            except FileNotFoundError:
                continue
            llave = str(ruta)
            vistos.add(llave)
            c = self._cache.get(llave)
            if c and c[0] == st.st_mtime_ns and c[1] == st.st_size:
                filas.append(c[2])
                continue
            try:
                s = json.loads(ruta.read_text(encoding="utf-8"))
                r = self._resumen(s)
            except Exception:
                continue
            self._cache[llave] = (st.st_mtime_ns, st.st_size, r)
            filas.append(r)
        for llave in set(self._cache) - vistos:
            self._cache.pop(llave, None)
        return filas

    def estado(self, f: dict, ahora: datetime) -> str:
        if f["estado_base"] == "completo":
            return "terminado"
        ult = _fecha(f["actualizada"])
        return "en_curso" if (ult and ahora - ult <= self.abandono) else "abandonado"

    # ---- filtros ----
    def filtrar(self, filas, ocultar_pruebas=True, estado="", desde="", hasta="", version="", q=""):
        ahora = datetime.now(M.MX)
        out = []
        for f in filas:
            f = {**f, "estado": self.estado(f, ahora)}
            if ocultar_pruebas and f["es_prueba"]:
                continue
            if estado and f["estado"] != estado:
                continue
            dia = (f["creada"] or "")[:10]
            if desde and dia < desde:
                continue
            if hasta and dia > hasta:
                continue
            if version and f["version"] != version:
                continue
            if q and _norm(q) not in _norm(f["nombre"]) and _norm(q) not in _norm(f["codigo"]):
                continue
            out.append(f)
        out.sort(key=lambda f: f["creada"] or "", reverse=True)
        return out

    # ---- datos del tablero ----
    def datos(self, **filtros) -> dict:
        q = filtros.pop("q", "")
        filas = self.filtrar(self.resumenes(), **filtros)
        term = [f for f in filas if f["estado"] == "terminado" and f["promedios"]]
        n = len(filas)
        duraciones = sorted(f["duracion_exacta"] for f in term if f["duracion_exacta"] is not None)
        resumen = {
            "iniciados": n,
            "terminados": sum(f["estado"] == "terminado" for f in filas),
            "en_curso": sum(f["estado"] == "en_curso" for f in filas),
            "abandonados": sum(f["estado"] == "abandonado" for f in filas),
            "porcentaje_terminacion": round(100 * sum(f["estado"] == "terminado" for f in filas) / n, 1) if n else None,
            "tiempo_promedio_min": round(sum(duraciones) / len(duraciones), 1) if duraciones else None,
            "tiempo_mediana_min": (round(duraciones[len(duraciones) // 2], 1) if len(duraciones) % 2
                                   else round((duraciones[len(duraciones) // 2 - 1] + duraciones[len(duraciones) // 2]) / 2, 1))
            if duraciones else None,
            "alumnos_con_alertas": sum(f["alertas"] > 0 for f in filas),
            "alertas": sum(f["alertas"] for f in filas),
        }
        dom = {k: 0 for k in RES.RIASEC}
        top1, top3 = {}, {}
        dims = {k: {"suma": 0.0, "etiquetas": {}} for k in CLAVES}
        for f in term:
            dom[f["dominante"]] += 1
            a1 = f["top3"][0]["area"]
            top1[a1] = top1.get(a1, 0) + 1
            for t in f["top3"]:
                top3[t["area"]] = top3.get(t["area"], 0) + 1
            for k in CLAVES:
                dims[k]["suma"] += f["promedios"][k]
                e = f["etiquetas"][k]
                dims[k]["etiquetas"][e] = dims[k]["etiquetas"].get(e, 0) + 1
        nt = len(term)
        por_item = []
        for p in self.motor.preguntas:
            xs = [f["valores"][p["id"]] for f in filas if p["id"] in f["valores"]]
            por_item.append({"id": p["id"], "texto": p["texto"], "sub_clave": p["sub_clave"], "n": len(xs),
                             "promedio": round(sum(xs) / len(xs), 2) if xs else None})
        # Por escala (no por el bloque RIASEC completo: son 6 intereses distintos que no deben correlacionar
        # entre sí, así que el alfa del bloque entero no tiene sentido). Ítems de la versión de cálculo activa.
        alfa = {}
        for k in CLAVES:
            items = self.motor.parametros.dimensiones[k]["items"]
            a = alfa_cronbach([[f["valores"][i] for i in items] for f in term])
            alfa[f"{NOMBRE_DIM[k]} ({len(items)} ítems)"] = round(a, 3) if a is not None else None
        conjunto_eval = self._conjunto_evaluacion(term)
        versiones = {}
        for f in term:
            versiones[f["version"]] = versiones.get(f["version"], 0) + 1
        ordenar = lambda d: sorted(({"area": k, "n": v} for k, v in d.items()), key=lambda x: (-x["n"], x["area"]))
        conjunto = {
            "terminados": nt,
            "dominante": [{"clave": k, "nombre": NOMBRE_DIM[k], "n": dom[k]} for k in RES.RIASEC],
            "top1": ordenar(top1),
            "top3": ordenar(top3),
            "dimensiones": [{"clave": k, "nombre": NOMBRE_DIM[k],
                             "promedio": round(dims[k]["suma"] / nt, 2) if nt else None,
                             "etiquetas": dims[k]["etiquetas"]} for k in CLAVES],
            "por_item": por_item,
            "alfa": alfa,
            "versiones": versiones,
            "evaluacion": conjunto_eval,
        }
        tabla = [f for f in filas if not q or _norm(q) in _norm(f["nombre"]) or _norm(q) in _norm(f["codigo"])]
        alumnos = [{
            "codigo": f["codigo"], "nombre": f["nombre"], "creada": f["creada"], "completada": f["completada"],
            "estado": f["estado"], "contestadas": f["contestadas"], "dominante": f["dominante"],
            "dominante_nombre": NOMBRE_DIM.get(f["dominante"]) if f["dominante"] else None,
            "top1": f["top3"][0] if f["top3"] else None, "version": f["version"],
            "es_prueba": f["es_prueba"], "alertas": f["alertas"], "duracion_min": f["duracion_min"],
            "en_revision": f["estado_base"] == "revision",
            "actualizada": f["actualizada"],
        } for f in tabla]
        return {"resumen": resumen, "conjunto": conjunto, "alumnos": alumnos,
                "versiones_disponibles": sorted(set(self.versiones.values())),
                "generado": datetime.now(M.MX).isoformat(timespec="seconds")}

    def _conjunto_evaluacion(self, term: list) -> Optional[dict]:
        """Conteos por respuesta (1-3), % de "Sí" por lugar del Top 3 (4) y comentarios (5)."""
        defin = self.motor.evaluacion
        if not defin:
            return None
        con = [f for f in term if f.get("evaluacion")]
        out = {"contestadas": len(con), "terminados": len(term), "preguntas": [], "comentarios": []}
        for q in defin["preguntas"]:
            if q["tipo"] == "opcion":
                cuenta = {o: 0 for o in q["opciones"]}
                for f in con:
                    v = f["evaluacion"].get(q["id"])
                    if v in cuenta:
                        cuenta[v] += 1
                out["preguntas"].append({"id": q["id"], "texto": q["texto"], "tipo": q["tipo"],
                                         "conteos": [{"opcion": o, "n": n} for o, n in cuenta.items()]})
            elif q["tipo"] == "areas_si_no":
                lugares = []
                for lugar in (1, 2, 3):
                    si = no = 0
                    for f in con:
                        fila = next((x for x in f["evaluacion"].get(q["id"]) or [] if x.get("lugar") == lugar), None)
                        if fila and fila.get("respuesta") == "Sí":
                            si += 1
                        elif fila:
                            no += 1
                    lugares.append({"lugar": lugar, "si": si, "no": no,
                                    "pct_si": round(100 * si / (si + no), 1) if (si + no) else None})
                out["preguntas"].append({"id": q["id"], "texto": q["texto"], "tipo": q["tipo"], "lugares": lugares})
            else:
                out["comentarios"] = sorted(
                    ({"codigo": f["codigo"], "nombre": f["nombre"], "fecha": f["evaluacion"].get("enviada_en"),
                      "texto": f["evaluacion"].get(q["id"])} for f in con if f["evaluacion"].get(q["id"])),
                    key=lambda c: c["fecha"] or "", reverse=True)
        return out

    # ---- detalle de un alumno ----
    def detalle(self, codigo: str) -> Optional[dict]:
        s = self.motor.almacen.por_codigo(codigo)
        if not s:
            return None
        f = self._resumen(s)
        f["estado"] = self.estado(f, datetime.now(M.MX))
        r = self.motor.asegurar_resultado(s)
        respuestas = []
        for p in self.motor.preguntas:
            x = s["respuestas"].get(str(p["id"]))
            respuestas.append({
                "id": p["id"], "texto": p["texto"], "sub_clave": p["sub_clave"],
                "valor": x["valor"] if x else None, "etiqueta": x["etiqueta"] if x else None,
                "como": x["como_se_obtuvo"] if x else None,
                "texto_literal": x["texto_literal"] if x and x["como_se_obtuvo"] not in ("boton",) else None,
                "intercambio": x.get("intercambio") if x and x["como_se_obtuvo"] not in ("boton", "directo") else None,
                "aclaraciones": (s.get("aclaraciones") or {}).get(str(p["id"]), 0),
                "correcciones": x["correcciones"] if x else 0,
                "valor_anterior": x.get("valor_anterior") if x else None,
            })
        calc = r["calculo"] if r else None
        return {
            "codigo": s["codigo"], "nombre": f["nombre"], "estado": f["estado"], "contestadas": f["contestadas"],
            "en_revision": s.get("estado") == "revision",
            "creada": s.get("creada"), "completada": s.get("completada"), "duracion_min": f["duracion_min"],
            "es_prueba": f["es_prueba"], "version": f["version"],
            "version_huella": calc["version_parametros"] if calc else None,
            "respuestas": respuestas,
            "alertas": s.get("alertas") or [],
            "aclaraciones_total": f["aclaraciones"],
            "vista_alumno": self.motor.vista_resultado(s) if r else None,
            "dimensiones_excel": [{"clave": k, "nombre": NOMBRE_DIM[k],
                                   "promedio": RES.texto_2dec(calc["dimensiones"][k]["promedio"]),
                                   "porcentaje": RES.texto_porcentaje(calc["dimensiones"][k]["porcentaje"]),
                                   "etiqueta": calc["dimensiones"][k]["interpretacion_excel"]} for k in CLAVES]
            if calc else None,
            "ranking": sorted(({"clave": m["clave"], "area": m["area"], "ranking": m["ranking"],
                                "afinidad": RES.texto_porcentaje(m["afinidad"]),
                                "puntaje": RES.texto_2dec(m["puntaje"])} for m in calc["matriz"]),
                              key=lambda x: x["ranking"]) if calc else None,
            "mensaje_ia": (r or {}).get("mensaje_ia"),
            "evaluacion": s.get("evaluacion"),
            "evaluacion_preguntas": self.motor.evaluacion["preguntas"] if self.motor.evaluacion else None,
            "uso_ia": s.get("uso_ia"),
        }

    def marcar_prueba(self, codigo: str, valor: Optional[bool]) -> bool:
        s = self.motor.almacen.por_codigo(codigo)
        if not s:
            return False
        s["es_prueba"] = valor  # None = volver a automático (por nombre)
        self.motor.almacen._escribir(self.motor.almacen.dir_s / f"{s['sesion_id']}.json", s)
        return True

    # ---- descargas ----
    def csv(self, filas: list[dict]) -> str:
        """Una fila por alumno (mismas columnas que /api/admin/exportar.csv + versión y si es prueba).
        Se arma con los resúmenes que ya están en memoria: no vuelve a leer los archivos."""
        cab = (["codigo", "nombre", "estado", "inicio", "fin", "contestadas"]
               + [f"r{i}" for i in range(1, 61)]
               + [f"prom_{k}" for k in CLAVES] + [f"nivel_{k}" for k in CLAVES]
               + ["riasec_dominante", "codigo_holland"]
               + [f"top{n}_{c}" for n in (1, 2, 3) for c in ("clave", "area", "afinidad")]
               + ["version_parametros", "alertas", "version_nombre", "es_prueba"]
               + ["eval_fecha", "eval_p1", "eval_p2", "eval_p3"]
               + [f"eval_p4_lugar{n}_{c}" for n in (1, 2, 3) for c in ("area", "respuesta")] + ["eval_p5"])
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cab)
        for f in filas:
            fila = [f["codigo"], f["nombre"], f["estado_base"], f["creada"], f["completada"] or "", f["contestadas"]]
            fila += [f["valores"].get(i, "") for i in range(1, 61)]
            if f["promedios"]:
                fila += [RES.texto_2dec(f["promedios"][k]) for k in CLAVES]
                fila += [f["etiquetas"][k] for k in CLAVES]
                fila += [f["dominante"], f["holland"]]
                for t in f["top3"]:
                    fila += [t["clave"], t["area"], t["afinidad_texto"]]
                fila += [f["version_huella"]]
            else:
                fila += [""] * (len(CLAVES) * 2 + 2 + 9 + 1)
            fila += [f["alertas"], f["version"] or "", "sí" if f["es_prueba"] else "no"]
            ev = f.get("evaluacion") or {}
            fila += [ev.get("enviada_en", ""), ev.get("p1", ""), ev.get("p2", ""), ev.get("p3", "")]
            p4 = {x.get("lugar"): x for x in ev.get("p4") or []}
            for n in (1, 2, 3):
                fila += [(p4.get(n) or {}).get("area", ""), (p4.get(n) or {}).get("respuesta", "")]
            fila += [ev.get("p5", "")]
            w.writerow(fila)
        return "\ufeff" + buf.getvalue()

    def filas_de(self, codigos: list[str]) -> list[dict]:
        """Resúmenes (de la memoria) de esos códigos, en ese orden."""
        por_codigo = {f["codigo"]: f for f in self.resumenes()}
        return [por_codigo[c] for c in codigos if c in por_codigo]

    def _hoja_evaluacion(self, wb, s: dict) -> None:
        """Hoja nueva al final del libro con la evaluación del alumno (las hojas del cliente no se tocan)."""
        from openpyxl.styles import Alignment, Font
        ws = wb.create_sheet("Evaluación VOKai")
        ws.column_dimensions["A"].width = 70
        ws.column_dimensions["B"].width = 40
        ws["A1"] = f"Evaluación del instrumento · {s['codigo']} · {(s.get('alumno') or {}).get('nombre') or ''}"
        ws["A1"].font = Font(bold=True, size=12)
        ev = s.get("evaluacion")
        if not ev or not self.motor.evaluacion:
            ws["A3"] = "El alumno todavía no contesta la evaluación."
            return
        ws["A2"] = f"Enviada: {ev.get('enviada_en', '')}"
        fila = 4
        for n, q in enumerate(self.motor.evaluacion["preguntas"], 1):
            ws.cell(fila, 1, f"{n}. {q['texto']}").font = Font(bold=True)
            ws.cell(fila, 1).alignment = Alignment(wrap_text=True, vertical="top")
            if q["tipo"] == "areas_si_no":
                for x in ev.get(q["id"]) or []:
                    fila += 1
                    ws.cell(fila, 1, f"   {x.get('lugar')}. {x.get('area')}")
                    ws.cell(fila, 2, x.get("respuesta"))
            else:
                ws.cell(fila, 2, ev.get(q["id"]) or "")
                ws.cell(fila, 2).alignment = Alignment(wrap_text=True, vertical="top")
            fila += 2

    def excel(self, codigo: str) -> Optional[bytes]:
        """Copia del Excel del cliente con las respuestas del alumno en Cuestionario!E5:E64."""
        if not self.plantilla_excel or not self.plantilla_excel.exists():
            return None
        s = self.motor.almacen.por_codigo(codigo)
        if not s:
            return None
        import openpyxl
        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "vokai.xlsx"
            shutil.copyfile(self.plantilla_excel, destino)
            wb = openpyxl.load_workbook(destino)
            ws = wb["Cuestionario"]
            for i in range(1, 61):
                if ws.cell(i + 4, 1).value != i:
                    raise ValueError("la plantilla de Excel cambió de formato")
                x = s["respuestas"].get(str(i))
                ws.cell(i + 4, 5).value = x["valor"] if x else None
            self._hoja_evaluacion(wb, s)
            wb.save(destino)
            return destino.read_bytes()
