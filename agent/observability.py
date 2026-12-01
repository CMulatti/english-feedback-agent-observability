"""
Registro de ejecución y trazas (observabilidad).

Se guarda en su propia base de datos (data/eventos.db), separada de la memoria del agente:
así, reiniciar las memorias para una demo o una evaluación no borra el registro.

Cada fila de la tabla 'eventos' es un SPAN: una operación con su duración, sus tokens
y su resultado. Los spans se agrupan en TRAZAS:

    evaluacion                 (raíz: lo que pidió el profesor)
    ├─ revisar_texto           (tool)
    ├─ consultar_historial     (tool)
    ├─ buscar_casos            (retriever)
    └─ evaluar_texto           (tool)
       ├─ retrieve_context     (retriever)
       └─ evaluar_texto ×3     (llm)

- traza_id: igual para todos los spans de una misma operación del profesor.
- span_id: identifica cada fila.
- span_padre_id: el span dentro del cual ocurrió (vacío en la raíz).
- tipo: raiz, tool, llm o retriever (los tipos de span de OpenInference).

Todo pasa por tres piezas:
- registrar_evento(): guarda una fila. Si hay una traza abierta, la conecta sola.
- @trazar("evaluacion"): abre una traza nueva (el span raíz).
- @registrar_span(...) y @registrar_tool: miden una función como span hijo.

Para saber "dónde estamos" se usan contextvars: variables que recuerdan la traza y el span
actuales mientras se ejecuta una función, sin tener que pasar los identificadores a mano.
"""

import contextvars
import functools
import sqlite3
import time
import uuid
from datetime import datetime

from config import settings

# Identificador de la sesión actual (cada vez que se abre la app)
SESION_ID = uuid.uuid4().hex[:8]

# Traza y span en curso. None significa "no estamos dentro de ninguna traza".
_traza_actual = contextvars.ContextVar("traza_actual", default=None)
_span_actual = contextvars.ContextVar("span_actual", default=None)

# Tipo de span por defecto según el componente que registra el evento
TIPO_POR_COMPONENTE = {"tool": "tool", "llm": "llm", "memoria": "retriever"}

COLUMNAS_TRAZA = ["traza_id", "span_id", "span_padre_id", "tipo"]

# Marca para "no se indicó el padre": se usa el span en curso. (None significa "sin padre".)
_PADRE_ACTUAL = object()


def nuevo_id():
    return uuid.uuid4().hex[:12]


# ---------- Tabla ----------

def crear_tabla_eventos():
    with sqlite3.connect(settings.EVENTOS_DB_PATH) as conexion:
        conexion.execute("""
            CREATE TABLE IF NOT EXISTS eventos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha_hora TEXT NOT NULL,
                sesion_id TEXT,
                componente TEXT,
                nombre TEXT,
                modelo TEXT,
                duracion_ms INTEGER,
                tokens_entrada INTEGER,
                tokens_salida INTEGER,
                resultado TEXT,
                tipo_error TEXT,
                detalle TEXT
            )
        """)
        # Las columnas de trazas se agregaron en la Etapa 3. Si la tabla ya existía
        # (con eventos anteriores), se agregan sin borrar nada: esos eventos quedan sin traza.
        existentes = {fila[1] for fila in conexion.execute("PRAGMA table_info(eventos)")}
        for columna in COLUMNAS_TRAZA:
            if columna not in existentes:
                conexion.execute(f"ALTER TABLE eventos ADD COLUMN {columna} TEXT")


def registrar_evento(componente, nombre, resultado, duracion_ms=None, modelo=None,
                     tokens_entrada=None, tokens_salida=None, tipo_error=None, detalle=None,
                     tipo=None, span_id=None, span_padre_id=_PADRE_ACTUAL):
    """
    Guarda un evento (un span). componente es 'tool', 'llm', 'memoria' o 'traza';
    resultado es 'ok' o 'error'. Si hay una traza abierta, el evento queda conectado
    a ella automáticamente: su padre es el span en curso.
    """
    crear_tabla_eventos()
    tipo = tipo or TIPO_POR_COMPONENTE.get(componente, componente)
    if span_padre_id is _PADRE_ACTUAL:
        span_padre_id = _span_actual.get()
    with sqlite3.connect(settings.EVENTOS_DB_PATH) as conexion:
        conexion.execute("""
            INSERT INTO eventos (fecha_hora, sesion_id, componente, nombre, modelo, duracion_ms,
                                 tokens_entrada, tokens_salida, resultado, tipo_error, detalle,
                                 traza_id, span_id, span_padre_id, tipo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (datetime.now().isoformat(timespec="seconds"), SESION_ID, componente, nombre,
              modelo, duracion_ms, tokens_entrada, tokens_salida, resultado, tipo_error,
              (detalle or "")[:300], _traza_actual.get(), span_id or nuevo_id(),
              span_padre_id, tipo))


# ---------- Spans ----------

def _medir(funcion, nombre, componente, tipo, resumen, args, kwargs, abre_traza):
    """
    Ejecuta la función como un span: lo marca como "span actual" mientras corre
    (para que sus hijos lo reconozcan como padre), mide la duración y lo registra al final.
    """
    span_id = nuevo_id()
    padre = None if abre_traza else _span_actual.get()
    token_traza = _traza_actual.set(nuevo_id()) if abre_traza else None
    token_span = _span_actual.set(span_id)
    inicio = time.time()
    try:
        resultado = funcion(*args, **kwargs)
    except Exception as error:
        registrar_evento(componente, nombre, "error", int((time.time() - inicio) * 1000),
                         tipo_error="exception", detalle=str(error), tipo=tipo,
                         span_id=span_id, span_padre_id=padre)
        raise
    else:
        con_error = isinstance(resultado, dict) and "error" in resultado
        registrar_evento(componente, nombre, "error" if con_error else "ok",
                         int((time.time() - inicio) * 1000),
                         tipo_error=f"{tipo}_error" if con_error else None,
                         detalle=resumen(resultado) if resumen else None, tipo=tipo,
                         span_id=span_id, span_padre_id=padre)
        return resultado
    finally:
        _span_actual.reset(token_span)
        if token_traza is not None:
            _traza_actual.reset(token_traza)


def trazar(nombre, resumen=None):
    """
    Decorador que abre una TRAZA nueva: la función es el span raíz, y todo lo que ocurra
    dentro (tools, llamadas al modelo, búsquedas) queda conectado a ella.
    resumen: función opcional que recibe el resultado y devuelve un texto para 'detalle'
    (por ejemplo, la acción del planner).
    """
    def decorador(funcion):
        @functools.wraps(funcion)
        def envoltura(*args, **kwargs):
            return _medir(funcion, nombre, "traza", "raiz", resumen, args, kwargs,
                          abre_traza=True)
        return envoltura
    return decorador


def registrar_span(tipo, componente=None):
    """Decorador que mide una función como span hijo del span en curso (por ejemplo, un retriever)."""
    def decorador(funcion):
        @functools.wraps(funcion)
        def envoltura(*args, **kwargs):
            return _medir(funcion, funcion.__name__, componente or tipo, tipo, None,
                          args, kwargs, abre_traza=False)
        return envoltura
    return decorador


def registrar_tool(funcion):
    """
    Decorador para las tools: mide cuánto tarda y registra si terminó bien o con error.
    Se escribe justo debajo de @tool. functools.wraps conserva el nombre y el docstring
    de la función, que LangChain necesita para describir la tool al LLM.
    """
    return registrar_span("tool")(funcion)


# ---------- Lectura ----------

def obtener_eventos(limite=20):
    """Devuelve los últimos eventos registrados (para revisar o probar)."""
    crear_tabla_eventos()
    with sqlite3.connect(settings.EVENTOS_DB_PATH) as conexion:
        conexion.row_factory = sqlite3.Row
        filas = conexion.execute(
            "SELECT * FROM eventos ORDER BY id DESC LIMIT ?", (limite,)).fetchall()
    return [dict(fila) for fila in filas]


def obtener_traza(traza_id):
    """Devuelve todos los spans de una traza, en el orden en que se registraron."""
    crear_tabla_eventos()
    with sqlite3.connect(settings.EVENTOS_DB_PATH) as conexion:
        conexion.row_factory = sqlite3.Row
        filas = conexion.execute(
            "SELECT * FROM eventos WHERE traza_id = ? ORDER BY id", (traza_id,)).fetchall()
    return [dict(fila) for fila in filas]