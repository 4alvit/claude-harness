---
name: product-showcase
description: Create illustrative product UI stills and short React/CSS demos for marketing heroes, feature cards, launch pages and bento grids. Use for mockups and product walkthrough visuals, not production-screen changes or real interaction testing.
---

# Product showcase visuals

Use this workflow only for authored product illustrations: a still mockup or a
short scene that shows one useful product moment. This compact Harness skill is
informed by [Stageshow](https://github.com/benjitaylor/skills/tree/main/stageshow);
it does not include upstream code, examples, assets or dependencies.

1. Inspect the requested product and destination. Reuse its actual visual
   language and approved assets. Do not invent capabilities, outcomes, customer
   data, logos or endorsements. Mark synthetic example content as illustrative.
2. Choose one focal screen, one action or message, and the intended frame size.
   Prefer a clear still unless motion helps explain the moment. If the visual
   must fit a narrow page column, design a compact composition for that size.
3. Use the project's existing framework and styles. For React projects, make an
   ordinary component with CSS; otherwise follow the existing stack. Keep the
   scene focused, crop with intent, and give the important screen enough space
   to read. Avoid adding packages or a separate demo app for a single visual.
4. Treat cursors, clicks and transitions as staged illustration. They do not
   operate or verify the real product. Keep motion brief and purposeful, and
   honor `prefers-reduced-motion` when the visual runs inside an application.
5. Run the project's existing build or visual check when available. If the
   authorized tools can capture the result, inspect it at its target size and
   one narrow size for clipped text, controls, awkward crops and motion resets.
   Do not claim visual inspection when only source was reviewed.
6. Report the output path, whether data is illustrative, the checks actually
   run, and whether a rendered frame was inspected.
