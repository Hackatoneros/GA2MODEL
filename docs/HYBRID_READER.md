# Lector híbrido: el modelo lee por identificador de palabra

Guía para quien monte el harness alrededor de `ga2model/extract/readers/word_reader.py`.
Estado: primera base funcionando, opcional (`--reader rules+words`). El modo por defecto
(`auto`) no cambia.

## Qué es

Dos lectores independientes sobre el mismo documento, reconciliados después:

- **Reglas** (lo que ya había): leen todo, y son las únicas que miden geometría (cadenas de
  cotas, ángulos en planta, elevaciones).
- **Modelo por palabras** (nuevo): recibe cada página como texto, con cada palabra etiquetada
  con su identificador y su posición, y responde solo con identificadores. El valor se
  extrae de esas palabras con los mismos parsers que usan las reglas.

El modelo decide *qué palabras* contienen cada dato; nunca escribe el dato. Por eso no puede
inventar un número y cada lectura lleva su recuadro exacto en la página.

`reconcile.assemble` junta las lecturas de ambos: si coinciden sube la confianza, si
discrepan sale un conflicto para el ingeniero.

## Cambios tras la primera medición

La primera versión (secciones "Primera medición" y siguientes) añadía mucho ruido: 48
conflictos nuevos en BF-C-0003 rev1, casi todos por tres causas del propio lector. Desde
entonces:

- **Solo rellena o confirma.** `read_pages` recibe lo que leyeron las reglas. Una lectura del
  modelo se conserva si el campo estaba vacío (o era un valor por defecto o derivado) o si
  coincide con la de las reglas. Si discrepa, se descarta: el valor publicado sigue siendo el
  de las reglas, determinista. Se pierde la detección de errores de las reglas por
  discrepancia; es una decisión a revisar cuando haya más respuestas con las que medir.
- **No crea boquillas.** Solo completa las que ya encontraron las reglas.
- **De cada boquilla lee tamaño, rating y cara.** Elevación, orientación y proyección son
  geometría con origen de medida y quedan para las reglas; el servicio es texto libre.
- **El tamaño debe llevar su unidad** (`"`, `DN`, `NPS`): un número suelto en la fila es
  tan probable que sea la cantidad.
- **Páginas en paralelo**, dos a la vez. Con ocho y con tres el servidor devolvió 429.
- **Una página sin respuesta no detiene el pipeline:** se avisa y esa página queda solo con
  las reglas.

Medido en los 10 recipientes contra solo reglas (`eval.compare`):

- Ningún campo de las respuestas de BF-C-0003 cambia y ningún valor leído por las reglas
  cambia en ningún equipo.
- La cobertura sube en todos: de 0,69 a 0,83 en el grupo `dev`, de 0,80 a 0,84 en `holdout`
  y de 0,74 a 0,79 en `other`.
- Rellena datos de diseño y pesos en nueve equipos (unos 60 campos entre todas las
  revisiones). **No están verificados**: no hay respuestas de esos equipos, y todos quedan
  bajo el umbral de revisión.
- **Riesgo para el delta:** en varios equipos el valor rellenado difiere entre rev1 y rev2
  (presión de BF-C-0001: 8,26 y 8,1; la proporción entre ambos es la de kg/cm² a bar). Puede
  ser un cambio real o la misma cifra leída en otra unidad. Hay que revisarlo antes de dar
  por buenos esos cambios en el delta.
- En BP-T-710 y BU-V-110 sustituye un espesor de envolvente por defecto (12 mm) por 7 y
  6 mm. Sin verificar.
- **Error de unidades visto:** en BP-T-710 rev2 el modelo señala bien `1.471 kPa`, pero el
  parser de presión lo convierte en 14,71 barg (son 0,0147). Sale como conflicto con el
  valor del GA. El fallo está en el parser, que comparten las reglas.
- **El modelo no decide qué boquillas existen.** `reconcile.assemble` toma como inventario
  las boquillas con estado, tipo, tamaño o servicio leídos, y descarta las demás. Una sola
  lectura de tamaño del modelo en BP-T-710 rev2 dejaba 1 boquilla de 14. Ahora solo
  completa boquillas cuyo inventario ya leyeron las reglas.

## Cómo se ejecuta

```bash
uv run python -m ga2model.pipeline --tag 80V01 --reader rules+words
uv run python -m eval.run --label <nombre> --reader rules+words --tags BF-C-0003 80V01
uv run python -m eval.compare <referencia> <nombre>
```

Necesita el modelo accesible (por defecto Haiku 5.5 en Databricks, `databricks auth login -p
hack`). Para otro servidor compatible con la API de chat de OpenAI: `GA2MODEL_VLM_URL` y
`GA2MODEL_VLM_MODEL`.

## Estructura

| Pieza | Dónde | Qué hace |
|---|---|---|
| Serialización de la página | `page_text` | Una línea por fila de texto: `y=<fila> \| <id>@<x>:<palabra> ...`; al final, las palabras verticales |
| Prompt | `PROMPT`, `_prompt` | Instrucciones, los 16 campos de `FIELD_HINTS` y las celdas de la tabla de boquillas |
| Esquema de respuesta | `_schema` | `fields: [{path, ids}]` y `nozzles: [{mark, size, rating, ...}]`, todo listas de ids |
| Llamada y caché | `_ask` | Una petición por página; respuesta guardada en `outputs/cache/words/` |
| De ids a candidatos | `read_answer` | Valida los ids, parsea el texto de esas palabras y crea `Candidate` con origen `model_grounded` |
| Entrada | `read_pages` | Recorre las páginas con capa de texto |
| Conexión | `extract_revision` en `ga2model/pipeline.py` | Páginas del GA y del HDM (si es PDF) |

El transporte (reintentos, token de Databricks, lectura de la respuesta) se reutiliza de
`local_vlm.py`.

## Primera medición

80V01 rev1 (GA de 1 página, HDM de 11), solo reglas frente a reglas más este lector, con
Haiku 5.5:

| Campo | Solo reglas | Con el lector por palabras | Palabras señaladas (HDM) |
|---|---|---|---|
| `design.pressure` | sin valor | 3,5 barg | `barg 3,5` en la fila `PRESSURE` |
| `design.material` | sin valor | SA 240 Tp 304/304L | fila `Shell & Heads:` |
| `design.corrosion_allowance` | sin valor | 0 mm | `mm 0` en la fila `CORROSION ALLOWANCE` |
| `weights.empty` | sin valor | 5.800 kg | fila `Fabrication Weigth (kg):` |
| `weights.operating` | sin valor | 21.500 kg | fila `Operating Weigth (kg):` |
| `weights.test` | sin valor | 24.300 kg | fila `Field Hydrotest weigth (kg):` |
| `shell.inner_diameter` | 1.900 mm (0,82) | 1.900 mm (0,95) | coincide con las reglas |

- Los seis valores nuevos se han comprobado contra la fila del HDM de la que salen. No hay
  respuestas leídas a mano de 80V01, así que no es una medida de precisión.
- `design.temperature` sigue sin valor.
- Ningún valor que ya leían las reglas cambió. Las boquillas son las mismas 16.
- Conflictos nuevos: 8. Uno es un error del modelo (diámetro de 1 mm), uno es una
  discrepancia de espesor dentro del GA (10 mm frente a 8 mm, sin revisar) y seis son
  diferencias de redacción en el servicio de las boquillas.

BF-C-0003 rev1 y rev2 (GA de 2 páginas, HDM de 11), contra las 180 respuestas leídas a mano
por revisión (`eval.run` + `eval.compare`):

| Medida | Solo reglas | Con el lector por palabras |
|---|---|---|
| Aciertos sobre las respuestas | 99 % | 99 %, ningún campo cambia |
| Boquillas | 24 | 24 |
| Valores con más de una fuente (rev1 / rev2) | 5 % / 4 % | 62 % / 47 % |
| Confianza media (rev1 / rev2) | 0,83 / 0,81 | 0,88 / 0,85 |
| Conflictos (rev1 / rev2) | 19 / 25 | 67 / 77 |

- **Los conflictos se triplican.** No se han revisado uno a uno: no se sabe cuántos son
  errores reales que antes no se veían y cuántos son ruido. Es lo primero que hay que
  mirar antes de plantear este lector como modo por defecto.
- **Cambian dos pesos de rev1:** vacío de 245.800 a 250.580 kg y operación de 398.600 a
  371.430 kg. El HDM y la tabla de cimentación del GA dan valores distintos y las
  respuestas aceptan ambos; con este lector gana el del GA.
- **Fallo encontrado y corregido en esta medición:** el HDM nombra filas con rangos de
  marcas (`L1-8`, `M1-4`). La primera versión las leía como una marca (`L18`) y creaba
  cuatro boquillas que no existen. Ahora se expanden con `vocab.marks_of`.

## Cosas a tener en cuenta

### Contrato con el modelo

- **Solo identificadores.** Si se añade al esquema cualquier campo de texto libre, se pierde
  la garantía de que el valor está en la página.
- **Valor y unidad, sin la etiqueta.** El prompt pide los ids del valor y de su unidad. El
  orden da igual: `read_answer` los reordena por posición de lectura.
- **Una palabra del PDF puede contener varias cosas** (`ID=4150mm`). El parser recibe la
  palabra entera; si no la entiende, la lectura se descarta sin avisar.
- **Los ids son por página.** Nunca se mezclan palabras de dos páginas en una lectura.
- **Cambiar el prompt, `FIELD_HINTS` o el esquema invalida toda la caché.** Sube
  `PROMPT_VERSION` cuando el cambio sea intencionado, para que quede registrado.
- **`FIELD_HINTS` se comparte con el lector por imagen.** Un cambio ahí afecta a los dos.

### Validación de la respuesta

Lo que ya hace `read_answer`:

- Ignora ids que no existen en la página y los repetidos.
- Descarta la lectura si el texto de esas palabras no se parsea como ese campo.
- Descarta filas de boquilla cuya marca no es una marca, un rango o una lista de marcas.
- En una fila con varias marcas (`L1-8`, `N4A/B`) solo reparte lo común a todas: tamaño,
  rating, cara y servicio. Elevación, orientación y proyección se ignoran en esas filas.

Lo que falta y se ha visto fallar:

- **Plausibilidad.** En 80V01 el modelo señaló un `1` suelto del HDM como diámetro interior
  (1 mm). Salió como conflicto, que es el comportamiento seguro, pero un rango físico por
  campo lo habría descartado antes.
- **Cercanía a la etiqueta.** No se comprueba que las palabras elegidas estén junto a una
  etiqueta del campo. `local_vlm._context_ok` hace algo parecido para el lector por imagen.
- **Diseño frente a operación.** En 80V01 leyó la presión de una fila `PRESSURE barg 3,5`.
  No está verificado que sea la de diseño y no la de operación.
- **Lecturas descartadas sin rastro.** Conviene contar por página cuántos ids eran inválidos
  y cuántas lecturas no se parsearon, y escribirlo en la traza.

### Reconciliación y confianza

- **Origen `model_grounded`, puntuación base 0,70** (`BASE_SCORE` en `ga2model/config.py`).
  Está por debajo del umbral de revisión (0,80): un valor que solo ve el modelo va siempre
  a revisión humana. Es intencionado mientras no haya medidas.
- **La confianza no está calibrada para este lector.** El 0,70 se midió con el lector por
  imagen. Para calibrarlo aparte hace falta un origen propio en `BASE_SCORE`.
- **Los campos de texto generan conflictos por diferencias de redacción.** `Inlet` frente a
  `Inlet with half-open pipe internal` cuenta como conflicto. En 80V01 aparecieron seis así
  en el servicio de las boquillas. Hay que decidir si el servicio se compara de forma laxa
  o si el modelo no lo lee.
- **El modelo y las reglas no son del todo independientes**: comparten los parsers. Un fallo
  del parser (unidades, separador decimal) lo cometen los dos y coinciden en el error.
- **GA frente a HDM.** El modelo lee los dos documentos; cuando discrepan entre sí, decide
  `reconcile`, igual que con las reglas.

### Determinismo y caché

- **El modelo no es determinista.** Los modelos Claude actuales rechazan fijar la
  temperatura; `_ask` lo intenta y, si el servidor responde 400, repite sin ella.
- **La caché es lo que hace repetible la ejecución.** La clave es el hash de versión del
  prompt, modelo, prompt (que incluye el texto de la página) y esquema. Misma página, misma
  respuesta, sin llamar al modelo.
- **Una respuesta mala también queda en caché.** Para repetirla hay que borrar su fichero o
  subir `PROMPT_VERSION`.
- **Las respuestas que no son JSON válido no se guardan**, así que la siguiente ejecución
  vuelve a preguntar.
- **La caché vive en `outputs/`, que no va a git.** Para una demo sin red hay que ejecutar
  antes en esa máquina.
- **Un cambio en ingest que altere una palabra o su posición cambia la clave** y fuerza una
  llamada nueva. Las posiciones se redondean al punto para reducirlo.

### Coste y latencia

- **Tamaño:** entre 80 y 1.570 palabras por página en los planos de TR. Una revisión de
  BF-C-0003 (13 páginas) son unos 100.000 tokens de entrada, estimados, no contados.
- **Coste orientativo con Haiku 5.5** a precio de lista (0,10 $ / 0,50 $ por millón): unos
  0,02 $ por revisión. Databricks factura con sus propias condiciones.
- **Latencia:** las páginas se piden una tras otra. 80V01 rev1 (12 páginas) tardó 83 s en
  frío. Las peticiones son independientes: se pueden lanzar en paralelo.
- **Páginas irrelevantes.** Se envían todas las del HDM. Un filtro previo por palabras clave
  reduciría entrada y tiempo.
- **Entre revisiones**, las páginas idénticas ya salen de la caché sin coste.

### Límites conocidos

- **Planos sin capa de texto** (GA de BP-T-710, VESOR de 62T02): este lector los salta. Los
  cubre el lector por imagen, que solo se activa con `rules+local`. Hoy no hay un modo que
  use los dos a la vez.
- **Palabras recuperadas por OCR** entran como cualquier otra, con sus errores de lectura.
  El tope de 0,70 que `Candidate.score` aplica a las fuentes OCR no actúa aquí, porque la
  fuente se marca como `model`. Pendiente de corregir.
- **Geometría:** el modelo no ve líneas. Cotas, ángulos y elevaciones dibujadas siguen
  siendo cosa de las reglas.
- **Tablas partidas entre páginas** o en dos bloques: cada página se lee por separado y las
  filas se unen por marca en `reconcile`. Sin medir.
- **Campos con varios valores** (espesores por virola): el esquema admite una lectura por
  campo y página.
- **VESOR y ESTRUCTURA** no se envían.
- **HDM en Excel:** no se envía; lo leen las reglas.

### Datos y privacidad

- Los planos de TR salen hacia el modelo. Hoy es el workspace de Databricks del equipo, en
  la UE. Para un cliente, el argumento es "dentro de su propio entorno" o un modelo local.
- Nada de `outputs/cache/` va a git: contiene texto de los planos.

## Qué falta por montar, por orden de valor

1. **Medir en más equipos.** Solo BF-C-0003 tiene respuestas leídas a mano. Sin un segundo
   equipo con respuestas no se sabe si generaliza (la issue #20 trabaja en ello).
2. **Registro por página en la traza:** ids inválidos, lecturas sin parsear, tokens usados.
3. **Comprobaciones de plausibilidad** por campo antes de crear el candidato.
4. **Peticiones en paralelo** y filtro de páginas.
5. **Origen propio en `BASE_SCORE`** y calibración de su puntuación.
6. **Decidir el modo por defecto:** si `auto` debe pasar a usar este lector, y cómo se
   combina con el lector por imagen en los planos sin texto.
7. **Sacar el transporte a un módulo común.** Ahora se importan `_post` y `_answer_text`
   de `local_vlm.py`; moverlos toca código de otra persona, así que hay que acordarlo.
8. **Prueba de robustez con el generador sintético** (issue #84): cambiar el orden de las
   columnas, las etiquetas y la posición del cajetín, y contar qué pierden las reglas y qué
   pierde el modelo.

## Cómo evaluar un cambio

1. `uv run python -m eval.check` debe seguir igual: mide solo reglas y confirma que el modo
   por defecto no se ha roto.
2. `eval.run` con `--reader rules` y con `--reader rules+words` sobre los mismos equipos, y
   `eval.compare` entre las dos ejecuciones.
3. En `eval.compare`, mirar primero "Truth fields that flipped": ningún `REGRESSED` sin
   explicar. Después "Core values that changed", comprobando cada valor en el plano.
4. Los conflictos nuevos no son fallos por sí mismos: son discrepancias que antes pasaban
   sin verse. Hay que mirar cuáles señalan un error real y cuáles son ruido.
