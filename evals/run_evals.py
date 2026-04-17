"""Lightweight eval runner.

For each scenario in ``dataset.yaml``:
1. Run the agent end-to-end with a fresh thread.
2. Collect the trajectory of tool calls.
3. Score:
   - trajectory_ok: expected tools all called (or any-of satisfied)
   - factuality_ok: all ``must_mention`` substrings present in the answer (case-insensitive)
   - tone_score: LLM-as-judge 1-5 score on tone_criteria (using the agent's own provider)

Outputs a Markdown report to stdout and ``evals/last_report.md``.

Run:
    uv run python -m evals.run_evals            # full dataset
    uv run python -m evals.run_evals --only sales_croissants_last_week
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from textwrap import dedent

import yaml
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent import build_agent, default_config
from app.llm import get_llm

logging.basicConfig(level=logging.WARNING)

DATASET_PATH = Path(__file__).parent / "dataset.yaml"
REPORT_PATH = Path(__file__).parent / "last_report.md"


@dataclass
class ScenarioResult:
    id: str
    question: str
    answer: str
    tools_called: list[str] = field(default_factory=list)
    trajectory_ok: bool = False
    factuality_ok: bool = False
    tone_score: int = 0
    tone_justification: str = ""

    @property
    def passed(self) -> bool:
        return self.trajectory_ok and self.factuality_ok and self.tone_score >= 3


JUDGE_PROMPT = dedent(
    """
    Tu es un juge sévère mais juste qui évalue la réponse d'un agent IA conversationnel
    assistant une boulangère française. Tu notes le ton et la pertinence sur 5.

    Question posée : {question}

    Réponse de l'agent :
    {answer}

    Critères de ton à vérifier :
    {criteria}

    Retourne UNIQUEMENT un JSON : {{"score": <1-5>, "justification": "<une phrase>"}}.
    - 5 = exemplaire sur tous les critères.
    - 3 = acceptable, des manquements mineurs.
    - 1 = viole plusieurs critères.
    """
).strip()


def _collect_trajectory(messages: list) -> tuple[list[str], str]:
    tools_called: list[str] = []
    final_answer = ""
    for m in messages:
        if isinstance(m, AIMessage):
            for tc in getattr(m, "tool_calls", []) or []:
                tools_called.append(tc["name"])
            if isinstance(m.content, str) and m.content:
                final_answer = m.content  # last wins
        elif isinstance(m, ToolMessage):
            pass
    return tools_called, final_answer


def _check_trajectory(scenario: dict, tools_called: list[str]) -> bool:
    if scenario.get("expected_tools") is not None:
        expected = scenario["expected_tools"]
        if not expected:  # [] means no tools should be called
            return len(tools_called) == 0
        return all(t in tools_called for t in expected)
    if scenario.get("expected_tools_any_of"):
        return any(t in tools_called for t in scenario["expected_tools_any_of"])
    return True


def _check_factuality(scenario: dict, answer: str) -> bool:
    mentions = scenario.get("must_mention", [])
    if not mentions:
        return True
    lower = answer.lower()
    return all(m.lower() in lower for m in mentions)


def _judge_tone(scenario: dict, answer: str) -> tuple[int, str]:
    criteria = scenario.get("tone_criteria", [])
    if not criteria:
        return 5, "no criteria"
    judge = get_llm()
    prompt = JUDGE_PROMPT.format(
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


def run_scenario(scenario: dict, thread_id: str) -> ScenarioResult:
    agent = build_agent()
    config = default_config(thread_id=thread_id)
    result = agent.invoke(
        {"messages": [HumanMessage(content=scenario["question"])]},
        config=config,
    )
    messages = result.get("messages", [])
    tools_called, answer = _collect_trajectory(messages)

    trajectory_ok = _check_trajectory(scenario, tools_called)
    factuality_ok = _check_factuality(scenario, answer)
    tone_score, tone_justification = _judge_tone(scenario, answer)

    return ScenarioResult(
        id=scenario["id"],
        question=scenario["question"],
        answer=answer,
        tools_called=tools_called,
        trajectory_ok=trajectory_ok,
        factuality_ok=factuality_ok,
        tone_score=tone_score,
        tone_justification=tone_justification,
    )


def format_report(results: list[ScenarioResult]) -> str:
    lines: list[str] = ["# Eval report\n"]
    passed = sum(1 for r in results if r.passed)
    lines.append(f"**{passed}/{len(results)} scenarios passed**\n")
    for r in results:
        status = "✅" if r.passed else "❌"
        lines += [
            f"## {status} `{r.id}`",
            f"> {r.question}",
            "",
            f"- trajectory_ok: **{r.trajectory_ok}** (tools: {r.tools_called or '—'})",
            f"- factuality_ok: **{r.factuality_ok}**",
            f"- tone_score: **{r.tone_score}/5** — _{r.tone_justification}_",
            "",
            "<details><summary>Answer</summary>\n",
            r.answer,
            "\n</details>\n",
        ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="Run a single scenario id", default=None)
    args = parser.parse_args()

    dataset = yaml.safe_load(DATASET_PATH.read_text(encoding="utf-8"))
    scenarios = dataset["scenarios"]
    if args.only:
        scenarios = [s for s in scenarios if s["id"] == args.only]
        if not scenarios:
            print(f"No scenario matches id={args.only!r}", file=sys.stderr)
            return 2

    results: list[ScenarioResult] = []
    for i, sc in enumerate(scenarios):
        print(f"[{i + 1}/{len(scenarios)}] running {sc['id']} …", file=sys.stderr)
        results.append(run_scenario(sc, thread_id=f"eval-{sc['id']}"))

    report = format_report(results)
    REPORT_PATH.write_text(report, encoding="utf-8")
    print(report)
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
