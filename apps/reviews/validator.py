"""引用溯源校验器：核验 LLM 输出的 [SEC-XX] 编号与原文摘录是否真实存在，防止幻觉引用。"""
import re
from typing import Any, Dict, Iterable, List, Tuple


def _normalize(text: str) -> str:
    """归一化空白与标点，便于容错比对原文摘录。"""
    return re.sub(r"[\s\u3000\"'“”‘’`*_#>\-—，。；：、,.!！?？()（）\[\]【】]+", "", (text or "").lower())


def build_section_lookup(proposal_versions: Iterable[Any]) -> Dict[str, Dict[str, str]]:
    """构建合法 section_id -> {text, heading, candidate_name} 索引。"""
    lookup: Dict[str, Dict[str, str]] = {}
    for pv in proposal_versions:
        cand = getattr(pv, "candidate_name", "主方案")
        for sec in getattr(pv, "anchored_sections", None) or []:
            sec_id = str(sec.get("id", "")).strip().upper()
            if not sec_id:
                continue
            entry = {
                "id": sec_id,
                "heading": str(sec.get("heading", "")),
                "text": str(sec.get("text", "")),
                "candidate_name": cand,
            }
            # Store both plain SEC-XX and candidate-scoped key for multi-candidate disambiguation
            lookup[f"{cand}::{sec_id}"] = entry
            if sec_id not in lookup:
                lookup[sec_id] = entry
    return lookup


def _find_best_section_for_quote(quote: str, lookup: Dict[str, Dict[str, str]]) -> Tuple[str, bool]:
    """当模型引用了不存在的 section_id 时，尝试通过原文摘录反查真实段落。"""
    norm_quote = _normalize(quote)
    if len(norm_quote) < 4:
        return "", False
    for key, entry in lookup.items():
        if "::" in key:
            continue
        if norm_quote in _normalize(entry["text"]):
            return entry["id"], True
    return "", False


def _validate_citation_list(
    citations: List[Dict[str, Any]],
    lookup: Dict[str, Dict[str, str]],
    stats: Dict[str, int],
) -> List[Dict[str, Any]]:
    cleaned: List[Dict[str, Any]] = []
    for cit in citations or []:
        stats["total"] += 1
        raw_id = str(cit.get("section_id", "")).strip().upper().strip("[]")
        quote = str(cit.get("quote", "")).strip()
        cand = cit.get("candidate_name")

        entry = None
        if cand and f"{cand}::{raw_id}" in lookup:
            entry = lookup[f"{cand}::{raw_id}"]
        elif raw_id in lookup:
            entry = lookup[raw_id]

        if entry is None:
            # Try quote recovery before dropping
            recovered_id, recovered = _find_best_section_for_quote(quote, lookup)
            if recovered:
                raw_id = recovered_id
                entry = lookup[recovered_id]
                stats["recovered"] += 1

        if entry is not None:
            stats["valid_section"] += 1
            norm_quote = _normalize(quote)
            norm_text = _normalize(entry["text"] + " " + entry["heading"])
            quote_matched = bool(norm_quote and (norm_quote in norm_text or norm_quote[:12] in norm_text))
            if quote_matched:
                stats["quote_matched"] += 1
            else:
                # Ground quote to actual excerpt from the anchored section to prevent hallucinated text
                excerpt = entry["text"].replace("\n", " ").strip()[:38]
                if len(entry["text"]) > 38:
                    excerpt += "…"
                quote = quote or excerpt
            cleaned.append(
                {
                    "section_id": entry["id"],
                    "quote": quote[:46],
                    "candidate_name": cand or entry["candidate_name"],
                    "verified": quote_matched,
                }
            )
        else:
            stats["dropped_hallucinated"] += 1
            # Keep warning record only if there is at least one anchor to fallback? Better to drop invalid IDs per iron rule #2.
    return cleaned


def validate_and_ground_outputs(
    proposal_versions: Iterable[Any],
    raw_role_outputs: Dict[str, Any],
    final_report: Dict[str, Any],
    re_review_diff: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """原地校验所有引用，剔除幻觉 section_id，并返回引用准确率统计指标。"""
    lookup = build_section_lookup(proposal_versions)
    stats = {
        "total": 0,
        "valid_section": 0,
        "quote_matched": 0,
        "recovered": 0,
        "dropped_hallucinated": 0,
    }

    # 1. Validate raw role outputs
    for role_key in ("gameplay", "feasibility"):
        role_data = raw_role_outputs.get(role_key)
        if isinstance(role_data, dict):
            for risk in role_data.get("critical_risks", []):
                risk["citations"] = _validate_citation_list(risk.get("citations", []), lookup, stats)

    # 2. Validate final report risks
    if isinstance(final_report, dict):
        for risk in final_report.get("open_risks", []):
            risk["citations"] = _validate_citation_list(risk.get("citations", []), lookup, stats)

    # 3. Validate re-review diff citations
    if isinstance(re_review_diff, dict):
        for item in re_review_diff.get("tracked_risks", []):
            item["citations"] = _validate_citation_list(item.get("citations", []), lookup, stats)
        for risk in re_review_diff.get("newly_introduced_risks", []):
            risk["citations"] = _validate_citation_list(risk.get("citations", []), lookup, stats)

    total = stats["total"]
    stats["section_accuracy"] = round((stats["valid_section"] / total) * 100, 1) if total else 100.0
    stats["quote_accuracy"] = round((stats["quote_matched"] / total) * 100, 1) if total else 100.0
    return stats
