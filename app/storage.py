"""Job storage, masked settings persistence, and built-in real PPTX demo fixture."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from pptx import Presentation

from app.parsers import parse_courseware_files
from app.synthesizer import (
    build_handoff_prompt,
    normalize_study_pack,
    synthesize_local,
    synthesize_via_llm,
)

DEFAULT_SETTINGS = {
    "base_url": "https://api.openai.com/v1",
    "api_key": "",
    "model": "gpt-4o-mini",
    "enable_vision": True,
    "auto_run_llm": False,
}


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _safe_filename(name: str) -> str:
    base = Path(name).name
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
    return cleaned or f"upload_{int(time.time())}.bin"


class WorkbenchStorage:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.jobs_dir = data_dir / "jobs"
        self.settings_path = data_dir / "settings.json"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    def _job_dir(self, job_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", job_id):
            raise ValueError("非法任务 ID")
        return self.jobs_dir / job_id

    def get_settings(self, masked: bool = True) -> dict[str, Any]:
        cfg = dict(DEFAULT_SETTINGS)
        if self.settings_path.exists():
            try:
                saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    cfg.update(saved)
            except json.JSONDecodeError:
                pass
        if masked:
            raw_key = str(cfg.get("api_key") or "")
            cfg["has_api_key"] = bool(raw_key)
            cfg["api_key_masked"] = (
                f"{raw_key[:4]}****{raw_key[-4:]}" if len(raw_key) >= 10 else ("****" if raw_key else "")
            )
            cfg.pop("api_key", None)
        return cfg

    def save_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        current = self.get_settings(masked=False)
        for field in ("base_url", "model", "enable_vision", "auto_run_llm"):
            if field in updates:
                current[field] = updates[field]
        if "api_key" in updates:
            new_key = str(updates["api_key"] or "").strip()
            if new_key and not new_key.startswith("****") and "****" not in new_key:
                current["api_key"] = new_key
            elif updates.get("clear_api_key"):
                current["api_key"] = ""
        elif updates.get("clear_api_key"):
            current["api_key"] = ""
        _atomic_write_json(self.settings_path, current)
        return self.get_settings(masked=True)

    def list_jobs(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if not self.jobs_dir.exists():
            return items
        for entry in self.jobs_dir.iterdir():
            meta_file = entry / "meta.json"
            if entry.is_dir() and meta_file.exists():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    items.append(meta)
                except json.JSONDecodeError:
                    continue
        items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
        return items

    def get_job(self, job_id: str) -> dict[str, Any]:
        jdir = self._job_dir(job_id)
        if not (jdir / "meta.json").exists():
            raise FileNotFoundError(f"找不到任务：{job_id}")
        meta = json.loads((jdir / "meta.json").read_text(encoding="utf-8"))
        parsed = json.loads((jdir / "parsed_source.json").read_text(encoding="utf-8"))
        study_pack = json.loads((jdir / "study_pack.json").read_text(encoding="utf-8"))
        handoff_path = jdir / "handoff_prompt.md"
        handoff_prompt = handoff_path.read_text(encoding="utf-8") if handoff_path.exists() else ""

        # Sync title/engine if user/Antigravity updated study_pack.json directly on disk.
        if (
            study_pack.get("course_title") != meta.get("title")
            or study_pack.get("engine") != meta.get("engine")
        ):
            meta["title"] = study_pack.get("course_title") or meta.get("title")
            meta["engine"] = study_pack.get("engine") or meta.get("engine")
            meta["updated_at"] = datetime.now().isoformat(timespec="seconds")
            _atomic_write_json(jdir / "meta.json", meta)

        return {
            "meta": meta,
            "parsed": parsed,
            "study_pack": study_pack,
            "handoff_prompt": handoff_prompt,
            "job_dir": str(jdir),
        }

    def create_job_from_uploads(
        self,
        uploaded_files: list[tuple[str, bytes]],
        title: str = "",
        mode: str = "auto",
        custom_focus: str = "",
    ) -> dict[str, Any]:
        if not uploaded_files:
            raise ValueError("请至少上传 1 份课件文件")

        job_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        jdir = self._job_dir(job_id)
        uploads_dir = jdir / "uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)

        saved_paths: list[Path] = []
        for idx, (orig_name, content) in enumerate(uploaded_files):
            safe_name = _safe_filename(orig_name)
            dest = uploads_dir / safe_name
            if dest.exists():
                dest = uploads_dir / f"{dest.stem}_{idx + 1}{dest.suffix}"
            dest.write_bytes(content)
            saved_paths.append(dest)

        parsed = parse_courseware_files(saved_paths, jdir)
        _atomic_write_json(jdir / "parsed_source.json", parsed)

        settings = self.get_settings(masked=False)
        use_llm = (mode == "llm") or (
            mode == "auto" and bool(settings.get("auto_run_llm")) and bool(settings.get("base_url")) and bool(settings.get("model"))
        )

        llm_error = ""
        if use_llm:
            try:
                study_pack = synthesize_via_llm(parsed, jdir, settings, custom_focus=custom_focus)
            except Exception as exc:
                llm_error = str(exc)
                study_pack = synthesize_local(parsed, job_title=title)
        else:
            study_pack = synthesize_local(parsed, job_title=title)

        if title.strip():
            study_pack["course_title"] = title.strip()

        _atomic_write_json(jdir / "study_pack.json", study_pack)

        handoff_prompt = build_handoff_prompt(parsed, jdir, study_pack["course_title"])
        (jdir / "handoff_prompt.md").write_text(handoff_prompt, encoding="utf-8")

        now_iso = datetime.now().isoformat(timespec="seconds")
        meta = {
            "id": job_id,
            "title": study_pack["course_title"],
            "engine": study_pack.get("engine", "local"),
            "file_count": parsed["stats"]["file_count"],
            "block_count": parsed["stats"]["block_count"],
            "total_chars": parsed["stats"]["total_chars"],
            "flashcard_count": len(study_pack.get("flashcards", [])),
            "quiz_count": len(study_pack.get("quiz", [])),
            "llm_error": llm_error,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        _atomic_write_json(jdir / "meta.json", meta)
        return self.get_job(job_id)

    def regenerate_job(self, job_id: str, mode: str = "llm", custom_focus: str = "") -> dict[str, Any]:
        jdir = self._job_dir(job_id)
        parsed = json.loads((jdir / "parsed_source.json").read_text(encoding="utf-8"))
        meta = json.loads((jdir / "meta.json").read_text(encoding="utf-8"))

        if mode == "llm":
            settings = self.get_settings(masked=False)
            study_pack = synthesize_via_llm(parsed, jdir, settings, custom_focus=custom_focus)
        else:
            study_pack = synthesize_local(parsed, job_title=meta.get("title", ""))

        _atomic_write_json(jdir / "study_pack.json", study_pack)
        meta["title"] = study_pack["course_title"]
        meta["engine"] = study_pack.get("engine", mode)
        meta["flashcard_count"] = len(study_pack.get("flashcards", []))
        meta["quiz_count"] = len(study_pack.get("quiz", []))
        meta["llm_error"] = ""
        meta["updated_at"] = datetime.now().isoformat(timespec="seconds")
        _atomic_write_json(jdir / "meta.json", meta)
        return self.get_job(job_id)

    def import_study_pack(self, job_id: str, raw_pack: dict[str, Any]) -> dict[str, Any]:
        jdir = self._job_dir(job_id)
        meta = json.loads((jdir / "meta.json").read_text(encoding="utf-8"))
        study_pack = normalize_study_pack(raw_pack, engine="imported")
        _atomic_write_json(jdir / "study_pack.json", study_pack)
        meta["title"] = study_pack["course_title"]
        meta["engine"] = study_pack["engine"]
        meta["flashcard_count"] = len(study_pack.get("flashcards", []))
        meta["quiz_count"] = len(study_pack.get("quiz", []))
        meta["llm_error"] = ""
        meta["updated_at"] = datetime.now().isoformat(timespec="seconds")
        _atomic_write_json(jdir / "meta.json", meta)
        return self.get_job(job_id)

    def delete_job(self, job_id: str) -> None:
        jdir = self._job_dir(job_id)
        if not jdir.exists():
            raise FileNotFoundError(f"找不到任务：{job_id}")
        shutil.rmtree(jdir)

    def resolve_thumbnail(self, job_id: str, rel_name: str) -> Path:
        jdir = self._job_dir(job_id)
        thumbs_root = (jdir / "thumbs").resolve()
        candidate = (thumbs_root / Path(rel_name).name).resolve()
        if thumbs_root not in candidate.parents or not candidate.exists():
            raise FileNotFoundError("找不到缩略图")
        return candidate

    def create_demo_job(self) -> dict[str, Any]:
        """Generate a real multi-slide PPTX courseware on the fly and run it through the full pipeline."""
        import io

        prs = Presentation()
        slides_data = [
            (
                "Transformer 与自注意力机制核心课",
                [
                    "课程目标：彻底搞懂为什么 Transformer 能取代 RNN 成为现代大模型底座",
                    "自注意力（Self-Attention）：让句子里的每个词都能直接向其他所有词查询上下文关联",
                    "并行计算优势：不再像 RNN 那样必须按时间步一个词一个词串行等待",
                ],
                "开场先问同学：为什么翻译长句子时 RNN 容易忘记开头的主语？这就是长程依赖瓶颈。",
            ),
            (
                "Q / K / V 三个矩阵到底怎么分工",
                [
                    "Query（查询向量）：当前这个词想知道什么信息，相当于图书馆检索条",
                    "Key（键向量）：每个词用来被匹配的内容标签，决定相关性高低",
                    "Value（值向量）：匹配成功之后真正被加权汇总带走的语义内容",
                    "缩放因子 √d_k：维度很大时点积值会爆炸，除以 √d_k 防止 Softmax 梯度消失",
                ],
                "考试高频易错点：很多人只背公式 QK^T/sqrt(d_k)，却说不清为什么要除以 sqrt(d_k)。",
            ),
            (
                "多头注意力与位置编码",
                [
                    "多头注意力（Multi-Head Attention）：把向量切分成多个子空间，同时关注语法指代、局部搭配和长程语义",
                    "位置编码（Positional Encoding）：自注意力本身对词序不敏感，必须显式注入位置信息",
                    "残差连接与 LayerNorm：缓解深层网络梯度消失，稳定每层特征分布",
                ],
                "记住对比：CNN 靠局部卷积核隐式带位置，RNN 靠顺序递推带位置，Transformer 必须外挂位置编码。",
            ),
            (
                "Encoder、Decoder 与现代大语言模型",
                [
                    "因果掩码（Causal Mask）：Decoder 预测下一个词时遮住未来位置，防止训练时偷看答案",
                    "KV Cache（键值缓存）：推理生成时缓存历史 token 的 Key 和 Value，避免重复计算",
                    "Decoder-only 架构：GPT、Gemini 等主流自回归大模型均基于带因果掩码的 Decoder 堆叠",
                ],
                "KV Cache 是工程面试必考题，用显存换算力，把生成复杂度从平方级降到线性。",
            ),
        ]

        layout = prs.slide_layouts[1]
        for title, bullets, note in slides_data:
            slide = prs.slides.add_slide(layout)
            slide.shapes.title.text = title
            tf = slide.placeholders[1].text_frame
            tf.clear()
            for i, b in enumerate(bullets):
                p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                p.text = b
            slide.notes_slide.notes_text_frame.text = note

        buf = io.BytesIO()
        prs.save(buf)
        return self.create_job_from_uploads(
            uploaded_files=[("示例课件_Transformer核心原理.pptx", buf.getvalue())],
            title="示例课件：Transformer 与自注意力核心原理",
            mode="local",
        )
