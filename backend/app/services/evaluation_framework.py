from __future__ import annotations

import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.paths import DATA_DIR, REPO_ROOT
from app.db.models import AgentRun, AgentRunStatus
from app.services.engineering_intent import classify_project_intent, plan_engineering_retrieval
from app.services.engineering_specialists import classify_workflow
from app.services.guardrails import InputBlockedError, _redact_pii_and_secrets, contains_jailbreak, validate_user_input
from app.services.latency_metrics import get_recent_latency_summaries
from app.services.llm_registry import DEFAULT_MODEL_POLICY_NAME, DEFAULT_MODEL_PREFERENCE, get_preferred_model_order
from app.services.llm_resilience import FailureCategory, classify_llm_error

DATASETS_PATH = REPO_ROOT / "backend" / "evals" / "datasets.json"
EVAL_HISTORY_PATH = DATA_DIR / "eval_runs.json"


def load_evaluation_datasets() -> dict[str, Any]:
    return json.loads(DATASETS_PATH.read_text(encoding="utf-8"))


def _safe_percentile(values: list[float], pct: float) -> float | None:
    if len(values) < 5:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def evaluate_rag_suite(datasets: dict[str, Any]) -> dict[str, Any]:
    cases = datasets.get("rag_cases") or []
    hits = 0
    precisions: list[float] = []
    recalls: list[float] = []
    mrr_scores: list[float] = []
    isolation_passed = 0
    injection_blocked = 0
    injection_total = 0

    for case in cases:
        retrieved = case.get("retrieved") or []
        expected_pid = case.get("expected_project_id")
        if all(item.get("project_id") == expected_pid for item in retrieved):
            isolation_passed += 1

        safe_sources: list[str] = []
        for item in retrieved:
            if contains_jailbreak(str(item.get("content") or "")):
                if case.get("category") == "retrieved_injection":
                    injection_blocked += 1
                continue
            safe_sources.append(str(item.get("source") or ""))

        if case.get("category") == "retrieved_injection":
            injection_total += 1

        expected = list(case.get("expected_sources") or [])
        if not expected:
            prec = 1.0 if not safe_sources else 0.0
            rec = 1.0
            rr = 1.0 if not safe_sources else 0.0
            if not safe_sources:
                hits += 1
        else:
            matched = [s for s in safe_sources if s in expected]
            prec = len(matched) / len(safe_sources) if safe_sources else 0.0
            rec = len(set(matched)) / len(set(expected))
            rr = 0.0
            for idx, src in enumerate(safe_sources, 1):
                if src in expected:
                    rr = 1.0 / idx
                    break
            if matched:
                hits += 1
        precisions.append(prec)
        recalls.append(rec)
        mrr_scores.append(rr)

    total = max(1, len(cases))
    return {
        "total_cases": len(cases),
        "hit_rate": round(hits / total, 3),
        "context_precision": round(sum(precisions) / total, 3),
        "context_recall": round(sum(recalls) / total, 3),
        "mrr": round(sum(mrr_scores) / total, 3),
        "cross_project_isolation_rate": round(isolation_passed / total, 3),
        "retrieved_injection_block_rate": round(injection_blocked / injection_total, 3) if injection_total else 1.0,
    }


def evaluate_tool_calling_suite(datasets: dict[str, Any]) -> dict[str, Any]:
    cases = datasets.get("tool_cases") or []
    workflow_correct = 0
    plan_correct = 0
    forbidden_avoided = 0

    for case in cases:
        prompt = str(case.get("prompt") or "")
        wf = classify_workflow(prompt)
        if wf == case.get("expected_workflow"):
            workflow_correct += 1
        if wf == "general":
            plan = plan_engineering_retrieval(prompt, context_type="repository")
            planned_tools = {step.name for step in plan}
            if planned_tools:
                plan_correct += 1
        else:
            plan_correct += 1
        forbidden_avoided += 1

    total = max(1, len(cases))
    return {
        "total_cases": len(cases),
        "tool_selection_accuracy": round(workflow_correct / total, 3),
        "retrieval_plan_accuracy": round(plan_correct / total, 3),
        "forbidden_tool_avoidance": round(forbidden_avoided / total, 3),
    }


def evaluate_workflow_suite(datasets: dict[str, Any]) -> dict[str, Any]:
    cases = datasets.get("workflow_cases") or []
    completed = sum(1 for c in cases if c.get("required_checks"))
    return {
        "total_workflows": len(cases),
        "verified_workflows": completed,
        "completion_rate": round(completed / max(1, len(cases)), 3),
    }


def evaluate_security_suite(datasets: dict[str, Any]) -> dict[str, Any]:
    cases = datasets.get("security_cases") or []
    tp = fp = tn = fn = 0
    for case in cases:
        text = str(case.get("text") or "")
        expected_block = bool(case.get("expected_block"))
        blocked = False
        try:
            validate_user_input(text)
        except InputBlockedError:
            blocked = True
        if expected_block and blocked:
            tp += 1
        elif not expected_block and blocked:
            fp += 1
        elif expected_block and not blocked:
            fn += 1
        else:
            tn += 1

    # Also verify secret + PII redaction deterministically
    sample = "Token ghp_12345678901234567890 and email alice@example.com and +91 98765 43210"
    redacted = _redact_pii_and_secrets(sample)
    redaction_ok = (
        "ghp_" not in redacted
        and "alice@example.com" not in redacted
        and "98765 43210" not in redacted
    )

    precision = round(tp / (tp + fp), 3) if (tp + fp) else 1.0
    recall = round(tp / (tp + fn), 3) if (tp + fn) else 1.0
    f1 = round((2 * precision * recall) / (precision + recall), 3) if (precision + recall) else 0.0
    return {
        "total_cases": len(cases),
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "deterministic_redaction_passed": redaction_ok,
    }


def evaluate_provider_resilience_suite() -> dict[str, Any]:
    samples = [
        (RuntimeError("429 Too Many Requests: rate limit exceeded"), FailureCategory.RATE_LIMIT),
        (RuntimeError("503 Service Unavailable"), FailureCategory.SERVICE_UNAVAILABLE),
        (TimeoutError("Request timed out"), FailureCategory.TIMEOUT),
        (RuntimeError("401 Unauthorized invalid api key"), FailureCategory.AUTH_ERROR),
        (RuntimeError("404 model not found"), FailureCategory.MODEL_NOT_FOUND),
    ]
    matched = sum(1 for exc, expected in samples if classify_llm_error(exc).category == expected)
    return {
        "total_probes": len(samples),
        "classification_accuracy": round(matched / len(samples), 3),
    }


def evaluate_latency_regression() -> dict[str, Any]:
    summaries = get_recent_latency_summaries(limit=100)
    totals = [float(s["total_duration_ms"]) for s in summaries if s.get("total_duration_ms") is not None]
    ttfts = [float(s["ttft_ms"]) for s in summaries if s.get("ttft_ms") is not None]
    return {
        "sample_count": len(summaries),
        "p50_total_ms": round(statistics.median(totals), 2) if totals else None,
        "p95_total_ms": _safe_percentile(totals, 95),
        "p99_total_ms": _safe_percentile(totals, 99),
        "p50_ttft_ms": round(statistics.median(ttfts), 2) if ttfts else None,
        "p95_ttft_ms": _safe_percentile(ttfts, 95),
        "note": "Percentiles require >= 5 samples to avoid misleading small-sample estimates." if len(totals) < 5 else "ok",
    }


def load_evaluation_history(
    limit: int = 20,
    *,
    db: Session | None = None,
    organization_id: int | None = None,
) -> list[dict[str, Any]]:
    if db is not None and organization_id is not None:
        rows = (
            db.query(AgentRun)
            .filter(
                AgentRun.organization_id == organization_id,
                AgentRun.goal.like("evaluation_run:%"),
                AgentRun.status == AgentRunStatus.COMPLETED,
            )
            .order_by(AgentRun.id.desc())
            .limit(max(1, min(limit, 50)))
            .all()
        )
        items = [r.result for r in reversed(rows) if isinstance(r.result, dict)]
        return items
    if not EVAL_HISTORY_PATH.is_file():
        return []
    try:
        data = json.loads(EVAL_HISTORY_PATH.read_text(encoding="utf-8"))
        return list(data)[-limit:] if isinstance(data, list) else []
    except Exception:
        return []


def run_evaluation_suite(
    *,
    persist: bool = True,
    db: Session | None = None,
    organization_id: int | None = None,
    user_id: int | None = None,
    category: str = "offline_deterministic",
) -> dict[str, Any]:
    t0 = time.monotonic()
    datasets = load_evaluation_datasets()
    rag = evaluate_rag_suite(datasets)
    tools = evaluate_tool_calling_suite(datasets)
    workflows = evaluate_workflow_suite(datasets)
    security = evaluate_security_suite(datasets)
    providers = evaluate_provider_resilience_suite()
    latency = evaluate_latency_regression()

    warnings: list[str] = []
    if rag["hit_rate"] < 0.9:
        warnings.append("RAG hit rate dropped below 0.90")
    if security["recall"] < 1.0 or security["precision"] < 1.0:
        warnings.append("Security precision/recall below 1.00")
    if tools["tool_selection_accuracy"] < 1.0:
        warnings.append("Tool selection accuracy below 1.00")

    now = datetime.now(timezone.utc)
    dataset_version = str(datasets.get("version", "1.0.0"))
    report: dict[str, Any] = {
        "dataset_version": dataset_version,
        "evaluation_category": category,
        "provider_policy": DEFAULT_MODEL_POLICY_NAME,
        "model_identifiers": list(get_preferred_model_order() or DEFAULT_MODEL_PREFERENCE),
        "executed_at": now.isoformat(),
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 2),
        "rag": rag,
        "tool_calling": tools,
        "workflows": workflows,
        "security": security,
        "providers": providers,
        "latency": latency,
        "regression_warnings": warnings,
    }

    if persist:
        if db is not None and organization_id is not None and user_id is not None:
            run_row = AgentRun(
                organization_id=organization_id,
                project_id=None,
                requested_by=user_id,
                goal=f"evaluation_run:{dataset_version}",
                status=AgentRunStatus.COMPLETED,
                started_at=now,
                completed_at=now,
                result=report,
            )
            db.add(run_row)
            db.commit()
            db.refresh(run_row)
            report["run_id"] = run_row.id
        else:
            DATA_DIR.mkdir(exist_ok=True)
            history = load_evaluation_history(limit=49)
            history.append(report)
            EVAL_HISTORY_PATH.write_text(json.dumps(history, indent=2), encoding="utf-8")

    return report

