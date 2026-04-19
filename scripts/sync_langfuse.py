"""Push prompts + eval dataset to Langfuse (idempotent, one-shot).

This script is **deploy-time tooling**, not runtime. Running it gives you:

1. Two Langfuse-managed prompts (``madeleine-system``, ``madeleine-judge``)
   with the proper mustache templates, editable in the UI and versioned.
2. A Langfuse dataset (``madeleine-scenarios``) mirroring every entry of
   ``evals/dataset.yaml`` — one dataset item per scenario.

The runtime code (agent, evals) does NOT fetch from Langfuse today — we
stay on local files as the source of truth. This script just publishes a
snapshot so the Langfuse UI can be used for prompt iteration, annotation
queues, dataset browsing, and future LLM-as-a-judge automations.

Usage:
    uv run python scripts/sync_langfuse.py            # sync everything
    uv run python scripts/sync_langfuse.py --prompts  # only prompts
    uv run python scripts/sync_langfuse.py --dataset  # only dataset
    uv run python scripts/sync_langfuse.py --force    # skip diff check

Requirements:
    LANGFUSE_ENABLED=true in .env (smoke-tested at startup).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml

from app.config import get_settings
from app.prompts.system_prompt import (
    SYSTEM_PROMPT_TEMPLATE,
    SYSTEM_PROMPT_VARIABLES,
)
from evals.run_evals import JUDGE_PROMPT_TEMPLATE, JUDGE_PROMPT_VARIABLES

REPO_ROOT = Path(__file__).resolve().parent.parent
DATASET_YAML = REPO_ROOT / "evals" / "dataset.yaml"
DATASET_NAME = "madeleine-scenarios"
SYSTEM_PROMPT_NAME = "madeleine-system"
JUDGE_PROMPT_NAME = "madeleine-judge"
PROMPT_LABEL = "production"


def _say(msg: str) -> None:
    """Direct print so CLI output isn't hijacked by any dependency's logging
    config (langfuse / chainlit both touch the root logger at import time)."""
    print(msg, flush=True)


# ─────────────────────────────────────────────────────────────────────────────
# Langfuse client
# ─────────────────────────────────────────────────────────────────────────────

def _get_client():
    s = get_settings()
    if not s.langfuse_enabled:
        _say("❌ LANGFUSE_ENABLED=false in .env — aborting.")
        sys.exit(2)
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        _say("❌ LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY missing — aborting.")
        sys.exit(2)

    from langfuse import Langfuse

    client = Langfuse(
        public_key=s.langfuse_public_key,
        secret_key=s.langfuse_secret_key,
        host=s.langfuse_host,
    )
    if not client.auth_check():
        _say("❌ Langfuse auth_check failed — check your keys/host.")
        sys.exit(2)
    _say(f"Connected to Langfuse ({s.langfuse_host})")
    return client


# ─────────────────────────────────────────────────────────────────────────────
# Prompts
# ─────────────────────────────────────────────────────────────────────────────

def _diff_prompt(client, name: str, new_body: str) -> bool:
    """Return True if Langfuse has no prompt with the same body at the
    ``production`` label (i.e. we should push a new version)."""
    try:
        existing = client.get_prompt(name, label=PROMPT_LABEL)
    except Exception:
        _say(f"  {name}: no '{PROMPT_LABEL}' version yet, will create v1")
        return True

    if existing.prompt.strip() == new_body.strip():
        _say(f"  {name}: up to date (v{existing.version}) — skipping")
        return False

    _say(
        f"  {name}: template differs from v{existing.version} "
        "— will publish a new version"
    )
    return True


def sync_prompts(client, force: bool) -> None:
    _say("── Prompts ──────────────────────────────────────────")

    plan = [
        (
            SYSTEM_PROMPT_NAME,
            SYSTEM_PROMPT_TEMPLATE,
            {
                "temperature": 0.3,
                "variables": SYSTEM_PROMPT_VARIABLES,
            },
            ["madeleine", "system", "agent"],
            "System prompt for Madeleine's LangGraph agent (bakery context).",
        ),
        (
            JUDGE_PROMPT_NAME,
            JUDGE_PROMPT_TEMPLATE,
            {
                "temperature": 0.0,
                "variables": JUDGE_PROMPT_VARIABLES,
                "output_format": "json",
            },
            ["madeleine", "judge", "evals"],
            "LLM-as-a-judge prompt used by evals/run_evals.py (tone scoring 1-5).",
        ),
    ]

    for name, body, config, tags, description in plan:
        if not force and not _diff_prompt(client, name, body):
            continue
        published = client.create_prompt(
            name=name,
            prompt=body,
            type="text",
            labels=[PROMPT_LABEL],
            tags=tags,
            config=config,
            commit_message=description,
        )
        _say(f"  ✅ {name} published as v{published.version}")


# ─────────────────────────────────────────────────────────────────────────────
# Dataset
# ─────────────────────────────────────────────────────────────────────────────

def _scenario_to_item(
    scenario: dict,
) -> tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Transform a YAML scenario into (id, input, expected_output, metadata)."""
    scenario_id = scenario["id"]

    item_input = {"question": scenario["question"]}

    # expected_output is the human-readable reference (tools + tone criteria),
    # useful when browsing the Langfuse dataset UI.
    expected_bits: list[str] = []
    if tools := scenario.get("expected_tools"):
        expected_bits.append(f"Tools attendus : {', '.join(tools) or '∅'}")
    if any_of := scenario.get("expected_tools_any_of"):
        expected_bits.append(f"Tools possibles : {', '.join(any_of)}")
    if forbidden := scenario.get("forbidden_tools"):
        expected_bits.append(f"Tools interdits : {', '.join(forbidden)}")
    if must := scenario.get("must_mention"):
        expected_bits.append(f"Doit mentionner : {', '.join(must)}")
    if must_not := scenario.get("must_not_mention"):
        expected_bits.append(f"Ne doit PAS mentionner : {', '.join(must_not)}")
    if tone := scenario.get("tone_criteria"):
        expected_bits.append("Ton attendu :\n- " + "\n- ".join(tone))

    expected_output = {"reference": "\n\n".join(expected_bits)}

    # Full scenario body as metadata → programmatic re-runs stay possible
    # against Langfuse-hosted items later.
    metadata = {
        "scenario_id": scenario_id,
        "priority": scenario.get("priority", "unspecified"),
        "expected_tools": scenario.get("expected_tools"),
        "expected_tools_any_of": scenario.get("expected_tools_any_of"),
        "forbidden_tools": scenario.get("forbidden_tools") or [],
        "must_mention": scenario.get("must_mention") or [],
        "must_not_mention": scenario.get("must_not_mention") or [],
        "tone_criteria": scenario.get("tone_criteria") or [],
        "expected_behaviour": scenario.get("expected_behaviour"),
    }

    # Stable id → upsert semantics on re-runs.
    item_id = f"scenario_{scenario_id}"
    return item_id, item_input, expected_output, metadata


def sync_dataset(client) -> None:
    _say("── Dataset ──────────────────────────────────────────")

    scenarios = yaml.safe_load(DATASET_YAML.read_text(encoding="utf-8"))["scenarios"]
    _say(f"  {DATASET_NAME}: {len(scenarios)} scenarios to sync")

    # ``create_dataset`` is idempotent server-side (no error if the dataset
    # already exists), so we don't try/except — just always call it to ensure
    # the description + metadata stay in sync with the code.
    client.create_dataset(
        name=DATASET_NAME,
        description=(
            "Golden set for Madeleine's bakery agent — 11 scenarios covering "
            "the 3 mandatory brief requests + edge cases (hallucination, "
            "ambiguity, destructive confirmation, weather forecast, chit-chat)."
        ),
        metadata={
            "source_file": "evals/dataset.yaml",
            "managed_by": "scripts/sync_langfuse.py",
        },
    )
    _say(f"  ✅ dataset '{DATASET_NAME}' ensured")

    pushed = 0
    for scenario in scenarios:
        item_id, item_input, expected_output, metadata = _scenario_to_item(scenario)
        client.create_dataset_item(
            dataset_name=DATASET_NAME,
            input=item_input,
            expected_output=expected_output,
            metadata=metadata,
            id=item_id,  # stable id → upsert
        )
        pushed += 1
        _say(f"  ✅ {item_id}")

    _say(f"  {pushed} items pushed/updated")


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prompts", action="store_true", help="Only sync prompts")
    parser.add_argument("--dataset", action="store_true", help="Only sync dataset")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force prompt push even if the template is unchanged",
    )
    args = parser.parse_args()

    # default: everything
    do_prompts = args.prompts or not (args.prompts or args.dataset)
    do_dataset = args.dataset or not (args.prompts or args.dataset)

    client = _get_client()

    if do_prompts:
        sync_prompts(client, force=args.force)
    if do_dataset:
        sync_dataset(client)

    client.flush()
    s = get_settings()
    _say("")
    _say(f"Done. Open {s.langfuse_host} to browse.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
