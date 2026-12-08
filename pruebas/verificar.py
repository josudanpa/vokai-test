"""Compara el JSON final de una prueba contra lo que el guion quería contestar (campo 'respaldo')."""
import json, sys
from collections import Counter
sys.stdout.reconfigure(encoding="utf-8")
guion = json.load(open(sys.argv[1], encoding="utf-8"))
r = json.load(open(sys.argv[2], encoding="utf-8"))
esperado = [guion["respaldo"][str(i)] for i in range(1, 61)]
v = r["valores_en_orden"]
dif = [(i + 1, esperado[i], v[i]) for i in range(60) if esperado[i] != v[i]]
print(f"completo={r['completo']} contestadas={r['contestadas']} validos_1a5={all(x in (1,2,3,4,5) for x in v)}")
print("como se obtuvo:", dict(Counter(x['como_se_obtuvo'] for x in r['respuestas'].values())))
print("con aclaraciones:", [k for k, x in r['respuestas'].items() if x['aclaraciones']], "| corregidas:", [k for k, x in r['respuestas'].items() if x['correcciones']])
print("distinto a lo que el guion pretendía (id, esperado, guardado):", dif or "ninguno")
print("alertas:", r["alertas"], "| duración min:", r["duracion_minutos"])
