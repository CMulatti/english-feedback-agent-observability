"""
Exporta el registro de eventos (trazas y spans) a JSON Lines.

JSON Lines (.jsonl) es el formato habitual para logs: un objeto JSON por línea, uno por span.
Se puede abrir con cualquier herramienta (pandas, Grafana, Kibana) y deja en el repositorio
una copia de los datos con que se calcularon las métricas, ya que data/eventos.db no se sube.

Uso (desde la raíz del proyecto):
    python -m scripts.exportar_registros

Escribe evidence/stage3/eventos.jsonl (cada exportación reemplaza la anterior).
Los eventos no contienen textos de los cadetes: solo duraciones, tokens, resultados,
códigos de cadete y los argumentos de las tools del chat.
"""

import json
import sqlite3

from config import settings
from agent.observability import crear_tabla_eventos


def exportar(destino=None):
    """Escribe un span por línea y devuelve cuántos se exportaron."""
    destino = destino or settings.BASE_DIR / "evidence" / "stage3" / "eventos.jsonl"
    destino.parent.mkdir(parents=True, exist_ok=True)
    crear_tabla_eventos()
    with sqlite3.connect(settings.EVENTOS_DB_PATH) as conexion:
        conexion.row_factory = sqlite3.Row                 # cada fila se puede leer como diccionario
        filas = conexion.execute("SELECT * FROM eventos ORDER BY id").fetchall()
    with open(destino, "w", encoding="utf-8") as archivo:
        for fila in filas:
            archivo.write(json.dumps(dict(fila), ensure_ascii=False) + "\n")
    return len(filas)


if __name__ == "__main__":
    cantidad = exportar()
    print(f"{cantidad} eventos exportados a evidence/stage3/eventos.jsonl")