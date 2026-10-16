# Operación, comprobación de resultados y diagnóstico

[README en español](../../../README.es.md) · [Instalación](INSTALLATION.md) ·
[Referencia de operación](../../OPERATIONS_AND_RUNTIME.md) · [Diagnóstico completo](../../TROUBLESHOOTING.md)

Esta guía complementa los contratos canónicos en inglés. Comandos, campos JSON,
modelos e ID conservan su nombre. Sustituye rutas de ejemplo y `RUN_ID` por valores
reales. Trabaja en el harness configurado y con el Python correspondiente.

## Delimitar la tarea

Define objetivo, directorio, cambios permitidos, herramientas, límites de tiempo
y turnos, y criterios comprobables. No concedas escritura a una tarea de lectura.
Una revisión ayuda, pero no sustituye los resultados observables de las pruebas.
Consulta perfiles y habilidades:

```bash
python3 bin/harness profiles
python3 bin/harness skills
python3 bin/doctor --profile workspace
```

Las tareas nativas usan `sonnet` u otro modelo Claude permitido; FCC usa un nombre
revisado como `north`. Un adaptador preparado no demuestra acceso real a la cuenta
o al servicio externo.

## Contexto pequeño y herramientas concretas

Este ejemplo nativo lee y busca sin modificar archivos:

```bash
python3 bin/harness run --profile workspace --model sonnet \
  --workdir /absolute/path/to/project --only-tools Read,Glob,Grep \
  --timeout 180 --max-turns 8 \
  --prompt 'Inspect the repository documentation. Identify three concrete inconsistencies, cite files, and distinguish observations from assumptions. Do not edit.'
```

Sustituye la ruta. El prompt inglés se conserva para comparar las guías; puedes
escribir tus propias tareas en español y pedir explícitamente ese idioma de
respuesta. Añade `--skill NAME` solo si hace falta; usa `--dry-run` para verificar
la construcción del comando.

`--workdir` no aísla el sistema de archivos. Los worktrees de edición aislados los
crea el coordinador en modo `edit`, no cada invocación directa. Las instrucciones
iniciales nativas están limitadas a 64 KiB UTF-8, sin incluir el prompt del sistema
de Claude ni los esquemas de herramientas. FCC comprueba también cada solicitud.
[Recetas](../../TASK_RECIPES.md) · [contexto](../../CONTEXT_BUDGET.md).

## Coordinar y recuperar sin duplicar

El flujo MCP es `harness_capabilities`, `harness_submit`, `harness_wait`,
`harness_result`; se cancela con `harness_cancel`. Guarda el ID, cursor y
`idempotency_key`. Si se pierde la respuesta al envío, utiliza la misma clave
y cuerpo idéntico para el mismo envío. Una clave nueva representa otra tarea
y puede duplicar efectos. Un timeout de espera no cancela nada. Lee más páginas
si `has_more` es verdadero. [API exacta](../../COORDINATOR_API.md).

Implementación, pruebas del host y revisores deben examinar el mismo candidato.
Si no está claro si se hizo push o merge, comprueba primero el estado remoto real.
No vuelvas a publicar a ciegas.

## Aceptación independiente

Distingue fin del proceso, informe válido, pruebas realmente ejecutadas y aceptación
independiente. HTTP 200 o una respuesta completa no demuestran código correcto.
Contrasta citas con fuentes, recalcula con las entradas, revisa logs completos
y asocia el diff con el candidato correcto. Leer un fragmento limitado no permite
afirmar que se verificó todo. [Resultados](../../RESULTS.md) · [contratos de evidencia](../../EVIDENCE_TASK_CONTRACTS.md).

```bash
python3 bin/harness list --limit 10
python3 bin/harness status RUN_ID
python3 bin/harness stop RUN_ID --wait 10
```

Estos comandos usan ID de ejecuciones directas, no `job-...` del coordinador.
Cancelar termina los procesos propios, pero no revierte cambios. Las evidencias
privadas se guardan en `.runs/<run-id>/` y no se suben a Git.

## Mantenimiento iterativo del repositorio

Usa [campañas](../../REPOSITORY_MAINTENANCE.md) y [flujos de código](../../CODE_WORKFLOWS.md).
En cada ronda fija objetivo y revisión inicial, reproduce el problema, divide
trabajos independientes, implementa y comprueba el candidato con pruebas relevantes
y revisión independiente. La cobertura superior al 80 % necesita una métrica
definida y pruebas útiles; el porcentaje no reemplaza comportamiento correcto.

Publica solo resultados autorizados con commits firmados, verifica CI en el commit
adecuado y corrige fallos. Hay variantes de 2/5/300 intentos y continuación supervisada.
El [planificador](../../CAMPAIGNS.md) acota las rondas, no garantiza mejora infinita
sin supervisión. Si no hay progreso demostrable, revisa el objetivo o el enfoque.

## Workbench e idioma

[Workbench](../../WORKBENCH.md) muestra proyectos, terminales, trabajos y resultados.
El idioma se elige en el acceso o en la barra y se guarda localmente en el navegador.
Se admiten inglés, ruso, alemán, español y francés. Terminal, código, textos del
modelo, diagnósticos API y valores del protocolo se conservan originales.
[Reglas de idioma](../../INTERNATIONALIZATION.md). Para acceso y HTTPS consulta
[la guía de acceso](../../WORKBENCH_ACCESS.md).

## Errores frecuentes

- **`Transport closed`:** comprueba la identidad runtime desde el cliente afectado
  y sigue [reconexión MCP](../../INSTALLATION.md#reconnect-the-parent-mcp-client).
  Otro cliente funcionando no demuestra que esta sesión esté reparada.
- **Launcher incompatible:** revisa backend, Python, versión y huella del código.
  No desactives las comprobaciones para aceptar otra versión.
- **429/503 o modelo ausente:** conserva el informe; en FCC consulta `bin/models list`
  y `bin/models health`, respeta indicaciones y reintenta de forma limitada.
  Health lee historial, no garantiza disponibilidad futura.
- **Contexto excesivo:** reduce herramientas, habilidades y entradas; pasa evidencias
  compactas a la siguiente etapa. Bytes nativos no son tokens exactos.
- **npm accesible solo desde tu terminal:** ejecuta allí
  `bash scripts/install-gateway-direct.sh` y conserva la ruta de logs. No desactives TLS.
- **Modelo local detenido:** es un estado válido. Consulta `bin/local-model status`,
  usa `start` para iniciarlo y `stop` para detenerlo. Recupera pesos ausentes mediante
  instalación explícita, no por respaldo cloud.
- **Falta acceso gráfico o web:** revisa permisos de la aplicación padre real y
  los de la pestaña/sitio. No eludas una denegación expresa mediante otro instrumento.

## Informe y publicación

Indica revisión, backend, perfil, modelo, ID de trabajo/ejecución, código de error,
pruebas efectivamente realizadas e incertidumbres. Elimina secretos y contenido
privado innecesario antes de compartir logs.
Actualiza conjuntamente referencias inglesas y traducciones afectadas, valida
links/diagramas y ejecuta pruebas pertinentes. [Publicar](../../DEVELOPMENT.md)
y [aceptar una actualización instalada](../../examples/post-upgrade/README.md) son pasos distintos.
