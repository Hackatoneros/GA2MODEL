# Cómo probar si un cambio mejora el JSON

Guía práctica. El porqué y las convenciones están en [EVAL_PLAN.md](EVAL_PLAN.md).

## Antes de empezar
- `data/tr/`: el dataset de TR (ver AGENTS.md > Data).
- `data/tr_truth/BF-C-0003/truth_rev1.json` y `truth_rev2.json`: las respuestas leídas de los
  planos (180 campos por revisión). Están fuera de git y fuera del espacio compartido de
  Databricks (lo ven otros equipos): pídelas por el canal privado del equipo. Sin ellas solo hay
  métricas de salud, no de acierto.
- **La primera vez**, crea tu referencia (las ejecuciones se guardan solo en tu portátil):
  `uv run python -m eval.run --label baseline --baseline`

## El ciclo: 4 comandos
```bash
# 1. Cambia algo (ver "Qué puedes cambiar" abajo)
# 2. Ejecuta: pipeline desde cero en los 10 recipientes TR, guardado aparte (~2-3 min)
uv run python -m eval.run --label nombre-del-cambio
# 3. Compara con la referencia aceptada (baseline) — o dos ejecuciones cualesquiera: compare A B
uv run python -m eval.compare
# 4. Si es mejor: commit y nueva referencia
git commit -m "..."  &&  uv run python -m eval.run --label nombre-del-cambio --baseline
```
Las cifras para el jurado de cualquier ejecución: `uv run python -m eval.report <nombre>`.

## Cómo leer `eval.compare`
| Sección | Qué mirar |
|---|---|
| **Not like for like** | Si aparece, cambiaron los documentos o las respuestas entre las dos ejecuciones: la comparación no es justa |
| **Truth fields that flipped** | Lo que manda. `FIXED` = pasó de mal a bien, `REGRESSED` = de bien a mal (comparado con las respuestas de BF-C-0003) |
| **Per TAG** | Métricas de salud en los 10 equipos. Orientativas: encontrar más boquillas sube los valores por defecto y sale como `WORSE` aunque sea una mejora |
| **Core values that changed** | Cada valor que cambió. En equipos sin respuestas, mira en el PDF si el cambio es bueno |

**Aceptar un cambio** si: ningún `REGRESSED` (o explicado), precisión de BF-C-0003 igual o mejor,
y los valores cambiados en otros equipos tienen sentido al mirarlos en el plano.

## Qué puedes cambiar
| Qué | Dónde | Ejemplo |
|---|---|---|
| Palabras que reconocen columnas y campos | `ga2model/extract/vocab.py` | añadir `TYPE` a las columnas de facing (ejemplo de abajo) |
| Confianza base de cada forma de leer | `BASE_SCORE` en `ga2model/config.py` | bajar `keyword` si sus lecturas suelen fallar |
| Cuándo dos lecturas "coinciden" | `AGREE_ABS_MM`, `AGREE_REL` en `config.py` | más estricto = más conflictos detectados |
| Qué documento manda si discrepan | `PREFERRED_DOC` en `ga2model/extract/reconcile.py` | pesos del GA de cada revisión en vez de la HDM |
| Lectores de texto, tablas, cotas | `ga2model/extract/*.py` | arreglar un patrón de `EL.+` |
| **Otro modelo de visión** | variables de entorno + `--reader rules+local` | ver abajo |

### Probar un modelo de visión
```bash
export GA2MODEL_VLM_URL=<url OpenAI-compatible>   # llama-server, Ollama o Databricks serving
export GA2MODEL_VLM_MODEL=<nombre del modelo>
export GA2MODEL_VLM_KEY=<token>                   # solo si el servidor lo pide; nunca en git
uv run python -m eval.run --label vlm-<modelo> --reader rules+local
uv run python -m eval.compare baseline vlm-<modelo>
```
La baseline es con `rules`: así se ve exactamente qué aporta el modelo. Para comparar dos modelos
entre sí: `eval.compare vlm-modeloA vlm-modeloB`.

## Cuando algo sale mal: por qué
- **Traza de un campo**: qué se leyó, de qué página, con qué puntuación, qué ganó y por qué
  perdieron los demás.
  ```bash
  grep '"nozzles.A1.elevation"' outputs/eval/runs/<ejecución>/outputs/BF-C-0003/rev1/trace.jsonl
  ```
- **A ojo**: `uv run python -m eval.show --tag BF-C-0003` (el plano con cada valor encuadrado
  donde se leyó, junto a nuestro modelo).

## ¿Funciona la evaluación? Compruébalo
```bash
uv run python -m eval.selftest           # segundos: errores puestos a propósito en la salida
uv run python -m eval.selftest --model   # ~1 min: el pipeline roto a propósito
```
Todo debe salir `PASS`.

## Ejemplo real: facing desde la columna TYPE
- **Hipótesis**: el facing (RF) falla en todas las boquillas porque está en la columna
  `TIPO / TYPE` ("WN RF") y el lector solo busca `FACING`/`CARA`.
- **Predicción** antes de ejecutar: ~48 campos `facing` pasan a `FIXED`, ningún `REGRESSED`.
- **Cambio**: una línea en `vocab.py`. **Ejecución**: `eval.run --label facing-type-column`.
- **Resultado**: 53 `FIXED`, 0 `REGRESSED`; precisión de BF-C-0003 56 % → 72 % (rev1) y
  59 % → 72 % (rev2). 43 facing (no 48: en rev1 faltan las boquillas L6 y M5).
- **Efectos que no se esperaban** y la evaluación encontró: la tabla se lee mejor entera
  (aparecen L3 y L5, se corrige el saliente de U1, delta 0,81 → 0,94 de precisión) y entran
  SA1/SA2, aberturas del faldón, como boquillas de más (siguiente cosa a arreglar).
