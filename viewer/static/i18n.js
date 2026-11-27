// Spanish / English switch. The viewer is written in English; in Spanish, every text that reaches the
// page is translated on its way in (a MutationObserver over <body>), so no other file has to know
// about languages. Texts read from the documents (services, codes, quoted readings) are left as they
// are: only the viewer's own words change. Unknown texts stay in English.
const LANG_KEY = "ga2model.lang";
export let lang = localStorage.getItem(LANG_KEY) === "es" ? "es" : "en";

// Whole texts, as they reach the page (a sentence broken by a <b> arrives in pieces).
const EXACT = {
  // header and tabs
  Equipment: "Equipo",
  Revision: "Revisión",
  Reviewer: "Revisor",
  "Nozzle names": "Marcas en el 3D",
  "Colour by confidence": "Color por confianza",
  "(on the Data tab)": "(en la pestaña Datos)",
  "Download IFC": "Descargar IFC",
  Chat: "Chat",
  DRAFT: "BORRADOR",
  APPROVED: "APROBADO",
  Data: "Datos",
  Review: "Revisión",
  Findings: "Avisos",
  Delta: "Cambios",
  Record: "Registro",
  "← Home": "← Inicio",
  "Back to all the equipment":"Volver a todos los equipos",
  "What changed between the two revisions, part by part": "Qué ha cambiado entre las dos revisiones, pieza a pieza",
  "Who extracted, checked and signed what, and when": "Quién extrajo, revisó y firmó cada cosa, y cuándo",
  "Read with confidence 80% or more": "Leído con confianza del 80% o más",
  "Between 50 and 80%: it goes to Review": "Entre 50 y 80%: pasa a Revisión",
  "Under 50%: weak": "Menos del 50%: floja",
  "Nobody read it: the model assumed the value": "Nadie lo leyó: el modelo supuso el valor",
  "Approved by the engineer": "Aprobado por el ingeniero",
  "Approved by the engineer in rev1":"Aprobado por el ingeniero en rev1",
  "values still to review": "valores pendientes de revisar",
  "Values still to review": "Valores pendientes de revisar",
  value: "valor",
  values: "valores",
  "Save progress": "Guardar avance",
  "✓ Saved": "✓ Guardado",
  "✓ Progress saved on the record": "✓ Avance guardado en el registro",
  "your name": "tu nombre",
  "Draft made by the program from the GA drawing and the data sheet. Check the amber parts in": "Borrador hecho por el programa a partir del plano general y la hoja de datos. Revisa las piezas en ámbar en",
  "Draft read from the drawing and the data sheet: check the amber values, then sign off.": "Borrador leído del plano y la hoja de datos: revisa los valores en ámbar y firma.",
  ", then sign off.": " y después firma.",
  "Changed after the sign-off": "Cambiado después de la firma",
  "Checked and signed off": "Revisado y firmado",
  "Checked and signed off by": "Revisado y firmado por",
  "Nothing left to check: ready to sign in Review": "No queda nada por revisar: listo para firmar en Revisión",
  "Every value the program read, grouped by part. Click a row to see where it was read.": "Todos los valores que leyó el programa, agrupados por pieza. Pulsa una fila para ver dónde se leyó.",
  "The values the program is not sure about. Confirm, correct or fill in each one, then sign off.": "Los valores de los que el programa no está seguro. Confirma, corrige o rellena cada uno y después firma.",
  "Places where two readings disagree. Compare them and choose the right one.": "Sitios donde dos lecturas no coinciden. Compáralas y elige la correcta.",
  "What changed between the two revisions of the drawing, part by part.": "Qué ha cambiado entre las dos revisiones del plano, pieza a pieza.",
  "Who read, checked and signed what, and when.": "Quién leyó, revisó y firmó cada cosa, y cuándo.",
  // objects
  General: "General",
  Shell: "Envolvente",
  Heads: "Fondos",
  "Top head": "Fondo superior",
  "Bottom head": "Fondo inferior",
  Support: "Soporte",
  Package: "Paquete",
  "Design data": "Datos de diseño",
  Design: "Diseño",
  Weights: "Pesos",
  // value names
  Tag: "Tag",
  "Equipment type": "Tipo de equipo",
  Type: "Tipo",
  State: "Estado",
  Service: "Servicio",
  Size: "Tamaño",
  Rating: "Clase",
  Facing: "Cara",
  Position: "Posición",
  "Located on": "Situada en",
  Elevation: "Elevación",
  Angle: "Ángulo",
  Standout: "Proyección",
  Offset: "Desplazamiento",
  "Flange type": "Tipo de brida",
  Schedule: "Schedule",
  Cover: "Tapa",
  "Wall thickness": "Espesor de pared",
  "Inside diameter": "Diámetro interior",
  "Length between tangents": "Longitud entre tangentes",
  "Length kind": "Tipo de longitud",
  "Head depth": "Profundidad del fondo",
  "Head type": "Tipo de fondo",
  "Support type": "Tipo de soporte",
  Height: "Altura",
  Spacing: "Separación",
  Length: "Longitud",
  Width: "Anchura",
  "Base height": "Altura de la base",
  Code: "Código",
  Material: "Material",
  Pressure: "Presión",
  Temperature: "Temperatura",
  "Corrosion allowance": "Sobreespesor de corrosión",
  Empty: "Vacío",
  Operating: "Operación",
  Test: "Prueba",
  size: "tamaño",
  angle: "ángulo",
  standout: "proyección",
  elevation: "elevación",
  position: "posición",
  offset: "desplazamiento",
  rating: "clase",
  facing: "cara",
  schedule: "schedule",
  service: "servicio",
  state: "estado",
  type: "tipo",
  cover: "tapa",
  code: "código",
  material: "material",
  pressure: "presión",
  temperature: "temperatura",
  empty: "vacío",
  operating: "operación",
  test: "prueba",
  height: "altura",
  spacing: "separación",
  "flange type": "tipo de brida",
  "wall thickness": "espesor de pared",
  "head type": "tipo de fondo",
  "head depth": "profundidad del fondo",
  "support type": "tipo de soporte",
  "inside diameter": "diámetro interior",
  "length between tangents": "longitud entre tangentes",
  "equipment type": "tipo de equipo",
  "base height": "altura de la base",
  // values that are words
  shell: "envolvente",
  "top head": "fondo superior",
  "bottom head": "fondo inferior",
  nozzle: "boquilla",
  active: "activa",
  deleted: "eliminada",
  hold: "en espera",
  skirt: "faldón",
  saddles: "cunas",
  legs: "patas",
  column: "columna",
  "vertical vessel": "recipiente vertical",
  "horizontal vessel": "recipiente horizontal",
  tank: "tanque",
  pump: "bomba",
  compressor: "compresor",
  "tangent to tangent": "entre tangentes",
  "blind flange": "brida ciega",
  "surface sensor": "sensor de superficie",
  // Data
  Value: "Valor",
  "What was read": "Lo que se leyó",
  Confidence: "Confianza",
  calculated: "calculado",
  assumed: "supuesto",
  "corrected by engineer": "corregido por el ingeniero",
  "✓ approved": "✓ aprobado",
  "Assumed: nobody read it": "Supuesto: nadie lo leyó",
  "Typed by the engineer": "Escrito por el ingeniero",
  "read from the text": "leído del texto",
  "read by OCR": "leído por OCR",
  "read from the drawing lines": "leído de las líneas del plano",
  "read from the sheet": "leído de la hoja",
  "read by the vision model": "leído por el modelo de visión",
  "calculated from other values": "calculado a partir de otros valores",
  "GA drawing": "Plano general",
  "data sheet": "hoja de datos",
  "Data sheet": "Hoja de datos",
  "Vendor drawing": "Plano del proveedor",
  Structure: "Estructura",
  "GA drawing:": "Plano general:",
  "Data sheet:": "Hoja de datos:",
  "Vendor drawing:": "Plano del proveedor:",
  "GA drawing + Data sheet:": "Plano general + Hoja de datos:",
  "GA drawing + Vendor drawing:": "Plano general + Plano del proveedor:",
  "no region": "sin zona en el plano",
  // Review
  "still have values to check": "tienen todavía valores por revisar",
  "Keyboard:": "Teclado:",
  "previous / next object ·": "objeto anterior / siguiente ·",
  "confirm ·": "confirmar ·",
  correct: "corregir",
  "to check": "por revisar",
  "nothing to check": "nada que revisar",
  "✓ checked": "✓ revisado",
  "⚑ marked as wrong": "⚑ marcado como erróneo",
  "no 3D part": "sin pieza 3D",
  "deleted: not drawn": "eliminada: no se dibuja",
  "sensor: not drawn": "sensor: no se dibuja",
  "not placed in 3D": "sin colocar en el 3D",
  Confirm: "Confirmar",
  "Save correction": "Guardar corrección",
  "Fill in": "Rellenar",
  "missing, fill it in": "falta, rellénalo",
  "assumed, not read": "supuesto, no leído",
  "needed for the 3D model": "necesario para el modelo 3D",
  "Not read from the drawing.": "No se leyó del plano.",
  "Not read from the drawing: the model assumes": "No se leyó del plano: el modelo supone",
  "Derived from other values: approve it if they are right.": "Calculado a partir de otros valores: apruébalo si esos son correctos.",
  "Why this value?": "¿Por qué este valor?",
  "Looking…": "Buscando…",
  "Wrong, or not sure? Mark it or leave a note": "¿Está mal o tienes dudas? Márcalo o deja una nota",
  "Change the note or remove the mark": "Cambiar la nota o quitar la marca",
  "Mark as wrong": "Marcar como erróneo",
  "Remove the mark": "Quitar la marca",
  "Save note": "Guardar nota",
  Undo: "Deshacer",
  "Saving…": "Guardando…",
  "Queued: waiting for the previous decision…": "En cola: esperando a la decisión anterior…",
  "Saving: rewriting the JSON, the IFC and the delta…": "Guardando: se reescriben el JSON, el IFC y los cambios…",
  "Nothing left to check.": "No queda nada por revisar.",
  "Signing off marks this revision as APPROVED.": "Al firmar, esta revisión queda como APROBADA.",
  "Sign off…": "Firmar…",
  "Signing…": "Firmando…",
  "✓ Checked and signed off": "✓ Revisado y firmado",
  "Every value of this revision is approved or corrected by the engineer. A correction from now on reopens it.": "Todos los valores de esta revisión están aprobados o corregidos por el ingeniero. Una corrección a partir de ahora la reabre.",
  "⚠ Another reading says": "⚠ Otra lectura dice",
  // record window
  "Approved by you, one by one": "Aprobados por ti, uno a uno",
  "Corrected or filled in by the engineer": "Corregidos o rellenados por el ingeniero",
  "Read with high confidence: approved by this sign-off, not checked one by one": "Leídos con confianza alta: se aprueban con esta firma, sin revisarlos uno a uno",
  "Notes left on values or parts": "Notas dejadas en valores o piezas",
  "Approved so far": "Aprobados hasta ahora",
  "Corrected so far": "Corregidos hasta ahora",
  "Flagged as wrong so far": "Marcados como erróneos hasta ahora",
  "Approved since the last save": "Aprobados desde el último guardado",
  "Corrected since the last save": "Corregidos desde el último guardado",
  "Flagged as wrong since the last save": "Marcados como erróneos desde el último guardado",
  "Still to check": "Quedan por revisar",
  Name: "Nombre",
  "Comment (optional)": "Comentario (opcional)",
  "I have checked this model against the drawing and the data sheet.": "He revisado este modelo contra el plano y la hoja de datos.",
  Cancel: "Cancelar",
  "Sign off": "Firmar",
  // part panel, drawing
  "Show on drawing": "Ver en el plano",
  "Where each value was read:": "Dónde se leyó cada valor:",
  "All boxes": "Todos los recuadros",
  "Press a red button above to jump to where that value was read · click a box for its card · wheel to zoom · drag to move · pick another part in the 3D to see its drawing":
    "Pulsa un botón rojo de arriba para ir a donde se leyó ese valor · pulsa un recuadro para ver su tarjeta · rueda para ampliar · arrastra para mover · elige otra pieza en el 3D para ver su plano",
  "Each picture is zoomed to where the value was read · wheel to zoom · drag to move": "Cada imagen está ampliada donde se leyó el valor · rueda para ampliar · arrastra para mover",
  // Findings
  "GA drawing and data sheet disagree": "El plano general y la hoja de datos no coinciden",
  "The same value says one thing in one document and another in the other. Press See both to compare them, and Use this on the one that is right.":
    "El mismo valor dice una cosa en un documento y otra en el otro. Pulsa Ver ambos para compararlos y Usar este en el que sea correcto.",
  "Two readings in the same document": "Dos lecturas en el mismo documento",
  "Two different numbers were read for the same value: usually one of them belongs to something else.": "Se leyeron dos números distintos para el mismo valor: normalmente uno de ellos pertenece a otra cosa.",
  "How the 3D was drawn": "Cómo se dibujó el 3D",
  "What was missing and how the 3D model filled it in.": "Qué faltaba y cómo lo completó el modelo 3D.",
  "Settled by you": "Resueltos por ti",
  "You chose which value to use. Press Use this on the other one to change your mind.": "Tú elegiste qué valor usar. Pulsa Usar este en el otro para cambiar de opinión.",
  "See both": "Ver ambos",
  "Use this": "Usar este",
  "used in 3D": "usado en el 3D",
  "✓ your choice": "✓ tu elección",
  "Saving your choice…": "Guardando tu elección…",
  "Data sheet is older: it may have changed since": "La hoja de datos es anterior: puede haber cambiado desde entonces",
  "the Data sheet is older: it may have changed since": "la hoja de datos es anterior: puede haber cambiado desde entonces",
  "the two documents say different things": "los dos documentos dicen cosas distintas",
  "two different readings: one of them is probably something else": "dos lecturas distintas: probablemente una es de otra cosa",
  "No conflicts or failed checks.": "No hay conflictos ni comprobaciones fallidas.",
  // Delta
  "No other revision processed yet.": "Todavía no hay otra revisión procesada.",
  "Affects:": "Afecta a:",
  "first stated": "indicado por primera vez",
  "↻ check again": "↻ revisar otra vez",
  piping: "tuberías",
  mechanical: "mecánica",
  civil: "civil",
  structural: "estructuras",
  "← All changes": "← Todos los cambios",
  modified: "modificado",
  added: "añadido",
  removed: "eliminado",
  changed: "cambiado",
  Change: "Cambio",
  "Click a row to see where each revision read it · ◀ ▶ or the arrow keys move between changed objects · Esc or a click on the empty background goes back to all the changes":
    "Pulsa una fila para ver dónde lo leyó cada revisión · ◀ ▶ o las flechas pasan de un objeto cambiado a otro · Esc o un clic en el fondo vacío vuelve a todos los cambios",
  "not in this revision": "no está en esta revisión",
  "unchanged (faded)": "sin cambios (atenuado)",
  // legends
  "to check: values still to review": "por revisar: valores pendientes",
  approved: "aprobado",
  "The review, step by step": "La revisión, paso a paso",
  "Sign off the revision, once nothing is left to check": "Firma la revisión cuando no quede nada por revisar",
  "This revision is signed off": "Esta revisión está firmada",
  "Nothing left to check: sign off the revision": "No queda nada por revisar: firma la revisión",
  "Search: a nozzle mark, a value name, a number": "Buscar: una marca de boquilla, un valor, un número",
  All: "Todo",
  Doubtful: "Dudosos",
  "Nozzles only": "Solo boquillas",
  Nozzles: "Boquillas",
  "previous / next section ·": "anterior / siguiente sección ·",
  "confirm ·": "confirmar ·",
  correct: "corregir",
  "To fill in": "Por rellenar",
  "To confirm": "Por confirmar",
  "Nothing matches the search.": "Nada coincide con la búsqueda.",
  "Fill in saves what you type as a value given by the engineer. It can be undone from the value's card in Data.": "Rellenar guarda lo que escribas como un valor dado por el ingeniero. Se puede deshacer desde la tarjeta del valor en Datos.",
  "Confirm keeps this value and records it as approved by you. Type another value to save it as your correction. Either can be undone from the value's card in Data.":
    "Confirmar mantiene este valor y lo registra como aprobado por ti. Escribe otro valor para guardarlo como tu corrección. Las dos cosas se pueden deshacer desde la tarjeta del valor en Datos.",
  "Parts of the 3D model": "Piezas del modelo 3D",
  "Click a part to see its values": "Pulsa una pieza para ver sus valores",
  heads: "fondos",
  support: "soporte",
  nozzles: "boquillas",
  machine: "máquina",
  driver: "accionamiento",
  gearbox: "reductor",
  coupling: "acoplamiento",
  Fit: "Encajar",
  Front: "Alzado",
  Plan: "Planta",
  Side: "Perfil",
  "The whole equipment, from the usual corner": "El equipo entero, desde la esquina habitual",
  "Front view, as the elevation of the drawing": "Vista de alzado, como en el plano",
  "Plan view, from above": "Vista en planta, desde arriba",
  "Side view": "Vista de perfil",
  "Scale at the centre of the view": "Escala en el centro de la vista",
  "marked as wrong by the engineer": "marcado como erróneo por el ingeniero",
  "still to review, inside another part": "por revisar, dentro de otra pieza",
  selected: "seleccionada",
  "Confidence of the values behind each part": "Confianza de los valores de cada pieza",
  // Record
  "Review record": "Registro de revisión",
  "every extraction, decision and sign-off of this equipment, newest first": "cada lectura, decisión y firma de este equipo, lo más reciente primero",
  "Download CSV": "Descargar CSV",
  Date: "Fecha",
  By: "Quién",
  Action: "Acción",
  Item: "Elemento",
  System: "Sistema",
  Extracted: "Leído",
  Compared: "Comparado",
  Approved: "Aprobado",
  "Approved at sign-off": "Aprobado en la firma",
  Corrected: "Corregido",
  "Flagged as wrong": "Marcado como erróneo",
  "Flag removed": "Marca retirada",
  "Note added": "Nota añadida",
  Undone: "Deshecho",
  "Progress saved": "Avance guardado",
  "Signed off": "Firmado",
  "List them": "Ver la lista",
  "the correction was taken back": "se deshizo la corrección",
  "the approval was taken back": "se deshizo la aprobación",
  "the flag was taken back": "se deshizo la marca",
  "Version files: saved versions, files to download and line-by-line comparison": "Ficheros de versión: versiones guardadas, ficheros para descargar y comparación línea a línea",
  "Nothing yet: run the pipeline first.": "Todavía no hay nada: lanza primero el pipeline.",
  "There is nothing to show yet. Read the documents first, then reload this page:": "Todavía no hay nada que enseñar. Lee primero los documentos y recarga esta página:",
  // Why this value?
  "The program found": "El programa encontró",
  "one reading": "una lectura",
  "for this value:": "para este valor:",
  "for this value and had to choose:": "para este valor y tuvo que elegir:",
  used: "usada",
  "not used: the other document has priority": "no usada: el otro documento tiene prioridad",
  "not used: fewer readings agree on it": "no usada: coinciden menos lecturas en ella",
  "Checks it ran afterwards:": "Comprobaciones que hizo después:",
  "Nobody read it.": "Nadie lo leyó.",
  "only one document gives this value": "solo un documento da este valor",
  "The program kept no record of how it read this value.": "El programa no guardó cómo leyó este valor.",
  // chat
  "Fix the model by chat": "Corregir el modelo por chat",
  "Say what is wrong in the model or the data, in your own words. You get a preview first: nothing is saved until you press Confirm.":
    "Di con tus palabras qué está mal en el modelo o en los datos. Primero verás una vista previa: no se guarda nada hasta que pulses Confirmar.",
  "✓ Confirm": "✓ Confirmar",
  "✗ Discard": "✗ Descartar",
  Send: "Enviar",
  "Thinking…": "Pensando…",
  // attributes
  "Values still to check": "Valores por revisar",
  "Places where two readings disagree, and notes on how the 3D was drawn": "Sitios donde dos lecturas no coinciden, y notas sobre cómo se dibujó el 3D",
  "Review record: who extracted, checked and signed what, and when": "Registro de revisión: quién leyó, revisó y firmó cada cosa, y cuándo",
  "Your name is saved with every value you approve, correct or mark": "Tu nombre se guarda con cada valor que apruebas, corriges o marcas",
  "Show each nozzle's mark and the 0° direction on the 3D": "Muestra la marca de cada boquilla y la dirección de 0° sobre el 3D",
  "Every decision is saved as you take it. This adds a line to the record saying where you stopped, with a comment.":
    "Cada decisión se guarda en el momento. Esto añade al registro una línea que dice dónde lo dejaste, con un comentario.",
  "Values you have approved, corrected or filled in, against the values still waiting in Review": "Valores que has aprobado, corregido o rellenado, frente a los que siguen esperando en Revisión",
  "Draft made by the program: an engineer still has to check it in Review": "Borrador hecho por el programa: un ingeniero todavía tiene que revisarlo en Revisión",
  "Every value was approved or corrected by the engineer": "Todos los valores están aprobados o corregidos por el ingeniero",
  "Right as it is? Press Confirm. Wrong? Type the right value, then press the button": "¿Está bien así? Pulsa Confirmar. ¿Está mal? Escribe el valor correcto y pulsa el botón",
  "Take this decision back: the value returns to how it was before": "Deshace esta decisión: el valor vuelve a como estaba antes",
  "Download the record as a CSV file": "Descarga el registro como fichero CSV",
  "Click to see it in the 3D": "Pulsa para verlo en el 3D",
  "Click to enlarge": "Pulsa para ampliar",
  Close: "Cerrar",
  "Zoom in": "Ampliar",
  "Zoom out": "Reducir",
  "Show every box of this page": "Muestra todos los recuadros de esta página",
  "Typed in Review by the engineer": "Escrito en Revisión por el ingeniero",
  "Read from the document": "Leído del documento",
  "e.g. check with the vendor": "p. ej. consultar con el proveedor",
  "e.g. support still to check with the vendor": "p. ej. falta consultar el soporte con el proveedor",
  "e.g. nozzle N1 is at 203°, not 0°": "p. ej. la boquilla N1 está a 203°, no a 0°",
  "Show or hide the chat: tell the assistant what is wrong and it shows a preview before saving": "Muestra u oculta el chat: dile al asistente qué está mal y te enseña una vista previa antes de guardar",
  "Save the previewed changes": "Guarda los cambios de la vista previa",
  "Drop the preview: nothing is saved": "Descarta la vista previa: no se guarda nada",
  "Speak (Spanish)": "Hablar",
  "The Review tab colours parts by what is left to review; open Data to colour by confidence": "La pestaña Revisión colorea las piezas por lo que queda por revisar; abre Datos para colorear por confianza",
  "The Delta tab colours parts by change; open another tab to colour by confidence": "La pestaña Cambios colorea las piezas por cambio; abre otra pestaña para colorear por confianza",
  "The Data sheet is older than the GA drawing": "La hoja de datos es anterior al plano general",
  Language: "Idioma",
  Theme: "Tema",
  "Switch to light": "Cambiar a claro",
  "Switch to dark": "Cambiar a oscuro",
  "Nothing yet: what you confirm or correct will show up here.": "Todavía no hay nada: lo que confirmes o corrijas aparecerá aquí.",
  // header: short labels, the export menu, the chat in the 3D and the glyphs of a row
  Marks: "Marcas",
  Confidence: "Confianza",
  Export: "Exportar",
  "Export this revision": "Exportar esta revisión",
  "IFC model": "Modelo IFC",
  "Data and sources": "Datos y fuentes",
  "Review record": "Registro de revisión",
  "Chat: say what is wrong with the model and see a preview before anything is saved":
    "Chat: di qué está mal en el modelo y verás una vista previa antes de guardar nada",
  assumed: "supuesto",
  typed: "escrito",
  "to check": "por revisar",
  marked: "marcada",
  done: "hecha",
  inside: "dentro",
  selected: "seleccionada",
  "without part": "sin pieza",
  "without a 3D part": "sin pieza 3D",
  "Nothing to check: read with confidence 80% or more, or already reviewed": "Nada que revisar: leído con confianza del 80% o más, o ya revisado",
  "Marked as wrong by the engineer": "Marcado como erróneo por el ingeniero",
  "A value still to review inside a part that is otherwise done": "Un valor por revisar dentro de una pieza que ya está hecha",
  "These have data but no 3D part: see the list of objects": "Tienen datos pero no pieza 3D: ver la lista de objetos",
  "The earlier revision never read these": "La revisión anterior no leyó estos valores",
  "From rev1 to rev2": "De rev1 a rev2",
  "Show or hide the chat: tell the assistant what is wrong and it shows a preview before saving":
    "Muestra u oculta el chat: dile al asistente qué está mal y te enseña una vista previa antes de guardar",
};

// Why the model assumed a value (written by the pipeline), and where a reading was found.
const REASONS = {
  "not found": "no encontrado",
  "head nozzle position not found": "no se encontró la posición de la boquilla del fondo",
  "no elevation read: half the shell": "no se leyó la elevación: mitad de la envolvente",
  "no elevation": "sin elevación",
  "typical pump": "bomba típica",
};
for (const [reason, said] of Object.entries(REASONS)) {
  EXACT[`(${reason}).`] = `(${said}).`;
  EXACT[`(${reason})`] = `(${said})`;
}
Object.assign(EXACT, {
  "in a table:": "en una tabla:",
  "on a label of the drawing:": "en una etiqueta del plano:",
  "calculated from other values:": "calculado a partir de otros valores:",
  "in the plan view:": "en la vista en planta:",
  "beside its keyword:": "junto a su palabra clave:",
  "on a dimension line:": "en una línea de cota:",
  "in the file name:": "en el nombre del fichero:",
  "in the tag:": "en el tag:",
});
const reason = (why) => why.replace(/\(([^()]+)\)/, (all, inside) => (REASONS[inside] ? `(${REASONS[inside]})` : all));

// Why a value waits in Review.
const WHY = {
  "it was marked as wrong": "se marcó como erróneo",
  "it changed since it was reviewed in an earlier revision": "cambió desde que se revisó en una revisión anterior",
  "nobody read it, and the 3D cannot be built without it": "nadie lo leyó, y sin él no se puede construir el 3D",
  "nobody read it": "nadie lo leyó",
  "nobody read it: the 3D uses an assumed value": "nadie lo leyó: el 3D usa un valor supuesto",
  "two readings disagree": "dos lecturas no coinciden",
  "the 3D had to adapt it": "el 3D tuvo que adaptarlo",
};

const s = (n) => (Number(n) === 1 ? "" : "s");
const es = (n) => (Number(n) === 1 ? "" : "es");
// Texts with numbers or names inside: [pattern, how to say it]. `t` translates a captured piece.
const PATTERNS = [
  [/^Nozzle (\S+)$/, (m) => `Boquilla ${m}`],
  [/^nozzle (\S+)$/, (m) => `boquilla ${m}`],
  [/^(Shell|Support) course (\d+)$/, (a, n) => `${t(a)} · virola ${n}`],
  [/^Course (\d+)$/, (n) => `Virola ${n}`],
  [/^(\d+) values?$/, (n) => `${n} valor${es(n)}`],
  [/^(\d+) nozzles$/, (n) => `${n} boquillas`],
  [/^(\d+)% high$/, (n) => `${n}% alta`],
  [/^(\d+)% medium$/, (n) => `${n}% media`],
  [/^(\d+)% low$/, (n) => `${n}% baja`],
  [/^(\d+)% → 100%, under (\d+)% goes to Review$/, (a, b) => `${a}% → 100%, por debajo de ${b}% va a Revisión`],
  [/^very low: under (\d+)%$/, (n) => `muy baja: menos de ${n}%`],
  [/^(\d+) of (\d+) checked \((\d+)%\)$/, (a, b, p) => `${a} de ${b} revisados (${p}%)`],
  [/^(\d+) left$/, (n) => `quedan ${n}`],
  [/^Signed: all (\d+) values approved$/, (n) => `Firmado: los ${n} valores aprobados`],
  [/^(\d+) of (\d+) objects$/, (a, b) => `${a} de ${b} objetos`],
  [/^(\d+) of (\d+) sections$/, (a, b) => `${a} de ${b} secciones`],
  [/^previous \/ next object$/, "anterior / siguiente sección"],
  [/^still have values to check \((\d+) values?\)\.$/, (n) => `tienen todavía valores por revisar (${n} valor${es(n)}).`],
  [/^(\d+) to check$/, (n) => `${n} por revisar`],
  [/^(\d+) to fill in$/, (n) => `${n} por rellenar`],
  [/^(\d+) to fill in below$/, (n) => `${n} por rellenar abajo`],
  [/^Validate (\d+) read values?$/, (n) => `Validar ${n} valor${es(n)} leído${s(n)}`],
  [/^page (\d+)$/, (n) => `página ${n}`],
  [/^(.+) page (\d+)$/, (doc, n) => (EXACT[doc] ? `${EXACT[doc]} página ${n}` : undefined)],
  [/^(.+) page (\d+) (\d+) box(?:es)?$/, (doc, n, b) => (EXACT[doc] ? `${EXACT[doc]} página ${n} ${b} recuadro${s(b)}` : undefined)],
  [/^(\d+) box(?:es)?$/, (b) => `${b} recuadro${s(b)}`],
  [/^(\d+) places$/, (n) => `${n} sitios`],
  [/^Loading (.+)…$/, (what) => `Cargando ${what}…`],
  [/^Review: (\d+) of (\d+) parts with nothing left to check$/, (a, b) => `Revisión: ${a} de ${b} piezas sin nada por revisar`],
  [/^nothing to check: read with confidence ≥ (\d+)% or already reviewed$/, (n) => `nada que revisar: leído con confianza ≥ ${n}% o ya revisado`],
  [/^(\d+) without part$/, (n) => `${n} sin pieza`],
  [/^Review: (\d+) \/ (\d+) parts done$/, (a, b) => `Revisión: ${a} / ${b} hechas`],
  [/^First stated in (\S+)$/, (rev) => `Enunciado por primera vez en ${rev}`],
  [/^(\d+) values? the earlier revision never read$/, (n) => `${n} valor${es(n)} que la revisión anterior no leyó`],
  [/^(\d+) object\(s\) with no 3D part: see the list$/, (n) => `${n} objeto${s(n)} sin pieza 3D: ver la lista`],
  [/^(\d+) change\(s\) with no 3D part: (.*)$/, (n, rest) => `${n} cambio${s(n)} sin pieza 3D: ${rest}`],
  [/^(\d+) (added|modified|removed)$/, (n, k) => `${n} ${{ added: "añadidos", modified: "modificados", removed: "eliminados" }[k]}`],
  [/^see-through: as in (.+)$/, (rev) => `transparente: como en ${rev}`],
  [/^(\d+) of (\d+)$/, (a, b) => `${a} de ${b}`],
  [/^(\d+) value\(s\) still to check before signing off$/, (n) => `Quedan ${n} valores por revisar antes de firmar`],
  [/^In the queue because (.+)\.$/, (why) => `Está en la cola porque ${WHY[why] ?? why.replace(/^the reading is not sure enough \((\d+)%, under (\d+)%\)$/, "la lectura no es lo bastante segura ($1%, por debajo de $2%)")}.`],
  [/^: (\d+) changes? in (\d+) objects?\.$/, (a, b) => `: ${a} cambio${s(a)} en ${b} objeto${s(b)}.`],
  [/^(\d+) changes?$/, (n) => `${n} cambio${s(n)}`],
  [/^(\d+) first stated$/, (n) => `${n} indicado${s(n)} por primera vez`],
  [/^Compare (\S+) and (\S+)$/, (a, b) => `Comparar ${a} y ${b}`],
  [/^(New|Removed) in (\S+)$/, (k, rev) => `${k === "New" ? "Nuevo" : "Eliminado"} en ${rev}`],
  [/^Where each revision read it · (.+)$/, (what) => `Dónde lo leyó cada revisión · ${t(what)}`],
  [/^(\d+) values? first stated in (\S+): not read in (\S+), either left open there or missed by the reading; check before treating them as design changes$/,
    (n, b, a) => `${n} valor${es(n)} indicado${s(n)} por primera vez en ${b}: no se leyeron en ${a}, o estaban sin definir o se le escaparon a la lectura; compruébalos antes de tratarlos como cambios de diseño`],
  [/^(\d+) value\(s\) first stated in (\S+): not read in (\S+), either left open there or missed by the reading; check before treating them as design changes$/,
    (n, b, a) => `${n} valor${es(n)} indicado${s(n)} por primera vez en ${b}: no se leyeron en ${a}, o estaban sin definir o se le escaparon a la lectura; compruébalos antes de tratarlos como cambios de diseño`],
  [/^(\d+) more values? (?:was|were) read with high confidence and never needed a check\. Signing off approves (?:it|them) too and marks this revision as APPROVED\.$/,
    (n) => `${n} valor${es(n)} más se leyó${Number(n) === 1 ? "" : "eron"} con confianza alta y nunca necesit${Number(n) === 1 ? "ó" : "aron"} revisión. Al firmar se aprueba${Number(n) === 1 ? "" : "n"} también y esta revisión queda como APROBADA.`],
  [/^Signed off by (.+) on (.+), and changed since: it has to be signed again\.$/, (who, when) => `Firmado por ${who} el ${when}, y cambiado después: hay que firmarlo otra vez.`],
  [/^of (.+) \((.+)\): it is a draft again until it is signed\.$/, (who, when) => `de ${who} (${when}): vuelve a ser borrador hasta que se firme.`],
  [/^: every value is approved or corrected by the engineer\.$/, () => ": todos los valores están aprobados o corregidos por el ingeniero."],
  [/^Marked as wrong: (.+)\. Solve it or remove the mark before signing\.$/, (what) => `Marcado como erróneo: ${what}. Resuélvelo o quita la marca antes de firmar.`],
  [/^Not saved: (.+)$/, (why) => `No se guardó: ${why}`],
  [/^Not signed: (.+)$/, (why) => `No se firmó: ${why}`],
  [/^(Sign off|Save progress on) (.+)$/, (k, what) => `${k === "Sign off" ? "Firmar" : "Guardar avance de"} ${what}`],
  [/^✓ Approved( at sign-off)?( by .+?)?( · .+)?$/, (at, by, when) => `✓ Aprobado${at ? " en la firma" : ""}${by ? by.replace(" by ", " por ") : ""}${when ?? ""}`],
  [/^✎ Corrected( by .+?)?( · .+)?$/, (by, when) => `✎ Corregido${by ? by.replace(" by ", " por ") : ""}${when ?? ""}`],
  [/^⚑ Marked as wrong( by [^:]+)?(: .+)?$/, (by, note) => `⚑ Marcado como erróneo${by ? by.replace(" by ", " por ") : ""}${note ?? ""}`],
  [/^✎ Note( by [^:]+)?(: .+)?$/, (by, note) => `✎ Nota${by ? by.replace(" by ", " por ") : ""}${note ?? ""}`],
  [/^✓ approved in (\S+)$/, (rev) => `✓ aprobado en ${rev}`],
  [/^↻ Changed since reviewed in (\S+): it was (.+): check it again\.$/, (rev, was) => `↻ Cambió desde que se revisó en ${rev}: era ${was}. Revísalo otra vez.`],
  [/^\((.+)\): compare them in Findings\.$/, (where) => `(${t(where)}): compáralas en Avisos.`],
  [/^Another reading says (.+): see Findings$/, (v) => `Otra lectura dice ${v}: ver Avisos`],
  [/^⚠ also (.+)$/, (v) => `⚠ también ${v}`],
  [/^Use (.+) in the 3D and the JSON$/, (v) => `Usar ${v} en el 3D y en el JSON`],
  [/^You typed another value in Review: (.+)$/, (v) => `Escribiste otro valor en Revisión: ${v}`],
  [/^How sure the reading is: (\S+) out of 1\. Below (\S+) it goes to Review\.$/, (c, th) => `Seguridad de la lectura: ${c} sobre 1. Por debajo de ${th} va a Revisión.`],
  [/^Nobody read it: the model assumed it(.*)$/, (why) => `Nadie lo leyó: el modelo lo supuso${reason(why)}`],
  [/^Calculated from other values(.*)$/, (why) => `Calculado a partir de otros valores${why}`],
  [/^assumed (.+)$/, (v) => `supuesto ${v}`],
  [/^Not read in (\S+): check before treating it as a design change$/, (rev) => `No se leyó en ${rev}: compruébalo antes de tratarlo como cambio de diseño`],
  [/^(\d+) different readings$/, (n) => `${n} lecturas distintas`],
  [/^(\d+) documents give the same value$/, (n) => `${n} documentos dan el mismo valor`],
  [/^another reading says (.+) \((.+)\)$/, (v, where) => `otra lectura dice ${v} (${t(where)})`],
  [/^passed: (.+)$/, (what) => `correcto: ${what}`],
  [/^Confidence (\d+)%: how strong the reading it used is\.$/, (n) => `Confianza ${n}%: lo sólida que es la lectura que usó.`],
  [/^The program did not find this value in the documents\.(?: The model uses (.+) so that the 3D can be drawn\.)?$/,
    (v) => `El programa no encontró este valor en los documentos.${v ? ` El modelo usa ${reason(v)} para poder dibujar el 3D.` : ""}`],

  [/^From (\S+) to (\S+)$/, (a, b) => `De ${a} a ${b}`],
  [/^corrected by the critic loop: (.+)$/s, (what) => `corregido por el revisor automático: ${what}`],
  [/^Equipment “(.+)” was not found: showing (.+)\.$/, (a, b) => `No se encontró el equipo «${a}»: se muestra ${b}.`],
  [/^(.+) has no (\S+): showing (\S+)\.$/, (a, b, c) => `${a} no tiene ${b}: se muestra ${c}.`],
  [/^(\d+) approved, (\d+) corrected, (\d+) flagged$/, (a, c, f) => `${a} aprobados, ${c} corregidos, ${f} marcados`],
  [/^(\d+) left to check$/, (n) => `quedan ${n} por revisar`],
  [/^(\d+) values approved(?: \((\d+) read with high confidence, not checked one by one\))?, (\d+) corrected$/,
    (a, r, c) => `${a} valores aprobados${r ? ` (${r} leídos con confianza alta, sin revisar uno a uno)` : ""}, ${c} corregidos`],
  [/^(\d+) values? of (.+)$/, (n, what) => `${n} valor${es(n)} de ${t(what)}`],
  [/^(\d+) values? in (\d+) objects?$/, (n, o) => `${n} valor${es(n)} en ${o} objeto${s(o)}`],
  [/^(.+): calculated from this$/, (what) => `${t(what)}: calculado a partir de esto`],
  [/^(.+) = (.+)$/, (name, v) => (EXACT[name] ? `${EXACT[name]} = ${t(v)}` : undefined)],
  [/^None of the values of (.+) was read at a place on a drawing \(they come from a table, an Excel cell or a default\)\.$/,
    (what) => `Ninguno de los valores de ${what} se leyó en un sitio de un plano (vienen de una tabla, una celda de Excel o un valor por defecto).`],
  [/^(Column|Vertical vessel|Horizontal vessel|Tank|Pump|Compressor)$/, (k) => ({ Column: "Columna", "Vertical vessel": "Recipiente vertical", "Horizontal vessel": "Recipiente horizontal", Tank: "Tanque", Pump: "Bomba", Compressor: "Compresor" })[k]],
];

// One piece of text, without the quoted reading that may follow it (that stays as it was read).
function piece(core) {
  if (EXACT[core] !== undefined) return EXACT[core];
  for (const [pattern, say] of PATTERNS) {
    const match = core.match(pattern);
    if (!match) continue;
    const out = say(...match.slice(1));
    if (out !== undefined) return out;
  }
  return undefined;
}
// A whole text: as it is, or in the pieces its " · " or ", " separators make ("Nozzle B1 · Size").
function t(core) {
  const whole = piece(core);
  if (whole !== undefined) return whole;
  const quoted = core.match(/^(.*?)(\s*“.*)$/s);
  if (quoted && quoted[1]) return t(quoted[1]) + quoted[2];
  for (const separator of [" · ", ", "]) {
    if (!core.includes(separator)) continue;
    const parts = core.split(separator);
    const said = parts.map((p) => piece(p.trim()));
    if (said.some((p) => p !== undefined)) return parts.map((p, i) => said[i] ?? p).join(separator);
  }
  return core;
}
const translate = (text) => {
  const core = text.trim();
  return core ? text.replace(core, t(core)) : text;
};

// What is not the viewer's own words: readings, code, typed text, the chat's answers.
const SKIP = "script, style, pre, code, textarea, .dline, .msg, .part-label.nozzle, #rev";
const ATTRIBUTES = ["title", "placeholder"];
// What each translated text said in English, so the switch can go back without loading the page
// again: kept per text node and per attribute, with the Spanish put in its place.
const spoken = new WeakMap();
const spokenAttributes = new WeakMap();
function translateNode(node) {
  if (lang !== "es") return;
  if (node.nodeType === Node.TEXT_NODE) {
    if (node.parentElement?.closest(SKIP)) return;
    const said = translate(node.nodeValue);
    if (said !== node.nodeValue) {
      spoken.set(node, { en: node.nodeValue, es: said });
      node.nodeValue = said;
    }
    return;
  }
  if (node.nodeType !== Node.ELEMENT_NODE || node.closest(SKIP)) return;
  for (const el of [node, ...node.querySelectorAll("[title], [placeholder]")])
    for (const name of ATTRIBUTES) {
      const value = el.getAttribute?.(name);
      if (!value || translate(value) === value) continue;
      spokenAttributes.set(el, { ...spokenAttributes.get(el), [name]: { en: value, es: translate(value) } });
      el.setAttribute(name, translate(value));
    }
  const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
  const texts = [];
  while (walker.nextNode()) texts.push(walker.currentNode);
  texts.forEach(translateNode);
}

// The switch itself, in the header; changing it reloads the page in the other language.
// Language as a slider: the thumb slides from EN to ES, so the pair reads as one control.
function addSwitch() {
  const seg = document.createElement("div");
  seg.id = "lang";
  seg.className = "seg";
  seg.setAttribute("role", "group");
  seg.setAttribute("aria-label", "Language");
  seg.dataset.lang = lang;
  seg.innerHTML = `<span class="thumb" aria-hidden="true"></span>
    <button type="button" data-lang="en" class="${lang === "en" ? "on" : ""}" aria-pressed="${lang === "en"}">EN</button>
    <button type="button" data-lang="es" class="${lang === "es" ? "on" : ""}" aria-pressed="${lang === "es"}">ES</button>`;
  seg.querySelectorAll("button").forEach((btn) =>
    btn.addEventListener("click", () => {
      if (btn.dataset.lang === lang) return;
      localStorage.setItem(LANG_KEY, btn.dataset.lang);
      lang = btn.dataset.lang;
      seg.dataset.lang = lang;
      seg.querySelectorAll("button").forEach((b) => {
        b.classList.toggle("on", b.dataset.lang === lang);
        b.setAttribute("aria-pressed", String(b.dataset.lang === lang));
      });
      speak();
    }),
  );
  document.querySelector("header .spacer").before(seg);
}

// For the search box: the words of the screen as they are shown.
window.ga2modelSay = (text) => (lang === "es" ? t(text) : text);
// Light or dark, next to the language: symbols, because the header has no room for two more words.
const THEME_KEY = "ga2model.theme";
// One button, two states: the icon is the theme you are in, the title is what a click does.
function addThemeSwitch() {
  const button = document.createElement("button");
  button.id = "theme";
  button.type = "button";
  button.className = "theme-toggle";
  // Drawn, not typed: the sun and moon characters land on whatever font the system has.
  const MOON = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/></svg>`;
  const SUN = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4"/></svg>`;
  const paint = () => {
    const dark = document.documentElement.dataset.theme === "dark";
    button.innerHTML = dark ? MOON : SUN;
    button.title = dark ? "Switch to light" : "Switch to dark";
    button.setAttribute("aria-label", button.title);
    button.setAttribute("aria-pressed", String(dark));
  };
  button.addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme === "dark";
    document.documentElement.dataset.theme = dark ? "light" : "dark";
    localStorage.setItem(THEME_KEY, document.documentElement.dataset.theme);
    paint();
    // app.js listens: the 3D keeps its own copy of the theme colours.
    window.dispatchEvent(new CustomEvent("ga2model:theme"));
  });
  paint();
  document.getElementById("lang").before(button);
}

addSwitch();
addThemeSwitch();
// Back to English: every text still showing the Spanish we put there gets its English again (one the
// page has rewritten since is already English and is left alone).
function untranslate() {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const was = spoken.get(walker.currentNode);
    if (was && walker.currentNode.nodeValue === was.es) walker.currentNode.nodeValue = was.en;
  }
  for (const el of document.body.querySelectorAll("[title], [placeholder]"))
    for (const [name, was] of Object.entries(spokenAttributes.get(el) ?? {}))
      if (el.getAttribute(name) === was.es) el.setAttribute(name, was.en);
}
// The page in the chosen language, now and for every text that reaches it later (in English the
// observer has nothing to do: translateNode returns at once).
function speak() {
  document.documentElement.lang = lang;
  if (lang === "es") translateNode(document.body);
  else untranslate();
}
speak();
new MutationObserver((changes) => {
  for (const change of changes) {
    if (change.type === "attributes") translateNode(change.target);
    else change.addedNodes.forEach(translateNode);
  }
}).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ATTRIBUTES });
