"""Multi-format courseware parsers for PDF, PPTX, DOCX, Markdown, TXT, and images."""

from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image
from docx import Document
from pptx import Presentation

SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".pptx",
    ".docx",
    ".md",
    ".markdown",
    ".txt",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
}

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


@dataclass
class PageBlock:
    index: int
    source_file: str
    source_type: str
    label: str
    title: str
    text: str
    notes: str = ""
    headings: list[str] = field(default_factory=list)
    bullets: list[str] = field(default_factory=list)
    tables: list[list[list[str]]] = field(default_factory=list)
    thumbnail_rel: str = ""
    image_path_rel: str = ""
    needs_vision: bool = False
    char_count: int = 0


def _clean_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_bullets_from_text(text: str) -> list[str]:
    bullets: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        cleaned = re.sub(r"^([-*•·▪▸●]|\d+[.)、])\s*", "", stripped)
        if len(cleaned) >= 4:
            bullets.append(cleaned)
    return bullets


def _save_thumbnail(img: Image.Image, out_path: Path, max_w: int = 720) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    copy = img.convert("RGB")
    if copy.width > max_w:
        ratio = max_w / float(copy.width)
        copy = copy.resize((max_w, max(1, int(copy.height * ratio))), Image.Resampling.LANCZOS)
    copy.save(out_path, format="PNG", optimize=True)


def parse_pdf(file_path: Path, thumbs_dir: Path, start_index: int) -> tuple[list[PageBlock], list[str]]:
    blocks: list[PageBlock] = []
    warnings: list[str] = []
    doc = pymupdf.open(str(file_path))
    try:
        for i, page in enumerate(doc):
            page_num = i + 1
            text_dict = page.get_text("dict")
            spans_info: list[tuple[float, str]] = []
            for b in text_dict.get("blocks", []):
                if b.get("type") != 0:
                    continue
                for line in b.get("lines", []):
                    line_txt = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
                    if not line_txt:
                        continue
                    max_size = max((float(s.get("size", 10.0)) for s in line.get("spans", [])), default=10.0)
                    spans_info.append((max_size, line_txt))

            full_text = _clean_text(page.get_text("text"))
            sizes = [sz for sz, _ in spans_info]
            median_size = sorted(sizes)[len(sizes) // 2] if sizes else 12.0
            headings = [
                txt for sz, txt in spans_info
                if sz >= median_size * 1.18 and 2 <= len(txt) <= 80
            ][:5]
            if not headings and spans_info:
                first_line = spans_info[0][1]
                if 2 <= len(first_line) <= 70:
                    headings = [first_line]

            title = headings[0] if headings else f"{file_path.stem} 第 {page_num} 页"
            thumb_name = f"p{start_index + len(blocks):03d}_{file_path.stem}_page{page_num}.png"
            thumb_name = re.sub(r"[^0-9A-Za-z._\u4e00-\u9fff-]", "_", thumb_name)
            thumb_path = thumbs_dir / thumb_name
            pix = page.get_pixmap(matrix=pymupdf.Matrix(1.2, 1.2), alpha=False)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            _save_thumbnail(img, thumb_path, max_w=720)

            needs_vision = len(full_text) < 25
            blocks.append(
                PageBlock(
                    index=start_index + len(blocks),
                    source_file=file_path.name,
                    source_type="pdf",
                    label=f"PDF 第 {page_num} 页",
                    title=title,
                    text=full_text,
                    headings=headings,
                    bullets=_extract_bullets_from_text(full_text)[:20],
                    thumbnail_rel=f"thumbs/{thumb_name}",
                    image_path_rel=f"thumbs/{thumb_name}" if needs_vision else "",
                    needs_vision=needs_vision,
                    char_count=len(full_text),
                )
            )
    finally:
        doc.close()

    scanned_count = sum(1 for b in blocks if b.needs_vision)
    if scanned_count:
        warnings.append(
            f"{file_path.name} 有 {scanned_count}/{len(blocks)} 页文字极少（疑似扫描/纯图页），已保留页面缩略图供视觉模型或 Antigravity 识图。"
        )
    return blocks, warnings


def parse_pptx(file_path: Path, start_index: int) -> tuple[list[PageBlock], list[str]]:
    blocks: list[PageBlock] = []
    warnings: list[str] = []
    prs = Presentation(str(file_path))
    image_slides = 0

    for i, slide in enumerate(prs.slides):
        slide_num = i + 1
        title = ""
        if slide.shapes.title and slide.shapes.title.text:
            title = _clean_text(slide.shapes.title.text).splitlines()[0]

        lines: list[str] = []
        bullets: list[str] = []
        tables: list[list[list[str]]] = []
        picture_count = 0

        for shape in slide.shapes:
            if shape.shape_type == 13:  # PICTURE
                picture_count += 1
            if shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    txt = _clean_text(p.text)
                    if not txt:
                        continue
                    lines.append(txt)
                    if txt != title and len(txt) >= 3:
                        bullets.append(txt)
            if shape.has_table:
                tbl: list[list[str]] = []
                for row in shape.table.rows:
                    row_vals = [_clean_text(cell.text) for cell in row.cells]
                    tbl.append(row_vals)
                    row_joined = " | ".join(v for v in row_vals if v)
                    if row_joined:
                        lines.append(row_joined)
                if tbl:
                    tables.append(tbl)

        notes = ""
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = _clean_text(slide.notes_slide.notes_text_frame.text)

        if not title:
            title = lines[0][:60] if lines else f"{file_path.stem} 幻灯片 {slide_num}"

        text_body = _clean_text("\n".join(lines))
        if picture_count > 0 and len(text_body) < 20:
            image_slides += 1

        blocks.append(
            PageBlock(
                index=start_index + len(blocks),
                source_file=file_path.name,
                source_type="pptx",
                label=f"PPT 第 {slide_num} 页",
                title=title,
                text=text_body,
                notes=notes,
                headings=[title] if title else [],
                bullets=bullets[:25],
                tables=tables,
                needs_vision=picture_count > 0 and len(text_body) < 20,
                char_count=len(text_body) + len(notes),
            )
        )

    if image_slides:
        warnings.append(
            f"{file_path.name} 有 {image_slides} 页以图片为主、文字很少，建议搭配视觉模型或在导出 PDF 后重新导入以获得逐页截图。"
        )
    return blocks, warnings


def parse_docx(file_path: Path, start_index: int) -> tuple[list[PageBlock], list[str]]:
    doc = Document(str(file_path))
    sections: list[dict[str, Any]] = []
    current = {"title": file_path.stem, "lines": [], "headings": [], "tables": []}

    for para in doc.paragraphs:
        txt = _clean_text(para.text)
        if not txt:
            continue
        style_name = (para.style.name or "").lower() if para.style else ""
        is_heading = "heading" in style_name or "标题" in style_name or style_name == "title"
        if is_heading and (current["lines"] or current["tables"]):
            sections.append(current)
            current = {"title": txt[:70], "lines": [], "headings": [txt[:70]], "tables": []}
        elif is_heading:
            current["title"] = txt[:70]
            current["headings"].append(txt[:70])
        else:
            current["lines"].append(txt)

    for table in doc.tables:
        tbl: list[list[str]] = []
        for row in table.rows:
            vals = [_clean_text(cell.text) for cell in row.cells]
            tbl.append(vals)
            joined = " | ".join(v for v in vals if v)
            if joined:
                current["lines"].append(joined)
        if tbl:
            current["tables"].append(tbl)

    if current["lines"] or current["tables"] or current["headings"]:
        sections.append(current)

    blocks: list[PageBlock] = []
    for i, sec in enumerate(sections or [{"title": file_path.stem, "lines": [], "headings": [], "tables": []}]):
        text_body = _clean_text("\n".join(sec["lines"]))
        blocks.append(
            PageBlock(
                index=start_index + i,
                source_file=file_path.name,
                source_type="docx",
                label=f"Word 第 {i + 1} 节",
                title=sec["title"] or f"{file_path.stem} 第 {i + 1} 节",
                text=text_body,
                headings=sec["headings"] or [sec["title"]],
                bullets=_extract_bullets_from_text(text_body)[:25],
                tables=sec["tables"],
                char_count=len(text_body),
            )
        )
    return blocks, []


def parse_markdown_or_text(file_path: Path, start_index: int) -> tuple[list[PageBlock], list[str]]:
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    ext = file_path.suffix.lower()
    source_type = "markdown" if ext in {".md", ".markdown"} else "text"

    sections: list[dict[str, Any]] = []
    current = {"title": file_path.stem, "lines": [], "headings": []}

    for line in raw.splitlines():
        m = re.match(r"^(#{1,4})\s+(.+)$", line.strip())
        if m:
            heading_txt = m.group(2).strip()
            if current["lines"]:
                sections.append(current)
                current = {"title": heading_txt[:70], "lines": [], "headings": [heading_txt[:70]]}
            else:
                current["title"] = heading_txt[:70]
                current["headings"].append(heading_txt[:70])
        else:
            current["lines"].append(line)

    if current["lines"] or current["headings"]:
        sections.append(current)

    # For plain text with no markdown headings, split large blobs into digestible chunks.
    if len(sections) == 1 and source_type == "text" and len("\n".join(sections[0]["lines"])) > 1600:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", _clean_text(raw)) if p.strip()]
        chunked: list[dict[str, Any]] = []
        buf: list[str] = []
        buf_len = 0
        for p in paragraphs:
            if buf and buf_len + len(p) > 1200:
                first_line = buf[0].splitlines()[0][:55]
                chunked.append({"title": first_line, "lines": buf, "headings": [first_line]})
                buf = [p]
                buf_len = len(p)
            else:
                buf.append(p)
                buf_len += len(p)
        if buf:
            first_line = buf[0].splitlines()[0][:55]
            chunked.append({"title": first_line, "lines": buf, "headings": [first_line]})
        sections = chunked

    blocks: list[PageBlock] = []
    for i, sec in enumerate(sections or [{"title": file_path.stem, "lines": [], "headings": []}]):
        text_body = _clean_text("\n".join(sec["lines"]))
        blocks.append(
            PageBlock(
                index=start_index + i,
                source_file=file_path.name,
                source_type=source_type,
                label=f"{'MD' if source_type == 'markdown' else '文本'} 第 {i + 1} 节",
                title=sec["title"] or f"{file_path.stem} 第 {i + 1} 节",
                text=text_body,
                headings=sec["headings"] or [sec["title"]],
                bullets=_extract_bullets_from_text(text_body)[:25],
                char_count=len(text_body),
            )
        )
    return blocks, []


def parse_image(file_path: Path, thumbs_dir: Path, start_index: int) -> tuple[list[PageBlock], list[str]]:
    thumb_name = f"img{start_index:03d}_{file_path.stem}.png"
    thumb_name = re.sub(r"[^0-9A-Za-z._\u4e00-\u9fff-]", "_", thumb_name)
    thumb_path = thumbs_dir / thumb_name

    with Image.open(file_path) as img:
        w, h = img.size
        _save_thumbnail(img, thumb_path, max_w=1280)

    block = PageBlock(
        index=start_index,
        source_file=file_path.name,
        source_type="image",
        label=f"图片讲义 #{start_index}",
        title=file_path.stem,
        text=f"[图片课件 {file_path.name}，分辨率 {w}x{h}。已归档为高清图，支持视觉大模型直接识图或投喂给 Antigravity 读图解析。]",
        headings=[file_path.stem],
        bullets=[],
        thumbnail_rel=f"thumbs/{thumb_name}",
        image_path_rel=f"thumbs/{thumb_name}",
        needs_vision=True,
        char_count=0,
    )
    return [block], [f"{file_path.name} 为图片格式（{w}x{h}），离线模式已归档原图；开启视觉 API 或投喂给 Antigravity 可直接识别图中文字与公式。"]


def parse_courseware_files(file_paths: list[Path], job_dir: Path) -> dict[str, Any]:
    thumbs_dir = job_dir / "thumbs"
    thumbs_dir.mkdir(parents=True, exist_ok=True)

    all_blocks: list[PageBlock] = []
    all_warnings: list[str] = []
    file_summaries: list[dict[str, Any]] = []

    for fp in file_paths:
        ext = fp.suffix.lower()
        start_idx = len(all_blocks) + 1
        if ext == ".pdf":
            blocks, warnings = parse_pdf(fp, thumbs_dir, start_idx)
        elif ext == ".pptx":
            blocks, warnings = parse_pptx(fp, start_idx)
        elif ext == ".ppt":
            blocks = []
            warnings = [
                f"{fp.name} 是旧版二进制 .ppt 格式，python-pptx 仅支持 .pptx；请在 PowerPoint / WPS 中另存为 .pptx 或导出为 .pdf 后重新导入。"
            ]
        elif ext == ".docx":
            blocks, warnings = parse_docx(fp, start_idx)
        elif ext in {".md", ".markdown", ".txt"}:
            blocks, warnings = parse_markdown_or_text(fp, start_idx)
        elif ext in IMAGE_EXTENSIONS:
            blocks, warnings = parse_image(fp, thumbs_dir, start_idx)
        else:
            blocks = []
            warnings = [f"暂不支持的文件类型：{fp.name}（{ext or '无扩展名'}）"]

        all_blocks.extend(blocks)
        all_warnings.extend(warnings)
        file_summaries.append(
            {
                "filename": fp.name,
                "ext": ext,
                "size_bytes": fp.stat().st_size if fp.exists() else 0,
                "block_count": len(blocks),
                "char_count": sum(b.char_count for b in blocks),
            }
        )

    total_chars = sum(b.char_count for b in all_blocks)
    vision_blocks = sum(1 for b in all_blocks if b.needs_vision)

    return {
        "files": file_summaries,
        "blocks": [asdict(b) for b in all_blocks],
        "warnings": all_warnings,
        "stats": {
            "file_count": len(file_summaries),
            "block_count": len(all_blocks),
            "total_chars": total_chars,
            "vision_blocks": vision_blocks,
        },
    }


def encode_image_data_url(image_path: Path, max_side: int = 1200) -> str:
    with Image.open(image_path) as img:
        copy = img.convert("RGB")
        if max(copy.width, copy.height) > max_side:
            copy.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        copy.save(buf, format="JPEG", quality=82)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"
