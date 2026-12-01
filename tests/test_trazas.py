"""
Tests de las trazas: cada operación del profesor queda como un árbol de spans.
No llaman a ningún modelo real.
"""

import sqlite3

from langchain_core.messages import AIMessage

from config import settings
from agent import core
from agent.chat import MemoriaConversacion, responder
from agent.llm import invocar_llm
from agent.observability import (registrar_evento, registrar_tool, trazar, obtener_eventos,
                                 obtener_traza, crear_tabla_eventos)
from tests.fakes import LLMFalso, ChatFalsoConTools
from tests.test_core import usar_llm, respuesta, SIN_SALUDO

EN_ESPANOL = ("Yo me levanto a las seis de la mañana y después voy al casino con mis amigos. "
              "En la tarde tengo clases y luego hago deporte en el gimnasio con mi compañía.")


def por_nombre(spans):
    return {span["nombre"]: span for span in spans}


def test_evento_fuera_de_una_traza_no_tiene_traza():
    registrar_evento("tool", "suelta", "ok")
    evento = obtener_eventos(limite=1)[0]
    assert evento["traza_id"] is None and evento["span_padre_id"] is None
    assert evento["tipo"] == "tool"


def test_la_raiz_agrupa_a_sus_hijos():
    @registrar_tool
    def hija():
        return {"ok": True}

    @trazar("operacion")
    def raiz():
        hija()
        hija()

    raiz()
    spans = obtener_traza(obtener_eventos(limite=1)[0]["traza_id"])
    padre = [s for s in spans if s["tipo"] == "raiz"]
    hijos = [s for s in spans if s["tipo"] == "tool"]
    assert len(padre) == 1 and padre[0]["span_padre_id"] is None
    assert len(hijos) == 2
    assert all(h["span_padre_id"] == padre[0]["span_id"] for h in hijos)


def test_cada_operacion_tiene_su_propia_traza():
    @trazar("operacion")
    def raiz():
        registrar_evento("tool", "algo", "ok")

    raiz()
    raiz()
    trazas = {e["traza_id"] for e in obtener_eventos(limite=4)}
    assert len(trazas) == 2


def test_la_llamada_al_modelo_es_hija_de_su_tool():
    @registrar_tool
    def tool_con_modelo():
        return {"texto": invocar_llm(LLMFalso(["Hola"]), "Hi", nombre="modelo")}

    trazar("operacion")(tool_con_modelo)()
    spans = por_nombre(obtener_traza(obtener_eventos(limite=1)[0]["traza_id"]))
    assert spans["modelo"]["tipo"] == "llm"
    assert spans["modelo"]["span_padre_id"] == spans["tool_con_modelo"]["span_id"]
    assert spans["modelo"]["tokens_entrada"] == 50


def test_evaluacion_completa_es_un_arbol(monkeypatch):
    usar_llm(monkeypatch, [respuesta(3, 3, 3)] * 3)
    core.procesar_texto(SIN_SALUDO, "cadet_routine", "CDT-001")
    raiz = obtener_eventos(limite=1)[0]
    spans = obtener_traza(raiz["traza_id"])
    nombres = por_nombre(spans)

    assert raiz["nombre"] == "evaluacion" and raiz["detalle"] == "revision_rapida"
    # Los pasos del flujo cuelgan de la raíz, incluida la búsqueda de correcciones (paso 4)
    for paso in ("revisar_texto", "consultar_historial", "buscar_casos", "evaluar_texto"):
        assert nombres[paso]["span_padre_id"] == raiz["span_id"], paso
    assert nombres["buscar_casos"]["tipo"] == "retriever"
    # El RAG de la Etapa 1 y las 3 llamadas al modelo cuelgan de evaluar_texto
    evaluar = nombres["evaluar_texto"]["span_id"]
    assert nombres["retrieve_context"]["span_padre_id"] == evaluar
    llamadas = [s for s in spans if s["tipo"] == "llm"]
    assert len(llamadas) == 3 and all(s["span_padre_id"] == evaluar for s in llamadas)


def test_texto_derivado_guarda_la_accion_sin_llamar_al_modelo(monkeypatch):
    usar_llm(monkeypatch, [])
    core.procesar_texto(EN_ESPANOL, "cadet_routine", "CDT-001")
    raiz = obtener_eventos(limite=1)[0]
    spans = obtener_traza(raiz["traza_id"])
    assert raiz["detalle"] == "escalar_profesor"
    assert not [s for s in spans if s["tipo"] == "llm"]


def test_las_tools_del_chat_cuelgan_de_la_pregunta():
    elegir = AIMessage(content="", tool_calls=[{"name": "consultar_historial",
                                                "args": {"cadete_id": "CDT-002"}, "id": "1"}])
    llm = ChatFalsoConTools(messages=iter([elegir, AIMessage(content="No history.")]))
    responder("How is CDT-002 doing?", MemoriaConversacion(), llm=llm)
    raiz = obtener_eventos(limite=1)[0]
    nombres = por_nombre(obtener_traza(raiz["traza_id"]))
    assert raiz["nombre"] == "pregunta_chat"
    assert nombres["consultar_historial"]["span_padre_id"] == raiz["span_id"]
    assert nombres["chat"]["detalle"].startswith("pasos: 2")


def test_una_base_antigua_se_actualiza_sin_perder_eventos():
    # Una tabla como la de la Etapa 2, sin columnas de trazas y con un evento
    with sqlite3.connect(settings.EVENTOS_DB_PATH) as conexion:
        conexion.execute("""CREATE TABLE eventos (id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha_hora TEXT NOT NULL, sesion_id TEXT, componente TEXT, nombre TEXT, modelo TEXT,
            duracion_ms INTEGER, tokens_entrada INTEGER, tokens_salida INTEGER, resultado TEXT,
            tipo_error TEXT, detalle TEXT)""")
        conexion.execute("INSERT INTO eventos (fecha_hora, nombre) VALUES ('2026-11-06', 'antiguo')")
    crear_tabla_eventos()
    registrar_evento("tool", "nuevo", "ok")
    eventos = obtener_eventos(limite=5)
    assert [e["nombre"] for e in eventos] == ["nuevo", "antiguo"]
    assert eventos[0]["tipo"] == "tool"