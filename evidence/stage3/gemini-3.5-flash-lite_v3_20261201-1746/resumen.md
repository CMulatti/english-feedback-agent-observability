# Evaluación del agente

- Modelo: `gemini-3.5-flash-lite`
- Versión del prompt: `v3`
- Corridas por texto: 3
- Fecha: 2026-12-01 17:46

## cadet_routine_02

Acción: `priorizar_revision` · Tiempo: 12.7 s

| Criterio | Profesora | Corrida 1 | Corrida 2 | Corrida 3 | Propuesta | Diferencia |
|---|---|---|---|---|---|---|
| Content | 3.0 | 3.0 | 3.0 | 3.0 | 3.0 | +0.0 |
| Organization | 4.0 | 2.5 | 2.5 | 2.5 | 2.5 | -1.5 |
| Language | 2.5-3.0 | 3.0 | 3.0 | 3.0 | 3.0 | +0.0 |

## cadet_routine_04

Acción: `revision_rapida` · Tiempo: 7.4 s

| Criterio | Profesora | Corrida 1 | Corrida 2 | Corrida 3 | Propuesta | Diferencia |
|---|---|---|---|---|---|---|
| Content | 3.5 | 3.0 | 3.0 | 3.0 | 3.0 | -0.5 |
| Organization | 4.0 | 3.0 | 3.0 | 3.0 | 3.0 | -1.0 |
| Language | 2.5-3.0 | 3.0 | 3.0 | 3.5 | 3.0 | +0.0 |

## cadet_routine_06

Acción: `caso_dudoso` · Tiempo: 5.6 s

| Criterio | Profesora | Corrida 1 | Corrida 2 | Corrida 3 | Propuesta | Diferencia |
|---|---|---|---|---|---|---|
| Content | 3.0 | 1.0 | 1.0 | 3.0 | 1.0 | -2.0 |
| Organization | 3.5 | 3.0 | 3.0 | 3.0 | 3.0 | -0.5 |
| Language | 2.5-3.0 | 3.0 | 3.0 | 3.0 | 3.0 | +0.0 |

## cadet_routine_08

Acción: `revision_rapida` · Tiempo: 7.5 s

| Criterio | Profesora | Corrida 1 | Corrida 2 | Corrida 3 | Propuesta | Diferencia |
|---|---|---|---|---|---|---|
| Content | 5.0 | 5.0 | 5.0 | 5.0 | 5.0 | +0.0 |
| Organization | 5.0 | 5.0 | 5.0 | 5.0 | 5.0 | +0.0 |
| Language | 5.0 | 5.0 | 5.0 | 5.0 | 5.0 | +0.0 |

## Resumen

- Puntajes comparados: 12
- Dentro del rango de la profesora: 7 (58%)
- Diferencia de 0,5 o menos: 9 (75%)
- Diferencia promedio: 0.46
- Textos con desacuerdo entre corridas: 1 de 4
- Acciones: priorizar_revision (1), revision_rapida (2), caso_dudoso (1)
- Tiempo promedio por texto: 8.3 s
- Errores en las corridas: ninguno
