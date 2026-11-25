# GA2MODEL — Reto Técnicas Reunidas · IndesIAHack 2026

> **De planos 2D a modelos 3D con IA.**
> Un agente que interpreta documentación de ingeniería, extrae geometría trazable y genera modelos BIM (IFC) actualizables.

**Fuentes de este README:**
- **[PDF]**: dosier oficial del reto (`indesiahack-2026-reto-tecnicas-reunidas.pdf`)
- **[Notas]**: lo que nos dijeron en la reunión con el equipo de Técnicas Reunidas

---

## 1. Contexto

**Técnicas Reunidas (TR)** es una empresa de ingeniería y construcción del sector energético, especializada en grandes plantas industriales. **[PDF]**

**El problema:** hoy la geometría de los equipos viaja como **documento** (PDF/Excel), no como **dato**. **[PDF] [Notas]**

- Hay 300–500 equipos por proyecto, con 3–5 revisiones de GA por equipo y 2–4 h de modelado manual por revisión. En total, unas **1.800–10.000 h de trabajo transcriptivo por proyecto**. **[PDF]**
- La geometría la consumen varias disciplinas: mecánica, estáticos, civil, piping, electricidad e instrumentación. Una cota o una boquilla mal puesta se propaga a cimentaciones, tuberías, estructuras, cables, etc. **[PDF]**
- Cada revisión (Rev B, C, D…) obliga a remodelar a mano en SP3D/Tekla. Los modelos de cada disciplina se desincronizan y los atributos quedan atrapados en PDFs. **[PDF]**
- Objetivo de negocio: **pasar de documentos a datos**. Reducir tiempo = ↑ beneficio. En vez de muchos planos y muchas versiones, datos. **[Notas]**

> *"El reto no es dibujar más rápido. Es mantener sincronizada la ingeniería."* **[PDF]**

---

## 2. El reto en 4 pasos **[PDF]**

| # | Paso | Qué significa |
|---|------|---------------|
| 01 | **Entender** | Leer vistas, cotas, tablas y notas en planos GA y hojas de datos mecánicos (HDM) |
| 02 | **Estructurar** | Transformar dimensiones, boquillas y atributos en **JSON trazable** |
| 03 | **Generar** | Construir un equipo 3D simplificado y exportarlo a **IFC** |
| 04 | **Actualizar** | Procesar una nueva revisión y **explicar qué cambió** |

**Demo mínima de éxito:** documentos (PDF) → JSON con confianza → IFC visible → rev1 vs. rev2.
El jurado debe poder seguir el dato desde el plano hasta la geometría.

---

## 3. MVP: las 4 capacidades obligatorias **[PDF]**

> En las notas aparecen como "los 4 MVPs mínimos". Se corresponden con estas cuatro capacidades.

| ID | Capacidad | Requisito |
|----|-----------|-----------|
| CAP-01 | **Ingestión autónoma** | Aceptar un GA real en PDF o imagen de alta resolución, y otros documentos técnicos en Excel o PDF |
| CAP-02 | **Extracción estructurada** | Dimensiones externas, tag, soporte y **≥3 boquillas** con posición y orientación |
| CAP-03 | **IFC cargable** | IFC4 / IFC4.3 (o IFC 2x3): carcasa + tapas + boquillas + soporte, **visible sin errores** |
| CAP-04 | **Actualización incremental** | Procesar la rev2 de un GA y documentar las diferencias frente a la rev1 |

**Recomendado:** visualización del output en 3D, datos técnicos y modificaciones.

**Requisitos transversales [Notas]:**
- **Determinista, trazable e integrable.** Lo marcaron como riesgo principal.
- **Explicable:** por qué sí y por qué no.
- **Incremental:** el sistema tiene que poder trabajar por revisiones.
- **Escalable y generalizable** (importante).
- **No hacer overfit al tanque.** El nivel de detalle debe ser alto en el ejemplo, pero la solución tiene que servir para otros equipos (y para poder venderla a otras empresas).
- Estructura del proyecto preparada para que los cambios no rompan nada y sea **fácil de modificar**.

---

## 4. Inputs

### 4.1 Documentos **[PDF]**

| ID | Documento | Formato | Estado | Contenido |
|----|-----------|---------|--------|-----------|
| IN-01 | **GA Drawing** | PDF | **Necesario** | Vistas, cotas, boquillas, pesos, soporte, centro de gravedad |
| IN-02 | **Data Sheet (HDM)** | Excel/PDF | **Necesario** | Presión, temperatura, material, código, tag, etc. |
| IN-03 | Vendor Package | PDF | Complementario | Identificar el GA dentro de un paquete documental |
| IN-04 | Plot Plan | PDF | Complementario | Coordenadas globales y posición relativa de equipos |
| IN-05 | Equipment List | XLSX | Complementario | Catálogo maestro, disciplina, área y estado |

Los diseños llegan con distinta madurez y a veces con información incompleta: FEED → IFD → Issued for Construction → as-built.

### 4.2 Lo que nos contaron sobre los inputs **[Notas]**
- **Siempre llega una hoja de datos**, aunque no haya plano. La info es parecida y el esquema es simple.
- **Mínimo garantizado: diámetro y altura.**
- **Puede que no nos den el plano final (el "tocho"), solo el plano temprano.** El plano final es lo que se manda a producción, así que sirve como **prueba de verdad** para validar lo que generemos a partir del temprano.
- Todo viene en PDF. Las **tablas pueden cambiar**: cada fabricante usa su template y **las columnas pueden variar**.
- **Las referencias no cambian** (igual que en el Excel).
- **Hay un identificador (TAG) en cada archivo**, que relaciona todos los documentos de un mismo equipo. Un mismo plano puede tener varias vistas de 1 equipo.
- Interpretar lo que se lee: p. ej., si se lee "techo tipo domo", inferir la geometría que corresponde.
- **Plot plan → No.** Se llama así. *(Ver dudas: el PDF lo pone como complementario.)*
- Todo usa el **mismo sistema de coordenadas**: ubicaciones, diámetro, altura.
- **Info no relevante para la geometría** (p. ej., temperatura): no se representa, pero **se guarda** como propiedad o log para usos futuros.

### 4.3 Dataset que proporciona TR **[PDF]**

Documentación real anonimizada, organizada por equipo (TAG) y por tipo de documento. No incluye cliente, proyecto, fabricante ni cajetines, pero sí geometría, cotas, tablas de boquillas y datos de diseño.

| Conjunto | Equipos | Contenido |
|----------|---------|-----------|
| **Mecánicos** | Bombas y compresores | GA en PDF, varias emisiones por equipo (RevN = orden de emisión) |
| **Estáticos A** | Recipientes, columnas y tanque | GA (rev1 y rev2), HDM, VESOR (orientación de boquillas y plataformas), estructura auxiliar. **Incluye IFC de referencia en 4 equipos** |
| **Estáticos B** | Recipientes y tanque | GA (rev1 y rev2), HDM, VESOR, estructura auxiliar |

**Convención de nombres:**
```
GAD_<TAG>_rev1 / GAD_<TAG>_rev2
HDM_<TAG>
VESOR_<TAG>
ESTRUCTURA_<TAG>
<TAG>.ifc
```

Referencia IFC: [buildingSMART IFC 4.3 – Annex E (Examples)](https://standards.buildingsmart.org/IFC/RELEASE/IFC4_3/HTML/annex-e.html)

---

## 5. Geometría

**[Notas]**
- Equipos estáticos: **cilindros verticales (V) y horizontales (H)**.
- Combinación de **conos, cilindros**, etc.
- **Elemento macro = cascarón (carcasa) del equipo** → es la prioridad.
- **Elemento externo** → sí.
- **Elemento interno** → no todo.

**[PDF]** Geometría paramétrica: **carcasa + tapas + boquillas + soporte** (p. ej., skirt).

---

## 6. Qué hay que verificar (inferencia del modelo) **[Notas]**

1. **Orientación:** vertical u horizontal (H o V)
2. **Diámetro** y dimensiones
3. **Altura**

Además:
- **Soporte:** p. ej., la suma de 2 cotas; con mayor o menor detalle.
- **Base** = dimensión propia.
- Contemplar **elevación negativa**.
- **Punto de referencia:** viene indicado y todas las medidas parten de él. *"Son los requerimientos."*
- **Si falta algo, el modelo lo reconoce y avisa.**

---

## 7. Arquitectura de referencia **[PDF]**

```
01 INGESTA      →  02 EXTRACCIÓN  →  03 NORMALIZACIÓN  →  04 GEOMETRÍA         →  05 VALIDACIÓN   →  06 EXPORTACIÓN
   PDF / Excel      OCR + visión       JSON + unidades       reglas / plantillas     checks + HITL       IFC + visor 3D
```

- **Campos de baja confianza** → mostrar la evidencia y pedir revisión.
- **Modelo aprobado** → promover al repositorio y notificar.
- **Regla de oro:** el agente genera un **DRAFT**; un ingeniero lo valida antes de producción.

Las 4 fases del agente: **Leer** (vistas, cotas, unidades, tablas, notas) → **Razonar** (reconciliar vistas, resolver la orientación, gestionar la incertidumbre) → **Construir** (geometría paramétrica) → **Publicar** (IFC + propiedades, JSON + confianza, delta de revisión).

> Resultado útil = geometría + datos + trazabilidad + validación humana.

**Sobre los "agentes" [Notas]:** ellos lo llaman así, pero en realidad se refieren a un **método que haga esa tarea**, no necesariamente a un agente LLM.

### Enfoques posibles (libertad de elección: justificar los trade-offs) **[PDF]**

| | Enfoque | Pros / contras |
|--|---------|----------------|
| A | **Visión + 3D**: extraer de vistas ortogonales y reconstruir | Flexible con planos limpios; sensible a la ambigüedad |
| B | **Datos + reglas**: extraer parámetros e instanciar familias paramétricas | Robusto y explicable; requiere plantillas por tipología |
| C | **RAG**: recuperar un GA similar y adaptar sus parámetros | Aprovecha históricos; depende de una biblioteca útil |
| D | **Híbrido / propio** | Premia la decisión técnica, no una tecnología concreta |

Preguntas clave: robustez · incertidumbre · coste · nivel de detalle · generalización.

---

## 8. Outputs **[PDF]**

| Output | ¿Obligatorio? | Contenido |
|--------|---------------|-----------|
| **IFC 3D** | Obligatorio | Geometría y jerarquía cargables en un visor |
| **JSON** | Obligatorio | Valor + unidad + fuente + **score de confianza** |
| **Visor** | Obligatorio | Inspección visual y checkpoint humano |
| **Delta** | Bonus | Cambios rev1 → rev2 claros y accionables |

> Una geometría "muda" no basta: cada valor debe conservar su procedencia y su confianza.

**[Notas]**
- **IFC completo y sin errores** para poder representarlo.
- *Idea nuestra (no lo pidieron):* usar un **IFC viewer online** existente como base para el visor.
- Idea a discutir con el equipo: **IFC + archivos complementarios** como producto que se puede vender y monetizar.

---

## 9. Gestión de cambios y trazabilidad

**[PDF] Ejemplo rev1 → rev2:**
- La boquilla N3 se desplaza +200 mm en Z
- El skirt se alarga +150 mm
- El peso de operación aumenta +800 kg

**Salida:** modelo actualizado + log de cambios + evidencia + conservación de la versión anterior.

**[Notas]**
- Ejemplo: cargamos una nueva revisión, antes 2300 y ahora 2500 → **marcamos el cambio** → al abrir de nuevo se ve en el dibujo (**saber y resaltar**).
- **Trazabilidad mediante changelogs.**
- Pendiente de definir: qué cambios enfrentamos (¿sube?, ¿baja?), cómo mostramos esta info y dónde se ve.

---

## 10. Evaluación **[PDF]**

| Peso | Criterio | Qué se mide |
|------|----------|-------------|
| **35%** | Fidelidad geométrica | Dimensiones principales y boquillas frente al IFC de referencia |
| **25%** | Extracción de atributos | Acierto de valor + unidad y calibración de la confianza |
| **20%** | Actualización incremental | Detección precisa de los cambios rev1 → rev2 |
| **10%** | Arquitectura y escalado | Viabilidad para cientos de equipos y revisiones |
| **10%** | Innovación técnica | Decisiones sólidas y valor no previsto |

> **La demo pesa más que las diapositivas.**

**[Notas]** La evaluación será "creativa".

### KPIs a definir **[Notas]**
Pensar qué KPIs son relevantes y saber explicarlos. Candidatos que se deducen de los criterios del PDF:
- Error dimensional frente al IFC de referencia
- % de acierto valor + unidad
- Calibración de la confianza
- % de cambios rev1→rev2 detectados
- Tiempo por equipo frente a las 2–4 h manuales

---

## 11. Demo final: 6 minutos **[PDF]**

| Tiempo | Bloque | Contenido |
|--------|--------|-----------|
| 0:00 | 1. Problema | Qué trabajo manual elimina |
| 0:45 | 2. Input | Mostrar los datos y señalar las evidencias |
| 1:30 | 3. Extracción | Mostrar el JSON + la confianza |
| 2:30 | 4. 3D | Generar el IFC y visualizarlo en vivo |
| 3:45 | 5. Cambio | Procesar el cambio y enseñar el delta |
| 5:00 | 6. Impacto y escala | Impacto en negocio, arquitectura, límites y siguientes pasos |

**Regla narrativa:** plano → dato → modelo → cambio → decisión.

**[Notas]** Nos planteamos un vídeo narrado por bloques. Opinión: 6 minutos se hace largo.

---

## 12. Estrategia de presentación **[Notas]**
- Si una idea es nuestra, **preguntarles si les interesaría** y qué importancia tiene (los grandes %). Aun así, apuntarla para la presentación.
- **Valor adicional:** preguntarles directamente en términos de tiempo, recursos y qué penalizar.

---

## 13. Contactos **[Notas]**
- **Técnicas Reunidas:**
  - **Giuseppe** (nombre a confirmar): perfil de ingeniería, planos y documentación técnica
  - **Pablo**: el más joven, perfil IA
- **Multiplica:** Gerardo Barbosa (consultoría)

---

## 14. Dudas abiertas / a confirmar

- [ ] **Plot plan:** en las notas pone "No", pero el PDF lo lista como input complementario (IN-04). ¿Significa que no lo tendremos en el dataset o que no hace falta usarlo?
- [ ] **Delta rev1→rev2:** el PDF lo pone como **bonus** en outputs, pero también como **CAP-04 obligatoria** del MVP y vale el 20% de la nota. Confirmar si es obligatorio.
- [ ] **Input inicial vs. detallado:** ¿varía mucho la información entre el plano temprano y el final? ¿Tendremos el plano final de algún equipo para usarlo como prueba de verdad?
- [ ] **Idioma de la presentación:** ¿inglés?
- [ ] ¿Qué equipo usamos como caso principal? El dataset Estáticos A tiene IFC de referencia en 4 equipos, lo que sirve para medir la fidelidad geométrica (35%).
- [ ] Formato de la demo: ¿vídeo, en vivo o mixto?
