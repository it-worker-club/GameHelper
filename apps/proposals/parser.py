"""Markdown / 纯文本策划案解析与 [SEC-XX] 稳定段落锚定引擎。"""
import re
from typing import Dict, List, Optional, Tuple

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
MAX_SECTION_CHARS = 650


def detect_input_type(raw_text: str) -> str:
    """自动判断输入属于「一句话创意 (pitch)」还是「详细策划案 (gdd)」。"""
    cleaned = (raw_text or "").strip()
    if not cleaned:
        return "pitch"
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    has_heading = any(HEADING_RE.match(ln) for ln in lines)
    if has_heading:
        return "gdd"
    if len(cleaned) < 220 and len(lines) <= 2:
        return "pitch"
    return "gdd"


def _split_long_block(heading: str, body: str) -> List[Tuple[str, str]]:
    """若单个标题下文本过长，按自然段二次切块，确保引用定位颗粒度精准。"""
    body = body.strip()
    if len(body) <= MAX_SECTION_CHARS:
        return [(heading, body)]

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    if len(paragraphs) <= 1:
        return [(heading, body)]

    chunks: List[Tuple[str, str]] = []
    buf: List[str] = []
    buf_len = 0
    part_idx = 1

    for para in paragraphs:
        if buf and buf_len + len(para) + 2 > MAX_SECTION_CHARS:
            label = heading if part_idx == 1 else f"{heading}（续 {part_idx}）"
            chunks.append((label, "\n\n".join(buf)))
            buf = [para]
            buf_len = len(para)
            part_idx += 1
        else:
            buf.append(para)
            buf_len += len(para) + 2

    if buf:
        label = heading if part_idx == 1 else f"{heading}（续 {part_idx}）"
        chunks.append((label, "\n\n".join(buf)))
    return chunks


def anchor_document(
    raw_text: str,
    input_type: Optional[str] = None,
) -> Tuple[str, List[Dict[str, object]]]:
    """解析策划案并生成带稳定编号 [SEC-01] / [PITCH] 的锚定段落列表。"""
    cleaned = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    resolved_type = input_type if input_type in ("pitch", "gdd") else detect_input_type(cleaned)

    if not cleaned:
        return resolved_type, []

    if resolved_type == "pitch":
        return "pitch", [
            {
                "id": "PITCH",
                "heading": "一句话创意",
                "text": cleaned,
                "char_count": len(cleaned),
            }
        ]

    lines = cleaned.splitlines()
    raw_blocks: List[Tuple[str, List[str]]] = []
    current_heading: Optional[str] = None
    current_lines: List[str] = []

    has_any_heading = any(HEADING_RE.match(ln.strip()) for ln in lines)

    if has_any_heading:
        for line in lines:
            m = HEADING_RE.match(line.strip())
            if m:
                if current_heading is not None or any(l.strip() for l in current_lines):
                    body_text = "\n".join(current_lines).strip()
                    if body_text:
                        raw_blocks.append((current_heading or "概述", [body_text]))
                current_heading = m.group(2).strip()
                current_lines = []
            else:
                current_lines.append(line)

        if current_heading is not None or any(l.strip() for l in current_lines):
            body_text = "\n".join(current_lines).strip()
            if body_text:
                raw_blocks.append((current_heading or "补充说明", [body_text]))
            elif current_heading:
                raw_blocks.append((current_heading, [current_heading]))
    else:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
        for idx, para in enumerate(paragraphs, start=1):
            first_line = para.splitlines()[0].strip()
            inferred = first_line[:24] + ("…" if len(first_line) > 24 else "")
            if len(para.splitlines()) == 1 and len(first_line) <= 28:
                inferred = f"段落 {idx}"
            raw_blocks.append((inferred, [para]))

    # Flatten & split long blocks
    final_pairs: List[Tuple[str, str]] = []
    for heading, body_parts in raw_blocks:
        combined = "\n".join(body_parts).strip()
        if not combined:
            continue
        final_pairs.extend(_split_long_block(heading, combined))

    anchored: List[Dict[str, object]] = []
    for idx, (heading, text) in enumerate(final_pairs, start=1):
        anchored.append(
            {
                "id": f"SEC-{idx:02d}",
                "heading": heading,
                "text": text,
                "char_count": len(text),
            }
        )

    return resolved_type, anchored


def format_anchored_for_prompt(sections: List[Dict[str, object]]) -> str:
    """将锚定段落序列化为供 LLM 精确引用的带编号文本。"""
    if not sections:
        return "（无内容）"
    parts = []
    for sec in sections:
        sec_id = sec.get("id", "SEC-00")
        heading = sec.get("heading", "")
        text = sec.get("text", "")
        parts.append(f"[{sec_id}] {heading}\n{text}")
    return "\n\n".join(parts)
