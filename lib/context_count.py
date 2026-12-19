"""Offline preview of conservative admission and optional model token counts."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys

from context_budget import ContextBudgetError, admit_request, catalog_limits
from fcc_vision_server import MAX_REQUEST_BYTES, preview_fcc_request
from model_policy import resolve_alias
from token_accounting import REGISTRY as TOKENIZER_REGISTRY


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="Reviewed harness alias or exact route")
    parser.add_argument("--context-length", required=True, type=int, help="Explicit preview capacity; not a verified provider limit")
    parser.add_argument("--max-completion-tokens", type=int)
    parser.add_argument("--request", default="-", help="Anthropic request JSON file, or - for stdin; never logged")
    parser.add_argument("--anthropic-only", action="store_true", help="Skip the installed FCC converter; diagnostic scope is narrower")
    args = parser.parse_args(argv)
    try:
        alias, entry = resolve_alias(args.model)
        limits = catalog_limits({"context_length": args.context_length,
                                 "top_provider": {"max_completion_tokens": args.max_completion_tokens}})
        if args.request == "-":
            raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        else:
            # --request is the path the operator types for their own offline preview; the read is bounded by
            # the size limit below. pythonsecurity:S8707 models argv as an HTTP request body.
            with Path(args.request).open("rb") as source:  # NOSONAR
                raw = source.read(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES:
            raise ContextBudgetError("Request exceeds the harness body limit")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ContextBudgetError("Request body must be a JSON object")
        selection = {"alias": alias, "catalog_id": entry["id"], "fcc_model": "open_router/" + entry["id"], "context_limits": limits}
        if alias in TOKENIZER_REGISTRY:
            selection["hugging_face_id"] = TOKENIZER_REGISTRY[alias]["repo"]
        payload["model"] = selection["fcc_model"]
        projection = None if args.anthropic_only else preview_fcc_request(payload)
        metrics = admit_request(payload, selection, converted_payload=projection)
        result = {"status": "admitted_preview", "context_budget": metrics}
        code = 0
    except ContextBudgetError as error:
        result = {"status": "rejected_preview", "error": str(error), "context_budget": error.details}
        code = 2
    except (ValueError, OSError, TypeError, KeyError, RecursionError):
        result = {"status": "invalid_preview", "error": "Invalid request, model, or unreadable input"}
        code = 2
    result.update(inference_allowed=False, capacity_provenance="caller-supplied preview capacity; not provider verification")
    print(json.dumps(result, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
