"""Markdown and standalone interactive HTML exporters with strict XSS escaping."""

from __future__ import annotations

import html
import json
from typing import Any


def _safe_json_for_script(obj: Any) -> str:
    """Serialize JSON safely for embedding inside an HTML <script type="application/json"> tag."""
    raw = json.dumps(obj, ensure_ascii=False)
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _mermaid_lines(node: dict[str, Any], depth: int = 1) -> list[str]:
    indent = "  " * depth
    label = str(node.get("label") or "").replace("\n", " ").replace('"', "'").strip()
    lines = [f"{indent}{label}"]
    for child in node.get("children") or []:
        if isinstance(child, dict):
            lines.extend(_mermaid_lines(child, depth + 1))
    return lines


def export_markdown(study_pack: dict[str, Any], parsed: dict[str, Any] | None = None) -> str:
    title = study_pack.get("course_title") or "课件学习包"
    summary = study_pack.get("one_line_summary") or ""
    difficulty = study_pack.get("difficulty") or "进阶"
    est_min = study_pack.get("estimated_study_minutes") or 20

    lines: list[str] = [
        f"# {title}",
        "",
        f"> **一句话总结**：{summary}",
        f"> **难度**：{difficulty} ｜ **建议复习时长**：约 {est_min} 分钟",
        "",
    ]

    if parsed and parsed.get("files"):
        file_list = "、".join(f["filename"] for f in parsed["files"])
        lines.extend([f"**来源课件**：{file_list}", ""])

    lines.append("## 一、结构化知识大纲与考点")
    lines.append("")
    for idx, sec in enumerate(study_pack.get("outline") or [], start=1):
        refs = "、".join(sec.get("source_refs") or [])
        ref_tag = f"（{refs}）" if refs else ""
        lines.append(f"### {idx}. {sec.get('section_title', '')}{ref_tag}")
        if sec.get("summary"):
            lines.append(f"{sec['summary']}")
        lines.append("")
        for kp in sec.get("key_points") or []:
            mark = "【重点】" if kp.get("importance") == "high" else "【要点】"
            lines.append(f"- {mark} {kp.get('point', '')}")
            if kp.get("pitfall"):
                lines.append(f"  - 易错提醒：{kp['pitfall']}")
        lines.append("")

    lines.append("## 二、大白话精讲笔记")
    lines.append("")
    for idx, item in enumerate(study_pack.get("plain_guide") or [], start=1):
        refs = "、".join(item.get("source_refs") or [])
        lines.append(f"### {idx}. {item.get('topic', '')}" + (f"（{refs}）" if refs else ""))
        if item.get("intuition"):
            lines.append(f"**直觉理解**：{item['intuition']}")
            lines.append("")
        steps = item.get("steps") or []
        if steps:
            lines.append("**拆解步骤**：")
            for s_idx, step in enumerate(steps, start=1):
                lines.append(f"{s_idx}. {step}")
            lines.append("")
        if item.get("takeaway"):
            lines.append(f"> **一句话带走**：{item['takeaway']}")
            lines.append("")

    lines.append("## 三、复习闪卡")
    lines.append("")
    for idx, fc in enumerate(study_pack.get("flashcards") or [], start=1):
        lines.append(f"- **Q{idx}**：{fc.get('front', '')}")
        lines.append(f"  - **A**：{fc.get('back', '')}")
    lines.append("")

    lines.append("## 四、自测题与解析")
    lines.append("")
    for idx, q in enumerate(study_pack.get("quiz") or [], start=1):
        lines.append(f"### 第 {idx} 题：{q.get('question', '')}")
        if q.get("type") == "mcq":
            for o_idx, opt in enumerate(q.get("options") or []):
                letter = chr(65 + o_idx)
                lines.append(f"- {letter}. {opt}")
            ans_idx = int(q.get("answer_index", 0))
            ans_letter = chr(65 + ans_idx) if 0 <= ans_idx < 26 else ""
            lines.append("")
            lines.append(f"**参考答案**：{ans_letter}. {q.get('answer_text', '')}")
        else:
            lines.append("")
            lines.append(f"**参考答案**：\n{q.get('answer_text', '')}")
        if q.get("explanation"):
            lines.append(f"**解析**：{q['explanation']}")
        lines.append("")

    mindmap = study_pack.get("mindmap")
    if isinstance(mindmap, dict) and mindmap.get("label"):
        lines.append("## 五、思维导图（Mermaid）")
        lines.append("")
        lines.append("```mermaid")
        lines.append("mindmap")
        root_label = str(mindmap.get("label", "主题")).replace("\n", " ").replace('"', "'")
        lines.append(f"  root(({root_label}))")
        for child in mindmap.get("children") or []:
            if isinstance(child, dict):
                lines.extend(_mermaid_lines(child, depth=2))
        lines.append("```")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def export_standalone_html(study_pack: dict[str, Any], parsed: dict[str, Any] | None = None) -> str:
    """Export a completely self-contained offline interactive HTML study sheet."""
    title_esc = html.escape(str(study_pack.get("course_title") or "课件复习网页"))
    summary_esc = html.escape(str(study_pack.get("one_line_summary") or ""))
    diff_esc = html.escape(str(study_pack.get("difficulty") or "进阶"))
    est_min = int(study_pack.get("estimated_study_minutes") or 20)
    files_str = ""
    if parsed and parsed.get("files"):
        files_str = html.escape(" · ".join(str(f.get("filename", "")) for f in parsed["files"]))

    embedded_json = _safe_json_for_script(study_pack)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="color-scheme" content="light dark">
<title>{title_esc} - 交互复习页</title>
<style>
:root {{
  color-scheme: light dark;
  --bg: light-dark(#f8f9fb, #0f141c);
  --surface: light-dark(#ffffff, #171e29);
  --subtle: light-dark(#eef2f7, #1f2937);
  --border: light-dark(#d9e1ec, #2c384a);
  --text: light-dark(#111827, #f3f6fb);
  --muted: light-dark(#526071, #9aa8bc);
  --accent: light-dark(#1d4ed8, #60a5fa);
  --accent-soft: light-dark(#e8f0fe, #1c2d4a);
  --ok: light-dark(#15803d, #4ade80);
  --warn: light-dark(#b45309, #fbbf24);
  --bad: light-dark(#b91c1c, #f87171);
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: "Inter", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
  font-size: 15px;
  line-height: 1.65;
  font-variant-numeric: tabular-nums;
}}
.page {{
  max-width: 1020px;
  margin: 0 auto;
  padding: 28px 20px 64px;
}}
header {{
  border-bottom: 1px solid var(--border);
  padding-bottom: 20px;
  margin-bottom: 24px;
}}
h1 {{
  margin: 0 0 8px;
  font-size: clamp(1.6rem, 3vw, 2.2rem);
  letter-spacing: -0.02em;
  line-height: 1.25;
}}
.meta {{
  color: var(--muted);
  font-size: 0.875rem;
  margin: 6px 0 0;
}}
.tabs {{
  display: flex;
  gap: 8px;
  border-bottom: 1px solid var(--border);
  margin-bottom: 24px;
  overflow-x: auto;
}}
.tab {{
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--muted);
  font: inherit;
  font-weight: 600;
  padding: 10px 14px;
  border-bottom: 2px solid transparent;
  cursor: pointer;
  white-space: nowrap;
  transition: color 160ms ease-out, border-color 160ms ease-out;
}}
.tab[aria-selected="true"] {{
  color: var(--accent);
  border-bottom-color: var(--accent);
}}
.panel {{ display: none; }}
.panel.active {{ display: block; }}
.block {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 18px 20px;
  margin-bottom: 16px;
}}
.block h2 {{
  margin: 0 0 8px;
  font-size: 1.125rem;
}}
.muted {{ color: var(--muted); font-size: 0.875rem; }}
ul.kp-list {{ margin: 10px 0 0; padding-left: 20px; }}
ul.kp-list li {{ margin-bottom: 8px; }}
.pitfall {{
  display: block;
  margin-top: 4px;
  color: var(--warn);
  font-size: 0.875rem;
}}
.takeaway {{
  margin-top: 12px;
  padding: 10px 14px;
  border-left: 3px solid var(--accent);
  background: var(--accent-soft);
  border-radius: 0 8px 8px 0;
  font-weight: 500;
}}
.fc-stage {{
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 16px;
}}
.fc-card {{
  width: 100%;
  max-width: 680px;
  min-height: 240px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 28px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  cursor: pointer;
  transition: border-color 180ms ease-out, transform 180ms ease-out;
}}
.fc-card:hover {{ border-color: var(--accent); transform: translateY(-1px); }}
.fc-body {{ font-size: 1.125rem; font-weight: 600; margin: 18px 0; white-space: pre-wrap; }}
.fc-controls {{ display: flex; gap: 10px; align-items: center; }}
.btn {{
  appearance: none;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  font: inherit;
  font-size: 0.875rem;
  font-weight: 600;
  padding: 8px 14px;
  border-radius: 8px;
  cursor: pointer;
  transition: background-color 150ms ease-out, border-color 150ms ease-out;
}}
.btn:hover {{ border-color: var(--accent); background: var(--subtle); }}
.btn.primary {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
.opt-list {{ display: flex; flex-direction: column; gap: 8px; margin-top: 12px; }}
.opt-btn {{
  text-align: left;
  padding: 10px 14px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--subtle);
  color: var(--text);
  font: inherit;
  cursor: pointer;
}}
.opt-btn.selected {{ border-color: var(--accent); background: var(--accent-soft); }}
.opt-btn.correct {{ border-color: var(--ok); }}
.opt-btn.wrong {{ border-color: var(--bad); }}
.explain {{
  margin-top: 12px;
  padding: 10px 14px;
  border-radius: 8px;
  background: var(--subtle);
  font-size: 0.875rem;
  white-space: pre-wrap;
}}
.mindmap-box {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  overflow: auto;
  padding: 16px;
}}
@media (prefers-reduced-motion: reduce) {{
  *, *::before, *::after {{ transition: none !important; }}
}}
</style>
</head>
<body>
<div class="page">
  <header>
    <h1>{title_esc}</h1>
    <p>{summary_esc}</p>
    <p class="meta">难度：{diff_esc} · 建议复习约 {est_min} 分钟{(' · 来源：' + files_str) if files_str else ''}</p>
  </header>

  <div class="tabs" role="tablist" aria-label="学习模块">
    <button class="tab" role="tab" aria-selected="true" data-tab="outline">知识大纲与考点</button>
    <button class="tab" role="tab" aria-selected="false" data-tab="guide">大白话精讲</button>
    <button class="tab" role="tab" aria-selected="false" data-tab="flashcards">复习闪卡</button>
    <button class="tab" role="tab" aria-selected="false" data-tab="quiz">交互自测</button>
    <button class="tab" role="tab" aria-selected="false" data-tab="mindmap">思维导图</button>
  </div>

  <section id="panel-outline" class="panel active"></section>
  <section id="panel-guide" class="panel"></section>
  <section id="panel-flashcards" class="panel"></section>
  <section id="panel-quiz" class="panel"></section>
  <section id="panel-mindmap" class="panel"></section>
</div>

<script id="study-data" type="application/json">{embedded_json}</script>
<script>
(() => {{
  const data = JSON.parse(document.getElementById('study-data').textContent);

  function el(tag, cls, text) {{
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }}

  // Tabs
  document.querySelectorAll('.tab').forEach((btn) => {{
    btn.addEventListener('click', () => {{
      const name = btn.dataset.tab;
      document.querySelectorAll('.tab').forEach((b) => b.setAttribute('aria-selected', String(b === btn)));
      document.querySelectorAll('.panel').forEach((p) => p.classList.toggle('active', p.id === 'panel-' + name));
    }});
  }});

  // Outline
  const pOutline = document.getElementById('panel-outline');
  (data.outline || []).forEach((sec) => {{
    const box = el('article', 'block');
    box.appendChild(el('h2', '', sec.section_title || '未命名章节'));
    if (sec.source_refs && sec.source_refs.length) {{
      box.appendChild(el('div', 'muted', '原课件对应：' + sec.source_refs.join('、')));
    }}
    if (sec.summary) box.appendChild(el('p', '', sec.summary));
    const ul = el('ul', 'kp-list');
    (sec.key_points || []).forEach((kp) => {{
      const li = el('li', '');
      const prefix = kp.importance === 'high' ? '【核心】' : '【要点】';
      li.appendChild(el('span', '', prefix + (kp.point || '')));
      if (kp.pitfall) li.appendChild(el('span', 'pitfall', '易错点：' + kp.pitfall));
      ul.appendChild(li);
    }});
    box.appendChild(ul);
    pOutline.appendChild(box);
  }});

  // Plain guide
  const pGuide = document.getElementById('panel-guide');
  (data.plain_guide || []).forEach((item) => {{
    const box = el('article', 'block');
    box.appendChild(el('h2', '', item.topic || '主题'));
    if (item.source_refs && item.source_refs.length) {{
      box.appendChild(el('div', 'muted', '出处：' + item.source_refs.join('、')));
    }}
    if (item.intuition) box.appendChild(el('p', '', item.intuition));
    if (item.steps && item.steps.length) {{
      const ol = el('ol', 'kp-list');
      item.steps.forEach((st) => ol.appendChild(el('li', '', st)));
      box.appendChild(ol);
    }}
    if (item.takeaway) box.appendChild(el('div', 'takeaway', '记住这一句：' + item.takeaway));
    pGuide.appendChild(box);
  }});

  // Flashcards
  const pFc = document.getElementById('panel-flashcards');
  const cards = data.flashcards || [];
  let fcIndex = 0;
  let fcFlipped = false;
  function renderFc() {{
    pFc.replaceChildren();
    if (!cards.length) {{
      pFc.appendChild(el('p', 'muted', '暂无闪卡。'));
      return;
    }}
    const cur = cards[fcIndex];
    const stage = el('div', 'fc-stage');
    const card = el('div', 'fc-card');
    card.appendChild(el('div', 'muted', (fcFlipped ? '背面 · 答案解析' : '正面 · 点击翻面') + '  (' + (fcIndex + 1) + ' / ' + cards.length + ')'));
    card.appendChild(el('div', 'fc-body', fcFlipped ? cur.back : cur.front));
    card.appendChild(el('div', 'muted', [cur.tag, cur.source_ref].filter(Boolean).join(' · ')));
    card.addEventListener('click', () => {{ fcFlipped = !fcFlipped; renderFc(); }});
    const ctrls = el('div', 'fc-controls');
    const prev = el('button', 'btn', '上一张');
    const flip = el('button', 'btn primary', fcFlipped ? '看问题' : '翻看答案');
    const next = el('button', 'btn', '下一张');
    prev.addEventListener('click', () => {{ fcIndex = (fcIndex - 1 + cards.length) % cards.length; fcFlipped = false; renderFc(); }});
    flip.addEventListener('click', () => {{ fcFlipped = !fcFlipped; renderFc(); }});
    next.addEventListener('click', () => {{ fcIndex = (fcIndex + 1) % cards.length; fcFlipped = false; renderFc(); }});
    ctrls.append(prev, flip, next);
    stage.append(card, ctrls);
    pFc.appendChild(stage);
  }}
  renderFc();

  // Quiz
  const pQuiz = document.getElementById('panel-quiz');
  const questions = data.quiz || [];
  const answers = {{}};
  let submitted = false;
  function renderQuiz() {{
    pQuiz.replaceChildren();
    questions.forEach((q, idx) => {{
      const box = el('article', 'block');
      box.appendChild(el('h2', '', (idx + 1) + '. ' + q.question));
      if (q.type === 'mcq') {{
        const list = el('div', 'opt-list');
        (q.options || []).forEach((opt, oi) => {{
          let cls = 'opt-btn';
          if (answers[q.id] === oi) cls += ' selected';
          if (submitted) {{
            if (oi === q.answer_index) cls += ' correct';
            else if (answers[q.id] === oi) cls += ' wrong';
          }}
          const btn = el('button', cls, String.fromCharCode(65 + oi) + '. ' + opt);
          btn.addEventListener('click', () => {{
            if (submitted) return;
            answers[q.id] = oi;
            renderQuiz();
          }});
          list.appendChild(btn);
        }});
        box.appendChild(list);
      }} else {{
        const toggle = el('button', 'btn', answers[q.id] ? '收起参考答案' : '查看参考答案');
        toggle.addEventListener('click', () => {{
          answers[q.id] = !answers[q.id];
          renderQuiz();
        }});
        box.appendChild(toggle);
      }}
      if ((q.type === 'mcq' && submitted) || (q.type === 'short' && answers[q.id])) {{
        const exp = el('div', 'explain', '参考答案：' + (q.answer_text || '') + (q.explanation ? '\\n解析：' + q.explanation : ''));
        box.appendChild(exp);
      }}
      pQuiz.appendChild(box);
    }});
    if (questions.some((q) => q.type === 'mcq')) {{
      const bar = el('div', 'fc-controls');
      const submitBtn = el('button', 'btn primary', submitted ? '重新自测' : '提交选择题并判分');
      submitBtn.addEventListener('click', () => {{
        if (submitted) {{
          Object.keys(answers).forEach((k) => delete answers[k]);
          submitted = false;
        }} else {{
          submitted = true;
        }}
        renderQuiz();
      }});
      bar.appendChild(submitBtn);
      if (submitted) {{
        const mcqs = questions.filter((q) => q.type === 'mcq');
        const ok = mcqs.filter((q) => answers[q.id] === q.answer_index).length;
        bar.appendChild(el('span', 'muted', '选择题得分：' + ok + ' / ' + mcqs.length));
      }}
      pQuiz.appendChild(bar);
    }}
  }}
  renderQuiz();

  // Mindmap SVG
  const pMap = document.getElementById('panel-mindmap');
  function renderMindmap(root) {{
    pMap.replaceChildren();
    const wrap = el('div', 'mindmap-box');
    const ns = 'http://www.w3.org/2000/svg';
    const nodes = [];
    const edges = [];
    const rowH = 38;
    const colW = 240;
    let leafY = 24;

    function layout(node, depth) {{
      const kids = Array.isArray(node.children) ? node.children : [];
      if (!kids.length) {{
        const y = leafY;
        leafY += rowH;
        const item = {{ label: String(node.label || ''), x: 20 + depth * colW, y, depth }};
        nodes.push(item);
        return item;
      }}
      const childItems = kids.map((c) => layout(c, depth + 1));
      const y = (childItems[0].y + childItems[childItems.length - 1].y) / 2;
      const item = {{ label: String(node.label || ''), x: 20 + depth * colW, y, depth }};
      nodes.push(item);
      childItems.forEach((ci) => edges.push([item, ci]));
      return item;
    }}
    layout(root || {{ label: '知识导图', children: [] }}, 0);

    const maxDepth = Math.max(...nodes.map((n) => n.depth), 1);
    const svgW = (maxDepth + 1) * colW + 80;
    const svgH = Math.max(260, leafY + 24);
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('width', String(svgW));
    svg.setAttribute('height', String(svgH));
    svg.setAttribute('viewBox', '0 0 ' + svgW + ' ' + svgH);

    edges.forEach(([a, b]) => {{
      const path = document.createElementNS(ns, 'path');
      const x1 = a.x + 190;
      const y1 = a.y + 14;
      const x2 = b.x;
      const y2 = b.y + 14;
      const mx = (x1 + x2) / 2;
      path.setAttribute('d', `M ${{x1}} ${{y1}} C ${{mx}} ${{y1}}, ${{mx}} ${{y2}}, ${{x2}} ${{y2}}`);
      path.setAttribute('fill', 'none');
      path.setAttribute('stroke', 'currentColor');
      path.setAttribute('stroke-opacity', '0.28');
      path.setAttribute('stroke-width', '1.6');
      svg.appendChild(path);
    }});

    nodes.forEach((n) => {{
      const g = document.createElementNS(ns, 'g');
      const rect = document.createElementNS(ns, 'rect');
      rect.setAttribute('x', String(n.x));
      rect.setAttribute('y', String(n.y));
      rect.setAttribute('width', '190');
      rect.setAttribute('height', '28');
      rect.setAttribute('rx', '6');
      rect.setAttribute('fill', n.depth === 0 ? 'var(--accent)' : 'var(--subtle)');
      rect.setAttribute('stroke', 'var(--border)');
      g.appendChild(rect);

      const txt = document.createElementNS(ns, 'text');
      txt.setAttribute('x', String(n.x + 10));
      txt.setAttribute('y', String(n.y + 19));
      txt.setAttribute('font-size', '12.5');
      txt.setAttribute('fill', n.depth === 0 ? '#ffffff' : 'var(--text)');
      txt.textContent = n.label.length > 16 ? n.label.slice(0, 15) + '…' : n.label;
      g.appendChild(txt);
      svg.appendChild(g);
    }});

    wrap.appendChild(svg);
    pMap.appendChild(wrap);
  }}
  renderMindmap(data.mindmap);
}})();
</script>
</body>
</html>
"""
