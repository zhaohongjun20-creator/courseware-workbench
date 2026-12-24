"""End-to-end automated tests for Courseware Workbench."""

from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pymupdf
from PIL import Image
from docx import Document
from pptx import Presentation

from app.exporter import export_markdown, export_standalone_html
from app.parsers import parse_courseware_files
from app.server import create_server, parse_multipart_form_data
from app.storage import WorkbenchStorage
from app.synthesizer import normalize_study_pack, synthesize_local


def _make_sample_pdf(path: Path) -> None:
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_text((72, 72), "Operating Systems Memory Management", fontsize=18)
    page1.insert_text((72, 110), "Paging: Splits physical memory into fixed-size frames.", fontsize=11)
    page1.insert_text((72, 130), "TLB: Hardware cache that speeds up virtual-to-physical lookup.", fontsize=11)
    # Page 2: blank/scanned-like page with almost no text
    doc.new_page()
    doc.save(str(path))
    doc.close()


def _make_sample_pptx(path: Path) -> None:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "数据库索引原理"
    tf = slide.placeholders[1].text_frame
    tf.text = "B+树索引：所有数据记录都保存在叶子节点，叶子之间有双向链表"
    p2 = tf.add_paragraph()
    p2.text = "覆盖索引：查询所需字段全部在索引树内，无需回表查询"
    slide.notes_slide.notes_text_frame.text = "讲师备注：最左前缀匹配原则是高频考点。"
    prs.save(str(path))


def _make_sample_docx(path: Path) -> None:
    doc = Document()
    doc.add_heading("计算机网络传输层", level=1)
    doc.add_paragraph("TCP三次握手：确保双方发送和接收能力均正常。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "协议"
    table.cell(0, 1).text = "特点"
    table.cell(1, 0).text = "UDP"
    table.cell(1, 1).text = "无连接、低延迟"
    doc.save(str(path))


def _make_sample_png(path: Path) -> None:
    img = Image.new("RGB", (640, 360), color=(32, 72, 148))
    img.save(path, format="PNG")


def _encode_multipart(fields: dict[str, str], files: list[tuple[str, str, bytes]]) -> tuple[str, bytes]:
    boundary = "----CoursewareTestBoundary7MA4YWxkTrZu0gW"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode())
        chunks.append(v.encode("utf-8") + b"\r\n")
    for field_name, filename, content in files:
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
        )
        chunks.append(content + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


class TestParsersAndExporters(unittest.TestCase):
    def test_multi_format_parsing_and_local_synthesis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pdf_p = tmp_path / "os_memory.pdf"
            pptx_p = tmp_path / "db_index.pptx"
            docx_p = tmp_path / "net_tcp.docx"
            md_p = tmp_path / "extra_notes.md"
            png_p = tmp_path / "board_shot.png"

            _make_sample_pdf(pdf_p)
            _make_sample_pptx(pptx_p)
            _make_sample_docx(docx_p)
            md_p.write_text("# 分布式共识\n\nRaft算法：通过领导者选举与日志复制实现强一致。\n", encoding="utf-8")
            _make_sample_png(png_p)

            job_dir = tmp_path / "job1"
            parsed = parse_courseware_files([pdf_p, pptx_p, docx_p, md_p, png_p], job_dir)

            # 2 PDF pages + 1 PPTX slide + 1 DOCX section + 1 MD section + 1 PNG image = 6 blocks
            self.assertEqual(parsed["stats"]["file_count"], 5)
            self.assertEqual(parsed["stats"]["block_count"], 6)
            self.assertEqual(parsed["stats"]["vision_blocks"], 2)  # blank PDF page + PNG

            # Verify speaker notes captured from PPTX
            pptx_blocks = [b for b in parsed["blocks"] if b["source_type"] == "pptx"]
            self.assertEqual(len(pptx_blocks), 1)
            self.assertIn("最左前缀匹配原则", pptx_blocks[0]["notes"])

            # Verify thumbnails actually written to disk
            thumb_blocks = [b for b in parsed["blocks"] if b["thumbnail_rel"]]
            self.assertEqual(len(thumb_blocks), 3)  # 2 PDF pages + 1 PNG
            for b in thumb_blocks:
                self.assertTrue((job_dir / b["thumbnail_rel"]).exists())

            # Verify local synthesizer produces all 4 study modules
            pack = synthesize_local(parsed)
            self.assertGreaterEqual(len(pack["outline"]), 5)
            self.assertGreaterEqual(len(pack["plain_guide"]), 5)
            self.assertGreaterEqual(len(pack["flashcards"]), 4)
            self.assertGreaterEqual(len(pack["quiz"]), 4)
            self.assertTrue(pack["mindmap"]["children"])

    def test_html_and_md_export_xss_safety(self) -> None:
        xss_payload = "<script>alert('xss')</script><img src=x onerror=alert(1)>"
        pack = normalize_study_pack(
            {
                "course_title": f"安全测试 {xss_payload}",
                "one_line_summary": f"总结 {xss_payload}",
                "outline": [
                    {
                        "section_title": xss_payload,
                        "source_refs": ["第 1 页"],
                        "summary": xss_payload,
                        "key_points": [{"point": xss_payload, "importance": "high", "pitfall": xss_payload}],
                    }
                ],
                "plain_guide": [
                    {"topic": xss_payload, "intuition": xss_payload, "steps": [xss_payload], "takeaway": xss_payload}
                ],
                "flashcards": [{"id": "fc-1", "front": xss_payload, "back": xss_payload}],
                "quiz": [
                    {
                        "id": "q-1",
                        "type": "mcq",
                        "question": xss_payload,
                        "options": [xss_payload, "安全选项"],
                        "answer_index": 0,
                        "explanation": xss_payload,
                    }
                ],
                "mindmap": {"label": xss_payload, "children": [{"label": "子节点", "children": []}]},
            }
        )

        html_out = export_standalone_html(pack)
        self.assertNotIn("<script>alert(", html_out)
        self.assertNotIn("<img src=x", html_out)
        self.assertIn("&lt;script&gt;alert", html_out)
        self.assertIn("&lt;img src=x", html_out)
        self.assertIn("\\u003cscript\\u003e", html_out)

        md_out = export_markdown(pack)
        self.assertIn("```mermaid", md_out)
        self.assertIn("mindmap", md_out)


class TestHTTPServerEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name) / "data"
        self.server = create_server("127.0.0.1", 0, data_dir=self.data_dir)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp_dir.cleanup()

    def _req(self, path: str, method: str = "GET", data: bytes | None = None, headers: dict[str, str] | None = None):
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers or {}, method=method)
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def test_full_api_lifecycle_and_secret_masking(self) -> None:
        # 1. Static & health
        status, _, body = self._req("/")
        self.assertEqual(status, 200)
        self.assertIn("课件总结工作台", body.decode("utf-8"))

        status, _, body = self._req("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "ok")

        # 2. Settings API masks secret key
        secret = "sk-super-secret-value-987654321"
        status, _, body = self._req(
            "/api/settings",
            method="POST",
            data=json.dumps({"base_url": "http://localhost:11434/v1", "model": "qwen2.5", "api_key": secret}).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        saved_resp = json.loads(body)
        self.assertTrue(saved_resp["has_api_key"])
        self.assertNotIn(secret, json.dumps(saved_resp))

        _, _, get_cfg_body = self._req("/api/settings")
        self.assertNotIn(secret, get_cfg_body.decode("utf-8"))

        # 3. Demo job creation
        status, _, body = self._req("/api/demo", method="POST")
        self.assertEqual(status, 201)
        demo_job = json.loads(body)
        self.assertEqual(demo_job["parsed"]["stats"]["block_count"], 4)
        self.assertGreaterEqual(len(demo_job["study_pack"]["flashcards"]), 6)

        # 4. Real multipart upload with Chinese PDF + PNG
        tmp_path = Path(self.tmp_dir.name)
        pdf_p = tmp_path / "操作系统复习.pdf"
        png_p = tmp_path / "黑板公式.png"
        _make_sample_pdf(pdf_p)
        _make_sample_png(png_p)

        ctype, payload = _encode_multipart(
            {"title": "操作系统期末冲刺", "mode": "local"},
            [
                ("files", "操作系统复习.pdf", pdf_p.read_bytes()),
                ("files", "黑板公式.png", png_p.read_bytes()),
            ],
        )
        status, _, body = self._req("/api/jobs", method="POST", data=payload, headers={"Content-Type": ctype})
        self.assertEqual(status, 201)
        uploaded_job = json.loads(body)
        job_id = uploaded_job["meta"]["id"]
        self.assertEqual(uploaded_job["study_pack"]["course_title"], "操作系统期末冲刺")
        self.assertEqual(uploaded_job["parsed"]["stats"]["block_count"], 3)

        # 5. Thumbnail serving
        thumb_rel = uploaded_job["parsed"]["blocks"][0]["thumbnail_rel"]
        thumb_name = thumb_rel.split("/")[-1]
        status, headers, thumb_bytes = self._req(f"/jobs/{job_id}/thumbs/{urllib.parse.quote(thumb_name)}")
        self.assertEqual(status, 200)
        self.assertTrue(thumb_bytes.startswith(b"\x89PNG"))

        # 6. Import upgraded study_pack JSON (simulating Antigravity handoff)
        upgraded = {
            "engine": "antigravity",
            "course_title": "操作系统期末冲刺（精讲版）",
            "one_line_summary": "已由 Antigravity 完成深度精讲",
            "outline": [{"section_title": "页式存储", "source_refs": ["PDF 第 1 页"], "summary": "核心原理", "key_points": [{"point": "页表与TLB", "importance": "high", "pitfall": ""}]}],
            "plain_guide": [{"topic": "TLB 为什么快", "source_refs": ["PDF 第 1 页"], "intuition": "就像手机通讯录里的常用联系人置顶", "steps": ["先查快表", "未命中再查内存页表"], "takeaway": "局部性原理让 TLB 命中率超 95%"}],
            "flashcards": [{"id": "fc-1", "front": "TLB 的作用？", "back": "缓存最近使用的页表项，加速虚拟地址到物理地址转换"}],
            "quiz": [{"id": "q-1", "type": "mcq", "question": "TLB 命中的直接收益是？", "options": ["减少内存访存次数", "增大硬盘容量"], "answer_index": 0, "explanation": "避免额外一次主存页表访问"}],
            "mindmap": {"label": "操作系统内存", "children": [{"label": "分页与TLB", "children": []}]},
        }
        status, _, body = self._req(
            f"/api/jobs/{job_id}/import",
            method="POST",
            data=json.dumps({"study_pack": upgraded}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        imported = json.loads(body)
        self.assertEqual(imported["study_pack"]["engine"], "antigravity")

        # 7. Exports (MD, HTML, JSON)
        status, _, md_bytes = self._req(f"/api/jobs/{job_id}/export?format=md")
        self.assertEqual(status, 200)
        self.assertIn("操作系统期末冲刺（精讲版）", md_bytes.decode("utf-8"))

        status, _, html_bytes = self._req(f"/api/jobs/{job_id}/export?format=html")
        self.assertEqual(status, 200)
        self.assertIn("<!DOCTYPE html>", html_bytes.decode("utf-8"))

        # 8. Delete job
        status, _, _ = self._req(f"/api/jobs/{job_id}", method="DELETE")
        self.assertEqual(status, 200)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req(f"/api/jobs/{job_id}")
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
