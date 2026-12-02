"""
Métricas de observabilidad (Etapa 3).

Lee tres fuentes y calcula las cinco métricas del agente:

- data/eventos.db             → spans y trazas: latencia, tokens, errores, uso de tools.
- data/agent.db               → evaluaciones confirmadas: ajustes del profesor y corridas.
- evidence/stage*/<ejecución>/ → evaluaciones de evaluation/ comparadas con profesor.

Cada función recibe datos ya cargados (DataFrames de pandas) y devuelve números o tablas,
así el script de análisis y el dashboard usan exactamente los mismos cálculos.
Este módulo no llama al modelo ni escribe nada.
"""

import json
import re
import sqlite3

import pandas as pd

from config import settings
from agent.observability import crear_tabla_eventos
from agent.memory.long_term import crear_tablas

CRITERIOS = ["Content", "Organization", "Language"]

# Precio de referencia por 1.000 tokens (apuntes de clase: Gemini Flash, ~0,00015 USD).
# El modelo que usamos es gratuito; el costo es una estimación si se pasara a un plan pago.
PRECIO_USD_POR_1K_TOKENS = 0.00015


# ---------- Carga ----------

def cargar_eventos(ruta=None):
    """Todos los eventos (spans) como DataFrame, con la fecha como datetime."""
    crear_tabla_eventos()                 # si la base es antigua, agrega las columnas de trazas
    with sqlite3.connect(ruta or settings.EVENTOS_DB_PATH) as conexion:
        eventos = pd.read_sql_query("SELECT * FROM eventos ORDER BY id", conexion)
    eventos["fecha_hora"] = pd.to_datetime(eventos["fecha_hora"])
    return eventos


def cargar_evaluaciones(ruta=None, incluir_ficticias=False):
    """
    Evaluaciones confirmadas por el profesor (memoria de largo plazo).
    El historial de la demo creado por scripts/seed_data.py tiene modelo = "mock": sus corridas
    y ajustes son aleatorios, así que se excluye de las métricas salvo que se pida.
    """
    crear_tablas()                        # si todavía no hay evaluaciones, crea la tabla vacía
    with sqlite3.connect(ruta or settings.DB_PATH) as conexion:
        evaluaciones = pd.read_sql_query("SELECT * FROM evaluaciones ORDER BY id", conexion)
    if not incluir_ficticias:
        evaluaciones = evaluaciones[evaluaciones["modelo"] != "mock"].reset_index(drop=True)
    for campo in ("corridas", "propuesto", "final", "razones", "debilidades"):
        evaluaciones[campo] = evaluaciones[campo].apply(lambda x: json.loads(x) if x else None)
    return evaluaciones


def leer_rango_profesora(linea):
    """'Content 3 | Organization 4 | Language 2.5 or 3' -> {'Content': (3, 3), ..., 'Language': (2.5, 3)}"""
    rangos = {}
    for parte in linea.split("|"):
        palabras = parte.split()
        valores = [float(p.replace(",", ".")) for p in palabras[1:] if p != "or"]
        rangos[palabras[0]] = (min(valores), max(valores))
    return rangos


def cargar_rangos_profesora(carpeta=None):
    """Puntajes de la profesora para cada texto de evaluation/."""
    carpeta = carpeta or settings.BASE_DIR / "evaluation"
    rangos = {}
    for ruta in sorted(carpeta.glob("*.md")):
        linea = re.search(r"Original scores:\s*(.+)", ruta.read_text(encoding="utf-8"))
        if linea:
            rangos[ruta.stem] = leer_rango_profesora(linea.group(1))
    return rangos


def cargar_ejecuciones(carpetas=None, rangos=None):
    """
    Una fila por ejecución × texto × criterio, a partir de los JSON que guarda
    scripts/evaluate_agent.py. Las carpetas se llaman <modelo>_<versión>_<AAAAMMDD-HHMM>.
    """
    carpetas = carpetas or [settings.BASE_DIR / "evidence" / "stage2",
                            settings.BASE_DIR / "evidence" / "stage3"]
    rangos = rangos if rangos is not None else cargar_rangos_profesora()
    filas = []
    for base in carpetas:
        for carpeta in sorted(base.glob("*_*_*")):
            partes = carpeta.name.rsplit("_", 2)
            if len(partes) != 3 or not carpeta.is_dir():
                continue
            modelo, version, fecha = partes
            for archivo in sorted(carpeta.glob("*.json")):
                resultado = json.loads(archivo.read_text(encoding="utf-8"))
                evaluacion = resultado.get("evaluacion")
                if not evaluacion or archivo.stem not in rangos:
                    continue
                for criterio in CRITERIOS:
                    minimo, maximo = rangos[archivo.stem][criterio]
                    propuesta = evaluacion["mediana"][criterio]
                    corridas = [c[criterio] for c in evaluacion["corridas"]]
                    filas.append({
                        "ejecucion": carpeta.name, "fecha": pd.to_datetime(fecha, format="%Y%m%d-%H%M"),
                        "modelo": modelo, "version": version, "texto": archivo.stem,
                        "criterio": criterio, "corridas": corridas, "propuesta": propuesta,
                        "minimo": minimo, "maximo": maximo,
                        "distancia": distancia_al_rango(propuesta, minimo, maximo),
                        "rango_corridas": max(corridas) - min(corridas),
                        "accion": (resultado.get("accion") or {}).get("tipo"),
                    })
    return pd.DataFrame(filas)


def distancia_al_rango(puntaje, minimo, maximo):
    """0 si el puntaje está dentro del rango de la profesora; si no, cuánto se aleja (con signo)."""
    if puntaje < minimo:
        return puntaje - minimo
    if puntaje > maximo:
        return puntaje - maximo
    return 0.0


# ---------- Ayudas ----------

def promedio(serie):
    """Promedio de una columna, o None si no hay datos (en vez de un error o NaN)."""
    return serie.mean() if len(serie) else None


def llamadas_al_modelo(eventos, nombre=None, solo_ok=False):
    """
    Las llamadas al modelo. Se filtra por 'componente' (no por 'tipo') para incluir
    también los eventos anteriores a las trazas, que no tienen tipo.
    """
    llamadas = eventos[eventos["componente"] == "llm"]
    if nombre:
        llamadas = llamadas[llamadas["nombre"] == nombre]
    if solo_ok:
        llamadas = llamadas[llamadas["resultado"] == "ok"]
    return llamadas


def evaluaciones_con_modelo(eventos):
    """Trazas de evaluación que llegaron al modelo (las derivadas en el paso 3 no lo usan)."""
    trazas = desglose_por_traza(eventos)
    return trazas[trazas["llamadas_llm"] > 0] if len(trazas) else trazas


# ---------- Trazas ----------

def raices(eventos, nombre=None):
    """Los spans raíz (una fila por operación del profesor)."""
    filas = eventos[eventos["tipo"] == "raiz"]
    return filas[filas["nombre"] == nombre] if nombre else filas


def desglose_por_traza(eventos, nombre="evaluacion"):
    """
    Una fila por traza: duración total y cuánto de ese tiempo fue modelo, búsquedas (retriever)
    y el resto (nuestro código y tools sin modelo). También tokens y llamadas al modelo.
    """
    filas = []
    for _, raiz in raices(eventos, nombre).iterrows():
        spans = eventos[eventos["traza_id"] == raiz["traza_id"]]
        llm = spans[spans["tipo"] == "llm"]
        retriever = spans[spans["tipo"] == "retriever"]
        ms_llm, ms_retriever = llm["duracion_ms"].fillna(0).sum(), retriever["duracion_ms"].fillna(0).sum()
        filas.append({
            "traza_id": raiz["traza_id"], "fecha_hora": raiz["fecha_hora"],
            "sesion_id": raiz["sesion_id"], "accion": raiz["detalle"],
            "total_ms": raiz["duracion_ms"], "modelo_ms": ms_llm, "busqueda_ms": ms_retriever,
            "resto_ms": max(raiz["duracion_ms"] - ms_llm - ms_retriever, 0),
            "llamadas_llm": len(llm), "errores_llm": int((llm["resultado"] == "error").sum()),
            "tokens_entrada": llm["tokens_entrada"].fillna(0).sum(),
            "tokens_salida": llm["tokens_salida"].fillna(0).sum(),
        })
    return pd.DataFrame(filas)


def arbol_de_traza(eventos, traza_id):
    """
    Los spans de una traza ordenados como árbol: primero el padre y debajo sus hijos.
    La columna 'nivel' indica la profundidad (0 = raíz), para dibujarlo con sangría.
    Los hijos se registran antes que el padre (el padre termina último), por eso se reordena.
    """
    spans = eventos[eventos["traza_id"] == traza_id]
    hijos = {}
    for _, span in spans.iterrows():
        padre = None if pd.isna(span["span_padre_id"]) else span["span_padre_id"]   # pandas usa NaN para "vacío"
        hijos.setdefault(padre, []).append(span)

    filas = []

    def agregar(span, nivel):
        filas.append({**span.to_dict(), "nivel": nivel})
        for hijo in hijos.get(span["span_id"], []):
            agregar(hijo, nivel + 1)

    for raiz in hijos.get(None, []):
        agregar(raiz, 0)
    return pd.DataFrame(filas)


# ---------- 1. Latencia ----------

def percentiles(valores):
    serie = pd.Series(valores, dtype="float").dropna()
    if serie.empty:
        return {"n": 0, "p50": None, "p95": None, "max": None}
    return {"n": len(serie), "p50": serie.quantile(0.5), "p95": serie.quantile(0.95), "max": serie.max()}


def latencia(eventos):
    """p50, p95 y máximo (en segundos) de evaluaciones evaluadas por el modelo, de las derivadas y del chat."""
    trazas = desglose_por_traza(eventos)
    evaluadas = trazas[trazas["llamadas_llm"] > 0]
    derivadas = trazas[trazas["llamadas_llm"] == 0]
    chat = raices(eventos, "pregunta_chat")
    llamadas = llamadas_al_modelo(eventos, "evaluar_texto", solo_ok=True)
    total_ms = max(evaluadas["total_ms"].sum(), 1)       # max(…, 1) evita dividir por cero
    return {
        "evaluacion": percentiles(evaluadas["total_ms"] / 1000),
        "derivada": percentiles(derivadas["total_ms"] / 1000),
        "chat": percentiles(chat["duracion_ms"] / 1000),
        "llamada_modelo": percentiles(llamadas["duracion_ms"] / 1000),
        "reparto": {   # qué fracción del tiempo de las evaluaciones va a cada parte
            "modelo": evaluadas["modelo_ms"].sum() / total_ms,
            "busqueda": evaluadas["busqueda_ms"].sum() / total_ms,
            "resto": evaluadas["resto_ms"].sum() / total_ms,
        },
    }


def arranque_en_frio(eventos):
    """Primera búsqueda de cada sesión (carga el modelo de embeddings) frente a las siguientes."""
    busquedas = eventos[eventos["nombre"] == "buscar_casos"].copy()
    if busquedas.empty:
        return {"primera_ms": None, "siguientes_ms": None, "sesiones": 0}
    busquedas["orden"] = busquedas.groupby("sesion_id").cumcount()
    primeras = busquedas[busquedas["orden"] == 0]["duracion_ms"]
    siguientes = busquedas[busquedas["orden"] > 0]["duracion_ms"]
    return {"primera_ms": primeras.median(), "siguientes_ms": siguientes.median() if len(siguientes) else None,
            "sesiones": len(primeras)}


def llamadas_lentas(eventos, umbral_s=10):
    """Llamadas al modelo que terminaron bien pero tardaron más del umbral (espera en el proveedor)."""
    llamadas = llamadas_al_modelo(eventos, "evaluar_texto", solo_ok=True)
    lentas = llamadas[llamadas["duracion_ms"] > umbral_s * 1000]
    return {"total": len(llamadas), "lentas": len(lentas),
            "tasa": len(lentas) / len(llamadas) if len(llamadas) else None,
            "detalle": lentas[["fecha_hora", "duracion_ms", "tokens_salida"]]}


# ---------- 2. Tokens y costo ----------

def tokens(eventos, precio=PRECIO_USD_POR_1K_TOKENS):
    """Tokens por evaluación, relación entrada/salida y costo estimado."""
    evaluadas = evaluaciones_con_modelo(eventos)
    llm = llamadas_al_modelo(eventos, solo_ok=True)
    entrada, salida = llm["tokens_entrada"].fillna(0).sum(), llm["tokens_salida"].fillna(0).sum()
    por_evaluacion = promedio(evaluadas["tokens_entrada"] + evaluadas["tokens_salida"]) if len(evaluadas) else None
    return {
        "entrada_por_evaluacion": promedio(evaluadas["tokens_entrada"]) if len(evaluadas) else None,
        "salida_por_evaluacion": promedio(evaluadas["tokens_salida"]) if len(evaluadas) else None,
        "llamadas_por_evaluacion": promedio(evaluadas["llamadas_llm"]) if len(evaluadas) else None,
        "relacion_entrada_salida": entrada / salida if salida else None,
        "costo_usd_por_evaluacion": por_evaluacion / 1000 * precio if por_evaluacion else None,
        "por_componente": llm.groupby("nombre")[["tokens_entrada", "tokens_salida"]].sum(),
    }


# ---------- 3. Precisión ----------

def precision_por_ejecucion(ejecuciones):
    """Agente frente a la profesora, por ejecución de evaluation/."""
    if ejecuciones.empty:
        return pd.DataFrame()
    agrupado = ejecuciones.groupby(["ejecucion", "fecha", "version"])
    tabla = agrupado.agg(
        puntajes=("distancia", "size"),
        dentro_del_rango=("distancia", lambda d: (d == 0).mean()),
        a_medio_punto=("distancia", lambda d: (d.abs() <= 0.5).mean()),
        diferencia_promedio=("distancia", lambda d: d.abs().mean()),
    ).reset_index()
    return tabla.sort_values("fecha")


def precision_por_version(ejecuciones):
    """Promedio por versión del prompt y por día: muestra la mejora de v2 a v3 y los cambios en el tiempo."""
    tabla = precision_por_ejecucion(ejecuciones)
    if tabla.empty:
        return tabla
    tabla["dia"] = tabla["fecha"].dt.date
    return tabla.groupby(["version", "dia"]).agg(
        ejecuciones=("ejecucion", "size"), dentro_del_rango=("dentro_del_rango", "mean"),
        a_medio_punto=("a_medio_punto", "mean"), diferencia_promedio=("diferencia_promedio", "mean"),
    ).reset_index()


def ajustes_del_profesor(evaluaciones):
    """Cuántos puntajes propuestos cambió el profesor al confirmar, por criterio."""
    filas = []
    for _, fila in evaluaciones.iterrows():
        if not fila["propuesto"] or not fila["final"]:
            continue
        for criterio in CRITERIOS:
            propuesto, final = fila["propuesto"].get(criterio), fila["final"].get(criterio)
            if propuesto is None or final is None:
                continue
            filas.append({"evaluacion_id": fila["id"], "criterio": criterio, "accion": fila["accion"],
                          "propuesto": propuesto, "final": final, "cambio": final - propuesto})
    ajustes = pd.DataFrame(filas)
    if ajustes.empty:
        return {"puntajes": 0, "ajustados": 0, "tasa": None, "por_criterio": pd.DataFrame()}
    ajustados = ajustes[ajustes["cambio"] != 0]
    return {"puntajes": len(ajustes), "ajustados": len(ajustados), "tasa": len(ajustados) / len(ajustes),
            "cambio_promedio": promedio(ajustados["cambio"].abs()) or 0,
            # Por criterio: cuántos puntajes subió y cuántos bajó el profesor
            "por_criterio": ajustes.groupby("criterio")["cambio"].agg(
                puntajes="size", subio=lambda c: (c > 0).sum(), bajo=lambda c: (c < 0).sum()),
            "detalle": ajustes}


# ---------- 4. Consistencia ----------

def consistencia(ejecuciones, evaluaciones=None):
    """
    Desacuerdo entre las 3 corridas: % de textos con alguna diferencia de 1 banda o más
    y rango promedio por criterio. Usa las evaluaciones de evaluation/ y, si se indican,
    también las confirmadas en la app.
    """
    filas = []
    if not ejecuciones.empty:
        for _, fila in ejecuciones.iterrows():
            filas.append({"origen": "evaluation/", "texto": f"{fila['ejecucion']}/{fila['texto']}",
                          "criterio": fila["criterio"], "rango": fila["rango_corridas"]})
    if evaluaciones is not None:
        for _, fila in evaluaciones.iterrows():
            if not fila["corridas"]:
                continue
            for criterio in CRITERIOS:
                valores = [c[criterio] for c in fila["corridas"] if criterio in c]
                if valores:
                    filas.append({"origen": "app", "texto": f"app/{fila['id']}", "criterio": criterio,
                                  "rango": max(valores) - min(valores)})
    rangos = pd.DataFrame(filas)
    if rangos.empty:
        return {"textos": 0, "con_desacuerdo": 0, "tasa": None, "rango_por_criterio": pd.Series(dtype=float)}
    por_texto = rangos.groupby("texto")["rango"].max()
    con_desacuerdo = (por_texto > settings.UMBRAL_DESACUERDO).sum()
    return {"textos": len(por_texto), "con_desacuerdo": int(con_desacuerdo),
            "tasa": con_desacuerdo / len(por_texto),
            "rango_por_criterio": rangos.groupby("criterio")["rango"].mean()}


def acciones_distintas_mismo_texto(ejecuciones):
    """Textos de evaluation/ que recibieron acciones distintas en distintas ejecuciones."""
    if ejecuciones.empty:
        return pd.DataFrame()
    acciones = ejecuciones.drop_duplicates(["ejecucion", "texto"]).groupby("texto")["accion"]
    return acciones.agg(lambda a: sorted(set(a))).reset_index()


# ---------- 5. Errores y derivación ----------

def errores(eventos):
    """Errores de las llamadas al modelo y de las tools, y si los reintentos los resolvieron."""
    llm = llamadas_al_modelo(eventos)
    tools = eventos[eventos["componente"] == "tool"]
    trazas = desglose_por_traza(eventos)
    con_errores = trazas[trazas["errores_llm"] > 0]
    return {
        "llamadas_llm": len(llm),
        "tasa_error_llm": (llm["resultado"] == "error").mean() if len(llm) else None,
        "por_tipo": llm[llm["resultado"] == "error"]["tipo_error"].value_counts(),
        "llamadas_tool": len(tools),
        "tasa_error_tool": (tools["resultado"] == "error").mean() if len(tools) else None,
        "errores_sin_traza": int(((llm["resultado"] == "error") & llm["traza_id"].isna()).sum()),
        "trazas_con_errores_llm": len(con_errores),
        # Si todos los intentos fallan, la evaluación se deriva al profesor (evaluacion_fallida);
        # si no se derivó, los reintentos resolvieron el error.
        "trazas_recuperadas": int((con_errores["accion"] != "escalar_profesor").sum()) if len(con_errores) else 0,
        "detalle": eventos[eventos["resultado"] == "error"][
            ["fecha_hora", "componente", "nombre", "tipo_error", "detalle"]],
    }


def derivacion(eventos):
    """Cuántas evaluaciones terminan con revisión especial del profesor (Human Escalation Rate)."""
    acciones = raices(eventos, "evaluacion")["detalle"].value_counts()
    total = acciones.sum()
    return {"evaluaciones": int(total), "acciones": acciones,
            "tasa_escalar": acciones.get("escalar_profesor", 0) / total if total else None,
            "tasa_caso_dudoso": acciones.get("caso_dudoso", 0) / total if total else None}


# ---------- Chat ----------

def uso_del_chat(eventos):
    """Qué tools eligió el modelo en el chat y cuántos pasos necesitó por pregunta."""
    chat = llamadas_al_modelo(eventos, "chat", solo_ok=True)
    usos, pasos = [], []
    for detalle in chat["detalle"].fillna(""):
        coincidencia = re.search(r"pasos: (\d+)", detalle)
        if coincidencia:
            pasos.append(int(coincidencia.group(1)))
        lista = detalle.split("tools:", 1)[-1]
        usos += re.findall(r"(\w+)\(", lista)
    return {"preguntas": len(chat), "preguntas_con_traza": int(chat["traza_id"].notna().sum()),
            "tools": pd.Series(usos, dtype="object").value_counts(), "pasos": percentiles(pasos)}


def resumen(eventos, evaluaciones, ejecuciones):
    """Los cinco indicadores principales, para las tarjetas del dashboard y el informe."""
    lat, tok = latencia(eventos), tokens(eventos)
    precision = precision_por_ejecucion(ejecuciones)
    cons, err = consistencia(ejecuciones, evaluaciones), errores(eventos)
    return {
        "latencia_p50_s": lat["evaluacion"]["p50"], "latencia_p95_s": lat["evaluacion"]["p95"],
        "tokens_por_evaluacion": (tok["entrada_por_evaluacion"] or 0) + (tok["salida_por_evaluacion"] or 0),
        "relacion_entrada_salida": tok["relacion_entrada_salida"],
        # Precisión de la versión actual del prompt (no se mezcla con versiones anteriores)
        "a_medio_punto": promedio(precision[precision["version"] == settings.VERSION_PROMPT]["a_medio_punto"])
                         if len(precision) else None,
        "tasa_desacuerdo": cons["tasa"],
        "tasa_error_llm": err["tasa_error_llm"],
        "tasa_ajuste_profesor": ajustes_del_profesor(evaluaciones)["tasa"] if len(evaluaciones) else None,
    }