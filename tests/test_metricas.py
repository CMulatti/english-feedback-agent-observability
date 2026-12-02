"""
Tests de las métricas. Los datos se generan con el flujo real del agente y modelos falsos,
así se prueban las métricas sobre spans iguales a los que produce la app.
"""

import json

import pytest

from config import settings
from agent import core, metricas
from agent.observability import registrar_evento
from tests.test_core import usar_llm, respuesta, SIN_SALUDO
from tests.test_trazas import EN_ESPANOL
from tests.fakes import LLMFalso

RETRO = ("¡Muy bien! Usaste vocabulario de la clase, como mess hall. Para mejorar: Escribiste: "
         "'I wake up at 6.00 am'. Mejor: 'Hello Jim, I wake up at 6.00 am'. Consejo: saluda siempre.")


@pytest.fixture
def datos(monkeypatch, tmp_path):
    """Dos evaluaciones (una de acuerdo y una con desacuerdo), un texto derivado y una confirmación."""
    # crear_llm crea un modelo falso nuevo en cada evaluación, así que cada una tiene su lista
    usar_llm(monkeypatch, [respuesta(3, 3, 3)] * 3, [RETRO])
    primera = core.procesar_texto(SIN_SALUDO, "cadet_routine", "CDT-001")
    usar_llm(monkeypatch, [respuesta(3, 3, 3), respuesta(3, 3, 5), respuesta(3, 3, 3)], [RETRO])
    core.procesar_texto(SIN_SALUDO, "cadet_routine", "CDT-002")
    core.procesar_texto(EN_ESPANOL, "cadet_routine", "CDT-003")
    # El profesor baja Organization en la primera
    core.confirmar_evaluacion(primera, {"Content": 3, "Organization": 2.5, "Language": 3},
                              {"Organization": "No connectors."})

    # Una ejecución de evaluation/ guardada como la guarda evaluate_agent.py
    carpeta = tmp_path / "evidence" / "stage3" / "modelo-falso_v3_20261201-1737"
    carpeta.mkdir(parents=True)
    (carpeta / "muestra_01.json").write_text(json.dumps({
        "accion": {"tipo": "caso_dudoso"},
        "evaluacion": {"mediana": {"Content": 3, "Organization": 2.5, "Language": 5},
                       "corridas": [{"Content": 3, "Organization": 2.5, "Language": 3},
                                    {"Content": 3, "Organization": 2.5, "Language": 5},
                                    {"Content": 3, "Organization": 2.5, "Language": 5}]}}))
    rangos = {"muestra_01": {"Content": (3, 3), "Organization": (4, 4), "Language": (2.5, 3)}}
    ejecuciones = metricas.cargar_ejecuciones([carpeta.parent], rangos)
    return metricas.cargar_eventos(), metricas.cargar_evaluaciones(), ejecuciones


def test_desglose_suma_el_tiempo_de_cada_parte(datos):
    eventos, _, _ = datos
    trazas = metricas.desglose_por_traza(eventos)
    assert len(trazas) == 3
    evaluada = trazas[trazas["llamadas_llm"] == 3].iloc[0]
    assert evaluada["tokens_entrada"] == 150                       # 3 llamadas × 50
    assert evaluada["modelo_ms"] + evaluada["busqueda_ms"] + evaluada["resto_ms"] >= evaluada["total_ms"] - 1


def test_latencia_separa_evaluadas_y_derivadas(datos):
    eventos, _, _ = datos
    lat = metricas.latencia(eventos)
    assert lat["evaluacion"]["n"] == 2
    assert lat["derivada"]["n"] == 1
    assert lat["llamada_modelo"]["n"] == 6


def test_tokens_y_relacion(datos):
    eventos, _, _ = datos
    tok = metricas.tokens(eventos)
    assert tok["llamadas_por_evaluacion"] == 3
    assert tok["entrada_por_evaluacion"] == 150
    assert tok["relacion_entrada_salida"] == pytest.approx(5.0)   # 50 / 10 en el modelo falso


def test_precision_contra_la_profesora(datos):
    _, _, ejecuciones = datos
    tabla = metricas.precision_por_ejecucion(ejecuciones)
    fila = tabla.iloc[0]
    assert fila["dentro_del_rango"] == pytest.approx(1 / 3)       # solo Content
    assert fila["a_medio_punto"] == pytest.approx(1 / 3)          # Organization -1.5, Language +2
    assert fila["diferencia_promedio"] == pytest.approx((0 + 1.5 + 2) / 3)


def test_ajustes_del_profesor(datos):
    _, evaluaciones, _ = datos
    ajustes = metricas.ajustes_del_profesor(evaluaciones)
    assert ajustes["puntajes"] == 3 and ajustes["ajustados"] == 1
    assert ajustes["cambio_promedio"] == 0.5


def test_consistencia(datos):
    _, evaluaciones, ejecuciones = datos
    cons = metricas.consistencia(ejecuciones, evaluaciones)
    assert cons["textos"] == 2                       # la ejecución de evaluation/ y la confirmada
    assert cons["con_desacuerdo"] == 1               # Language 3 / 5 / 5 en la ejecución


def test_derivacion(datos):
    eventos, _, _ = datos
    der = metricas.derivacion(eventos)
    assert der["evaluaciones"] == 3
    assert der["tasa_escalar"] == pytest.approx(1 / 3)
    assert der["tasa_caso_dudoso"] == pytest.approx(1 / 3)


def test_errores_y_reintentos(monkeypatch):
    usar_llm(monkeypatch, [Exception("503 UNAVAILABLE")] + [respuesta(3, 3, 3)] * 3)
    core.procesar_texto(SIN_SALUDO, "cadet_routine", "CDT-001")
    err = metricas.errores(metricas.cargar_eventos())
    assert err["tasa_error_llm"] == pytest.approx(1 / 4)
    assert err["por_tipo"]["overloaded"] == 1
    assert err["trazas_con_errores_llm"] == 1 and err["trazas_recuperadas"] == 1


def test_arranque_en_frio_y_llamadas_lentas():
    for ms in (6000, 30, 25):
        registrar_evento("memoria", "buscar_casos", "ok", duracion_ms=ms, tipo="retriever")
    for ms in (2500, 31000, 2700):
        registrar_evento("llm", "evaluar_texto", "ok", duracion_ms=ms, tokens_salida=480)
    eventos = metricas.cargar_eventos()
    frio = metricas.arranque_en_frio(eventos)
    assert frio["primera_ms"] == 6000 and frio["siguientes_ms"] == 27.5
    lentas = metricas.llamadas_lentas(eventos)
    assert lentas["lentas"] == 1 and lentas["tasa"] == pytest.approx(1 / 3)


def test_uso_del_chat_lee_tools_y_pasos():
    registrar_evento("llm", "chat", "ok", detalle="pasos: 2 | tools: consultar_historial(cadete_id=CDT-002)")
    registrar_evento("llm", "chat", "ok", detalle="tools: buscar_contexto(consulta=x)")   # formato antiguo
    uso = metricas.uso_del_chat(metricas.cargar_eventos())
    assert uso["preguntas"] == 2
    assert set(uso["tools"].index) == {"consultar_historial", "buscar_contexto"}
    assert uso["pasos"]["max"] == 2


def test_leer_rango_profesora():
    assert metricas.leer_rango_profesora("Content 3 | Organization 4 | Language 2.5 or 3") == {
        "Content": (3, 3), "Organization": (4, 4), "Language": (2.5, 3)}


def test_el_analisis_genera_el_informe(datos, monkeypatch, tmp_path, capsys):
    from scripts import analizar_registros
    monkeypatch.setattr(settings, "BASE_DIR", tmp_path)       # lee la ejecución del fixture
    analizar_registros.main()
    informes = list((tmp_path / "evidence" / "stage3").glob("analisis_*.md"))
    assert len(informes) == 1
    texto = informes[0].read_text(encoding="utf-8")
    for seccion in ("## 1. Latencia", "## 2. Tokens", "## 3. Precisión", "## 4. Consistencia",
                    "## 5. Errores", "## Chat"):
        assert seccion in texto
    # El mismo análisis en JSON, con los mismos números
    datos = json.loads(informes[0].with_suffix(".json").read_text(encoding="utf-8"))
    assert datos["datos"]["evaluaciones_confirmadas"] == 1
    assert datos["latencia"]["evaluacion"]["n"] == 2
    assert datos["derivacion"]["acciones"]["escalar_profesor"] == 1


def test_exportar_registros_a_jsonl(datos, tmp_path):
    from scripts.exportar_registros import exportar
    destino = tmp_path / "eventos.jsonl"
    cantidad = exportar(destino)
    lineas = destino.read_text(encoding="utf-8").splitlines()
    assert cantidad == len(lineas) == len(metricas.cargar_eventos())
    primero = json.loads(lineas[0])
    assert {"traza_id", "span_id", "span_padre_id", "tipo", "duracion_ms"} <= set(primero)


def test_el_historial_ficticio_no_cuenta(datos):
    from agent.memory.long_term import guardar_evaluacion
    guardar_evaluacion({"fecha": "2026-09-01", "cadete_id": "CDT-009", "task_id": "weekend_email",
                        "corridas": [], "propuesto": {"Content": 3, "Organization": 3, "Language": 3},
                        "final": {"Content": 2, "Organization": 3, "Language": 3}, "razones": {},
                        "debilidades": [], "accion": "revision_rapida", "modelo": "mock",
                        "version_prompt": "mock"})
    assert len(metricas.cargar_evaluaciones()) == 1                       # solo la real
    assert len(metricas.cargar_evaluaciones(incluir_ficticias=True)) == 2


def test_precision_por_version(datos):
    _, _, ejecuciones = datos
    tabla = metricas.precision_por_version(ejecuciones)
    assert list(tabla["version"]) == ["v3"] and tabla.iloc[0]["ejecuciones"] == 1


def test_arbol_de_traza(datos):
    eventos, _, _ = datos
    evaluada = metricas.desglose_por_traza(eventos).query("llamadas_llm == 3").iloc[0]
    arbol = metricas.arbol_de_traza(eventos, evaluada["traza_id"])
    assert arbol.iloc[0]["nombre"] == "evaluacion" and arbol.iloc[0]["nivel"] == 0
    assert set(arbol[arbol["nivel"] == 2]["nombre"]) == {"retrieve_context", "evaluar_texto"}
    assert len(arbol) == len(eventos[eventos["traza_id"] == evaluada["traza_id"]])


def test_ajustes_separa_subidas_y_bajadas(datos):
    _, evaluaciones, _ = datos
    por_criterio = metricas.ajustes_del_profesor(evaluaciones)["por_criterio"]
    assert por_criterio.loc["Organization", "bajo"] == 1 and por_criterio.loc["Organization", "subio"] == 0