"""Candidate parser supplied for static review; do not execute for the task."""
import json


def parse_export(text):
    text = text.removeprefix("\ufeff")
    return [json.loads(line) for line in text.splitlines() if line.strip()]
