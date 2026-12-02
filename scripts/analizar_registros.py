"""
Análisis de registros y trazas (Etapa 3).

Calcula las cinco métricas con los datos reales del agente y busca puntos críticos:
cuellos de botella, llamadas lentas, errores y derivaciones.

Uso (desde la raíz del proyecto):
    python -m scripts.analizar_registros

El informe se imprime y se guarda en evidence/stage3/ en dos formatos:
- analisis_<fecha-hora>.md: para leer.
- analisis_<fecha-hora>.json: los mismos números, para compararlos entre análisis o usarlos en otra herramienta.
No llama al modelo ni modifica los datos. Los cálculos están en agent/metricas.py;
aquí solo se escriben los resultados, una función por sección del informe.
"""

import json
from datetime import date, datetime

import pandas as pd

from config import settings
from agent import metricas
from agent.chat import MAX_PASOS

UMBRAL_LLAMADA_LENTA_S = 10

# Metas del proyecto (alcance de la Etapa 2) y referencias de los apuntes de clase
META_LATENCIA_S = 90
META_A_MEDIO_PUNTO = 0.70
RELACION_SANA = (4, 6)              # entrada/salida entre 4:1 y 6:1
ALERTA_ERROR_TOOL = 0.025           # más de 2,5%
ALERTA_ESCALAMIENTO = 0.08          # más de 8%


# ---------- Formato ----------

def pct(valor):
    return "–" if valor is None else f"{valor:.0%}"


def num(valor, decimales=1):
    return "–" if valor is None else f"{valor:,.{decimales}f}".replace(",", " ")


def seg(valor, decimales=1):
    return "–" if valor is None else f"{num(valor, decimales)} s"


def tabla(df, columnas=None):
    """DataFrame → tabla Markdown. Las fechas se muestran como texto y los decimales con 2 cifras."""
    if df is None or len(df) == 0:
        return ["_(sin datos)_"]
    if columnas:
        df = df[columnas]
    lineas = ["| " + " | ".join(str(c) for c in df.columns) + " |",
              "|" + "---|" * len(df.columns)]
    for _, fila in df.iterrows():
        celdas = [f"{v:.2f}" if isinstance(v, float) else str(v) for v in fila]
        lineas.append("| " + " | ".join(celdas) + " |")
    return lineas


# ---------- Secciones del informe ----------

def seccion_datos(eventos, evaluaciones, ejecuciones):
    con_traza = eventos[eventos["traza_id"].notna()]
    operaciones = metricas.raices(eventos)["nombre"].value_counts()
    return ["## Datos analizados", "",
            f"- Eventos en el registro: {len(eventos)} ({len(con_traza)} con traza; "
            f"los anteriores a la Etapa 3 no tienen traza)",
            f"- Trazas: {con_traza['traza_id'].nunique()} ("
            + ", ".join(f"{cantidad} {nombre}" for nombre, cantidad in operaciones.items()) + ")",
            f"- Evaluaciones confirmadas por el profesor: {len(evaluaciones)}",
            f"- Ejecuciones de evaluation/: {ejecuciones['ejecucion'].nunique() if len(ejecuciones) else 0}", ""]


def seccion_latencia(eventos):
    lat = metricas.latencia(eventos)
    evaluacion, reparto = lat["evaluacion"], lat["reparto"]
    frio = metricas.arranque_en_frio(eventos)
    lentas = metricas.llamadas_lentas(eventos, UMBRAL_LLAMADA_LENTA_S)

    def fila(nombre, datos, decimales=1):
        return (f"| {nombre} | {datos['n']} | {seg(datos['p50'], decimales)} | "
                f"{seg(datos['p95'], decimales)} | {seg(datos['max'], decimales)} |")

    cumplida = evaluacion["max"] is not None and evaluacion["max"] < META_LATENCIA_S
    lineas = ["## 1. Latencia", "",
              "| Operación | n | p50 | p95 | Máximo |", "|---|---|---|---|---|",
              fila("Evaluación con el modelo", evaluacion),
              fila("Texto derivado (sin modelo)", lat["derivada"], 2),
              fila("Pregunta en el chat", lat["chat"]),
              fila("Una llamada al modelo", lat["llamada_modelo"]), "",
              f"Meta: evaluación en menos de {META_LATENCIA_S} s → "
              f"{'cumplida' if cumplida else 'revisar'} (máximo {seg(evaluacion['max'])}).", "",
              f"**Dónde se va el tiempo de una evaluación:** modelo {pct(reparto['modelo'])}, "
              f"búsquedas {pct(reparto['busqueda'])}, resto {pct(reparto['resto'])}.", "",
              f"**Arranque en frío:** la primera búsqueda de cada sesión tarda {num(frio['primera_ms'], 0)} ms "
              f"(mediana de {frio['sesiones']} sesiones); las siguientes, {num(frio['siguientes_ms'], 0)} ms.", "",
              f"**Llamadas lentas:** {lentas['lentas']} de {lentas['total']} llamadas al modelo "
              f"({pct(lentas['tasa'])}) tardaron más de {UMBRAL_LLAMADA_LENTA_S} s y terminaron bien.", ""]
    if lentas["lentas"]:
        detalle = lentas["detalle"].assign(fecha_hora=lentas["detalle"]["fecha_hora"].astype(str))
        lineas += tabla(detalle) + [""]
    return lineas


def seccion_tokens(eventos):
    tok = metricas.tokens(eventos)
    relacion = tok["relacion_entrada_salida"]
    minimo, maximo = RELACION_SANA
    por_encima = relacion is not None and relacion > maximo
    return (["## 2. Tokens y costo", "",
             f"- Llamadas al modelo por evaluación: {num(tok['llamadas_por_evaluacion'])}",
             f"- Tokens por evaluación: {num(tok['entrada_por_evaluacion'], 0)} de entrada y "
             f"{num(tok['salida_por_evaluacion'], 0)} de salida",
             f"- Relación entrada/salida: {num(relacion)}:1 (referencia de clase: {minimo}:1 a {maximo}:1"
             f"{'; por encima' if por_encima else ''})",
             f"- Costo estimado por evaluación con un plan pago "
             f"({metricas.PRECIO_USD_POR_1K_TOKENS} USD por 1.000 tokens): "
             f"{num(tok['costo_usd_por_evaluacion'] or 0, 4)} USD", "", "Por componente:", ""]
            + tabla(tok["por_componente"].fillna(0).astype(int).reset_index()) + [""])


def seccion_precision(evaluaciones, ejecuciones):
    precision = metricas.precision_por_ejecucion(ejecuciones)
    ajustes = metricas.ajustes_del_profesor(evaluaciones)
    lineas = ["## 3. Precisión", "", "**Agente frente a la profesora (evaluation/):**", ""]
    if len(precision):
        vista = precision.assign(fecha=precision["fecha"].dt.strftime("%Y-%m-%d %H:%M"))
        lineas += tabla(vista, ["fecha", "version", "puntajes", "dentro_del_rango", "a_medio_punto",
                                "diferencia_promedio"])
        por_version = metricas.precision_por_version(ejecuciones)
        lineas += ["", f"**Promedio por versión y día** (meta: {pct(META_A_MEDIO_PUNTO)} a 0,5 o menos):", ""]
        lineas += tabla(por_version.assign(dia=por_version["dia"].astype(str)))
    else:
        lineas += ["_(sin ejecuciones)_"]
    lineas += ["", f"**Ajustes del profesor en la app** ({len(evaluaciones)} evaluaciones reales, sin el "
                   f"historial ficticio de la demo): {ajustes['ajustados']} de {ajustes['puntajes']} "
                   f"puntajes ({pct(ajustes['tasa'])}); cambio promedio "
                   f"{num(ajustes.get('cambio_promedio'), 2)} banda.", ""]
    if len(ajustes["por_criterio"]):
        lineas += tabla(ajustes["por_criterio"].reset_index()) + [""]
    return lineas


def seccion_consistencia(evaluaciones, ejecuciones):
    cons = metricas.consistencia(ejecuciones, evaluaciones)
    rangos = ", ".join(f"{criterio} {rango:.2f}" for criterio, rango in cons["rango_por_criterio"].items())
    lineas = ["## 4. Consistencia", "",
              f"- Textos con desacuerdo entre corridas (1 banda o más): {cons['con_desacuerdo']} de "
              f"{cons['textos']} ({pct(cons['tasa'])})",
              f"- Rango promedio entre corridas, por criterio: {rangos or '–'}", ""]
    acciones = metricas.acciones_distintas_mismo_texto(ejecuciones)
    distintas = acciones[acciones["accion"].apply(len) > 1] if len(acciones) else acciones
    if len(distintas):
        lineas += ["**Mismo texto, acciones distintas según la ejecución:**", ""]
        lineas += [f"- {fila['texto']}: {', '.join(fila['accion'])}" for _, fila in distintas.iterrows()]
        lineas += [""]
    return lineas


def seccion_errores(eventos):
    err = metricas.errores(eventos)
    der = metricas.derivacion(eventos)
    tipos = ", ".join(f"{tipo}: {cantidad}" for tipo, cantidad in err["por_tipo"].items())
    acciones = ", ".join(f"{accion} {cantidad}" for accion, cantidad in der["acciones"].items())
    lineas = ["## 5. Errores y derivación", "",
              f"- Llamadas al modelo con error: {pct(err['tasa_error_llm'])} de {err['llamadas_llm']}"
              + (f" ({tipos})" if tipos else ""),
              f"- Tools con error: {pct(err['tasa_error_tool'])} de {err['llamadas_tool']} "
              f"(alerta de clase: más de {ALERTA_ERROR_TOOL:.1%})",
              f"- Evaluaciones con errores del modelo: {err['trazas_con_errores_llm']}; "
              f"terminaron bien gracias a los reintentos: {err['trazas_recuperadas']}"
              + (f" ({err['errores_sin_traza']} errores son anteriores a las trazas y no se pueden "
                 f"asociar a una evaluación)" if err["errores_sin_traza"] else ""),
              f"- Acciones del planner ({der['evaluaciones']} evaluaciones): {acciones or '–'}",
              f"- Derivadas al profesor sin evaluar: {pct(der['tasa_escalar'])}; casos dudosos: "
              f"{pct(der['tasa_caso_dudoso'])} (alerta de clase para escalamiento: más de "
              f"{pct(ALERTA_ESCALAMIENTO)})", ""]
    if len(err["detalle"]):
        detalle = err["detalle"].assign(fecha_hora=err["detalle"]["fecha_hora"].astype(str))
        lineas += ["Errores registrados:", ""] + tabla(detalle) + [""]
    return lineas


def seccion_chat(eventos):
    chat = metricas.uso_del_chat(eventos)
    tools = ", ".join(f"{nombre} ({cantidad})" for nombre, cantidad in chat["tools"].items())
    return ["## Chat", "",
            f"- Preguntas: {chat['preguntas']} ({chat['preguntas_con_traza']} con traza)",
            f"- Pasos por pregunta (solo con traza): mediana {num(chat['pasos']['p50'], 0)}, "
            f"máximo {num(chat['pasos']['max'], 0)} (límite configurado: {MAX_PASOS})",
            f"- Tools elegidas: {tools or '–'}", ""]


# ---------- JSON ----------

def a_json(valor):
    """
    Convierte los resultados de metricas.py a tipos que JSON entiende:
    tablas de pandas → listas de filas, números de numpy → números de Python, NaN → null, fechas → texto.
    """
    if isinstance(valor, dict):
        return {str(clave): a_json(v) for clave, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [a_json(v) for v in valor]
    if isinstance(valor, pd.DataFrame):
        return a_json(valor.reset_index(drop=valor.index.name is None).to_dict(orient="records"))
    if isinstance(valor, pd.Series):
        return a_json(valor.to_dict())
    if isinstance(valor, (datetime, date, pd.Timestamp)):
        return valor.isoformat()
    if hasattr(valor, "item"):                    # números de numpy (int64, float64, bool_)
        valor = valor.item()
    if isinstance(valor, float):
        return None if pd.isna(valor) else round(valor, 4)
    return valor


def datos_json(eventos, evaluaciones, ejecuciones):
    """Los mismos resultados del informe, como un diccionario listo para guardar en JSON."""
    lentas = metricas.llamadas_lentas(eventos, UMBRAL_LLAMADA_LENTA_S)
    tokens = metricas.tokens(eventos)
    ajustes = metricas.ajustes_del_profesor(evaluaciones)
    errores = metricas.errores(eventos)
    return a_json({
        "generado": datetime.now().isoformat(timespec="seconds"),
        "datos": {"eventos": len(eventos), "eventos_con_traza": int(eventos["traza_id"].notna().sum()),
                  "evaluaciones_confirmadas": len(evaluaciones),
                  "ejecuciones_evaluation": ejecuciones["ejecucion"].nunique() if len(ejecuciones) else 0},
        "resumen": metricas.resumen(eventos, evaluaciones, ejecuciones),
        "latencia": metricas.latencia(eventos),
        "arranque_en_frio": metricas.arranque_en_frio(eventos),
        "llamadas_lentas": {"umbral_s": UMBRAL_LLAMADA_LENTA_S, "total": lentas["total"],
                            "lentas": lentas["lentas"], "tasa": lentas["tasa"]},
        "tokens": tokens,
        "precision_por_version": metricas.precision_por_version(ejecuciones),
        "ajustes_del_profesor": {clave: ajustes[clave] for clave in ("puntajes", "ajustados", "tasa", "por_criterio")},
        "consistencia": metricas.consistencia(ejecuciones, evaluaciones),
        "errores": {clave: v for clave, v in errores.items() if clave != "detalle"},
        "derivacion": metricas.derivacion(eventos),
        "chat": metricas.uso_del_chat(eventos),
    })


# ---------- Informe ----------

def main():
    eventos = metricas.cargar_eventos()
    evaluaciones = metricas.cargar_evaluaciones()
    ejecuciones = metricas.cargar_ejecuciones()

    lineas = ["# Análisis de registros y trazas", "", f"Generado: {datetime.now():%Y-%m-%d %H:%M}", ""]
    lineas += seccion_datos(eventos, evaluaciones, ejecuciones)
    lineas += seccion_latencia(eventos)
    lineas += seccion_tokens(eventos)
    lineas += seccion_precision(evaluaciones, ejecuciones)
    lineas += seccion_consistencia(evaluaciones, ejecuciones)
    lineas += seccion_errores(eventos)
    lineas += seccion_chat(eventos)

    texto = "\n".join(lineas) + "\n"
    print(texto)
    carpeta = settings.BASE_DIR / "evidence" / "stage3"
    carpeta.mkdir(parents=True, exist_ok=True)
    nombre = f"analisis_{datetime.now():%Y%m%d-%H%M}"
    (carpeta / f"{nombre}.md").write_text(texto, encoding="utf-8")
    datos = datos_json(eventos, evaluaciones, ejecuciones)
    (carpeta / f"{nombre}.json").write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Informe guardado en {carpeta / nombre}.md y .json")


if __name__ == "__main__":
    main()