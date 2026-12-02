"""
Dashboard de observabilidad (Etapa 3).

Segunda página de la app: Streamlit la muestra en la barra lateral porque está en la carpeta pages/.
Ejecutar como siempre: streamlit run app.py

Muestra las cinco métricas del agente con los mismos cálculos que scripts/analizar_registros.py
(todos están en agent/metricas.py). No llama al modelo ni modifica los datos.

El tema (claro u oscuro) se define en .streamlit/config.toml, no aquí.
"""

import math
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from config import settings
from agent import metricas
from agent.chat import MAX_PASOS

st.set_page_config(page_title="Observabilidad del agente", layout="wide")

# ---------- Umbrales ----------
# Metas del proyecto (Etapa 2) y referencias de los apuntes de clase

META_LATENCIA_S = 90            # meta del proyecto: evaluación en menos de 90 s
COLA_LENTA_S = 30               # p95 por encima de esto: la espera ya se nota
LLAMADA_LENTA_S = 10            # una llamada al modelo de más de 10 s es "lenta"
RELACION_SANA = (4, 6)          # apuntes de clase: entrada/salida entre 4:1 y 6:1
META_A_MEDIO_PUNTO = 0.70       # meta del proyecto: 70% de puntajes a 0,5 o menos
ALERTA_ERROR_TOOL = 0.025       # apuntes de clase: alerta si más de 2,5%
ALERTA_ESCALAMIENTO = 0.08      # apuntes de clase: alerta si más de 8%

# Modelos para la calculadora. Fuentes oficiales, revisadas el 1 y 2 de diciembre de 2026:
# - límites: página Rate limit de Google AI Studio (vista "Free" y vista "Tier 1" del proyecto;
#   en Tier 1, AI Studio muestra cuánto se suma al límite gratuito, por ejemplo +3.99K RPM)
# - precios del plan pago (USD por 1 millón de tokens de entrada y de salida): ai.google.dev/gemini-api/docs/pricing
MODELOS = {
    "Gemini 3.5 Flash-Lite": {"gratis": {"rpm": 15, "tpm": 250_000, "rpd": 500},
                              "pago": {"rpm": 4_005, "tpm": 4_000_000, "rpd": 150_000}, "precio": (0.30, 2.50)},
    "Gemini 3.1 Flash-Lite": {"gratis": {"rpm": 15, "tpm": 250_000, "rpd": 500},
                              "pago": {"rpm": 4_005, "tpm": 4_000_000, "rpd": 150_000}, "precio": (0.25, 1.50)},
    "Gemma 4 31B": {"gratis": {"rpm": 30, "tpm": 16_000, "rpd": 14_400},
                    "pago": None, "precio": None},     # solo plan gratuito (26B y 31B tienen los mismos límites)
}

# ---------- Colores de los gráficos ----------

ROJO = "#dc2626"                # metas, umbrales y valores fuera de rango
COLORES_PARTE = {"modelo": "#ea580c", "búsqueda": "#16a34a", "nuestro código": "#9ca3af"}
COLORES_TIPO = {"raiz": "#6b7280", "tool": "#2563eb", "retriever": "#16a34a", "llm": "#ea580c"}


def color_texto():
    """Color del texto dibujado dentro de un gráfico: claro sobre fondo oscuro y al revés."""
    # Primero el tema fijado en .streamlit/config.toml; si no hay, el que tiene el navegador
    oscuro = (st.get_option("theme.base") or st.context.theme.type) == "dark"
    return "#fafafa" if oscuro else "#31333f"


def escala(colores):
    """Convierte un diccionario {categoría: color} en la escala de colores de Altair."""
    return alt.Scale(domain=list(colores), range=list(colores.values()))


# ---------- Datos ----------
# st.cache_data guarda el resultado por 60 s: así cambiar de pestaña no vuelve a leer las bases.
# La ruta va como argumento para que la caché sepa de qué base viene cada resultado.

@st.cache_data(ttl=60)
def cargar_eventos(ruta):
    return metricas.cargar_eventos(ruta)


@st.cache_data(ttl=60)
def cargar_evaluaciones(ruta):
    return metricas.cargar_evaluaciones(ruta)


@st.cache_data(ttl=60)
def cargar_ejecuciones(base):
    evidencias = Path(base) / "evidence"
    return metricas.cargar_ejecuciones([evidencias / "stage2", evidencias / "stage3"])


def filtrar_por_fecha(eventos, evaluaciones, ejecuciones, desde, hasta):
    """Deja solo lo ocurrido entre las dos fechas (incluidas)."""
    def entre(fechas):
        dias = pd.to_datetime(fechas).dt.date
        return (dias >= desde) & (dias <= hasta)
    eventos = eventos[entre(eventos["fecha_hora"])]
    if len(evaluaciones):
        evaluaciones = evaluaciones[entre(evaluaciones["fecha"])]
    if len(ejecuciones):
        ejecuciones = ejecuciones[entre(ejecuciones["fecha"])]
    return eventos, evaluaciones, ejecuciones


# ---------- Formato ----------

def vacio(valor):
    return valor is None or pd.isna(valor)


def pct(valor):
    return "–" if vacio(valor) else f"{valor:.0%}"


def seg(valor):
    return "–" if vacio(valor) else f"{valor:.1f} s"


def numero(valor, decimales=0):
    return "–" if vacio(valor) else f"{valor:,.{decimales}f}"


def semaforo(valor, verde, rojo, mayor_es_mejor=False):
    """
    Ícono de estado de una tarjeta. Si menor es mejor (latencia, errores):
    verde hasta 'verde', rojo desde 'rojo' y amarillo entre ambos. Si mayor es mejor, al revés.
    """
    if vacio(valor):
        return "⚪"
    if mayor_es_mejor:
        valor, verde, rojo = -valor, -verde, -rojo
    if valor <= verde:
        return "🟢"
    return "🔴" if valor >= rojo else "🟡"


def linea_horizontal(y, discontinua=True):
    """Línea de referencia (una meta o un umbral) para superponer en un gráfico."""
    return alt.Chart(pd.DataFrame({"y": [y]})).mark_rule(
        color=ROJO, strokeDash=[4, 4] if discontinua else [1, 0]).encode(y="y:Q")


# ---------- Tarjetas ----------

def tarjetas(eventos, evaluaciones, ejecuciones):
    lat = metricas.latencia(eventos)["evaluacion"]
    relacion = metricas.tokens(eventos)["relacion_entrada_salida"]
    precision = metricas.precision_por_version(ejecuciones)
    actual = precision[precision["version"] == settings.VERSION_PROMPT] if len(precision) else precision
    desacuerdo = metricas.consistencia(ejecuciones, evaluaciones)["tasa"]
    err = metricas.errores(eventos)
    der = metricas.derivacion(eventos)
    especial = (der["tasa_escalar"] + der["tasa_caso_dudoso"]) if der["evaluaciones"] else None

    # Precisión del último día y cambio respecto del día anterior (para ver la deriva)
    ultimo = actual.iloc[-1]["a_medio_punto"] if len(actual) else None
    anterior = actual.iloc[-2]["a_medio_punto"] if len(actual) > 1 else None
    cambio = None if anterior is None else f"{(ultimo - anterior) * 100:+.0f} pts"

    minimo, maximo = RELACION_SANA
    col1, col2, col3, col4, col5, col6 = st.columns(6)

    col1.metric("Latencia p95", seg(lat["p95"]), help="El 95% de las evaluaciones tarda menos que esto")
    col1.caption(f"{semaforo(lat['p95'], COLA_LENTA_S, META_LATENCIA_S)} target < {META_LATENCIA_S} s · "
                 f"mediana {seg(lat['p50'])}")

    col2.metric("Relación de tokens", "–" if vacio(relacion) else f"{relacion:.1f} : 1",
                help="Tokens de entrada por cada token de salida")
    col2.caption(f"{semaforo(relacion, maximo, 10)} sana: {minimo}–{maximo} : 1")

    col3.metric(f"Precisión ({settings.VERSION_PROMPT})", pct(ultimo), delta=cambio,
                help="Puntajes a 0,5 o menos de la profesora en el set de evaluación (último día)")
    col3.caption(f"{semaforo(ultimo, META_A_MEDIO_PUNTO, META_A_MEDIO_PUNTO - 0.1, mayor_es_mejor=True)} "
                 f"target ≥ {META_A_MEDIO_PUNTO:.0%} a 0,5 o menos")

    col4.metric("Desacuerdo", pct(desacuerdo), help="Textos cuyos tres runs difieren en 1 banda o más")
    col4.caption("⚪ sin target: más bajo = más consistente")

    col5.metric("Errores de tools", pct(err["tasa_error_tool"]),
                help=f"Llamadas al modelo con error: {pct(err['tasa_error_llm'])}")
    col5.caption(f"{semaforo(err['tasa_error_tool'], ALERTA_ERROR_TOOL, 2 * ALERTA_ERROR_TOOL)} "
                 f"alerta > {ALERTA_ERROR_TOOL:.1%}")

    col6.metric("Revisión especial", pct(especial),
                help=f"Derivados: {pct(der['tasa_escalar'])} · Dudosos: {pct(der['tasa_caso_dudoso'])}")
    col6.caption(f"{semaforo(especial, ALERTA_ESCALAMIENTO, 0.3)} alerta de clase > {ALERTA_ESCALAMIENTO:.0%}")


# ---------- Pestañas ----------

def pestana_latencia(eventos):
    lat = metricas.latencia(eventos)
    trazas = metricas.evaluaciones_con_modelo(eventos)
    if trazas.empty:
        st.info("Todavía no hay evaluaciones con trazas.")
        return

    st.markdown("**Tiempo de una evaluación: ¿en qué se va?**")
    col1, col2, col3 = st.columns(3)
    col1.metric("Modelo", pct(lat["reparto"]["modelo"]))
    col2.metric("Búsqueda en memoria (retriever)", pct(lat["reparto"]["busqueda"]))
    col3.metric("Nuestro código y otras tools", pct(lat["reparto"]["resto"]))

    # Altair necesita una fila por barra: melt pasa de "una columna por parte" a "una fila por parte"
    partes = trazas.assign(n=range(1, len(trazas) + 1)).melt(
        id_vars=["n", "fecha_hora", "accion"], value_vars=["modelo_ms", "busqueda_ms", "resto_ms"],
        var_name="parte", value_name="ms")
    partes["segundos"] = partes["ms"] / 1000
    partes["parte"] = partes["parte"].map({"modelo_ms": "modelo", "busqueda_ms": "búsqueda", "resto_ms": "nuestro código"})
    barras = alt.Chart(partes).mark_bar().encode(
        x=alt.X("n:O", title="Evaluación (en orden)", axis=alt.Axis(labelAngle=0)),
        y=alt.Y("segundos:Q", title="Segundos"),
        color=alt.Color("parte:N", title="Parte", scale=escala(COLORES_PARTE)),
        tooltip=["fecha_hora:T", "accion:N", "parte:N", alt.Tooltip("segundos:Q", format=".1f")])
    st.altair_chart(barras + linea_horizontal(lat["evaluacion"]["p95"]), use_container_width=True)
    st.caption(f"Línea discontinua: p95 = {seg(lat['evaluacion']['p95'])}. Mediana = {seg(lat['evaluacion']['p50'])}. "
               "Los tramos verdes altos son arranques en frío; los naranjos altos, llamadas lentas al modelo.")

    izquierda, derecha = st.columns(2)
    with izquierda:
        st.markdown(f"**Llamadas individuales al modelo** (línea roja: {LLAMADA_LENTA_S} s)")
        llamadas = metricas.llamadas_al_modelo(eventos, "evaluar_texto", solo_ok=True).copy()
        llamadas["segundos"] = llamadas["duracion_ms"] / 1000
        llamadas["lenta"] = llamadas["segundos"] > LLAMADA_LENTA_S
        puntos = alt.Chart(llamadas).mark_circle(size=60).encode(
            x=alt.X("fecha_hora:T", title="Hora"), y=alt.Y("segundos:Q", title="Segundos"),
            color=alt.Color("lenta:N", legend=None,
                            scale=alt.Scale(domain=[False, True], range=[COLORES_PARTE["modelo"], ROJO])),
            tooltip=["fecha_hora:T", alt.Tooltip("segundos:Q", format=".1f"), "tokens_salida:Q"])
        st.altair_chart(puntos + linea_horizontal(LLAMADA_LENTA_S, discontinua=False), use_container_width=True)
        lentas = metricas.llamadas_lentas(eventos, LLAMADA_LENTA_S)
        st.caption(f"{lentas['lentas']} de {lentas['total']} llamadas ({pct(lentas['tasa'])}) tardaron más de "
                   f"{LLAMADA_LENTA_S} s con una respuesta de largo normal: tiempo de espera en el proveedor.")

    with derecha:
        st.markdown("**Percentiles de latencia**")
        filas = {"Evaluación con modelo": lat["evaluacion"], "Texto derivado (sin modelo)": lat["derivada"],
                 "Pregunta en el chat": lat["chat"], "Una llamada al modelo": lat["llamada_modelo"]}
        tabla = pd.DataFrame.from_dict(filas, orient="index").rename(columns={"p50": "p50 (s)", "p95": "p95 (s)", "max": "max (s)"})
        st.dataframe(tabla.round(2), use_container_width=True)

        frio = metricas.arranque_en_frio(eventos)
        st.markdown("**Arranque en frío** (el modelo de embeddings se carga en la primera búsqueda de cada sesión)")
        col1, col2 = st.columns(2)
        col1.metric("Primera búsqueda", f"{numero(frio['primera_ms'])} ms")
        col2.metric("Búsquedas siguientes", f"{numero(frio['siguientes_ms'])} ms")


def pestana_tokens(eventos):
    tok = metricas.tokens(eventos)
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Llamadas al modelo por evaluación", numero(tok["llamadas_por_evaluacion"], 1))
    col2.metric("Tokens de entrada por evaluación", numero(tok["entrada_por_evaluacion"]))
    col3.metric("Tokens de salida por evaluación", numero(tok["salida_por_evaluacion"]))
    col4.metric("Costo estimado por evaluación (plan pago)", f"${numero(tok['costo_usd_por_evaluacion'], 4)}")

    if vacio(tok["relacion_entrada_salida"]):
        st.info("Todavía no hay llamadas al modelo.")
        return
    componentes = tok["por_componente"].reset_index().melt(id_vars="nombre", var_name="tipo", value_name="tokens")
    componentes["tipo"] = componentes["tipo"].map({"tokens_entrada": "entrada", "tokens_salida": "salida"})
    st.markdown("**Tokens por componente**")
    st.altair_chart(alt.Chart(componentes).mark_bar().encode(
        y=alt.Y("nombre:N", title=None), x=alt.X("tokens:Q", title="Tokens totales"),
        color=alt.Color("tipo:N", title=None), tooltip=["nombre", "tipo", "tokens"]), use_container_width=True)
    minimo, maximo = RELACION_SANA
    st.caption(f"Relación entrada/salida: {tok['relacion_entrada_salida']:.1f} : 1 (referencia de clase: "
               f"{minimo}–{maximo} : 1). Cada evaluación envía el mismo prompt (rúbrica, criterios, ficha de la "
               "tarea y muestras) tres veces.")


def pestana_precision(evaluaciones, ejecuciones):
    precision = metricas.precision_por_ejecucion(ejecuciones)
    if precision.empty:
        st.info("No hay runs de scripts/evaluate_agent.py en evidence/.")
    else:
        st.markdown("**Agente frente a la profesora en el set de evaluación, run por run**")
        datos = precision.melt(id_vars=["fecha", "version"], value_vars=["a_medio_punto", "dentro_del_rango"],
                               var_name="medida", value_name="valor")
        datos["medida"] = datos["medida"].map({"a_medio_punto": "a 0,5 o menos", "dentro_del_rango": "dentro del rango"})
        lineas = alt.Chart(datos).mark_line(point=True).encode(
            x=alt.X("fecha:T", title="Run"),
            y=alt.Y("valor:Q", title="Proporción de puntajes", axis=alt.Axis(format="%"), scale=alt.Scale(domain=[0, 1])),
            color=alt.Color("medida:N", title=None), shape=alt.Shape("version:N", title="Prompt"),
            tooltip=["fecha:T", "version:N", "medida:N", alt.Tooltip("valor:Q", format=".0%")])
        st.altair_chart(lineas + linea_horizontal(META_A_MEDIO_PUNTO), use_container_width=True)
        st.caption(f"Línea discontinua: target ({META_A_MEDIO_PUNTO:.0%} a 0,5 o menos). El mismo modelo y el mismo "
                   "prompt pueden dar resultados distintos en días distintos (deriva o drift).")
        st.dataframe(metricas.precision_por_version(ejecuciones).round(2), hide_index=True,
                     use_container_width=True)

    st.markdown("**Ajustes del profesor al confirmar** (solo evaluaciones reales; se excluye el historial ficticio de la demo)")
    ajustes = metricas.ajustes_del_profesor(evaluaciones)
    if not ajustes["puntajes"]:
        st.info("Todavía no hay evaluaciones confirmadas.")
        return
    col1, col2 = st.columns(2)
    col1.metric("Puntajes ajustados", f"{ajustes['ajustados']} de {ajustes['puntajes']}", help="Más bajo es mejor")
    col2.metric("Tasa de ajuste", pct(ajustes["tasa"]))
    st.dataframe(ajustes["por_criterio"].reset_index().rename(columns={
        "criterio": "Criterio", "puntajes": "Puntajes", "subio": "Subió", "bajo": "Bajó"}),
        hide_index=True, use_container_width=True)


def pestana_consistencia(evaluaciones, ejecuciones):
    cons = metricas.consistencia(ejecuciones, evaluaciones)
    col1, col2 = st.columns(2)
    col1.metric("Textos con desacuerdo (≥ 1 banda)", f"{cons['con_desacuerdo']} de {cons['textos']}")
    col2.metric("Tasa", pct(cons["tasa"]))

    if len(cons["rango_por_criterio"]):
        rangos = cons["rango_por_criterio"].reset_index()
        st.altair_chart(alt.Chart(rangos).mark_bar().encode(
            x=alt.X("criterio:N", title=None, sort="-y", axis=alt.Axis(labelAngle=0)),
            y=alt.Y("rango:Q", title="Rango promedio entre runs (bandas)"),
            tooltip=["criterio", alt.Tooltip("rango:Q", format=".2f")]), use_container_width=True)
        st.caption("El rango es la diferencia entre el puntaje más alto y el más bajo de los tres runs. "
                   "Mientras más alto, menos coincide el modelo consigo mismo en ese criterio.")

    if len(ejecuciones):
        st.markdown("**Mismo texto, acción de revisión distinta según el run**")
        acciones = ejecuciones.drop_duplicates(["ejecucion", "texto"])      # una fila por texto y ejecución
        st.altair_chart(alt.Chart(acciones).mark_rect().encode(
            x=alt.X("fecha:O", title="Run", timeUnit="yearmonthdatehoursminutes"),
            y=alt.Y("texto:N", title=None), color=alt.Color("accion:N", title="Acción"),
            tooltip=["texto", "fecha:T", "accion"]), use_container_width=True)


def pestana_errores(eventos):
    err = metricas.errores(eventos)
    der = metricas.derivacion(eventos)
    col1, col2, col3 = st.columns(3)
    col1.metric("Llamadas al modelo con error", pct(err["tasa_error_llm"]), help=f"de {err['llamadas_llm']} llamadas")
    col2.metric("Llamadas a tools con error", pct(err["tasa_error_tool"]), help=f"de {err['llamadas_tool']} llamadas")
    col3.metric("Evaluaciones fallidas tras reintentos", err["trazas_con_errores_llm"] - err["trazas_recuperadas"])

    izquierda, derecha = st.columns(2)
    with izquierda:
        st.markdown("**Errores por tipo**")
        if len(err["por_tipo"]):
            tipos = err["por_tipo"].rename_axis("tipo").reset_index(name="cantidad")
            st.altair_chart(alt.Chart(tipos).mark_bar().encode(
                y=alt.Y("tipo:N", title=None), x=alt.X("cantidad:Q", title="Cantidad")), use_container_width=True)
        else:
            st.success("Sin errores del modelo.")
    with derecha:
        st.markdown("**Acciones del planner**")
        if len(der["acciones"]):
            acciones = der["acciones"].rename_axis("accion").reset_index(name="cantidad")
            st.altair_chart(alt.Chart(acciones).mark_bar().encode(
                y=alt.Y("accion:N", title=None, sort="-x"), x=alt.X("cantidad:Q", title="Evaluaciones"),
                color=alt.Color("accion:N", legend=None)), use_container_width=True)
        st.caption(f"Derivados sin evaluar: {pct(der['tasa_escalar'])} · dudosos: "
                   f"{pct(der['tasa_caso_dudoso'])}. En este agente todo texto termina con el profesor; la "
                   "alerta de clase (> 8%) aplica a agentes que traspasan una conversación que no pudieron resolver.")

    if len(err["detalle"]):
        st.markdown("**Registro de errores**")
        st.dataframe(err["detalle"], hide_index=True, use_container_width=True)


def pestana_trazas(eventos):
    raices = metricas.raices(eventos).sort_values("fecha_hora", ascending=False)
    if raices.empty:
        st.info("Todavía no hay trazas.")
        return

    # Una opción por traza: ID · fecha · operación · duración · resultado. Se abre la evaluación más reciente.
    opciones = {f"{r['traza_id']} · {r['fecha_hora']:%Y-%m-%d %H:%M:%S} · {r['nombre']} · "
                f"{r['duracion_ms'] / 1000:.1f} s · {r['detalle'] or ''}": r["traza_id"] for _, r in raices.iterrows()}
    nombres = list(raices["nombre"])
    inicial = nombres.index("evaluacion") if "evaluacion" in nombres else 0
    elegida = st.selectbox("Traza", list(opciones), index=inicial, help="La más reciente primero")

    arbol = metricas.arbol_de_traza(eventos, opciones[elegida])
    arbol["fila"] = range(len(arbol))
    arbol["span"] = [("└ " if nivel else "") + nombre for nivel, nombre in zip(arbol["nivel"], arbol["nombre"])]
    arbol["sangria"] = arbol["nivel"] * 20          # píxeles hacia la derecha por cada nivel
    arbol["segundos"] = arbol["duracion_ms"].fillna(0) / 1000

    # Dos gráficos lado a lado que comparten la fila: a la izquierda el árbol (texto con sangría),
    # a la derecha la duración de cada span
    fila = alt.Y("fila:O", axis=None)
    alto = max(120, 30 * len(arbol))
    nombres_spans = alt.Chart(arbol).mark_text(align="left", fontSize=13, color=color_texto()).encode(
        y=fila, x=alt.X("sangria:Q", scale=None, axis=None), text="span:N").properties(width=230, height=alto)
    barras = alt.Chart(arbol).mark_bar().encode(
        y=fila, x=alt.X("segundos:Q", title="Duración (s)"),
        color=alt.Color("tipo:N", scale=escala(COLORES_TIPO), title="Tipo de span"),
        tooltip=["nombre", "tipo", alt.Tooltip("segundos:Q", format=".2f"), "tokens_entrada", "tokens_salida",
                 "resultado", "tipo_error"]).properties(width=650, height=alto)
    st.altair_chart(alt.hconcat(nombres_spans, barras, spacing=0).configure_view(stroke=None))
    st.caption(f"Traza {opciones[elegida]}. Cada barra es un span; la sangría indica su padre. "
               "El span raíz cubre toda la operación.")
    st.dataframe(arbol[["nivel", "nombre", "tipo", "span_id", "span_padre_id", "duracion_ms", "tokens_entrada",
                        "tokens_salida", "resultado", "tipo_error", "detalle"]],
                 hide_index=True, use_container_width=True)


def pestana_chat(eventos):
    uso = metricas.uso_del_chat(eventos)
    col1, col2, col3 = st.columns(3)
    col1.metric("Preguntas", uso["preguntas"])
    col2.metric("Pasos por pregunta (mediana)", numero(uso["pasos"]["p50"]))
    col3.metric("Pasos máximos", numero(uso["pasos"]["max"]),
                help=f"Límite: {MAX_PASOS}. Un valor cercano al límite sugeriría un bucle de razonamiento.")

    if len(uso["tools"]):
        tools = uso["tools"].rename_axis("tool").reset_index(name="usos")
        st.markdown("**Tools elegidas por el modelo**")
        st.altair_chart(alt.Chart(tools).mark_bar().encode(
            y=alt.Y("tool:N", title=None, sort="-x"), x=alt.X("usos:Q", title="Veces elegida")),
            use_container_width=True)

    chat = metricas.llamadas_al_modelo(eventos, "chat", solo_ok=True)
    if len(chat):
        st.dataframe(chat[["fecha_hora", "duracion_ms", "tokens_entrada", "tokens_salida", "detalle"]]
                     .sort_values("fecha_hora", ascending=False), hide_index=True, use_container_width=True)


def pestana_calculadora(eventos):
    """
    Proyección de una prueba real con los tokens y tiempos medidos (inspirada en la calculadora de clase).
    Compara modelos y planes: el plan gratuito usa los límites oficiales del proyecto; el pago, sus precios.
    """
    st.markdown("**¿Cuánto tomaría y costaría una prueba completa?** Según los promedios medidos.")
    llamadas = metricas.llamadas_al_modelo(eventos, "evaluar_texto", solo_ok=True)
    retro = metricas.llamadas_al_modelo(eventos, "generar_retroalimentacion", solo_ok=True)
    if llamadas.empty:
        st.info("Todavía no hay llamadas al modelo medidas.")
        return

    # Lo que elige el usuario
    col1, col2, col3 = st.columns(3)
    textos = col1.number_input("Textos a evaluar", min_value=1, value=450, step=1,
                               help="Por ejemplo, un día de pruebas de todos los niveles")
    corridas = col2.number_input("Runs por texto", min_value=1, max_value=5, value=settings.N_EVALUACIONES)
    con_retro = col3.checkbox("Generar retroalimentación para cada texto", value=True)
    col4, col5 = st.columns(2)
    nombre = col4.selectbox("Modelo", list(MODELOS))
    modelo = MODELOS[nombre]
    planes = ["Gratuito", "Pago (Tier 1)"] if modelo["precio"] else ["Gratuito"]
    plan = col5.radio("Plan", planes, horizontal=True)

    limites = modelo["gratis"] if plan == "Gratuito" else modelo["pago"]
    privacidad = ("En el plan gratuito, Google puede usar los textos enviados para mejorar sus productos."
                  if plan == "Gratuito" else "En el plan pago, Google no usa los textos para mejorar sus productos.")
    st.caption(f"Límites oficiales del {'plan gratuito' if plan == 'Gratuito' else 'Tier 1'} para {nombre}: {limites['rpm']:,} RPM · {limites['tpm']:,} TPM · "
               f"{limites['rpd']:,} RPD. {privacidad}")

    # Lo medido (con nuestro modelo actual; otro modelo podría usar algo más o menos tokens)
    entrada_llamada, salida_llamada = llamadas["tokens_entrada"].mean(), llamadas["tokens_salida"].mean()
    entrada_retro = retro["tokens_entrada"].mean() if len(retro) else 0
    salida_retro = retro["tokens_salida"].mean() if len(retro) else 0

    # La proyección
    llamadas_evaluacion = textos * corridas
    llamadas_retro = textos if con_retro else 0
    total_llamadas = llamadas_evaluacion + llamadas_retro
    entrada = llamadas_evaluacion * entrada_llamada + llamadas_retro * entrada_retro
    salida = llamadas_evaluacion * salida_llamada + llamadas_retro * salida_retro

    # Dos tiempos: el mínimo que permiten los límites del plan (lo que primero se agote entre RPM y TPM)
    # y el que tomaría con la latencia medida, una llamada tras otra. Manda el mayor.
    por_minuto = min(limites["rpm"], limites["tpm"] / max(entrada_llamada, 1))
    minutos_limites = total_llamadas / por_minuto
    minutos_latencia = total_llamadas * llamadas["duracion_ms"].median() / 1000 / 60
    minutos = max(minutos_limites, minutos_latencia)
    dias = math.ceil(total_llamadas / limites["rpd"])
    if dias > 1:
        limita = "el límite diario (RPD)"
    elif minutos_latencia >= minutos_limites:
        limita = "la latencia del modelo, no los límites del plan"
    else:
        limita = "el límite de tokens por minuto (TPM)" if por_minuto < limites["rpm"] else "el límite por minuto (RPM)"

    if plan == "Gratuito":
        costo = 0.0
    else:
        precio_entrada, precio_salida = modelo["precio"]
        costo = entrada / 1_000_000 * precio_entrada + salida / 1_000_000 * precio_salida

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Llamadas al modelo", numero(total_llamadas))
    col2.metric("Días necesarios", dias, help="Según el límite diario (RPD); se reinicia a medianoche del Pacífico")
    col3.metric("Tiempo estimado", f"{minutos / 60:.1f} h",
                help=f"Por límites del plan: {minutos_limites / 60:.1f} h · con la latencia medida, una llamada "
                     f"tras otra: {minutos_latencia / 60:.1f} h. Se muestra el mayor.")
    col4.metric("Costo", f"${costo:,.2f}")
    st.caption(f"Lo que pone el ritmo: {limita}. Tokens: {numero(entrada)} de entrada y {numero(salida)} de salida "
               f"(medido: {entrada_llamada:,.0f} de entrada por llamada de evaluación). "
               + ("" if plan == "Gratuito" else "El context caching (USD 0,03 por millón para 3.5 Flash-Lite) "
                  "abarataría la entrada, que repite rúbrica, criterios y muestras."))


# ---------- Página ----------

st.title("Observabilidad del agente")
st.caption("Métricas de las trazas del agente (data/eventos.db), las confirmaciones del profesor (data/agent.db) "
           "y los runs de evaluación (evidence/).")

eventos = cargar_eventos(str(settings.EVENTOS_DB_PATH))
evaluaciones = cargar_evaluaciones(str(settings.DB_PATH))
ejecuciones = cargar_ejecuciones(str(settings.BASE_DIR))

with st.sidebar:
    st.header("Filtros")
    if eventos.empty:
        st.info("Todavía no hay eventos registrados.")
        st.stop()
    primero, ultimo = eventos["fecha_hora"].min().date(), eventos["fecha_hora"].max().date()
    rango = st.date_input("Fechas", value=(primero, ultimo), min_value=primero, max_value=ultimo)
    if st.button("Recargar datos"):
        st.cache_data.clear()
        st.rerun()

# Mientras el usuario elige el rango, date_input devuelve solo la primera fecha: se usa todo el período
desde, hasta = rango if len(rango) == 2 else (primero, ultimo)
eventos, evaluaciones, ejecuciones = filtrar_por_fecha(eventos, evaluaciones, ejecuciones, desde, hasta)

tarjetas(eventos, evaluaciones, ejecuciones)
st.divider()

latencia, tokens, precision, consistencia, errores, trazas, chat, calculadora = st.tabs(
    ["Latencia", "Tokens y costo", "Precisión", "Consistencia", "Errores y derivación", "Trazas", "Chat", "Calculadora"])
with latencia:
    pestana_latencia(eventos)
with tokens:
    pestana_tokens(eventos)
with precision:
    pestana_precision(evaluaciones, ejecuciones)
with consistencia:
    pestana_consistencia(evaluaciones, ejecuciones)
with errores:
    pestana_errores(eventos)
with trazas:
    pestana_trazas(eventos)
with chat:
    pestana_chat(eventos)
with calculadora:
    pestana_calculadora(eventos)