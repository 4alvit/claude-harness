Perform a screenshot-only vision test in the already-open local app with exact
bundle ID org.victron.claude-harness-demo, window title Claude Harness Demo.
Do not interact with any controls. Do not use inspect_ui or OCR: this test must
check the actual image reaching the model. Accessibility may be absent; that does
not block this screenshot-only task because Screen Recording is granted.

Use the Peekaboo image tool with app_target org.victron.claude-harness-demo and
format data. Read the six-character CODE and the color of the circle from that
image. Do not infer the circle's color from its text label. If the tool cannot
capture this exact app, return blocked without capturing any other window.

Call report_result with this structure, then finish with a brief confirmation:
{"outcome":"succeeded","summary":"vision screenshot inspected","evidence":["CODE=the code you can actually see","COLOR=the circle color you can actually see"],"changes":[],"blockers":[]}.
Use outcome blocked if the image was unavailable or illegible.
