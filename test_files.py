"""文件记忆回归。只使用临时目录、合成文件及隔离的服务身份。"""

import base64
import io
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

from memory_server import file_ingest, file_store, files, storage
from memory_server.access import Principal
from memory_server.encoder import LocalEncoder
from memory_server.errors import Problem


def package(parts):
    """构造最小 Office 文本部件。"""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        for path, xml in parts.items():
            z.writestr(path, xml)
    return stream.getvalue()


def upload(name, data):
    if isinstance(data, str):
        data = data.encode()
    return {"filename": name, "content_base64": base64.b64encode(data).decode()}


class FileTests(unittest.TestCase):
    """单独验证每类解析器和降级路径。"""

    def test_office(self):
        cases = [
            (
                "docx",
                {"word/document.xml": "<d><p><r><t>项目</t><t>花园</t></r></p></d>"},
                "第 1 段",
                "项目花园",
            ),
            (
                "pptx",
                {"ppt/slides/slide1.xml": "<d><p><r><t>季度复盘</t></r></p></d>"},
                "第 1 张幻灯片",
                "季度复盘",
            ),
            (
                "xlsx",
                {
                    "xl/workbook.xml": '<w xmlns:r="rel"><sheet name="明细" r:id="a"/></w>',
                    "xl/_rels/workbook.xml.rels": '<w><rel Id="a" Target="worksheets/sheet2.xml"/></w>',
                    "xl/sharedStrings.xml": "<w><si><t>年报</t></si></w>",
                    "xl/worksheets/sheet2.xml": '<w><row r="9"><c t="s"><v>0</v></c><c><v>345</v></c><c t="inlineStr"><is><t>元</t></is></c></row></w>',
                },
                "明细 · 第 9 行",
                "年报 | 345 | 元",
            ),
        ]
        for kind, data, location, text in cases:
            with self.subTest(ext=kind):
                self.assertEqual(file_ingest.parse(package(data), kind), [[location, text]])

    def test_image_and_scanned_pdf(self):
        from PIL import Image, ImageDraw, ImageFont

        image = Image.new("RGB", (840, 146), "white")
        try:
            font = ImageFont.truetype("DejaVuSans.ttf", 60)
        except OSError:
            font = ImageFont.load_default(size=60)
        ImageDraw.Draw(image).text((22, 30), "RELEASE REPORT 2026", font=font, fill="black")
        for ext in ("png", "pdf"):
            buf = io.BytesIO()
            image.save(buf, format=ext.upper())
            result = file_ingest.parse(buf.getvalue(), ext)
            self.assertIn("OCR", result[0][0])
            self.assertIn("2026", result[0][1])

    def test_rejects(self):
        for name in ("../x.txt", "a.exe", "a\n.txt", r"C:\x.txt", ".env", "a\u202etxt.md"):
            with self.assertRaises(Problem):
                file_ingest.decode(upload(name, "test"))
        with self.assertRaises(Problem):
            file_ingest.parse(b"x" * 120001, "txt")
        with self.assertRaises(Problem):
            file_ingest.parse(
                package({"word/document.xml": "<!DOCTYPE a><a><p><t>test</t></p></a>"}), "docx"
            )

    def test_automatic_versions_and_replay(self):
        with tempfile.TemporaryDirectory() as temp, closing(storage.connect(Path(temp) / "test.db")) as c:
            file_store.initialize(c)
            user = Principal("writer", {"role": "writer", "projects": ["demo"]})

            def submit(text):
                data = dict(upload("note.md", text), project="demo", source_id="doc-01")
                return files.upload(c, user, data, LocalEncoder(), Path(temp))

            first = submit("第一版")
            second = submit("第二版")
            replay = submit("第一版")
            self.assertEqual(first["file"]["file_id"], second["file"]["file_id"])
            self.assertEqual(second["file"]["version"], 2)
            self.assertTrue(replay["duplicate"])
            self.assertEqual(replay["file"]["revision"], second["file"]["revision"])

    def test_offline_snapshot_and_dedup(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)

            def db():
                return storage.connect(base / "sample.db")

            encoder = LocalEncoder()
            with closing(db()) as c:
                file_store.initialize(c)

                def call(actor, op, **data):
                    who = Principal(actor, {"role": "writer", "projects": ["demo"]})
                    return files.dispatch(c, who, "file_" + op, dict(data, project="demo"), encoder, base)

                raw = "海岸线保护材料"
                a, b = [call(name, "upload", **upload("plan.md", raw))["file"] for name in ("a", "b")]
                self.assertFalse(a["indexed"])
                self.assertEqual(call("a", "search", q=raw)["total"], 1)
                self.assertNotEqual(a["file_id"], b["file_id"])
                self.assertEqual(len(list(file_store.folder(base).iterdir())), 1)
                storage.backup(base, db)
                backup = next((base / "backups").glob("*.objects"))
                for row in (a, b):
                    call(row["owner"], "delete", file_id=row["file_id"], expected_revision=row["revision"])
                    self.assertEqual((backup / row["sha256"]).read_text(), raw)
                    self.assertEqual((file_store.folder(base) / row["sha256"]).exists(), row is a)
                for table in ("files", "file_versions", "file_chunks"):
                    self.assertEqual(c.execute(f"select count(*) from {table}").fetchone()[0], 0)


def integration(tool, req):
    """在 test_v5 的随机端口、临时身份和真实模型上测试六个工具及管理端。"""
    doc = upload(
        "运营分析.md", "项目已完成备份、部署、测试和 GitHub 同步。\n季度财务报表记录了营收增长和成本下降。"
    )
    project = {"project": "demo"}
    first = tool("file_upload", **project, **doc)["file"]
    assert first["layer"] == "agent" and first["indexed"] and first["importance"] >= 0.7
    ident = dict(project, file_id=first["file_id"])
    assert tool("file_upload", **project, **doc)["duplicate"]
    assert not tool("file_search", "writer-b", **project, q="营收增长")["files"]
    tool("file_read", "legacy", 404, **ident)
    tool("file_upload", "legacy", 403, **project, **doc)
    tool("file_upload", status=403, project="private-demo", **doc)
    tool("file_upload", status=415, **upload("file.exe", "fake"))
    shared = tool("file_update", **ident, expected_revision=first["revision"], layer="project")["file"]
    assert not tool("file_list", "writer-b")["files"]
    assert tool("file_list", "legacy", **project)["total"] == 1
    assert not tool("file_read", "writer-b", **ident)["versions"]
    tool("file_read", "legacy", 403, **ident, include_original=True)
    result = tool("file_search", "writer-b", **project, q="营收增长")["files"][0]
    assert "第 2 行" in result["location"] and "sha256" not in result
    assert tool("search", "legacy", **project, q="营收增长")["file_matches"][0]["version"] == 1
    semantic = tool("file_search", "writer-b", **project, q="季度财务报告收入和支出趋势")["files"]
    assert semantic and semantic[0]["match"] == "语义"
    tool("file_delete", "writer-b", 404, **ident, expected_revision=shared["revision"])
    tool("file_update", status=409, **ident, expected_revision=first["revision"], layer="agent")
    revoked = tool("file_update", **ident, expected_revision=shared["revision"], layer="agent")["file"]
    tool("file_read", "legacy", 404, **ident)
    private = tool(
        "file_upload",
        **ident,
        expected_revision=revoked["revision"],
        layer="project",
        **upload("报价.txt", "内部报价\n密码=synthetic-demo-value"),
    )["file"]
    assert private["blocked"] and private["layer"] == "agent" and "synthetic" not in private["summary"]
    tool("file_update", status=403, **ident, expected_revision=private["revision"], layer="project")
    latest = tool(
        "file_upload",
        **ident,
        expected_revision=private["revision"],
        layer="project",
        **upload("新版.txt", "风力发电设备检修计划"),
    )["file"]
    assert latest["version"] == 3 and latest["layer"] == "project"
    tool("file_read", "legacy", 404, **ident, version=2)
    assert not tool("file_search", "legacy", **project, q="synthetic-demo-value")["files"]
    read = req("file_read?file_id=" + first["file_id"] + "&version=1&include_original=1")
    assert len(read["versions"]) == 3 and read["content_base64"] == doc["content_base64"]
    removed = req("file_delete", dict(ident, expected_revision=latest["revision"]))
    assert removed["deleted_versions"] == 3
    assert (
        not tool("file_list", **project)["files"]
        and not tool("file_search", q="风力发电", **project)["files"]
    )
    print(
        "PASS files: local semantic match, ACL, scope revocation, sensitivity, history, download, deletion",
        flush=True,
    )
