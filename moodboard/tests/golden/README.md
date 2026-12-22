# Golden set del agente editorial (DDR-002 F6)

`captures/*.md` son capturas tal y como llegan del iPhone. Las de este directorio son **semilla
sintética** (inventadas, sin datos reales) para que el arnés y los tests funcionen. El gate de la
fase 6 pide **30 capturas reales anonimizadas**: sustituye o amplía estas con las tuyas, quitando
nombres, direcciones, teléfonos y cualquier dato que no quieras en git. Los crudos sin anonimizar se
quedan fuera del repo (`capture/archive/`).

- Tests (`tests/test_agent.py`): cada captura sufre manipulaciones (cifra, URL, ref o negación
  añadida, negación quitada, marcador perdido) y las guardas deben detectarlas al 100 %. No usa LLM.
- Arnés real (`scripts/golden_agent.py`): pasa cada captura por Ollama, aplica las guardas y deja
  un informe para revisar a mano cuántas propuestas aceptarías (objetivo ≥ 80 %).
