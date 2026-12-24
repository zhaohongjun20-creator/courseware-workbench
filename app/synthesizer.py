"""Dual-engine study pack synthesizer: Local instant analyzer + LLM API + Antigravity handoff."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from app.parsers import encode_image_data_url

SYSTEM_PROMPT = """你是一位极擅长把枯燥课件讲透的金牌老师。
请根据提供的课件解析内容，严格输出一个合法的 JSON 对象（不要包裹在多余解释里），包含以下字段：
{
  "course_title": "课程/课件主题标题",
  "one_line_summary": "一句话讲清楚这份课件到底在解决什么问题",
  "difficulty": "入门 / 进阶 / 硬核",
  "estimated_study_minutes": 25,
  "outline": [
    {
      "section_title": "章节名称",
      "source_refs": ["PPT 第 1 页", "PPT 第 2 页"],
      "summary": "该章节核心脉络总结（2-3句）",
      "key_points": [
        {"point": "核心知识点", "importance": "high|medium", "pitfall": "常见易错点或考试陷阱（可为空字符串）"}
      ]
    }
  ],
  "plain_guide": [
    {
      "topic": "大白话精讲主题",
      "source_refs": ["PPT 第 3 页"],
      "intuition": "用生活类比或直觉把核心道理讲透，专门补齐课件跳步的地方",
      "steps": ["关键推导或理解步骤 1", "关键推导或理解步骤 2"],
      "takeaway": "记住这一句就够了"
    }
  ],
  "flashcards": [
    {
      "id": "fc-1",
      "front": "正面问题或核心概念",
      "back": "背面精炼答案（可带记忆口诀）",
      "tag": "所属章节",
      "source_ref": "PPT 第 2 页"
    }
  ],
  "quiz": [
    {
      "id": "q-1",
      "type": "mcq",
      "question": "题干",
      "options": ["选项A", "选项B", "选项C", "选项D"],
      "answer_index": 0,
      "answer_text": "标准答案说明",
      "explanation": "为什么选这个、其他选项错在哪里",
      "source_ref": "PPT 第 4 页"
    },
    {
      "id": "q-2",
      "type": "short",
      "question": "简答题题干",
      "options": [],
      "answer_index": -1,
      "answer_text": "参考答案要点（分点列出）",
      "explanation": "评分踩分点与思路提示",
      "source_ref": "PPT 第 5 页"
    }
  ],
  "mindmap": {
    "label": "核心主题",
    "children": [
      {
        "label": "一级分支",
        "children": [
          {"label": "二级要点", "children": []}
        ]
      }
    ]
  }
}

要求：
1. 必须忠实于课件真实内容，绝不编造课件没提到的虚假公式或结论；需要补充跳步解释时明确基于原课件逻辑。
2. 至少产出 6 张高质量闪卡、5 道自测题（含选择题和简答题）、清晰的分层思维导图。
3. 大白话精讲要真像好老师面对面讲解，少说套话，多给直觉类比、前置因果和避坑提醒。
4. 只输出纯 JSON，确保可被 json.loads 直接解析。
"""


def _extract_key_terms(text: str) -> list[tuple[str, str]]:
    """Extract (term, definition) pairs from colon/dash definitions in courseware text."""
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in text.splitlines():
        s = line.strip()
        if not s or len(s) < 6:
            continue
        s = re.sub(r"^([-*•·▪▸●]|\d+[.)、])\s*", "", s)
        m = re.match(r"^([^：:]{2,26})[：:]\s*(.{6,180})$", s)
        if m:
            term = m.group(1).strip()
            defn = m.group(2).strip()
            if term not in seen and not term.startswith(("http", "第")):
                seen.add(term)
                pairs.append((term, defn))
    return pairs


def _clean_snippet(text: str, limit: int = 160) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


def synthesize_local(parsed: dict[str, Any], job_title: str = "") -> dict[str, Any]:
    """Deterministic zero-API study pack built directly from parsed courseware structure."""
    blocks: list[dict[str, Any]] = parsed.get("blocks", [])
    files = parsed.get("files", [])
    default_title = job_title or (
        Path(files[0]["filename"]).stem if files else "未命名课件"
    )
    if blocks and blocks[0].get("title") and len(blocks[0]["title"]) >= 3 and not job_title:
        default_title = blocks[0]["title"][:50]

    # Group blocks into outline sections (merge up to 2 short consecutive blocks if many pages).
    outline: list[dict[str, Any]] = []
    plain_guide: list[dict[str, Any]] = []
    flashcards: list[dict[str, Any]] = []
    quiz: list[dict[str, Any]] = []
    mindmap_children: list[dict[str, Any]] = []

    all_terms: list[tuple[str, str, str]] = []

    for idx, b in enumerate(blocks):
        title = (b.get("title") or b.get("label") or f"第 {idx + 1} 节").strip()
        label = b.get("label") or f"第 {idx + 1} 节"
        text = (b.get("text") or "").strip()
        notes = (b.get("notes") or "").strip()
        combined = "\n".join(x for x in [text, notes] if x)
        bullets = [x for x in (b.get("bullets") or []) if x != title]

        terms = _extract_key_terms(combined)
        for t, d in terms:
            all_terms.append((t, d, label))

        key_points: list[dict[str, str]] = []
        for t, d in terms[:4]:
            key_points.append(
                {
                    "point": f"{t}：{d}",
                    "importance": "high",
                    "pitfall": "注意准确区分定义条件与适用边界，避免只背名词不记前提。",
                }
            )
        for bl in bullets:
            if len(key_points) >= 5:
                break
            if any(bl in kp["point"] for kp in key_points):
                continue
            key_points.append(
                {
                    "point": _clean_snippet(bl, 120),
                    "importance": "high" if len(key_points) < 2 else "medium",
                    "pitfall": "",
                }
            )
        if not key_points:
            if b.get("needs_vision"):
                key_points.append(
                    {
                        "point": "该页以图片/板书为主，已保存页面缩略图；配置视觉模型或投喂 Antigravity 可直接识图展开。",
                        "importance": "medium",
                        "pitfall": "图片页容易遗漏图注和公式条件，复习时务必结合原图核对。",
                    }
                )
            else:
                key_points.append(
                    {
                        "point": _clean_snippet(combined or title, 120),
                        "importance": "medium",
                        "pitfall": "",
                    }
                )

        summary_src = bullets[0] if bullets else combined
        sec_summary = (
            _clean_snippet(summary_src, 150)
            if summary_src
            else f"围绕「{title}」展开的核心要点与结构整理。"
        )
        if notes:
            sec_summary = f"{sec_summary}（含讲师备注：{_clean_snippet(notes, 80)}）"

        outline.append(
            {
                "section_title": title,
                "source_refs": [label],
                "summary": sec_summary,
                "key_points": key_points,
            }
        )

        # Plain-language guide entry for content-bearing blocks (cap at 12 for readability).
        if len(plain_guide) < 12:
            steps = [_clean_snippet(kp["point"], 110) for kp in key_points[:4]]
            intuition = (
                f"这一部分的核心是把「{title}」讲明白。"
                + (
                    f"先抓住最关键的一句：{_clean_snippet(notes or bullets[0] if (notes or bullets) else combined, 130)}"
                    if (notes or bullets or combined)
                    else "建议结合原页配图梳理前后因果关系。"
                )
            )
            plain_guide.append(
                {
                    "topic": title,
                    "source_refs": [label],
                    "intuition": intuition,
                    "steps": steps or ["先通读原页标题与核心概念，再把定义拆成「前提 + 结论」。"],
                    "takeaway": f"复述「{title}」时，至少要讲清它的核心定义与 1 个典型应用场景。",
                }
            )

        # Mindmap branch (cap at 10 branches, 4 children each).
        if len(mindmap_children) < 10:
            leaf_nodes = [
                {"label": _clean_snippet(kp["point"], 34), "children": []}
                for kp in key_points[:4]
            ]
            mindmap_children.append({"label": _clean_snippet(title, 28), "children": leaf_nodes})

    # Build flashcards from extracted terms first, then section summaries.
    for t, d, ref in all_terms[:10]:
        flashcards.append(
            {
                "id": f"fc-{len(flashcards) + 1}",
                "front": f"什么是「{t}」？核心含义是什么？",
                "back": d,
                "tag": ref,
                "source_ref": ref,
            }
        )

    for sec in outline:
        if len(flashcards) >= 10:
            break
        ref = sec["source_refs"][0] if sec["source_refs"] else ""
        pts = "；".join(kp["point"] for kp in sec["key_points"][:2])
        flashcards.append(
            {
                "id": f"fc-{len(flashcards) + 1}",
                "front": f"请梳理「{sec['section_title']}」的核心要点",
                "back": pts or sec["summary"],
                "tag": sec["section_title"][:16],
                "source_ref": ref,
            }
        )

    # Build quiz: MCQs from terms (with real distractors from other terms/points) + short answers.
    distractor_pool = [d for _, d, _ in all_terms] + [
        kp["point"] for sec in outline for kp in sec["key_points"]
    ]
    distractor_pool = [_clean_snippet(x, 72) for x in distractor_pool if len(x.strip()) >= 8]

    for i, (t, d, ref) in enumerate(all_terms[:4]):
        correct = _clean_snippet(d, 72)
        others = [x for x in distractor_pool if x != correct and t not in x]
        unique_others: list[str] = []
        for o in others:
            if o not in unique_others:
                unique_others.append(o)
            if len(unique_others) == 3:
                break
        fallback_distractors = [
            "仅作为辅助格式规范，不参与核心流程决策",
            "与当前主题无关的历史遗留定义",
            "只在离线静态存储阶段生效，不影响运行结果",
        ]
        while len(unique_others) < 3:
            unique_others.append(fallback_distractors[len(unique_others)])

        answer_index = i % 4
        options = unique_others[:answer_index] + [correct] + unique_others[answer_index:]
        quiz.append(
            {
                "id": f"q-{len(quiz) + 1}",
                "type": "mcq",
                "question": f"关于「{t}」，以下表述最符合课件内容的是？",
                "options": options,
                "answer_index": answer_index,
                "answer_text": correct,
                "explanation": f"依据 {ref} 原文：「{t}」的核心说明为：{d}",
                "source_ref": ref,
            }
        )

    for sec in outline[:3]:
        if len(quiz) >= 6:
            break
        ref = sec["source_refs"][0] if sec["source_refs"] else ""
        pts = "\n".join(f"- {kp['point']}" for kp in sec["key_points"][:3])
        quiz.append(
            {
                "id": f"q-{len(quiz) + 1}",
                "type": "short",
                "question": f"请用自己的话总结「{sec['section_title']}」的关键内容，并指出最容易忽略的细节。",
                "options": [],
                "answer_index": -1,
                "answer_text": pts or sec["summary"],
                "explanation": f"答出上述要点并能串联前后逻辑即可拿满分（参考 {ref}）。",
                "source_ref": ref,
            }
        )

    total_chars = parsed.get("stats", {}).get("total_chars", 0)
    est_minutes = max(8, min(90, int(len(blocks) * 2.5 + total_chars / 600)))

    return {
        "engine": "local",
        "course_title": default_title,
        "one_line_summary": (
            f"共解析 {parsed['stats']['file_count']} 份课件、{parsed['stats']['block_count']} 页/节"
            f"（提取 {total_chars} 字），已生成结构化大纲、大白话导读、{len(flashcards)} 张闪卡、{len(quiz)} 道自测题与思维导图。"
        ),
        "difficulty": "进阶" if len(blocks) >= 10 else "入门",
        "estimated_study_minutes": est_minutes,
        "outline": outline,
        "plain_guide": plain_guide,
        "flashcards": flashcards,
        "quiz": quiz,
        "mindmap": {
            "label": _clean_snippet(default_title, 26),
            "children": mindmap_children or [{"label": "待补充内容", "children": []}],
        },
    }


def build_handoff_prompt(parsed: dict[str, Any], job_dir: Path, job_title: str) -> str:
    """Generate a ready-to-paste Antigravity prompt so users can get deep AI synthesis with zero API keys."""
    source_json_path = job_dir / "parsed_source.json"
    output_json_path = job_dir / "study_pack.json"
    vision_files = [
        str(job_dir / b["image_path_rel"])
        for b in parsed.get("blocks", [])
        if b.get("image_path_rel")
    ]
    vision_note = ""
    if vision_files:
        listed = "\n".join(f"  - {p}" for p in vision_files[:12])
        vision_note = f"\n其中包含以下图片/扫描页缩略图，请用 read_file 一起看图识别：\n{listed}\n"

    return (
        f"请帮我把这份课件做一次高质量深度精讲，并直接把结果写入工作台的 `study_pack.json`：\n\n"
        f"- 课件标题：{job_title}\n"
        f"- 已解析源文件：`{source_json_path}`（共 {parsed['stats']['file_count']} 份文件 / {parsed['stats']['block_count']} 页）\n"
        f"- 目标输出路径：`{output_json_path}`\n"
        f"{vision_note}\n"
        f"请严格按下面 JSON 结构覆盖写入 `{output_json_path}`（写入后我在本地工作台点一下「刷新任务」就能直接交互学习与导出）：\n"
        f"- `engine`: \"antigravity\"\n"
        f"- `course_title`, `one_line_summary`, `difficulty`, `estimated_study_minutes`\n"
        f"- `outline`: 每章含 `section_title`, `source_refs`, `summary`, `key_points[{{point, importance, pitfall}}]`\n"
        f"- `plain_guide`: 大白话精讲（把课件跳步的地方补齐讲透），每条含 `topic`, `source_refs`, `intuition`, `steps[]`, `takeaway`\n"
        f"- `flashcards`: 至少 8 张高质量复习闪卡 `{{id, front, back, tag, source_ref}}`\n"
        f"- `quiz`: 至少 6 道自测题（含 `mcq` 选择题和 `short` 简答题），带标准答案与错因解析\n"
        f"- `mindmap`: 完整树形结构 `{{label, children: [...]}}`\n"
    )


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("模型返回内容中未找到合法 JSON 对象")
    return json.loads(cleaned[start : end + 1])


def normalize_study_pack(data: dict[str, Any], engine: str = "llm") -> dict[str, Any]:
    """Validate and normalize study_pack JSON so UI and exporters never crash on missing keys."""
    if not isinstance(data, dict):
        raise ValueError("study_pack 必须是 JSON 对象")

    outline = data.get("outline") if isinstance(data.get("outline"), list) else []
    plain_guide = data.get("plain_guide") if isinstance(data.get("plain_guide"), list) else []
    flashcards = data.get("flashcards") if isinstance(data.get("flashcards"), list) else []
    quiz = data.get("quiz") if isinstance(data.get("quiz"), list) else []
    mindmap = data.get("mindmap") if isinstance(data.get("mindmap"), dict) else {"label": "知识导图", "children": []}

    norm_flashcards = []
    for idx, fc in enumerate(flashcards):
        if not isinstance(fc, dict):
            continue
        norm_flashcards.append(
            {
                "id": str(fc.get("id") or f"fc-{idx + 1}"),
                "front": str(fc.get("front") or "").strip(),
                "back": str(fc.get("back") or "").strip(),
                "tag": str(fc.get("tag") or "核心概念").strip(),
                "source_ref": str(fc.get("source_ref") or "").strip(),
            }
        )

    norm_quiz = []
    for idx, q in enumerate(quiz):
        if not isinstance(q, dict):
            continue
        q_type = str(q.get("type") or ("mcq" if q.get("options") else "short")).lower()
        options = [str(o) for o in q.get("options", [])] if isinstance(q.get("options"), list) else []
        try:
            ans_idx = int(q.get("answer_index", 0 if q_type == "mcq" else -1))
        except (TypeError, ValueError):
            ans_idx = 0 if q_type == "mcq" else -1
        norm_quiz.append(
            {
                "id": str(q.get("id") or f"q-{idx + 1}"),
                "type": "mcq" if q_type == "mcq" and options else "short",
                "question": str(q.get("question") or "").strip(),
                "options": options,
                "answer_index": ans_idx if (q_type == "mcq" and 0 <= ans_idx < len(options)) else (-1 if q_type != "mcq" else 0),
                "answer_text": str(q.get("answer_text") or (options[ans_idx] if 0 <= ans_idx < len(options) else "")).strip(),
                "explanation": str(q.get("explanation") or "").strip(),
                "source_ref": str(q.get("source_ref") or "").strip(),
            }
        )

    return {
        "engine": str(data.get("engine") or engine),
        "course_title": str(data.get("course_title") or "未命名课件").strip(),
        "one_line_summary": str(data.get("one_line_summary") or "").strip(),
        "difficulty": str(data.get("difficulty") or "进阶").strip(),
        "estimated_study_minutes": int(data.get("estimated_study_minutes") or 20),
        "outline": outline,
        "plain_guide": plain_guide,
        "flashcards": norm_flashcards,
        "quiz": norm_quiz,
        "mindmap": mindmap,
    }


def synthesize_via_llm(
    parsed: dict[str, Any],
    job_dir: Path,
    settings: dict[str, Any],
    custom_focus: str = "",
) -> dict[str, Any]:
    """Call an OpenAI-compatible Chat Completions endpoint (OpenAI / DeepSeek / Gemini / Ollama)."""
    base_url = str(settings.get("base_url") or "").strip().rstrip("/")
    api_key = str(settings.get("api_key") or "").strip()
    model = str(settings.get("model") or "").strip()
    use_vision = bool(settings.get("enable_vision", True))

    if not base_url or not model:
        raise ValueError("请先在「模型设置」中填写 API Base URL 和模型名称（本地 Ollama 可不填 Key）。")

    blocks = parsed.get("blocks", [])
    text_parts: list[str] = []
    for b in blocks:
        header = f"=== [{b['label']}] {b['title']} ({b['source_file']}) ==="
        body = b.get("text", "")
        notes = f"\n[讲师备注] {b['notes']}" if b.get("notes") else ""
        text_parts.append(f"{header}\n{body}{notes}")

    joined_source = "\n\n".join(text_parts)
    if len(joined_source) > 48000:
        joined_source = joined_source[:48000] + "\n\n[注：课件内容较长，已按前 48000 字符截断]"

    user_instruction = (
        f"以下是解析后的课件内容，请按要求输出完整学习包的纯 JSON。\n"
        + (f"用户额外重点要求：{custom_focus}\n" if custom_focus.strip() else "")
        + f"\n{joined_source}"
    )

    vision_images: list[str] = []
    if use_vision:
        for b in blocks:
            rel = b.get("image_path_rel")
            if rel and len(vision_images) < 6:
                img_path = job_dir / rel
                if img_path.exists():
                    vision_images.append(encode_image_data_url(img_path))

    if vision_images:
        user_content: Any = [{"type": "text", "text": user_instruction}]
        for data_url in vision_images:
            user_content.append({"type": "image_url", "image_url": {"url": data_url}})
    else:
        user_content = user_instruction

    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.3,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
    }

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw_resp = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"模型接口返回 HTTP {exc.code}：{err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接到模型接口 {endpoint}：{exc.reason}") from exc

    parsed_resp = json.loads(raw_resp)
    choices = parsed_resp.get("choices") or []
    if not choices:
        raise RuntimeError("模型返回结果缺少 choices 字段")
    content = choices[0].get("message", {}).get("content", "")
    if isinstance(content, list):
        content = "\n".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    study_data = _extract_json_object(str(content))
    return normalize_study_pack(study_data, engine=f"llm:{model}")
