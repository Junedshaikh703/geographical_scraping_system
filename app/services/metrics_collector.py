"""Lightweight, thread-safe performance and AI telemetry collector for Dakini AI.

Designed to be non-intrusive: all recording helpers swallow unexpected exceptions,
use bounded in-memory buffers, and never alter existing API or pipeline contracts.
"""
from __future__ import annotations

import re
import threading
from datetime import datetime, timezone
from typing import Any, Optional

_MAX_EVENTS = 2000
_SECRET_KEY_RE = re.compile(r"([?&]key=)[^&\s'\"]+", re.I)


def _sanitize_error(msg: Any) -> str:
    text = str(msg or "")
    return _SECRET_KEY_RE.sub(r"\1[REDACTED]", text)[:200]


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 3)
    k = (len(sorted_values) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_values) - 1)
    if f == c:
        return round(sorted_values[f], 3)
    return round(sorted_values[f] + (sorted_values[c] - sorted_values[f]) * (k - f), 3)


def _summarize_ms(values: list[float]) -> dict[str, float | int]:
    if not values:
        return {"count": 0, "avg_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "min_ms": 0.0, "max_ms": 0.0, "total_ms": 0.0}
    ordered = sorted(values)
    total = sum(ordered)
    return {
        "count": len(ordered),
        "avg_ms": round(total / len(ordered), 3),
        "p50_ms": _percentile(ordered, 50),
        "p95_ms": _percentile(ordered, 95),
        "min_ms": round(ordered[0], 3),
        "max_ms": round(ordered[-1], 3),
        "total_ms": round(total, 3),
    }


class MetricsCollector:
    """Thread-safe in-memory telemetry collector for AI extraction, pipeline stages, and CRM automation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._ai_events: list[dict[str, Any]] = []
            self._extraction_events: list[dict[str, Any]] = []
            self._stage_timings: dict[str, list[float]] = {}
            self._crm_events: list[dict[str, Any]] = []
            self._campaign_shards: list[dict[str, Any]] = []

    def record_ai_call(
        self,
        *,
        url: str,
        model: str,
        endpoint_type: str,
        status: str,
        http_status: int = 0,
        api_latency_ms: float = 0.0,
        digest_ms: float = 0.0,
        parse_ms: float = 0.0,
        total_ms: float = 0.0,
        prompt_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
        prompt_chars: int = 0,
        copyright_guard_triggered: bool = False,
        error_reason: str = "",
    ) -> None:
        try:
            event = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "url": url,
                "model": model,
                "endpoint_type": endpoint_type,
                "status": status,
                "http_status": int(http_status or 0),
                "api_latency_ms": round(float(api_latency_ms), 3),
                "digest_ms": round(float(digest_ms), 3),
                "parse_ms": round(float(parse_ms), 3),
                "total_ms": round(float(total_ms), 3),
                "prompt_tokens": int(prompt_tokens or 0),
                "output_tokens": int(output_tokens or 0),
                "total_tokens": int(total_tokens or 0),
                "prompt_chars": int(prompt_chars or 0),
                "copyright_guard_triggered": bool(copyright_guard_triggered),
                "error_reason": _sanitize_error(error_reason),
            }
            with self._lock:
                self._ai_events.append(event)
                if len(self._ai_events) > _MAX_EVENTS:
                    self._ai_events.pop(0)
        except Exception:
            pass

    def record_extraction_outcome(
        self,
        *,
        url: str,
        used_ai: bool,
        total_ms: float,
        ai_fields: list[str],
        regex_fields: list[str],
    ) -> None:
        try:
            event = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "url": url,
                "used_ai": bool(used_ai),
                "total_ms": round(float(total_ms), 3),
                "ai_fields": list(ai_fields),
                "regex_fields": list(regex_fields),
                "had_regex_fallback": bool(regex_fields),
            }
            with self._lock:
                self._extraction_events.append(event)
                if len(self._extraction_events) > _MAX_EVENTS:
                    self._extraction_events.pop(0)
        except Exception:
            pass

    def record_stage_timing(self, stage: str, duration_ms: float) -> None:
        try:
            with self._lock:
                bucket = self._stage_timings.setdefault(stage, [])
                bucket.append(round(float(duration_ms), 3))
                if len(bucket) > _MAX_EVENTS:
                    bucket.pop(0)
        except Exception:
            pass

    def record_campaign_shard(
        self,
        *,
        campaign_id: str,
        shard: str,
        duration_ms: float,
        discovered: int,
        qualified: int,
        with_phone: int,
        status: str,
    ) -> None:
        try:
            entry = {
                "campaign_id": campaign_id,
                "shard": shard,
                "duration_ms": round(float(duration_ms), 3),
                "discovered": int(discovered),
                "qualified": int(qualified),
                "with_phone": int(with_phone),
                "status": status,
            }
            with self._lock:
                self._campaign_shards.append(entry)
                if len(self._campaign_shards) > _MAX_EVENTS:
                    self._campaign_shards.pop(0)
        except Exception:
            pass

    def record_crm_export(
        self,
        *,
        crm_type: str,
        status: str,
        status_code: int,
        leads_count: int,
        format_ms: float,
        dispatch_ms: float,
        retries: int,
        trigger_type: str,
    ) -> None:
        try:
            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "crm_type": crm_type,
                "status": status,
                "status_code": int(status_code or 0),
                "leads_count": int(leads_count or 0),
                "format_ms": round(float(format_ms), 3),
                "dispatch_ms": round(float(dispatch_ms), 3),
                "retries": int(retries or 0),
                "trigger_type": trigger_type,
            }
            with self._lock:
                self._crm_events.append(entry)
                if len(self._crm_events) > _MAX_EVENTS:
                    self._crm_events.pop(0)
        except Exception:
            pass

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            ai_events = list(self._ai_events)
            ext_events = list(self._extraction_events)
            stage_timings = {k: list(v) for k, v in self._stage_timings.items()}
            crm_events = list(self._crm_events)
            shards = list(self._campaign_shards)

        status_counts: dict[str, int] = {}
        api_latencies: list[float] = []
        digest_latencies: list[float] = []
        parse_latencies: list[float] = []
        total_ai_latencies: list[float] = []
        prompt_tokens_list: list[int] = []
        output_tokens_list: list[int] = []
        total_tokens_list: list[int] = []
        copyright_guards = 0

        for ev in ai_events:
            st = ev["status"]
            status_counts[st] = status_counts.get(st, 0) + 1
            if ev["api_latency_ms"] > 0:
                api_latencies.append(ev["api_latency_ms"])
            if ev["digest_ms"] > 0:
                digest_latencies.append(ev["digest_ms"])
            if ev["parse_ms"] > 0:
                parse_latencies.append(ev["parse_ms"])
            if ev["total_ms"] > 0 and st != "skipped":
                total_ai_latencies.append(ev["total_ms"])
            if ev["total_tokens"] > 0:
                prompt_tokens_list.append(ev["prompt_tokens"])
                output_tokens_list.append(ev["output_tokens"])
                total_tokens_list.append(ev["total_tokens"])
            if ev["copyright_guard_triggered"]:
                copyright_guards += 1

        attempted = sum(v for k, v in status_counts.items() if k != "skipped")
        succeeded = status_counts.get("success", 0)

        ai_field_counts: dict[str, int] = {}
        regex_field_counts: dict[str, int] = {}
        fallback_supplemented = 0
        for ev in ext_events:
            for f in ev["ai_fields"]:
                ai_field_counts[f] = ai_field_counts.get(f, 0) + 1
            for f in ev["regex_fields"]:
                regex_field_counts[f] = regex_field_counts.get(f, 0) + 1
            if ev["used_ai"] and ev["had_regex_fallback"]:
                fallback_supplemented += 1

        crm_by_type: dict[str, list[dict[str, Any]]] = {}
        for ev in crm_events:
            crm_by_type.setdefault(ev["crm_type"], []).append(ev)

        crm_summary: dict[str, Any] = {
            "total_exports": len(crm_events),
            "success_count": sum(1 for e in crm_events if e["status"] == "success"),
            "failure_count": sum(1 for e in crm_events if e["status"] != "success"),
            "format_latency": _summarize_ms([e["format_ms"] for e in crm_events]),
            "dispatch_latency": _summarize_ms([e["dispatch_ms"] for e in crm_events]),
            "by_adapter": {
                k: {
                    "count": len(v),
                    "success_rate_pct": round(100.0 * sum(1 for e in v if e["status"] == "success") / len(v), 2),
                    "format_latency": _summarize_ms([e["format_ms"] for e in v]),
                    "dispatch_latency": _summarize_ms([e["dispatch_ms"] for e in v]),
                }
                for k, v in crm_by_type.items()
            },
        }

        return {
            "ai_extraction": {
                "total_invocations": len(ai_events),
                "attempted_api_calls": attempted,
                "succeeded": succeeded,
                "success_rate_pct": round((100.0 * succeeded / attempted), 2) if attempted else 0.0,
                "status_breakdown": status_counts,
                "api_latency": _summarize_ms(api_latencies),
                "digest_latency": _summarize_ms(digest_latencies),
                "parse_latency": _summarize_ms(parse_latencies),
                "total_ai_latency": _summarize_ms(total_ai_latencies),
                "tokens": {
                    "samples_with_usage": len(total_tokens_list),
                    "total_prompt_tokens": sum(prompt_tokens_list),
                    "total_output_tokens": sum(output_tokens_list),
                    "total_tokens": sum(total_tokens_list),
                    "avg_prompt_tokens": round(sum(prompt_tokens_list) / len(prompt_tokens_list), 1) if prompt_tokens_list else 0.0,
                    "avg_output_tokens": round(sum(output_tokens_list) / len(output_tokens_list), 1) if output_tokens_list else 0.0,
                    "avg_total_tokens": round(sum(total_tokens_list) / len(total_tokens_list), 1) if total_tokens_list else 0.0,
                },
                "copyright_guard_triggers": copyright_guards,
                "events": ai_events,
            },
            "extraction_attribution": {
                "total_sites": len(ext_events),
                "ai_assisted_sites": sum(1 for e in ext_events if e["used_ai"]),
                "regex_only_sites": sum(1 for e in ext_events if not e["used_ai"]),
                "ai_plus_regex_supplemented_sites": fallback_supplemented,
                "ai_field_counts": ai_field_counts,
                "regex_field_counts": regex_field_counts,
                "overall_extraction_latency": _summarize_ms([e["total_ms"] for e in ext_events]),
            },
            "pipeline_stages": {stage: _summarize_ms(vals) for stage, vals in stage_timings.items()},
            "campaign_shards": shards,
            "crm_automation": crm_summary,
        }


METRICS_COLLECTOR = MetricsCollector()
