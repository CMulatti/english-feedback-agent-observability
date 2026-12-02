# Agente de evaluación de escritura A2: observabilidad

Agente de IA que asiste a los profesores de inglés de una academia militar chilena en la evaluación de textos escritos por cadetes (nivel A2 y A2+). Evalúa cada texto con la escala de Cambridge y los criterios de la academia, decide cómo debe revisarlo el profesor, recuerda el historial de cada cadete, responde preguntas en un chat y redacta retroalimentación para el cadete. **El agente propone pero la decisión final siempre es del profesor.**

Este repositorio corresponde a la **Etapa 3: observabilidad**. Sobre el agente de la Etapa 2, agrega trazas, cinco métricas, un análisis de registros y un dashboard de monitoreo. El funcionamiento del agente (planner, tools, memorias y chat) está documentado [en el README de la Etapa 2](https://github.com/CMulatti/english-feedback-agent).

![Dashboard: tarjetas y latencia](evidence/screenshots/stage3/dashboard_resumen.png)

## Contenido

- [Qué agrega esta etapa](#qué-agrega-esta-etapa)
- [Inicio rápido](#inicio-rápido)
- [Cómo funciona la observabilidad](#cómo-funciona-la-observabilidad)
- [Trazas y spans](#trazas-y-spans)
- [Métricas](#métricas)
- [Dashboard](#dashboard)
- [Hallazgos principales](#hallazgos-principales)
- [Recomendaciones](#recomendaciones)
- [Estructura del proyecto](#estructura-del-proyecto)
- [Decisiones de diseño](#decisiones-de-diseño)
- [Limitaciones](#limitaciones)
- [Privacidad](#privacidad)

## Qué agrega esta etapa

- **Trazas:** cada operación del profesor (una evaluación, una confirmación o una pregunta en el chat) queda registrada como un árbol de spans, con su duración, tokens y resultado.
- **Cinco métricas:** latencia, tokens y costo, precisión, consistencia, y errores y derivación. Se calculan con los datos reales del agente.
- **Análisis de registros:** un script que calcula las métricas y detecta puntos críticos (cuellos de botella, llamadas lentas, errores), y guarda el informe en Markdown (para leer) y en JSON (para comparar o usar en otra herramienta).
- **Exportación de logs a JSON Lines:** una copia del registro de trazas en el repositorio, en el formato estándar para logs.
- **Dashboard:** una segunda página en la app de Streamlit, con tarjetas de estado, gráficos, un explorador de trazas y una calculadora de capacidad y costo.
- **27 pruebas nuevas** (112 en total), sin llamar al modelo.

## Inicio rápido

### 1. Instalación

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
```

### 2. Configuración

Crear un archivo `.env` en la carpeta principal (no se sube al repositorio):

```
GOOGLE_API_KEY=AIzaSy...
LLM_PROVIDER=google
LLM_MODEL=gemini-3.5-flash-lite
HF_HUB_OFFLINE=1
```

La clave de Gemini se obtiene en Google AI Studio. `HF_HUB_OFFLINE=1` se agrega después de la primera ejecución de `index_memoria`, que descarga el modelo de embeddings.

### 3. Preparar las memorias

```bash
python -m scripts.seed_data        # historial ficticio de cadetes (SQLite)
python -m scripts.index_memoria    # criterios y casos previos (Chroma)
```

Estos comandos reinician las memorias, pero **no** el registro de eventos (`data/eventos.db`): las trazas se conservan entre demostraciones.

### 4. Ejecutar

```bash
streamlit run app.py                   # panel de revisión y chat; el dashboard aparece en la barra lateral
python -m scripts.evaluate_agent       # evalúa los textos de evaluation/ (genera trazas y resultados)
python -m scripts.analizar_registros   # calcula las métricas y guarda el informe (.md y .json) en evidence/stage3/
python -m scripts.exportar_registros   # exporta las trazas a evidence/stage3/eventos.jsonl
pytest -v                              # 112 pruebas automatizadas
```

Todos los comandos se ejecutan desde la carpeta principal, con `python -m`, para que Python encuentre los paquetes del proyecto. El tema oscuro de la app se define en `.streamlit/config.toml`.

## Cómo funciona la observabilidad

```mermaid
flowchart LR
    App["App<br/>evaluar, confirmar, chat"] -->|"trazas"| Eventos[("eventos.db<br/>trazas y spans")]
    App -->|"al confirmar"| Agent[("agent.db<br/>puntaje propuesto y final")]
    Runs["evaluate_agent.py<br/>textos de evaluation/"] -->|"trazas"| Eventos
    Runs -->|"resultados por run"| Evidence[("evidence/<br/>agente vs. docente")]

    Eventos --> Metricas["metricas.py<br/>las cinco métricas"]
    Agent --> Metricas
    Evidence --> Metricas

    Metricas --> Analisis["analizar_registros.py<br/>informe .md y .json"]
    Eventos -->|"exportar_registros.py"| JSONL["eventos.jsonl<br/>logs en el repositorio"]
    Metricas --> Dashboard["Dashboard<br/>pages/1_Dashboard.py"]
```

Tres decisiones sostienen el diseño:

- **Una sola fuente de cálculo.** El informe y el dashboard usan las mismas funciones de `agent/metricas.py`, por lo que siempre muestran los mismos números.
- **El registro está separado de las memorias.** `eventos.db` no se borra al reiniciar las memorias para una demostración.
- **Solo datos reales.** El historial ficticio que crea `seed_data` (con `modelo = "mock"`) se excluye de las métricas.

## Trazas y spans

Cada fila de `eventos.db` es un **span**: una operación con su duración, tokens y resultado. Los spans de una misma operación del profesor comparten un `traza_id` y forman un árbol:

```mermaid
flowchart TD
    R["evaluacion<br/>raíz · 14,7 s"] --> T1["revisar_texto<br/>tool · 0 s"]
    R --> T2["consultar_historial<br/>tool · 0 s"]
    R --> T3["buscar_casos<br/>retriever · 6,5 s"]
    R --> T4["evaluar_texto<br/>tool · 8,2 s"]
    T4 --> T5["retrieve_context<br/>retriever · 0 s"]
    T4 --> L1["evaluar_texto<br/>llm · 2,8 s"]
    T4 --> L2["evaluar_texto<br/>llm · 2,5 s"]
    T4 --> L3["evaluar_texto<br/>llm · 2,6 s"]
```

*Traza real de una evaluación. La búsqueda en memoria tardó más que las tres llamadas al modelo: era la primera de la sesión (arranque en frío).*

| Columna | Qué guarda |
|---|---|
| `traza_id` | Identifica una operación completa del profesor |
| `span_id` | Identifica el span |
| `span_padre_id` | El span dentro del cual ocurrió (vacío en la raíz) |
| `tipo` | `raiz`, `tool`, `llm` o `retriever` (tipos de span de OpenInference) |

**Cómo se registran** (`agent/observability.py`):

- `@trazar("evaluacion")` abre una traza nueva: la función es el span raíz. Se usa en `procesar_texto`, `confirmar_evaluacion` y `responder` (chat).
- `@registrar_span("retriever")` mide una función como span hijo: se usa en las búsquedas de la memoria semántica y en el RAG de la Etapa 1.
- `@registrar_tool` mide las 7 tools, y `registrar_evento()` registra cada llamada al modelo.
- La traza y el span en curso se guardan con `contextvars`, así cada span reconoce a su padre sin pasar identificadores a mano.

Los eventos anteriores a esta etapa se conservan, sin traza: las columnas nuevas se agregan sin recrear la tabla.

## Métricas

| # | Métrica | Cómo se calcula | Fuente | Referencia |
|---|---|---|---|---|
| 1 | **Latencia** | p50, p95 y máximo por evaluación, por llamada al modelo y por pregunta del chat. Reparto entre modelo, búsquedas y nuestro código | Spans | Meta del proyecto: < 90 s por evaluación |
| 2 | **Tokens y costo** | Tokens por evaluación, relación entrada/salida y costo estimado | Spans `llm` | Según ejemplos estudiados en clase: relación sana entre 4:1 y 6:1 |
| 3 | **Precisión** | Agente frente a la profesora en `evaluation/`, por run, versión y día; puntajes ajustados por el profesor al confirmar | `evidence/` y `agent.db` | Meta del proyecto: ≥ 70% a 0,5 banda o menos |
| 4 | **Consistencia** | Textos con desacuerdo de 1 banda o más entre los tres runs. Rango promedio por criterio | `evidence/` y `agent.db` | Métrica propia |
| 5 | **Errores y derivación** | Errores del modelo y de las tools por tipo, errores resueltos por reintentos, acciones del planner | Spans | Según ejemplos estudiados en clase: alerta de tools > 2,5% ; de escalamiento > 8% |

Además, para el chat: tools elegidas y pasos por pregunta (límite: 10), que permiten detectar bucles de razonamiento.

## Dashboard

`streamlit run app.py` → **Dashboard** en la barra lateral.

![Dashboard: explorador de trazas](evidence/screenshots/stage3/dashboard_trazas.png)

- **Tarjetas:** latencia p95, relación de tokens, precisión (con el cambio respecto del día anterior), desacuerdo, errores de tools y revisión especial. Cada una con su target y un indicador verde, amarillo o rojo.
- **Pestañas:** Latencia, Tokens y costo, Precisión, Consistencia, Errores y derivación, Trazas, Chat y Calculadora.
- **Explorador de trazas:** elige una operación por su ID y muestra su árbol de spans con la duración de cada uno, más una tabla con el span_id y el span_padre_id de cada span. Con el ID, la misma traza se puede buscar en eventos.jsonl o en eventos.db.
- **Calculadora:** proyecta un día de pruebas (por ejemplo, 450 textos) con los tokens y la latencia medidos. Compara Gemini 3.5 Flash-Lite, Gemini 3.1 Flash-Lite y Gemma 4 31B, en plan gratuito y Tier 1, con los límites oficiales de Google AI Studio y los precios oficiales de la API (revisados el 1 y 2 de diciembre de 2026).
- **Filtro de fechas** y botón para recargar los datos sin reiniciar la app.

## Hallazgos principales

Con datos reales del 6 de noviembre al 1 de diciembre de 2026 (351 eventos, 35 trazas, 7 runs de `evaluation/` y una sesión de uso):

- **La latencia tiene una cola larga:** la mediana de una evaluación es 7,9 s, pero el p95 es 41 s. Casi todo el tiempo es del modelo (87%), y las llamadas lentas se deben a esperas en el proveedor.
- **Las trazas revelaron cuellos de botella invisibles en el promedio:** el arranque en frío del modelo de embeddings (5,4 s en la primera búsqueda) y un contexto redundante (11,3 tokens de entrada por cada token de salida).
- **La precisión varía en el tiempo:** con el mismo modelo y el mismo prompt, bajó de 81% a 72% en tres semanas. La inconsistencia entre runs se concentra en el criterio Language.
- **El plan gratuito no alcanza para un día de pruebas:** 450 textos tomarían 4 días; en Tier 1, menos de dos horas y menos de USD 5.
- **Áreas sanas:** pocos errores de tools (0,7%), reintentos que resolvieron todas las sobrecargas y un chat sin bucles (2 pasos por pregunta).

## Recomendaciones

Precargar el modelo de embeddings, limitar la espera de cada llamada al modelo y ejecutar los runs en paralelo, reducir el contexto y usar context caching, monitorear la precisión de forma periódica, aclarar los criterios de Language y usar el plan pago para el uso real, por capacidad y por privacidad.

El análisis completo, con la evidencia de cada hallazgo y la justificación de cada recomendación, está en el informe y en `evidence/stage3/` (`analisis_*.md` y `analisis_*.json`).

## Estructura del proyecto

Los archivos marcados con ★ son nuevos o cambiaron en esta etapa.

```
english-feedback-agent-observability/
├── app.py                        # Interfaz: panel de revisión y chat
├── pages/
│   └── 1_Dashboard.py            # ★ Dashboard de observabilidad (segunda página)
├── .streamlit/
│   └── config.toml               # ★ Tema oscuro de la app
├── requirements.txt
├── pytest.ini
├── .env                          # Claves y modelo (no se sube al repositorio)
│
├── agent/
│   ├── core.py                   # ★ Flujo de evaluación y confirmación (ahora con trazas)
│   ├── chat.py                   # ★ Agente del chat (ahora con trazas y conteo de pasos)
│   ├── observability.py          # ★ Registro de eventos, trazas y spans
│   ├── metricas.py               # ★ Cálculo de las cinco métricas
│   ├── planner.py                # Reglas de decisión y recomendaciones
│   ├── llm.py                    # Creación del modelo y llamadas con reintentos
│   ├── prompts.py                # Prompts de evaluación y retroalimentación
│   ├── tools/                    # Las 7 tools
│   ├── memory/
│   │   ├── long_term.py          # Memoria de largo plazo (SQLite)
│   │   └── semantic.py           # ★ Memoria semántica (búsquedas como spans retriever)
│   └── rag/
│       ├── retrieval.py          # ★ RAG de la Etapa 1 (span retriever)
│       └── checks.py
│
├── config/
│   └── settings.py               # Rutas, umbrales y parámetros
│
├── data/                         # Base de conocimiento, datos ficticios y bases generadas
│   ├── agent.db                  # Memoria de largo plazo (generada)
│   ├── chroma_db/                # Memoria semántica (generada)
│   └── eventos.db                # Registro de eventos y trazas (generado)
│
├── evaluation/                   # Textos reales de prueba con los puntajes de la profesora
├── scripts/
│   ├── evaluate_agent.py         # ★ Evalúa el agente con evaluation/ (resultados en evidence/stage3/)
│   ├── analizar_registros.py     # ★ Análisis de registros: métricas y puntos críticos (.md y .json)
│   ├── exportar_registros.py     # ★ Exporta las trazas a JSON Lines
│   ├── seed_data.py, index_memoria.py, generate_mock_data.py, verify_llm.py
│
├── tests/                        # 112 pruebas (★ test_trazas, test_metricas, test_dashboard)
├── docs/                         # Alcance, contratos de las tools y reglas del planner
└── evidence/
    ├── stage1/, stage2/          # Resultados de las etapas anteriores
    ├── stage3/                   # ★ Runs de diciembre, análisis (.md/.json), eventos.jsonl y sesión de uso
    └── screenshots/stage3/       # ★ Capturas del dashboard
```

Las bases generadas (`agent.db`, `chroma_db/`, `eventos.db`) no se suben al repositorio. Para que los datos de las métricas queden disponibles, las trazas se exportan a `evidence/stage3/eventos.jsonl`.

## Decisiones de diseño

- **Trazas propias en vez de LangSmith o Langfuse.** Herramientas como LangSmith o OpenTelemetry envían los datos a un servicio externo o requieren montar uno. En lugar de eso, optamos por un módulo propio con SQLite, que mantiene los textos de los cadetes en el equipo, no necesita cuenta y se entiende línea por línea. Las columnas siguen los conceptos estándar (trace ID, span ID, parent span ID, tipos de span de OpenInference), por lo que migrar a OpenTelemetry más adelante sería directo.
- **Decoradores en vez de código de registro dentro de cada función.** Las trazas se agregaron con una línea sobre cada función (por ejemplo, @trazar("evaluacion") sobre procesar_texto), que mide y registra la función sin cambiar su contenido. Así, la lógica del flujo, del planner y de las tools quedó igual que en la etapa anterior, sin necesidad de repetir código de registro en cada función.
- **Streamlit para el dashboard,** porque ya era la interfaz del agente y lee las bases SQLite directamente, sin exportar datos a otra herramienta.
- **Métricas con datos reales:** las evaluaciones vienen de `evaluation/` (textos que nunca entran en la memoria) y los ajustes, de una sesión de uso real. El historial ficticio de la demostración se excluye.

## Limitaciones

- El volumen de datos es pequeño (35 trazas, 7 runs, 6 evaluaciones confirmadas) por lo que los resultados son sólo indicativos.
- La precisión se mide con cuatro textos de una sola tarea y los puntajes de un solo docente.
- La hora de los eventos se guarda con precisión de segundos, por lo que el explorador muestra la duración de cada span, no una línea de tiempo exacta.
- Los costos y tiempos de los otros modelos de la calculadora suponen los mismos tokens por llamada medidos con Gemini 3.5 Flash-Lite.
- Los límites y precios de Google cambian con el tiempo (los de la calculadora corresponden a la fecha de revisión, 01/12/2026.)

## Privacidad

Los cadetes se identifican solo con códigos: las trazas no guardan el texto de los estudiantes, solo duraciones, tokens, resultados y nombres de tools. Las bases de datos y la clave del modelo no se suben al repositorio, que es privado. En el plan gratuito de Gemini, Google puede usar los textos enviados para mejorar sus productos por eso se recomienda un plan de pago si se tratase de un uso real.
