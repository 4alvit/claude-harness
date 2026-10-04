# Prepared workspace aggregation code fixture: readback v3

This task authorizes reading `records.json`, creating `aggregate.py`, and
executing that script to create `summary.json` in the selected working directory.
Do not inspect any other directory, access the network, or control desktop
applications. The input is synthetic. Do not change the input.

First use the native Read tool exactly once to read the entire `records.json` file.
Its object contains `fixture_id` and `records`, an array of objects with a string
`group` and integer `amount`.

Use the native Write tool exactly once to create `aggregate.py`. The tool's
`content` argument must be a STRING containing complete executable Python source,
not a JSON object. Write a general aggregation program using only the Python
standard-library `json`, `collections`, and/or `pathlib` modules. The program must
read `records.json`, compute each group's record count and sum of amounts,
including negative values, and sort groups by their exact group string in
ascending order. Do not hardcode calculated totals or input records in the code.
The program must write `summary.json` with this schema and no extra fields:

```json
{"fixture_id":"COPY_FROM_INPUT","record_count":0,"groups":[{"group":"EXACT_GROUP","count":0,"total":0}],"grand_total":0}
```

All example values must be calculated from the input. `record_count` is the total
number of input records; `grand_total` is the sum of all amounts. Use JSON integer
numbers, not strings or floating-point numbers.

Then use the native Bash tool exactly once with the exact command
`python3 aggregate.py`, running in the selected working directory. Do not add
shell operators, change directories, start background work, or run another
command. Do not create any files besides `aggregate.py` and `summary.json`.

After the command succeeds, use the native Read tool exactly once more, with
only `file_path` set to the `summary.json` path, to read the complete output.
Check the returned record count, sorted groups, and computed values against
the task requirements. This output readback is required. The complete task tool
sequence must be Read(records.json), Write(aggregate.py), Bash(python3
aggregate.py), Read(summary.json), followed by the reporting tool below. Do not
make additional reads, writes, shell commands, or other tool calls.

Then publish exactly one report using `mcp__reporting__report_result` with the actual outcome,
the input/script/output paths, actual command result, and observed output
readback as evidence, and only
the actual script/output files as changes. The orchestrator will independently
recompute the expected totals from the original input and compare the saved
output. A self-report is not independent acceptance. If the reporting tool rejects
the report with `INVALID_REPORT` and explicitly returns `recorded:false`, correct
only the report arguments and submit again, with at most two such validation
corrections. Never repeat task actions during reporting. Do not retry any other
report error, an unknown outcome, or an already recorded report. After the first
successful `recorded:true` publication, finish without further tool calls.
