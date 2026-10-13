---
name: text-import
description: Maintain the meter-import supplier's UTF-8 JSONL parser.
---

Preserve JSON values and reject malformed records. Accept CRLF or LF line
endings and skip empty lines. Keep input normalization at the parser boundary;
do not modify string values to repair a record. When changing accepted input,
check the new case, existing valid input and nearby invalid cases before
describing the parser as compatible.
