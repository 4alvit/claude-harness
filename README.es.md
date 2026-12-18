# claude-harness

[English](README.md) · [Русский](README.ru.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md)

[Perfil opcional Browsentic: instalación explícita, siete herramientas de texto y límites del navegador activo.](docs/BROWSENTIC.md)

[Ideas de DeepSeek y diagnóstico de evidencias](docs/DEEPSEEK_ADOPTION.md) · [Compañero dsh-pet opcional](docs/DSH_PET.md) · [Pantalla Android con scrcpy](docs/ANDROID_MIRRORING.md) · [Importar un GGUF local y revertir](docs/LOCAL_MODELS.md). Guías detalladas en inglés.

![Formulario de tareas de Workbench en perspectiva con datos ficticios.](docs/screenshots/workbench-hero.png)

Interfaz real de Workbench · datos de demostración · [Captura original](docs/screenshots/workbench-task.jpg) · [Cómo reproducirla](docs/screenshots/README.md)

Ejecuta tareas de Claude con límites, coordina trabajadores desde tu CLI y
comprueba los resultados mediante evidencias guardadas. El harness funciona
en tu máquina y añade trabajos persistentes, revisión de código y una Workbench
opcional en el navegador.

Basta con **Claude Code nativo** en macOS o Linux. El backend **FCC** permite rutas
gratuitas de nube elegidas explícitamente y un modelo local opcional en Apple Silicon.
El modo nativo no necesita FCC, OpenCode, agy ni una pasarela.

La [integración opcional de ARTEMIS para Android](docs/ARTEMIS.md) añade `mobile-observe` y `mobile` para un dispositivo configurado explícitamente. Requiere instalación y configuración independientes; no amplía los perfiles ni el contexto inicial predeterminados.

[Medir la salida de evidencia y comparar native/FCC](docs/EVIDENCE_EFFICIENCY.md) — guía en inglés.

[Comparar estrategias de agentes](docs/HARNESS_EXPERIMENTS.md): experimentos native/FCC limitados, con un objetivo fijo, una referencia inicial conservada y selección explícita por el coordinador. Guía en inglés.

[Ofertas temporales de modelos](docs/TEMPORARY_MODEL_ROUTES.md): verificar precio y vencimiento, probar la ruta y conservar el proveedor habitual. Guía en inglés.

[Betas del código fuente y comprobación de integridad](docs/RELEASES.md): contenido de la versión preliminar y validaciones pendientes (en inglés).

[Observaciones compactas y validación de acciones del navegador](docs/BROWSER_EFFICIENCY.md): identidad del DOM, disponibilidad y verificación independiente (referencia en inglés).

[Proveedores candidatos](docs/PROVIDER_CANDIDATES.md): catálogo sin conexión, actualizaciones con verificación de origen y evaluación antes de habilitar un modelo (guía en inglés).

El [flujo opcional de recursos visuales](docs/VISUAL_ASSETS.md) conserva el diseño aprobado y verifica los archivos SVG. Los [trabajos de Higgsfield](docs/HIGGSFIELD.md) requieren un presupuesto explícito de créditos; la generación en la nube está desactivada por defecto.

La [introducción opcional al proyecto](docs/PROJECT_ONBOARDING.md) explica código seleccionado y propone un ejercicio. Las [nuevas comprobaciones](docs/LEARNHARNESS_ADOPTION.md) revisan los límites de arquitectura y la vigencia de las métricas de contexto guardadas.

El [flujo opcional de revisión de interfaces](docs/APP_INTERFACE_REVIEW.md) mejora las pantallas de trabajo con datos coherentes, estados claros y comprobaciones acotadas en el navegador.

## Por dónde empezar

- **¿Quiere ver el progreso y los reintentos limitados?** Use la [consola de tareas](docs/CONSOLE.md) (guía en inglés).
- **¿Qué ocurre con una tarea de Workbench?** La [vista de progreso](docs/WORKBENCH_TASK_FLOW.md) muestra la etapa observada, los bloqueos y el siguiente paso de revisión (guía en inglés).

- [Instalación en español](docs/i18n/es/INSTALLATION.md) y [operación y diagnóstico](docs/i18n/es/OPERATIONS.md).
- [Guía nativa completa](docs/NATIVE_CLAUDE.md), [instalación FCC](docs/INSTALLATION.md) y [campañas de mantenimiento](docs/REPOSITORY_MAINTENANCE.md).
- [Arquitectura](docs/ARCHITECTURE.md), [fuentes de la wiki](docs/wiki/Home-es.md) e [índice](docs/INDEX.md).

Las referencias técnicas canónicas están en inglés. El [registro de cambios](CHANGELOG.md)
describe las novedades; la [validación](docs/VALIDATION.md) recoge pruebas fechadas
y sus límites. Un resultado histórico no garantiza disponibilidad actual.

## Qué hace

![Componentes y flujo de evidencias](docs/assets/architecture.svg)

- Cinco herramientas MCP para descubrir capacidades, enviar trabajos, esperar,
  obtener resultados y cancelar. Claude, Codex, OpenCode o agy pueden coordinar;
  una instalación nativa solo necesita Claude.
- Selección exacta de herramientas y habilidades, límites de tiempo y turnos.
  Cada trabajador recibe su tarea, no toda la conversación del coordinador.
- Worktrees Git separados en el modo de edición del coordinador, con implementación,
  comprobaciones del host, revisión independiente y reparaciones acotadas.
- Entradas, llamadas, informes y procedencia conservados. Los contratos opcionales
  verifican citas exactas, lecturas completas y búsquedas literales.
- Perfiles opcionales para navegador, escritorio, documentos, servicios y REA.

Un perfil no es una zona aislada del sistema operativo. Bash y las herramientas
visuales conservan los permisos de la cuenta del host. El informe de éxito del
modelo no sustituye la aceptación independiente. [Capacidades](docs/CAPABILITIES.md)
· [recetas](docs/TASK_RECIPES.md).

## Del objetivo al resultado verificado

![Tarea acotada, comprobaciones independientes, revisión y publicación autorizada](docs/assets/agent-workflow.svg)

Define un cambio medible, asigna una tarea limitada al implementador y verifica
el mismo candidato con pruebas del host y un revisor independiente. Corrige los
hallazgos antes del push autorizado, CI sobre la revisión aceptada y la fusión.
El [ejemplo completo](docs/DELIVERY_WALKTHROUGH.md) incluye comandos native/FCC,
evidencias de revisión e iteraciones posteriores acotadas.

![JavaScript inicial y catálogos de idiomas cargados por separado](docs/assets/language-payloads.svg)

La medición de cinco idiomas del 15 de octubre de 2026 mostró un aumento del
JavaScript inicial del **1,06% sin comprimir / 2,19% con gzip**; los demás idiomas
se cargan por separado. Pasaron **16 comprobaciones de localización/estructura y
20 pruebas de navegador**. No son métricas de calidad del modelo ni de cobertura.
[Método de medición](docs/UI_PERFORMANCE.md) · [validación y límites](docs/VALIDATION.md).

## Backends de ejecución

**`claude-native`** ejecuta el Claude CLI instalado y autenticado. El núcleo usa
Git, Claude y la biblioteca estándar de Python: 3.13+ en macOS o 3.11+ en Linux,
con las funciones `waitid` comprobadas. El modelo predeterminado es `sonnet`;
se aplican las condiciones y límites de la cuenta. Las tareas de repositorio
no requieren Node, navegador ni escritorio gráfico. No hay sustitución automática
por una ruta gratuita o local cuando falla internet.

**`fcc`** utiliza un proxy propio. El entorno completo verificado es Apple Silicon
macOS, Python **3.14.10**, FCC **6.19.81**, Claude Code **2.1.267** y, para el escritorio,
Peekaboo **4.5.0**. Se verifican huellas del código además de versiones. Las rutas
deben superar las comprobaciones actuales de precio cero y capacidades.
[Política de modelos](docs/MODELS.md).

Los perfiles nativos `research`/`full` no están disponibles por su dependencia web
de FCC. Controlar el escritorio macOS no implica compatibilidad gráfica con Linux.
Cada perfil opcional mantiene sus propios requisitos.

## Inicio rápido con Claude nativo

Comprueba `claude --version` y `claude auth status --json`. Usa un directorio nuevo
y una versión compatible de Python. El repositorio privado exige acceso Git
autorizado desde esta máquina.

```bash
git clone git@github.com:4alvit/claude-harness.git "$HOME/claude-harness"
cd "$HOME/claude-harness"
python3 -m venv .venv
. .venv/bin/activate
python3 bin/setup --backend claude-native --auth subscription --profile workspace
python3 bin/doctor --profile workspace
python3 bin/harness run --profile workspace --model sonnet \
  --workdir "$PWD" --only-tools Read --timeout 120 --max-turns 6 --dry-run \
  --prompt 'Read README.md. Quote one complete sentence exactly, identify the file, and state that you did not test installation.'
```

Quita `--dry-run` para realizar la petición al modelo. Compara la cita con el
original y revisa el registro de ejecución. `doctor` y la simulación comprueban
requisitos y construcción del comando, no una inferencia exitosa. En otro terminal,
activa de nuevo el mismo entorno virtual. [Autenticación y Linux](docs/NATIVE_CLAUDE.md).

## Inicio rápido con FCC

Estos comandos presuponen dependencias FCC/Claude y credenciales configuradas.
`setup` por sí solo no las instala. En otra máquina sigue la
[instalación completa](docs/INSTALLATION.md).

```bash
cd "$HOME/victron/claude-harness"
bin/setup
bin/proxy start
bin/models list
bin/doctor --profile workspace --model north
bin/harness run --profile workspace --model north \
  --workdir "$PWD" --only-tools Read --timeout 120 --max-turns 6 --dry-run \
  --prompt 'Read README.md. Quote one complete sentence exactly, identify the file, and state that you did not test installation.'
```

Comprueba la ruta antes de quitar `--dry-run`. El proxy normal escucha por separado
en `127.0.0.1:18082`. `bin/proxy status` y `bin/proxy stop` gestionan su proceso.
No se habilitan rutas de respaldo guardadas de pago. Si se confirma un fallo antes
de devolver la respuesta a FCC, una petición puede probar hasta tres modelos
`:free` exactos adicionales con precio cero. `automatic_free_catalog` en
`bin/models list` muestra los modelos aptos; `bin/models health --run-id RUN_ID`
muestra los intentos. No se repiten la tarea ni las llamadas a herramientas.
Invocar `fcc-claude` directamente no aplica automáticamente las herramientas ni
las garantías de rutas del harness.
Para auditorías independientes, elige explícitamente `--model auto-free`: el
harness asigna por turnos un modelo gratuito exacto de OpenRouter compatible en
cada ejecución. North sigue siendo el valor predeterminado; la ruta queda fijada,
salvo el cambio limitado tras un fallo anterior a la primera respuesta. El catálogo
gratuito no demuestra calidad ni privacidad. Antes de enviar código, consulta
[`docs/MODELS.md`](docs/MODELS.md#distribute-independent-runs-across-the-eligible-pool).

## Claude coordina a otros Claude

Desde la instalación nativa y su entorno virtual, elige un directorio existente
con tus proyectos. Se crea un archivo de configuración nuevo; reutilízalo después.

```bash
native_projects="$HOME/projects"
native_parent_config="$PWD/.state/native-parent.mcp.json"
test -d "$native_projects"
python3 bin/coordinator-config --client claude \
  --backend claude-native --auth subscription \
  --allow-root "$native_projects" --max-running 2 \
  --state-dir "$PWD/.state/coordinator-native" --output "$native_parent_config"
cd "$native_projects"
claude --strict-mcp-config --mcp-config "$native_parent_config"
```

Pide al coordinador que consulte `harness_capabilities`, envíe una tarea pequeña
de lectura, guarde su ID y compare `harness_result` con la fuente. `fcc-harness`
conserva su nombre histórico incluso en modo nativo. Los trabajadores son procesos
Claude separados en la misma máquina, sin herramientas de coordinación recursiva.
Los [ejemplos MCP](docs/NATIVE_CLAUDE.md#let-claude-coordinate-other-claude-sessions)
y la [guía del coordinador](docs/COORDINATOR.md) explican idempotencia y recuperación.
`run` directo usa el directorio indicado; los worktrees aislados pertenecen al
modo de edición del coordinador.

## Herramientas y tamaño del contexto

Consulta `bin/harness profiles` y `bin/harness skills`. `--only-tools` selecciona
el conjunto exacto; `--skill NAME` carga solo el flujo necesario. Las tareas
automáticas reciben además una herramienta de informe estructurado.

```bash
python3 bin/harness run --profile workspace --model sonnet \
  --workdir /absolute/path/to/project --only-tools Read,Glob,Grep \
  --timeout 180 --max-turns 8 \
  --prompt 'Inspect the repository documentation. Identify three concrete inconsistencies, cite files, and distinguish observations from assumptions. Do not edit.'
```

Sustituye el directorio de ejemplo. Este comando es nativo; FCC usa nombres
revisados como `north`. Las instrucciones iniciales nativas tienen un límite de
64 KiB UTF-8, no una garantía de tokens de la petición completa. FCC aplica además
su política de admisión de solicitudes. Los manuales, traducciones y habilidades
no seleccionadas no se incluyen en cada contexto. [Política](docs/CONTEXT_BUDGET.md).

## Workbench e idiomas

La [Workbench](docs/WORKBENCH.md) opcional ofrece proyectos, terminales tmux
persistentes, trabajos, planes revisados y resultados. El modo nativo presenta
rutas Claude; FCC puede configurar otros clientes compatibles. Los worktrees
normales comparten la cuenta del host; [Lima](docs/WORKBENCH_VM.md) es opcional.

La interfaz y las guías iniciales están disponibles en inglés, ruso, alemán,
español y francés. Las referencias técnicas canónicas siguen en inglés.
No se traducen automáticamente las tareas, respuestas del modelo, terminales
ni identificadores API. [Política de idiomas](docs/INTERNATIONALIZATION.md).

## Modelos e integraciones opcionales

[Seis flujos REA bajo demanda](docs/REA_PROMPTS.md) (guía en inglés).

- [Modelo local](docs/LOCAL_MODELS.md): Ollama para Apple Silicon, comprobación
  Metal, `install`/`start`/`stop`/`uninstall` y selección explícita FCC `--model local`.
- [Rutas y piloto OmniRoute](docs/MODEL_ROUTING.md): evidencias de transporte,
  identidad solicitada frente a declarada por la pasarela y rutas `gateway:*`.
- [Piloto sintético de UnoRouter](docs/UNOROUTER_PILOT.md) (guía en inglés): pruebas
  opcionales con modelo y grupo de proveedor fijos, verificación de precio cero
  y sin reintentos automáticos. Solo envía datos sintéticos incorporados; no
  requiere Cline ni cambiar la ruta predeterminada.
- [Chrome](browser/README.md), [navegador headless](docs/HEADLESS_BROWSER.md) y
  [escritorio](docs/NATIVE_ACCESS.md), cada uno con sus permisos.
- [Artefactos](artifacts/README.md), [Office](docs/OFFICE_DELIVERY.md),
  [presentaciones](docs/NATIVE_PRESENTATIONS.md) y [diagramas](docs/DIAGRAM_LAYOUTS.md).
- [REA](docs/REVERSE_ENGINEERING.md), [REA ampliado](docs/REA_EXTENDED.md),
  [consultas semánticas](docs/SEMANTIC.md) y [servicios](docs/SERVICES.md).
- [Estudio del protocolo AceStream](docs/ACESTREAM_PROTOCOL_STUDY.md) (guía en inglés): análisis estático con Ghidra y capturas sin conexión, operaciones restringidas, informe con evidencias y uso manual de Freebuff.

```bash
bash scripts/install-gateway-direct.sh
```

Este instalador opcional compila la versión fijada de OmniRoute mediante npm
DIRECT y ejecuta pruebas sintéticas. No importa claves ni inicia un servicio
persistente de pasarela o modelo. `--install-only` solo compila; `--check-only`
prueba una compilación existente. Las rutas nativas y FCC habituales son independientes.

## Resultados y aceptación independiente

`.runs/<run-id>/` conserva datos privados de tarea, comando, herramientas y resultado.
Los ID de trabajos del coordinador difieren de los ID de ejecuciones directas.

```bash
python3 bin/harness list --limit 10
python3 bin/harness status RUN_ID
python3 bin/harness stop RUN_ID --wait 10
```

Sustituye `RUN_ID` por el ID real. Cancelar termina los procesos propios, pero
no revierte acciones completadas. Ante un resultado externo incierto, examina
las evidencias antes de repetirlo. Fin del proceso, informe válido, transporte
completo y aceptación son hechos diferentes. [Resultados](docs/RESULTS.md) ·
[contratos](docs/EVIDENCE_TASK_CONTRACTS.md) · [prueba de aceptación](docs/examples/post-upgrade/README.md).

## Operación y actualizaciones

Un commit aprobado, un checkout actualizado y un proceso activo son estados
distintos. Antes de reemplazar archivos en uso, termina los trabajos, desconecta
todos los coordinadores del mismo pool, detén los servicios propios y guarda
una copia coherente. Después ejecuta setup, recompila la UI si corresponde,
reinicia servicios y comprueba la identidad desde cada cliente real. El modo
nativo no requiere proxy FCC.

[Actualización general](docs/INSTALLATION.md#upgrade-an-existing-installation) ·
[actualización nativa](docs/NATIVE_CLAUDE.md#update-or-move-a-native-installation).
Que funcione otro cliente MCP no demuestra que este chat se haya reconectado.
Los estados privados, registros, claves y configuraciones no se publican en Git.

## Desarrollo y comprobaciones

Lee las guías de [mantenimiento](docs/MAINTENANCE.md) y [publicación](docs/DEVELOPMENT.md).
Usa una rama de trabajo, revisión independiente y pruebas de regresión relevantes.

```bash
bash scripts/test-native.sh -v  # supported plain Python; no FCC package required
bash scripts/test.sh -v         # full pinned test environment
git diff --check
```

La [guía del repositorio](docs/REPOSITORY.md) explica el entorno de pruebas.
Las simulaciones y CI verde no validan un proveedor, escritorio o cuenta real.
Workbench tiene pruebas de compilación y navegador propias. Commits firmados,
CI correcto y merge autorizado no sustituyen la instalación posterior.

## Mapa de documentación

- [Índice](docs/INDEX.md) · [arquitectura](docs/ARCHITECTURE.md) · [wiki](docs/wiki/Home-es.md).
- [Instalación en español](docs/i18n/es/INSTALLATION.md) · [operación en español](docs/i18n/es/OPERATIONS.md).
- [Nativo](docs/NATIVE_CLAUDE.md) · [FCC](docs/INSTALLATION.md) · [diagnóstico](docs/TROUBLESHOOTING.md).
- [API](docs/COORDINATOR_API.md) · [flujos de código](docs/CODE_WORKFLOWS.md) · [campañas](docs/REPOSITORY_MAINTENANCE.md).
- [Idiomas](docs/INTERNATIONALIZATION.md) · [validación](docs/VALIDATION.md) · [cambios](CHANGELOG.md).

Fuente: [4alvit/claude-harness](https://github.com/4alvit/claude-harness).
Las rutas locales de evidencias históricas son artefactos privados, no archivos
que falten en una clonación normal.

## Selección del runner de CI

Consulta [RUNNERS.md](RUNNERS.md) para cambiar entre GitHub-hosted y runners self-hosted efímeros, verificar el cambio y retirar los runners anteriores.

- [Tareas periódicas, cambio de modelo y entrega por Telegram](docs/RECURRING_TASKS.md)
- [Auditoría de archivos seleccionados y segunda revisión independiente](docs/SOURCE_AUDITS.md) — guía en inglés.

## Licencia

El material original del proyecto se distribuye bajo la [licencia MIT](LICENSE).
Las [licencias de terceros](THIRD_PARTY_LICENSES.md) describen el material
incluido con condiciones propias y los avisos que deben conservarse.
