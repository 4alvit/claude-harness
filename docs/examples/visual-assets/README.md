# Local visual-asset walkthrough

This disposable example demonstrates registration, deterministic checks and
selective invalidation. The supplied identity is synthetic. Run from a harness
checkout; nothing contacts Higgsfield, installs software or spends credits.

```bash
visual_harness="$PWD"
visual_project="$(mktemp -d /tmp/harness-visual-example.XXXXXX)"
visual_project="$(cd "$visual_project" && pwd -P)"
printf 'Example project: %s\n' "$visual_project"
cp docs/examples/visual-assets/* "$visual_project/"
python3 "$visual_harness/bin/visual-assets" --project "$visual_project" init

python3 "$visual_harness/bin/visual-assets" --project "$visual_project" approve \
  --slot palette --value-file palette.json --expected-revision 0 --approved-by demo-operator
python3 "$visual_harness/bin/visual-assets" --project "$visual_project" approve \
  --slot typography --value-file typography.json --expected-revision 0 --approved-by demo-operator
python3 "$visual_harness/bin/visual-assets" --project "$visual_project" approve \
  --slot logo --value-file logo.json --expected-revision 0 --approved-by demo-operator

python3 "$visual_harness/bin/visual-assets" --project "$visual_project" register \
  --id release-card --path card.svg --depends palette typography --checks-file card-checks.json
python3 "$visual_harness/bin/visual-assets" --project "$visual_project" register \
  --id symbol --path symbol.svg --depends palette --checks-file symbol-checks.json
python3 "$visual_harness/bin/visual-assets" --project "$visual_project" verify --id release-card
python3 "$visual_harness/bin/visual-assets" --project "$visual_project" verify --id symbol

python3 "$visual_harness/bin/visual-assets" --project "$visual_project" approve \
  --slot typography --value-file typography-next.json --expected-revision 1 --approved-by demo-operator
python3 "$visual_harness/bin/visual-assets" --project "$visual_project" status
```

The final status should mark `release-card` stale because it depends on the
changed typography. `symbol` should remain current. Neither SVG is rewritten.
The example prints its project directory before the commands;
keep its state for inspection or remove only that disposable directory later.

Approving a new font does not make it available on a rendering machine. Edit
the card to apply the reviewed font, update its expected checks, register and
verify again. Then inspect the rendered result. Exact source text in five
languages is not evidence that every machine has the required glyphs.

See the [workflow reference](../../VISUAL_ASSETS.md) for limits and
[optional cloud jobs](../../HIGGSFIELD.md) for the separate paid capability.
