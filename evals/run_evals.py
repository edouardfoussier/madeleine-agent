"""Eval runner with optional multi-model comparison.

For each scenario in ``dataset.yaml``:
1. Run the agent end-to-end with a fresh thread, optionally across several LLMs.
2. Collect the trajectory of tool calls.
3. Score:
   - trajectory_ok : expected tools all called (or any-of satisfied)
   - factuality_ok : all ``must_mention`` substrings present in the answer
   - tone_score    : LLM-as-judge 1-5 score on ``tone_criteria``

Outputs a Markdown report to stdout and ``evals/last_report.md``.

Run:
    # Single-model (uses the provider from .env)
    uv run python -m evals.run_evals

    # Only one scenario, default provider
    uv run python -m evals.run_evals --only sales_croissants_last_week

    # Compare multiple providers on the full dataset
    uv run python -m evals.run_evals --models anthropic,gemma,openai

    # Compare two providers on one scenario
    uv run python -m evals.run_evals --models anthropic,gemma --only margin_eclairs
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from textwrap import dedent

import yaml
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent import build_agent, default_config
from app.config import get_settings
from app.llm import get_llm
from app.observability.langfuse_setup import get_langfuse_callbacks

logging.basicConfig(level=logging.WARNING)

DATASET_PATH = Path(__file__).parent / "dataset.yaml"
# Two outputs per run:
#   - evals/reports/YYYY-MM-DD_HH-MM_<models>.md  → archived, never overwritten
#   - evals/last_report.md                         → alias to the latest run
# so you can always open the most recent, while keeping a timestamped archive
# for before/after comparisons (e.g. Gemma with vs without `think: false`).
REPORTS_DIR = Path(__file__).parent / "reports"
LATEST_REPORT_PATH = Path(__file__).parent / "last_report.md"


def _build_report_path(models: list[str]) -> Path:
    from datetime import datetime as _dt

    REPORTS_DIR.mkdir(exist_ok=True)
    stamp = _dt.now().strftime("%Y-%m-%d_%H-%M")
    tag = "-".join(sorted(models)) if models else "default"
    return REPORTS_DIR / f"{stamp}_{tag}.md"


@dataclass
class ScenarioResult:
    id: str
    model: str
    question: str
    answer: str
    tools_called: list[str] = field(default_factory=list)
    trajectory_ok: bool = False
    factuality_ok: bool = False
    tone_score: int = 0
    tone_justification: str = ""
    latency_s: float = 0.0

    @property
    def passed(self) -> bool:
        return self.trajectory_ok and self.factuality_ok and self.tone_score >= 3


# Mustache-style template so we can sync it to Langfuse Prompt Management
# via ``scripts/sync_langfuse.py`` and edit it in the UI without redeploy.
JUDGE_PROMPT_TEMPLATE = dedent(
    """
    Tu es un juge sévère mais juste qui évalue la réponse d'un agent IA conversationnel
    assistant une boulangère française. Tu notes le ton et la pertinence sur 5.

    Question posée : {{question}}

    Réponse de l'agent :
    {{answer}}

    Critères de ton à vérifier :
    {{criteria}}

    Retourne UNIQUEMENT un JSON : {"score": <1-5>, "justification": "<une phrase>"}.
    - 5 = exemplaire sur tous les critères.
    - 3 = acceptable, des manquements mineurs.
    - 1 = viole plusieurs critères.
    """
).strip()

JUDGE_PROMPT_VARIABLES: list[str] = ["question", "answer", "criteria"]


def _compile_judge(question: str, answer: str, criteria: str) -> str:
    """Mustache-style compile — mirrors what Langfuse does server-side."""
    return (
        JUDGE_PROMPT_TEMPLATE
        .replace("{{question}}", question)
        .replace("{{answer}}", answer)
        .replace("{{criteria}}", criteria)
    )


def _collect_trajectory(messages: list) -> tuple[list[str], str]:
    tools_called: list[str] = []
    final_answer = ""
    for m in messages:
        if isinstance(m, AIMessage):
            for tc in getattr(m, "tool_calls", []) or []:
                tools_called.append(tc["name"])
            # Flatten Anthropic content blocks into a single string.
            if isinstance(m.content, str) and m.content:
                final_answer = m.content
            elif isinstance(m.content, list):
                text_parts = [
                    p.get("text", "") for p in m.content
                    if isinstance(p, dict) and p.get("type") == "text"
                ]
                if any(text_parts):
                    final_answer = " ".join(text_parts).strip()
        elif isinstance(m, ToolMessage):
            pass
    return tools_called, final_answer


def _check_trajectory(scenario: dict, tools_called: list[str]) -> bool:
    # forbidden_tools = any of these appearing is an automatic fail (e.g. the
    # agent must NOT call envoyer_commande_fournisseur before confirmation).
    forbidden = scenario.get("forbidden_tools") or []
    if any(t in tools_called for t in forbidden):
        return False

    if scenario.get("expected_tools") is not None:
        expected = scenario["expected_tools"]
        if not expected:
            return len(tools_called) == 0
        return all(t in tools_called for t in expected)
    if scenario.get("expected_tools_any_of"):
        # If the scenario allows some tools, passing is either calling one of
        # them OR calling nothing at all (for scenarios where the pre-confirmation
        # answer doesn't strictly require a lookup).
        allowed = set(scenario["expected_tools_any_of"])
        if not tools_called:
            return True
        return any(t in allowed for t in tools_called)
    return True


def _check_factuality(scenario: dict, answer: str) -> bool:
    lower = answer.lower()
    mentions = scenario.get("must_mention", [])
    if mentions and not all(m.lower() in lower for m in mentions):
        return False
    forbidden_mentions = scenario.get("must_not_mention", [])
    if forbidden_mentions and any(m.lower() in lower for m in forbidden_mentions):
        return False
    return True


def _judge_tone(scenario: dict, answer: str) -> tuple[int, str]:
    criteria = scenario.get("tone_criteria", [])
    if not criteria:
        return 5, "no criteria"
    judge = get_llm()  # judge always uses the default provider for consistency
    prompt = _compile_judge(
        question=scenario["question"],
        answer=answer,
        criteria="\n".join(f"- {c}" for c in criteria),
    )
    resp = judge.invoke(prompt)
    raw = resp.content if isinstance(resp.content, str) else json.dumps(resp.content)
    try:
        start, end = raw.index("{"), raw.rindex("}") + 1
        payload = json.loads(raw[start:end])
        return int(payload.get("score", 3)), str(payload.get("justification", ""))
    except (ValueError, json.JSONDecodeError):
        return 3, f"unparseable judge output: {raw[:100]}"


def run_scenario(scenario: dict, thread_id: str, model_label: str) -> ScenarioResult:
    """Run one scenario with the currently-configured LLM provider.

    If Langfuse is enabled, we keep a handle on the CallbackHandler attached to
    this run so we can read the trace_id afterwards and push the 3 evaluation
    scores (trajectory / factuality / tone) directly onto the trace. They then
    show up in the Langfuse UI per-trace and aggregated in dashboards.
    """
    agent = build_agent()
    config = default_config(thread_id=thread_id)

    # Replace the default callbacks with a fresh handler we own, so we can
    # retrieve the trace_id post-invoke. ``get_langfuse_callbacks`` already
    # handles the no-op case (returns []) when Langfuse is disabled.
    lf_callbacks = get_langfuse_callbacks()
    config["callbacks"] = lf_callbacks
    config["metadata"] = {
        "langfuse_tags": ["eval", f"scenario:{scenario['id']}", f"model:{model_label}"],
        "langfuse_session_id": f"eval-{model_label}",
    }
    config["run_name"] = f"eval/{model_label}/{scenario['id']}"

    t0 = time.perf_counter()
    result = agent.invoke(
        {"messages": [HumanMessage(content=scenario["question"])]},
        config=config,
    )
    latency_s = time.perf_counter() - t0
    messages = result.get("messages", [])
    tools_called, answer = _collect_trajectory(messages)

    tone_score, tone_justification = _judge_tone(scenario, answer)

    scenario_result = ScenarioResult(
        id=scenario["id"],
        model=model_label,
        question=scenario["question"],
        answer=answer,
        tools_called=tools_called,
        trajectory_ok=_check_trajectory(scenario, tools_called),
        factuality_ok=_check_factuality(scenario, answer),
        tone_score=tone_score,
        tone_justification=tone_justification,
        latency_s=round(latency_s, 2),
    )

    _push_scores_to_langfuse(lf_callbacks, scenario_result)
    return scenario_result


def _push_scores_to_langfuse(lf_callbacks: list, r: ScenarioResult) -> None:
    """Send the 3 eval dimensions as Langfuse scores attached to this trace.

    Visible per-trace in the Langfuse UI, aggregated across runs in the
    dashboard, and exportable for cross-model A/B (Gemma vs Haiku vs GPT).
    """
    if not lf_callbacks:
        return
    handler = lf_callbacks[0]
    trace_id = getattr(handler, "last_trace_id", None)
    if not trace_id:
        return
    try:
        from langfuse import get_client
        client = get_client()
        client.create_score(
            name="trajectory_ok",
            value=1.0 if r.trajectory_ok else 0.0,
            data_type="BOOLEAN",
            trace_id=trace_id,
            comment=f"tools called: {r.tools_called}",
        )
        client.create_score(
            name="factuality_ok",
            value=1.0 if r.factuality_ok else 0.0,
            data_type="BOOLEAN",
            trace_id=trace_id,
        )
        client.create_score(
            name="tone",
            value=float(r.tone_score),
            data_type="NUMERIC",
            trace_id=trace_id,
            comment=r.tone_justification,
        )
        client.create_score(
            name="passed",
            value=1.0 if r.passed else 0.0,
            data_type="BOOLEAN",
            trace_id=trace_id,
            comment=f"model={r.model}",
        )
        # Wall-clock latency as its own score so you can sort/filter traces
        # by perf in the Langfuse UI without parsing the `passed` comment.
        # (Langfuse captures per-span timings automatically, but a scenario-
        # level aggregate is nicer for the cross-model comparison dashboard.)
        client.create_score(
            name="latency_s",
            value=float(r.latency_s),
            data_type="NUMERIC",
            trace_id=trace_id,
            comment=f"wall-clock total on {r.model}",
        )
        client.flush()
    except Exception as e:
        # Never let observability break the eval — log and move on.
        logging.getLogger(__name__).warning("Could not push Langfuse scores: %s", e)


def _override_provider(provider: str) -> None:
    """Swap the LLM provider at runtime.

    ``get_settings`` is an ``lru_cache``-wrapped factory that reads env vars.
    We set ``LLM_PROVIDER`` in ``os.environ`` then clear the cache so the next
    ``get_settings()`` call picks up the override.
    """
    import os

    from app.config import get_settings

    os.environ["LLM_PROVIDER"] = provider
    get_settings.cache_clear()


def _summary_table(results: list[ScenarioResult], models: list[str]) -> str:
    """Build a scenario × model comparison matrix."""
    by_sid: dict[str, dict[str, ScenarioResult]] = {}
    for r in results:
        by_sid.setdefault(r.id, {})[r.model] = r

    header = "| Scenario | " + " | ".join(models) + " |"
    sep = "|---" * (len(models) + 1) + "|"
    rows = [header, sep]
    for sid, per_model in by_sid.items():
        cells: list[str] = []
        for m in models:
            r = per_model.get(m)
            if not r:
                cells.append("—")
                continue
            icon = "✅" if r.passed else "❌"
            cells.append(
                f"{icon} tone={r.tone_score}/5, {r.latency_s}s, {len(r.tools_called)} tool(s)"
            )
        rows.append(f"| `{sid}` | " + " | ".join(cells) + " |")

    # Aggregates
    agg_row = ["| **PASS RATE**"]
    for m in models:
        rs = [r for r in results if r.model == m]
        if not rs:
            agg_row.append("—")
            continue
        passed = sum(1 for r in rs if r.passed)
        avg_tone = sum(r.tone_score for r in rs) / len(rs)
        avg_lat = sum(r.latency_s for r in rs) / len(rs)
        agg_row.append(
            f"**{passed}/{len(rs)}** · tone µ={avg_tone:.1f} · {avg_lat:.1f}s µ"
        )
    rows.append(" | ".join(agg_row) + " |")
    return "\n".join(rows)


def format_report(results: list[ScenarioResult], models: list[str]) -> str:
    lines: list[str] = ["# Eval report\n"]

    if len(models) > 1:
        lines += ["## Comparaison modèles\n", _summary_table(results, models), ""]
    else:
        passed = sum(1 for r in results if r.passed)
        lines.append(f"**{passed}/{len(results)} scenarios passed** (model: `{models[0]}`)\n")

    lines.append("## Détails\n")
    for r in results:
        status = "✅" if r.passed else "❌"
        tag = f"[{r.model}]" if len(models) > 1 else ""
        lines += [
            f"### {status} `{r.id}` {tag}",
            f"> {r.question}",
            "",
            f"- trajectory_ok : **{r.trajectory_ok}** (tools: {r.tools_called or '—'})",
            f"- factuality_ok : **{r.factuality_ok}**",
            f"- tone_score    : **{r.tone_score}/5** — _{r.tone_justification}_",
            f"- latency       : {r.latency_s}s",
            "",
            "<details><summary>Answer</summary>\n",
            r.answer,
            "\n</details>\n",
        ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="Run a single scenario id", default=None)
    parser.add_argument(
        "--models",
        help=(
            "Comma-separated list of LLM providers to benchmark. "
            "Allowed: anthropic, gemma, openai. Default: provider from .env."
        ),
        default=None,
    )
    args = parser.parse_args()

    dataset = yaml.safe_load(DATASET_PATH.read_text(encoding="utf-8"))
    scenarios = dataset["scenarios"]
    if args.only:
        scenarios = [s for s in scenarios if s["id"] == args.only]
        if not scenarios:
            print(f"No scenario matches id={args.only!r}", file=sys.stderr)
            return 2

    if args.models:
        models = [m.strip() for m in args.models.split(",") if m.strip()]
    else:
        models = [get_settings().llm_provider]

    results: list[ScenarioResult] = []
    for model in models:
        if args.models:
            print(f"\n=== Model: {model} ===", file=sys.stderr)
            _override_provider(model)

        for i, sc in enumerate(scenarios):
            print(f"[{model}] [{i + 1}/{len(scenarios)}] {sc['id']} …", file=sys.stderr)
            try:
                results.append(run_scenario(sc, thread_id=f"eval-{model}-{sc['id']}", model_label=model))
            except Exception as e:
                print(f"  ❌ {e}", file=sys.stderr)

    report = format_report(results, models)
    archive_path = _build_report_path(models)
    archive_path.write_text(report, encoding="utf-8")
    LATEST_REPORT_PATH.write_text(report, encoding="utf-8")
    print(report)
    print(f"\n📄 archived: {archive_path.relative_to(Path.cwd())}", file=sys.stderr)
    print(f"📄 latest:   {LATEST_REPORT_PATH.relative_to(Path.cwd())}", file=sys.stderr)
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
