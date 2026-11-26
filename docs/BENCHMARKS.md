# BENCHMARKS: cuánto tarda el agente y cuánto ahorra

Todo lo que sigue está medido en este repo (comandos al final, artefactos en `outputs/bench/`)
o tiene enlace. Ninguna cifra es una estimación sin decir de dónde sale: cuando es un supuesto,
va marcado **supuesto** y con su fuente.

Medido el **2026-11-26** en la rama `adrian`, commit `798367c`, con el dataset TR completo
(`data/tr`: 16 equipos, 25 revisiones, 36 PDF y 126 MB).

Dos pasadas seguidas en la misma máquina dan ±15 % (la mediana por revisión salió 6,39 s
las dos veces; el delta, 4,39 y 4,58) (el portátil es Windows/WSL2 y comparte CPU):
las cifras son orden de magnitud, no cronómetro de laboratorio.

## 0. Lo que va a las diapositivas

| Qué | Número | De dónde |
|---|---|---|
| Leer un equipo y una revisión (GA + HDM + VESOR → JSON + IFC) | **6,4 s** mediana · 9,5 s p90 · 64–65 s el peor (PDF de 19,6 MB) | `eval/bench.py`, 25 revisiones reales, reglas, sin modelo, offline |
| Comparar rev1 → rev2 (valores, texto del plano, IFC y **informe PDF**) | **4,4 s** | `eval/bench.py`, 11 pares |
| Todo el dataset TR de una pasada, un comando | **4 min 15 s** (16 equipos, 25 revisiones, 11 deltas) | `/usr/bin/time uv run python -m ga2model.pipeline --all` |
| Con el modelo de visión encendido | **~76 s** por revisión (8 llamadas × ~8,7 s) y **0 s** después (caché en disco) | `eval/bench.py --vlm-probe` + `local_vlm.VLM_TILES` |
| Lo que le queda a la persona: campos marcados para revisar | **54** de **202** leídos (27 %) | `eval/savings.py` sobre `outputs/bench/e2e/*/equipment.json` |
| Frente al modelado a mano | **2–4 h** por revisión → **85–92 % menos tiempo** (81–94 % en el rango pesimista/optimista) | brief TR p.6 + verificar un campo 15–25 s |
| Por proyecto (300–500 equipos × 3–5 revisiones) | **1.500–9.200 h ahorradas** ≈ **49.000–298.000 €** | esas mismas fuentes + Eurostat 32,2 €/h |

## 1. Cómo se mide

`eval/bench.py` llama a las mismas funciones del pipeline, en el mismo orden, con un
`perf_counter` alrededor de cada etapa, y escribe `outputs/bench/bench.json` y `bench.md`.

| | |
|---|---|
| Máquina | AMD Ryzen 7 5700U (8 núcleos / 16 hilos), 7,4 GB RAM, Linux 6.18 sobre WSL2 |
| Python | 3.11.18 (uv) · pymupdf 1.28.6 · ifcopenshell 0.9.0 · numpy 2.4.6 |
| Lectura | `--reader rules`: reglas + capa de texto del PDF, sin red, determinista y gratis |
| Memoria | pico de 2,44 GB en la pasada completa (el PDF de 19,6 MB de `COMPRESOR-GA2`) |

Etapas que se cronometran por separado:

| etapa | qué hace |
|---|---|
| `ingest` | abrir el PDF: texto con posición, segmentos, círculos, imágenes |
| `classify` | decidir el tipo de equipo (columna, tanque, vertical, horizontal, máquina) |
| `extract` | reglas sobre el plano: cotas, tabla de boquillas, notas, material |
| `hdm` | leer la hoja de datos mecánica (PDF) |
| `vesor` | leer la orientación de boquillas cuando el paquete la trae |
| `assemble` | cruzar lecturas, calcular confianza, decidir qué va a revisión |
| `geometry` | construir las piezas paramétricas (envuelta, cabezas, boquillas, apoyo) |
| `ifc` | escribir el IFC4 y validarlo con ifcopenshell |
| `delta` | comparar dos revisiones, diff del texto del plano, delta IFC e informe PDF |

## 2. Por etapa y por revisión (25 revisiones reales)

Segundos, una pasada cada una. La tabla completa está en `outputs/bench/bench.md`; aquí el
resumen y los totales.

| etapa | total (25 revisiones) | % del trabajo | mediana por revisión |
|---|---:|---:|---:|
| `ingest` | 105,10 s | 40 % | 2,2 s |
| `extract` | 58,10 s | 22 % | 1,6 s |
| `delta` (11 pares) | 48,25 s | 18 % | 4,4 s |
| `hdm` | 40,30 s | 15 % | 3,8 s |
| `vesor` | 4,97 s | 2 % | 0,8 s |
| `ifc` | 4,52 s | 2 % | 0,2 s |
| `assemble` | 0,38 s | 0,1 % | 0,01 s |
| `classify` | 0,16 s | 0,1 % | 0,01 s |
| `geometry` | **0,02 s** | **0,0 %** | 0,001 s |
| **total** | **261,8 s** | 100 % | — |

Dos lecturas: el 80 % del tiempo es leer documentos (`ingest` + `extract` + `hdm` + `vesor`), y
**construir el 3D es gratis** (`geometry` 0,02 s): el modelo es paramétrico, los segundos se van
en entender el plano, no en dibujarlo.

### Por equipo

| grupo | n | mediana | máximo |
|---|---:|---:|---:|
| Estáticos (columnas, vasijas, tanque: SET-A y SET-B) | 19 | 6,9 s | 10,4 s |
| Bombas (`BOMBA-GA1`, `BOMBA-GA2`) | 3 | 2,7 s | 3,9 s |
| Compresores (`COMPRESOR-GA1`, `COMPRESOR-GA2`) | 3 | 6,4 s | 65,1 s |

Los extremos tienen causa conocida, no son ruido:

- **`COMPRESOR-GA2`: 65,1 s** (55 s en `ingest`), porque su PDF pesa 19,6 MB y tiene 5 páginas
  llenas de vector. Es el único que se sale de escala; el resto cabe en 10,4 s.
- **`80V01`/`81V01`: 4,2 s de `hdm`** cada una, por HDMs de 7 MB con tablas largas.
- El suelo es `BOMBA-GA1` (1,3 s): un plano de una página, poco texto.

## 3. El dataset completo de una pasada

```
/usr/bin/time -f "E2E_WALL=%e s  MAXRSS=%M KB" uv run python -m ga2model.pipeline --all \
    --data data/tr --out outputs/bench/e2e --reader rules
```

- **255,36 s** de pared, 2,5 GB de pico de memoria.
- 16 TAGs, 25 revisiones, 11 deltas completos (`delta_*.json/md/ifc` + `report_*.md/pdf`).
- 0 incidencias de validación IFC en las 25 revisiones (lo imprime el propio pipeline).
- 8.164 `Value` en el contrato, 5.457 con valor y fuente leídos (el resto son huecos que van a
  la cola de revisión, por diseño), 7,1 MB de JSON de equipo en total.

## 4. Delta rev1 → rev2

11 pares, mediana **4,4–4,6 s** (dos pasadas: 4,39 y 4,58), mínimo 1,3 s, máximo 7,3 s. Incluye:
comparar los dos JSON, diff del texto de los dos planos, delta IFC autocontenido y el **informe
de cambios en PDF** (21 páginas en BF-C-0003) que el ingeniero se lleva a la reunión.

Es la parte que en el proceso manual no existe: no hay que volver a modelar, solo leer qué
cambió.

## 5. Visor

`uv run uvicorn viewer.app:app --port 8000`, servido sobre `outputs/bench/e2e`:

| petición | 1ª vez | 2ª vez (caché) | tamaño |
|---|---:|---:|---:|
| arrancar el servidor | 4,5 s | — | — |
| `GET /` (HTML) | 4 ms | 4 ms | 2 KB |
| `GET /api/tags` | 6 ms | 4 ms | 0,6 KB |
| `GET /api/BF-C-0003/rev1/equipment` | 15 ms | 13 ms | 324 KB |
| `GET /api/BF-C-0003/rev1/meshes` (3D) | **162 ms** | 24 ms | 1,36 MB |
| `GET /api/BF-C-0003/rev1/model.ifc` | 6 ms | 4 ms | 208 KB |
| `GET /api/BF-C-0003/deltas` | 7 ms | 6 ms | 135 KB |
| `GET /api/drawing?...` (página del plano) | **271 ms** | 4 ms | 746 KB |

Es decir: abrir el modelo y girarlo es instantáneo para una persona; lo que tarda es renderizar
la página del PDF la primera vez (0,27 s).

## 6. Modelo de visión (opcional, `--reader auto`)

- **~8,7 s por llamada** (3 medidas: 8,0 / 8,7 / 8,9 s; `eval/bench.py --vlm-probe --tag BF-C-0008`).
- El plano se parte en `VLM_TILES × VLM_TILES` = **4 llamadas por página** (para que la letra
  pequeña se lea), así que un GA de 2 páginas son 8 llamadas ≈ **70 s**, más 6 s de reglas:
  **~76 s por equipo y revisión**, que coincide con los ~73 s que ya decía `docs/PITCH.md`.
- Después queda en `outputs/cache/vlm/`: **la segunda pasada no llama al modelo** (0 s, y el
  pipeline funciona igual sin él).
- **Aviso operativo:** el endpoint de Databricks devolvió `HTTP 429 Too Many Requests` dos veces
  durante estas pruebas (el código reintenta 1-2-4 s y se rinde). Para la demo, `--reader rules`
  o la caché ya caliente.

## 7. Lo que cuesta comprobar que va bien

| comando | tiempo | resultado |
|---|---:|---|
| `uv run python -m eval.check` | **32,8 s** | BF-C-0003 rev1 y rev2: **180/180** valores correctos frente a la clave leída a mano |
| `uv run python -m eval.show --tag BF-C-0003` | 25,6 s | HTML con cada valor encuadrado en el plano (con las respuestas del modelo ya en caché) |

## 8. El proceso humano, con fuentes

| dato | valor | fuente |
|---|---|---|
| modelado manual por equipo y revisión | **2–4 h** | brief oficial de TR, p.6 (`indesiahack-2026-reto-tecnicas-reunidas.pdf`), *"2–4 h modelado manual por revisión"* |
| equipos por proyecto | **300–500** | brief TR, p.6 |
| revisiones GA por equipo | **3–5** | brief TR, p.6 |
| trabajo transcriptivo por proyecto | **1.800–10.000 h** | brief TR, p.6 (es el mismo producto: 300·3·2 = 1.800 y 500·5·4 = 10.000) |
| verificar un campo contra su documento | **15–25 s** | [imagetotable.ai: 15 s por campo](https://imagetotable.ai/blog/handwritten-ledger-ocr-vs-manual-data-entry) · [timecraftadvisory: 20–25 s por campo](https://www.timecraftadvisory.com/blog/ai-reduce-manual-data-entry) |
| coste de la hora trabajada (España, 2025) | **32,2 €/h** | [Eurostat `lc_lci_lev`](https://ec.europa.eu/eurostat/databrowser/view/lc_lci_lev/default/table), NACE M "actividades profesionales, científicas y técnicas", coste laboral total del empleador (DOI 10.2908/LC_LCI_LEV) |

El baseline es de TR, no nuestro: eso es lo que hace la comparación defendible delante del
jurado. Lo único externo es lo que cuesta una hora y lo que se tarda en verificar un dato.

## 9. El ahorro, calculado (no estimado a ojo)

`uv run python -m eval.savings` recalcula estas tablas desde `outputs/bench/bench.json` y los
JSON publicados; nada está escrito a mano en el resultado.

### Por equipo y revisión

| revisión humana | agente (máquina + persona) | ahorro vs 2 h | ahorro vs 4 h |
|---|---:|---:|---:|
| pesimista (25 s/campo) | 22,6 min (22 min de persona) | **81 %** | **91 %** |
| central (20 s/campo) | 18,1 min (18 min de persona) | **85 %** | **92 %** |
| optimista (15 s/campo) | 13,6 min (14 min de persona) | **89 %** | **94 %** |

La persona no desaparece: cambia 2–4 h de modelar a mano por **una lista de ~54 campos** con su
recorte del plano al lado. La conclusión aguanta el escenario malo: incluso a 25 s por campo y
contra el mejor caso humano (2 h), se ahorra el 81 %.

### Por proyecto

| equipos | revisiones | horas a mano | horas con el agente | horas ahorradas | € ahorrados |
|---:|---:|---:|---:|---:|---:|
| 300 | 3 | 1.800–3.600 h | 272 h | **1.528–3.328 h** | 49.191–107.151 € |
| 300 | 5 | 3.000–6.000 h | 454 h | **2.546–5.546 h** | 81.977–178.577 € |
| 500 | 3 | 3.000–6.000 h | 454 h | **2.546–5.546 h** | 81.985–178.585 € |
| 500 | 5 | 5.000–10.000 h | 757 h | **4.243–9.243 h** | 136.629–297.629 € |

Las horas del agente son casi todas de persona (revisar), no de máquina: 1.500 revisiones son
**2,7 h de CPU** en total. El cuello de botella pasa a ser el ingeniero, que es justo lo que
interesa: su tiempo se va en decidir, no en transcribir.

## 10. Lo que esta cuenta NO dice

- El baseline son 2–4 h para **modelar el equipo** en SP3D/Tekla. Nuestro IFC es un modelo
  paramétrico simplificado (envuelta, cabezas, boquillas, apoyo), no el modelo detallado del
  vendor: el ahorro es sobre el **primer borrador**, no sobre el detalle de fabricación.
- Se cobra a la persona un campo marcado por cada vez, aunque varios caigan en la misma tabla
  del plano: es una **cota superior** del tiempo de revisión.
- El agente produce un **DRAFT**: el ahorro supone que el ingeniero valida lo marcado, no que se
  publique sin mirar.
- La cobertura es la que es: 27 % de los valores leídos van a la cola (por diseño, confianza
  < 0,8). Bajar ese número es el trabajo pendiente, y con él baja el ahorro de la columna
  "persona" todavía más.
- **`docs/PITCH.md` tiene cifras de una pasada anterior** que no coinciden con estas: dice
  260 campos y 74 en cola (28 %) para BF-C-0003, 7,4/8,9 s y 3 min 55 s para el dataset. Hoy el
  mismo JSON tiene 439 `Value` (344 con valor), **62 en cola (14 %)** y el dataset tarda
  **4 min 15 s**. Antes de la charla hay que dejar una sola definición de "campo"; la de este
  documento es `iter_values(eq)`, la misma que usa la cola de revisión.

## 11. Reproducirlo

```bash
uv run python -m eval.bench                      # 25 revisiones, etapa a etapa -> outputs/bench/
uv run python -m eval.bench --report-only        # regenera bench.md desde bench.json
uv run python -m eval.bench --vlm-probe --tag BF-C-0008 --tiles 2   # latencia del modelo
/usr/bin/time -f "E2E_WALL=%e s MAXRSS=%M KB" \
    uv run python -m ga2model.pipeline --all --data data/tr --out outputs/bench/e2e
uv run python -m eval.savings                    # las tablas de ahorro -> outputs/bench/savings.md
uv run python -m eval.check                      # 180/180 y sus recortes de evidencia
```

`outputs/` no se commitea (regla del repo): si alguien necesita los artefactos, se regeneran con
esos cinco comandos en menos de seis minutos.
