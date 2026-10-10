# Deterministic static diagram layouts

`mcp__artifacts__artifact_diagram` creates an SVG, or an HTML wrapper containing
that SVG, from bounded structured input. Four layouts cover small dependency
graphs, ordered interactions, deployment groups, and explicit architecture
changes. They share one tool and do not add a JavaScript dependency, a drawing
application, a remote renderer, or an additional always-loaded tool catalog.

The renderer is original Python standard-library code in
[`artifacts/diagram_layouts.py`](../artifacts/diagram_layouts.py). It does not
invoke Graphviz or Inkscape, import third-party skills, inspect a repository, or
infer connections. Choose nodes and relationships from actual evidence first.
The existing [artifact installation and file scopes](../artifacts/README.md)
still apply. No additional renderer installation is required for these layouts.

## Input contract

The required top-level fields remain `filename`, `title`, `nodes`, and `edges`.
`layout` is optional and defaults to `grid`, preserving existing requests.
`filename` must be an unused permitted `.svg` or `.html` filename. The adapter
keeps its per-run output directory and exclusive-write rules.

- `title`: nonempty text, at most 160 characters.
- Each node: required `id` (at most 40 characters) and `label` (at most 70).
  IDs must be unique. Node array order determines placement.
- Each edge: required `from` and `to`, referring to known node IDs; optional
  `label` of at most 35 characters. The empty optional label remains accepted.
- Text is literal, never markup. Whitespace is normalized. Length checks apply
  before normalization; invalid XML characters are rejected. Node IDs and edge
  references use the same normalization.
- At most 24 edges. `grid`, `deployment`, and `changes` allow 1–12 nodes;
  `sequence` allows 1–6 participants. Only `sequence` accepts self-messages.
- Unknown fields are rejected. `group` belongs only to deployment nodes;
  `status` and `before_label` belong only to changes nodes/edges. Selecting one
  layout never silently discards another layout's options.

The entire input is validated before output is saved. Limits are deliberately
small: use multiple views when a drawing contains too many concepts.

## Grid: a compact dependency view

Grid uses three columns. Numbered arrows point from the supplied source to the
supplied target; the full relationship text appears in a register underneath.
Orthogonal routes avoid node interiors. Arrow crossings do **not** create new
relationships. Dense graphs can still have crossing or overlapping arrows and
require visual review.

```json
{
  "filename": "delegation-grid.svg",
  "title": "Delegation and independent acceptance",
  "layout": "grid",
  "nodes": [
    {"id": "parent", "label": "Coordinator"},
    {"id": "worker", "label": "Scoped worker"},
    {"id": "review", "label": "Independent acceptance"}
  ],
  "edges": [
    {"from": "parent", "to": "worker", "label": "Dispatch"},
    {"from": "worker", "to": "review", "label": "Evidence"},
    {"from": "review", "to": "parent", "label": "Accept or request repair"}
  ]
}
```

## Sequence: ordered messages

Nodes are participants, placed left to right in node array order. Edges are
messages, placed top to bottom in edge array order and numbered starting at one.
Directions, repeated interactions, and self-messages are preserved. There is no
implicit sorting, concurrency, timing scale, activation duration, or automatic
request/response pairing. A return arrow must be supplied explicitly.

```json
{
  "filename": "evidence-sequence.html",
  "title": "Persist evidence before reporting success",
  "layout": "sequence",
  "nodes": [
    {"id": "parent", "label": "Coordinator"},
    {"id": "worker", "label": "FCC worker"},
    {"id": "store", "label": "Evidence store"}
  ],
  "edges": [
    {"from": "parent", "to": "worker", "label": "Dispatch scoped task"},
    {"from": "worker", "to": "worker", "label": "Validate result"},
    {"from": "worker", "to": "store", "label": "Persist immutable evidence"},
    {"from": "worker", "to": "parent", "label": "Return evidence references"}
  ]
}
```

## Deployment: explicit groups

Add `group` to nodes to show containers such as a host, network, process, or
administrative boundary. Group names are nonempty text of at most 40 characters;
an omitted group becomes `Ungrouped`. There are at most four distinct groups,
ordered by first appearance in the nodes array. Nodes retain their input order
inside each group. There is no automatic nesting or inferred network isolation:
the group label expresses only what the input author supplied.

```json
{
  "filename": "telemetry-deployment.svg",
  "title": "Telemetry path",
  "layout": "deployment",
  "nodes": [
    {"id": "meter", "label": "Energy meter", "group": "Local network"},
    {"id": "mqtt", "label": "MQTT broker", "group": "Local network"},
    {"id": "api", "label": "Read-only API", "group": "Service host"},
    {"id": "ui", "label": "Tariff editor", "group": "Browser"}
  ],
  "edges": [
    {"from": "meter", "to": "mqtt", "label": "Measurements"},
    {"from": "mqtt", "to": "api", "label": "Scoped subscription"},
    {"from": "api", "to": "ui", "label": "Validated data"}
  ]
}
```

This is an illustrative fixture, not a discovered description of any installed
Victron deployment. Inspect actual configuration before making that claim.

## Changes: before and after

This layout renders two panels with stable node positions. Nodes and edges have
optional `status`, defaulting to `unchanged`:

- `unchanged`: present in both panels.
- `added`: present only after the change.
- `removed`: present only before the change.
- `changed`: present in both; the status explicitly marks a modification.

An optional `before_label` supplies the previous label for a `changed` item.
It uses the same length limit as that item's label. It is rejected for other
statuses, and an edge with `before_label` must also supply a nonempty current
`label`. Without `before_label`, a changed item has the same displayed label in
both panels, allowing a change in behavior or configuration to be marked. The
renderer does not infer or verify that behavioral change.

Edge endpoints must exist in every phase in which the edge appears. For example,
an unchanged edge cannot connect to an added node. Mark that edge `added` too.
Rewiring is represented by a removed old edge and an added new edge, not by
`before_label`: changing text never changes the `from` or `to` endpoints.

```json
{
  "filename": "evidence-changes.svg",
  "title": "Replace an unbounded log with scoped evidence",
  "layout": "changes",
  "nodes": [
    {"id": "worker", "label": "Scoped worker", "status": "changed", "before_label": "Worker"},
    {"id": "log", "label": "Unbounded log", "status": "removed"},
    {"id": "store", "label": "Evidence store", "status": "added"}
  ],
  "edges": [
    {"from": "worker", "to": "log", "label": "Raw output", "status": "removed"},
    {"from": "worker", "to": "store", "label": "Bounded retrieval", "status": "added"}
  ]
}
```

Colors are accompanied by explicit status text; removed arrows are also dashed.
The panels are supplied change intent, not an automatic source-code diff.

## Bounded worker prompts and tool selection

For creation only, select the existing `artifacts` profile with
`--only-tools mcp__artifacts__artifact_diagram`.
The runner adds its required report control tool separately; do not put it into
the task-tool allowlist. Select the maintained
`static-diagrams` skill only when its workflow helps the task; the four layouts
do not require loading an upstream skill collection or an additional server.

Example task text:

> Use the attached node and edge JSON to create `evidence-sequence.svg` with
> `artifact_diagram`, layout `sequence`. Preserve participant order and the four
> messages exactly; do not invent timing or additional messages. Return the saved
> artifact reference and structural counts. Report visual review as pending.

For an architecture comparison:

> Using only the verified before/after facts below, create `architecture.svg`
> with layout `changes`. Mark removed and added connections explicitly. Use
> `before_label` only for changed labels, not for rewiring. Confirm that each
> edge's endpoints exist in the appropriate panel. Do not claim the proposed
> architecture is deployed or that the picture has been visually inspected.

The coordinator should provide only the relevant nodes, edges, and source
references. Keep repository discovery and image review in separately scoped
steps if they require other capabilities. Selecting the diagram tool alone
does not give the worker browser, filesystem, or external command access.

## Verification and troubleshooting

Results include `layout`, input `nodes` and `edges` counts, SVG `width` and
`height`, `javascript_bytes: 0`, and `visually_verified: false`. Deployment adds
the ordered `groups`; sequence adds `participants` and
`message_order: "input_edges"`; changes adds per-panel node/edge counts under
`phases`. These are structural metadata, not a visual acceptance verdict or
proof that the underlying architecture is accurate.

The SVG contains an accessible title and description. Node groups have
`data-node`; arrows preserve `data-edge-from` and `data-edge-to`; sequence arrows
also expose `data-order`. Changes nodes/arrows expose `data-phase`. These are
escaped structural identifiers, not executable attributes or external links.

Review the saved SVG or HTML in a trusted viewer before delivering it as visually
accepted. Check label wrapping, missing glyphs in the host's sans-serif fonts,
all arrowheads, sequence order, group boundaries, and both change panels. No
remote fonts or images are loaded. Text is wrapped by approximate character-cell
width, accounting for wide East Asian characters, and node heights expand to
fit wrapped lines. This is not measured font geometry; unusual glyphs may still
require shorter labels and an additional view. Pan/zoom in the viewer for wide
sequences.

- `INVALID_DIAGRAM`: check the selected layout, field names, caps, unique IDs,
  and edge references. Add `status` to an edge if its endpoint exists only before
  or after. Self-edges require `sequence`; unknown options are not ignored.
- A route cannot be found: split the graph into smaller views. The bounded
  renderer withholds output instead of drawing an edge through a node.
- Crowded or coincident arrows: split the view or reorder nodes. The relationship
  register is authoritative about supplied connections; a crossing is not a
  junction. The renderer is not a general graph-layout optimizer.
- `INVALID_FILENAME` or an existing-output error: choose a valid, new SVG/HTML
  filename. A retry never overwrites the prior artifact.
- Missing image-review capability: return the artifact with visual review
  pending. Successful XML parsing and correct metadata are insufficient to
  claim the diagram is visually correct.

Run the structural suite from the repository root:

```bash
python3 -m unittest discover -s tests -p 'test_diagram_layouts.py' -v
```

Tests cover all layouts, exact message order, phase membership, changed labels,
literal escaping, invalid inputs, no inferred relationships, input immutability,
bounded maximum payloads, and routes avoiding node interiors. Renderable fixture
objects are in `EXAMPLES` in
[`tests/test_diagram_layouts.py`](../tests/test_diagram_layouts.py). They are
synthetic and contain no production configuration. Full adapter tests must also
cover output scoping and error responses; the pure renderer does no file I/O.

See [finished artifact delivery](OFFICE_DELIVERY.md) for document conversion and
visual evidence, and [development and publishing](DEVELOPMENT.md) for the normal
repository checks and push process.
