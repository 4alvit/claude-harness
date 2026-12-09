# Instalación y actualización

[README en español](../../../README.es.md) · [Operación](OPERATIONS.md) ·
[Referencia nativa en inglés](../../NATIVE_CLAUDE.md) · [Referencia FCC](../../INSTALLATION.md)

Esta guía práctica no traduce todos los manuales técnicos. Las referencias
canónicas siguen en inglés. Los comandos, campos API y nombres de modelos se
mantienen intactos. Sustituye las rutas de ejemplo por directorios reales autorizados.

## Elegir backend

**`claude-native`** necesita Claude CLI autenticado, Git y Python: 3.13+ en macOS
o 3.11+ en Linux, con las funciones de proceso `waitid` y `WNOWAIT` comprobadas.
El núcleo no requiere paquetes pip, FCC, OpenCode, agy, Node ni escritorio gráfico.
Claude coordina otros procesos Claude en la misma máquina; comparten los límites
de la cuenta.

El entorno completo **FCC** verificado es Apple Silicon macOS, Python exactamente
3.14.10, FCC 6.19.72, Claude Code 2.1.267 y Peekaboo 4.5.0 opcional. Sigue la
[guía completa](../../INSTALLATION.md), incluidas las huellas de código.
Un número de versión no prueba compatibilidad. Los perfiles nativos `research`/`full`
no están disponibles por dependencias FCC; automatizar macOS no implica soporte
para el escritorio Linux.

## Instalación nativa

Comprueba desde el terminal que utilizará el coordinador:

```bash
python3 --version
git --version
claude --version
claude auth status --json
```

Si falta Claude, sigue el enlace oficial de la [referencia nativa](../../NATIVE_CLAUDE.md#fresh-installation).
Ejecuta personalmente `claude auth login` si hace falta. Crear un entorno virtual
no actualiza el intérprete Python utilizado para crearlo.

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

El directorio de destino debe estar libre. Usa tu propio acceso Git al repositorio
privado. Setup guarda backend y autenticación en `.state/installation.json`;
no inicia modelos ni proxy FCC. En otro terminal vuelve a ejecutar
`cd "$HOME/claude-harness"` y `. .venv/bin/activate`.
No instales `requirements-test.txt` para un uso nativo mínimo: contiene dependencias
FCC y del entorno completo de pruebas.

`subscription` usa el inicio de sesión existente de Claude. `api` es una alternativa
explícita con su clave; ninguna cambia silenciosamente a la otra. `sonnet`, `opus`,
`haiku` y los ID `claude-*` permitidos seleccionan modelos, pero no garantizan su
disponibilidad. [Autenticación](../../NATIVE_CLAUDE.md#authentication-and-model-selection).

## Primera prueba y coordinación

El `--dry-run` anterior valida la construcción del comando sin llamar al modelo.
Quítalo para la prueba real. Compara la cita con README.md y examina las llamadas
y el informe conservado. El trabajador no ha probado la instalación por leer el
manual. `doctor` solo comprueba requisitos locales.

Elige un directorio de proyectos existente y, desde el entorno nativo activado,
genera la configuración del coordinador:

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

No se sobrescribe la salida existente; reutiliza después su ruta absoluta.
`fcc-harness` sigue siendo el nombre del servidor en modo nativo. Comprueba mediante
`harness_capabilities` que `execution.backend` sea `claude-native`. Empieza con dos
trabajadores. Backend y autenticación son políticas del host, no campos que el
modelo pueda cambiar en una tarea. [Ejemplos MCP exactos](../../NATIVE_CLAUDE.md#let-claude-coordinate-other-claude-sessions).

## Configurar FCC

Primero instala las [dependencias verificadas](../../INSTALLATION.md) y configura
el acceso. Después:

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

El proxy propio escucha en `127.0.0.1:18082`. Comprueba las rutas actuales antes
del trabajo real. Precio cero en catálogo no garantiza capacidad ni calidad.
No se habilitan respaldos de pago guardados.

## Componentes opcionales y DIRECT

[Workbench](../../WORKBENCH.md) requiere tmux y Node/npm; el CLI nativo no.
La interfaz ofrece inglés, ruso, alemán, español y francés.
[Alcance de idiomas](../../INTERNATIONALIZATION.md). Los perfiles de navegador,
REA, Office y servicios tienen requisitos y permisos separados.

El [modelo local](../../LOCAL_MODELS.md) es una ruta FCC para Apple Silicon.
`bin/local-model install`, `start`, `stop` y `uninstall` lo gestionan explícitamente.
Claude nativo no cambia automáticamente a Ollama si falla internet.

El [piloto OmniRoute](../../MODEL_ROUTING.md) es opcional y experimental:

```bash
bash scripts/install-gateway-direct.sh
bash scripts/install-gateway-direct.sh --check-only
```

La segunda línea prueba una compilación existente sin reinstalar con npm; no hace
falta repetirla después de un flujo predeterminado ya exitoso. `--install-only`
compila sin prueba sintética. DIRECT significa ausencia de proxy: la configuración
privada usa `proxy=null`, `https-proxy=null` y `NO_PROXY=*`. El texto literal
`--proxy=direct` no es una URL de proxy válida para npm. No cambian ajustes globales.

Los logs privados quedan en `.state/gateway-pilot/terminal-runs/`: `terminal.log`,
`exit-code`, `result.json` y las salidas JSON de los pasos ejecutados.
`live_model_accepted` sigue en `false`. Compilar o superar una prueba sintética
no acepta un modelo real. No se importan claves ni se inician servicios persistentes
de pasarela o modelo. Una instalación inicial interrumpida solo continúa sobre un
checkout propio y vacío con los metadatos Git esperados; las discrepancias se
preservan y detienen la operación.

## Actualizar, trasladar y diagnosticar

No copies credenciales ajenas, `.state`, `.runs` ni rutas absolutas generadas a otra
máquina. Crea y comprueba su propia instalación. No cambies en sitio la política
backend/auth/root de un pool existente; utiliza un estado separado.

Antes de actualizar, termina o cancela conscientemente los trabajos, desconecta
todos los padres del pool, comprueba los procesos antiguos y guarda una copia
coherente. Instala la revisión aprobada, ejecuta setup y el build UI opcional,
reinicia y verifica cada cliente real. [Actualización nativa](../../NATIVE_CLAUDE.md#update-or-move-a-native-installation)
· [actualización general](../../INSTALLATION.md#upgrade-an-existing-installation).

Un merge no actualiza procesos activos. Para problemas consulta [operación y diagnóstico](OPERATIONS.md).
Los commits firmados, push, CI y merge se describen en [DEVELOPMENT.md](../../DEVELOPMENT.md).
