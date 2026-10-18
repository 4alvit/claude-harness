# Workbench screenshot

`workbench-task.jpg` is a real browser capture of the Workbench UI at source
revision `4b5e20a`, taken on 2026-10-17 at 1440 × 1080. It shows the task form
before submission. Workspaces, providers and job history come from the
synthetic [`fixture-state.json`](fixture-state.json); no model, terminal,
credential, user workspace or production service was used.

The [perspective hero](workbench-hero.png) retains those interface pixels with
rounded corners, perspective and a soft shadow. The
[flat screenshot](workbench-task.jpg) remains available for details.

## Recreate the capture

1. Install the locked Workbench UI dependencies and build it:
   `npm --prefix workbench/ui ci --ignore-scripts` and
   `npm --prefix workbench/ui run build`.
2. From the repository root, run `python3 scripts/serve-docs-preview.py`.
   This separate loopback preview serves only allowlisted built assets and a
   read-only synthetic `/api/state`. It has no command execution, login,
   provider connection or write endpoints. Do not use it as an installation.
3. Open `http://127.0.0.1:43822/` in a fresh browser origin at 1440 × 1080.
   Select **New job**. Enter the following sample without selecting **Start job**:

   ```text
   Review the getting-started guide in this demo workspace.

   Check each command against the current CLI, improve unclear steps, and return a concise change summary with validation evidence.
   ```

4. Save a viewport screenshot without browser chrome as
   `docs/screenshots/workbench-task.jpg`, and update the source revision above.
   Stop the preview with Ctrl-C when finished.
5. Run `bash scripts/render-docs-hero.sh` with ImageMagick 7, and review the
   source and the hero before publishing. The renderer checks source dimensions
   and does not redraw text or controls. Identical inputs with ImageMagick
   7.1.2-31 produce the same output; other versions may resample differently.

This demonstrates the real task form with fictional state. It does not prove
provider availability, task execution, host isolation or acceptance of a result.
