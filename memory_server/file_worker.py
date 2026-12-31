"""受限子进程。只解析 stdin 的字节，输出定位文本，不跟随链接、不运行公式或宏。"""

import io
import json
import posixpath
import re
import struct
import sys
import zipfile
from pathlib import Path

MAX_PIXELS = 16_000_000
MAX_TEXT = 120_000
MAX_PAGES = 120
MAX_XML = 40 * 1024 * 1024


def limits():
    """限制单次解析的资源，避免图片、XML 和复杂 PDF 占满服务进程。"""
    if sys.platform.startswith("linux"):
        import resource

        for key, maximum in [
            (resource.RLIMIT_CPU, 45),
            (resource.RLIMIT_FSIZE, 1048576),
            (resource.RLIMIT_AS, 2 * 1024**3),
            (resource.RLIMIT_CORE, 0),
        ]:
            _, hard = resource.getrlimit(key)
            resource.setrlimit(key, (maximum if hard == -1 else min(maximum, hard), hard))
    packages = Path(__file__).resolve().parents[1] / "_filedeps"
    if packages.is_dir():
        sys.path.insert(0, str(packages))


def text(data):
    """文本优先按 UTF-8 解码，兼容带 BOM 的 UTF-16 和中文旧编码。"""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        value = data.decode("utf-16")
    else:
        try:
            value = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            value = data.decode("gb18030")
    if re.search(r"[\x00-\x08\x0e-\x1f]", value):
        raise ValueError
    for n, line in enumerate(value.splitlines(), 1):
        yield f"第 {n} 行", line


def ocr(image):
    """OCR 权重随本地包发布；同份扫描 PDF 复用一次模型。"""
    from PIL import ImageOps

    if image.width * image.height > MAX_PIXELS or max(image.size) > 16384:
        raise ValueError
    import cv2
    import numpy as np
    from rapidocr_onnxruntime import RapidOCR

    if not hasattr(ocr, "engine"):
        cv2.setNumThreads(1)
        ocr.engine = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1, print_verbose=False)
    pixels = np.asarray(ImageOps.exif_transpose(image).convert("RGB"))
    rows, _ = ocr.engine(cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR))
    return "\n".join(row[1] for row in rows or [])


def pdf(source):
    """使用文字层，空白文字层按页离线识别，保留实际页码。"""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(source)
    if len(doc) > MAX_PAGES:
        raise OverflowError
    for n in range(len(doc)):
        page = doc[n]
        try:
            layer = page.get_textpage()
            value = layer.get_text_bounded()
            layer.close()
            location = f"第 {n + 1} 页"
            if not value.strip():
                scale = min(2, 2200 / max(page.get_size()))
                bitmap = page.render(scale=scale)
                value = ocr(bitmap.to_pil())
                bitmap.close()
                location += " · OCR"
            yield location, value
        finally:
            page.close()
    doc.close()


def nodes(root, tag):
    return root.iterfind(".//{*}" + tag)


def strings(root):
    return "".join(t.text or "" for t in nodes(root, "t"))


def office(source, ext, grid=False):
    """只读指定 OOXML 部件，工作表按关系 ID 定位，绝不按成员名称解压到磁盘。"""
    from defusedxml.ElementTree import fromstring

    with zipfile.ZipFile(source) as archive:
        names = archive.namelist()
        if (
            len(names) > 3000
            or len(names) != len(set(names))
            or sum(info.file_size for info in archive.infolist()) > MAX_XML
            or any("vbaproject" in n.lower() for n in names)
        ):
            raise ValueError

        def xml(name):
            return fromstring(archive.read(name), forbid_dtd=True)

        if ext == "docx":
            for n, p in enumerate(nodes(xml("word/document.xml"), "p"), 1):
                yield f"第 {n} 段", strings(p)
        elif ext == "pptx":
            slides = sorted(
                int(match[1])
                for path in names
                if (match := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", path))
            )
            if len(slides) > MAX_PAGES:
                raise OverflowError
            if "ppt/presentation.xml" in names and "ppt/_rels/presentation.xml.rels" in names:
                rels = {r.get("Id"): r.get("Target") for r in xml("ppt/_rels/presentation.xml.rels")}
                ordered = [rels[relation(s)] for s in nodes(xml("ppt/presentation.xml"), "sldId")]
                slides = [
                    int(re.fullmatch(r"(?:/ppt/)?slides/slide(\d+)\.xml", path)[1]) for path in ordered
                ]
            for index, n in enumerate(slides, 1):
                yield (
                    f"第 {index} 张幻灯片",
                    "\n".join(strings(p) for p in nodes(xml(f"ppt/slides/slide{n}.xml"), "p")),
                )
        else:
            shared = (
                [strings(item) for item in nodes(xml("xl/sharedStrings.xml"), "si")]
                if "xl/sharedStrings.xml" in names
                else []
            )
            rels = {r.get("Id"): r.get("Target") for r in xml("xl/_rels/workbook.xml.rels")}
            for sheet in nodes(xml("xl/workbook.xml"), "sheet"):
                name = sheet.attrib["name"]
                path = posixpath.normpath(posixpath.join("xl", rels[relation(sheet)])).lstrip("/")
                if not re.fullmatch(r"xl/worksheets/[^/]+\.xml", path):
                    raise ValueError
                if grid:
                    yield name, 0, []
                for i, row in enumerate(nodes(xml(path), "row"), 1):
                    values = []
                    for ordinal, cell in enumerate(row.findall("{*}c"), 1):
                        v = cell.findtext("{*}v", "")
                        kind = cell.get("t")
                        value = (
                            shared[int(v)] if kind == "s" else strings(cell) if kind == "inlineStr" else v
                        )
                        if grid:
                            # 使用原始列标，避免空单元格导致后续金额错列。
                            ref = re.fullmatch(r"([A-Z]{1,3})[0-9]+", cell.get("r", ""))
                            col = 0
                            if ref:
                                for letter in ref[1]:
                                    col = col * 26 + ord(letter) - 64
                            if value:
                                values.append([col or ordinal, value])
                        elif value:
                            values.append(value)
                    if grid:
                        yield name, int(row.get("r", i)), values
                        continue
                    yield f"{name} · 第 {int(row.get('r', i))} 行", " | ".join(values)


def relation(item):
    return next(value for key, value in item.attrib.items() if key.endswith("}id"))


def legacy_doc(ole):
    """读取 Word 97–2003 正文的 piece table，拒绝加密文件和不支持的旧版布局。"""
    body = ole.openstream("WordDocument").read()
    flags = struct.unpack_from("<H", body, 10)[0]
    if flags & 0x0100:
        raise ValueError
    table = ole.openstream("1Table" if flags & 0x0200 else "0Table").read()
    offset, size = struct.unpack_from("<II", body, 0x1A2)
    data = table[offset : offset + size]
    pos = 0
    while data[pos] == 1:
        pos += 3 + struct.unpack_from("<H", data, pos + 1)[0]
    if data[pos] != 2:
        raise ValueError
    length = struct.unpack_from("<I", data, pos + 1)[0]
    pieces = data[pos + 5 : pos + 5 + length]
    count = (length - 4) // 12
    limit = struct.unpack_from("<I", body, 76)[0]
    result = []
    for n in range(count):
        first, end = struct.unpack_from("<II", pieces, n * 4)
        if first >= limit:
            break
        pointer = struct.unpack_from("<I", pieces, 4 * (count + 1) + 8 * n + 2)[0]
        compressed = pointer & 0x40000000
        start = (pointer & 0x3FFFFFFF) // (2 if compressed else 1)
        size = (min(limit, end) - first) * (1 if compressed else 2)
        if size < 0 or start + size > len(body):
            raise ValueError
        result.append(
            body[start : start + size].decode("cp1252" if compressed else "utf-16-le", errors="replace")
        )
    for n, p in enumerate("".join(result).split("\r"), 1):
        yield f"第 {n} 段", p.replace("\x07", " ")


def legacy_ppt(data, depth=0):
    """顺序读取 PowerPoint 二进制文本记录，不解析嵌入对象。"""
    pos = 0
    if depth > 24:
        raise ValueError
    while pos + 8 <= len(data):
        flags, kind, size = struct.unpack_from("<HHI", data, pos)
        end = pos + 8 + size
        if end > len(data):
            raise ValueError
        part = data[pos + 8 : end]
        if flags & 15 == 15:
            yield from legacy_ppt(part, depth + 1)
        elif kind in (4000, 4008):
            yield part.decode("utf-16-le" if kind == 4000 else "cp1252", errors="replace")
        pos = end


def extract(data, ext):
    """按扩展名选择固定解析器，未知格式不能分派到可执行程序。"""
    source = io.BytesIO(data)
    if ext in ("txt", "md", "csv", "sql"):
        yield from text(data)
    elif ext in ("png", "jpg", "jpeg", "webp", "bmp"):
        from PIL import Image

        with Image.open(source, formats=("JPEG", "PNG", "WEBP", "BMP")) as img:
            yield "图片 · OCR", ocr(img)
    elif ext == "pdf":
        yield from pdf(source)
    elif ext in ("docx", "xlsx", "pptx"):
        yield from office(source, ext)
    elif ext == "xls":
        import xlrd

        book = xlrd.open_workbook(file_contents=data, on_demand=True)
        for sheet in book.sheets():
            for n in range(sheet.nrows):
                yield (
                    f"{sheet.name} · 第 {n + 1} 行",
                    " | ".join(str(x) for x in sheet.row_values(n) if x != ""),
                )
    elif ext in ("doc", "ppt"):
        import olefile

        with olefile.OleFileIO(source) as ole:
            if ext == "doc":
                yield from legacy_doc(ole)
            else:
                for n, value in enumerate(legacy_ppt(ole.openstream("PowerPoint Document").read()), 1):
                    yield f"第 {n} 个文本块", value


def preview(raw, ext, number):
    """仅返回静态页面或结构化文字，不运行文件中的链接、宏、公式。"""
    if ext == "pdf":
        import base64
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(io.BytesIO(raw))
        if not 1 <= number <= len(doc) <= MAX_PAGES:
            raise ValueError
        page = doc[number - 1]
        stream = io.BytesIO()
        page.render(scale=min(4, 2200 / max(page.get_size()))).to_pil().convert("RGB").save(
            stream, "JPEG", quality=91
        )
        return {"pages": len(doc), "jpeg": base64.b64encode(stream.getvalue()).decode("ascii")}
    if ext in ("doc", "docx"):
        paragraphs = []
        size = 0
        for _, line in extract(raw, ext):
            if line.strip():
                size += len(line)
                if size > MAX_TEXT or len(paragraphs) >= 12000:
                    raise OverflowError
                paragraphs.append(line)
        return {"paragraphs": paragraphs}
    sheets = []
    size = count = 0
    rows = office(io.BytesIO(raw), "xlsx", True) if ext == "xlsx" else xls_grid(raw)
    for name, index, cells in rows:
        if index == 0:
            if len(sheets) >= 256:
                raise OverflowError
            sheets.append({"name": name, "rows": []})
        elif cells:
            count += len(cells)
            size += sum(len(value) for _, value in cells)
            if count > 60000 or size > MAX_TEXT:
                raise OverflowError
            sheets[-1]["rows"].append([index, cells])
    return {"sheets": sheets}


def xls_grid(raw):
    """旧版工作簿只读取已保存的值，保留工作表名、行号和列号。"""
    import xlrd

    book = xlrd.open_workbook(file_contents=raw, on_demand=True)
    for sheet in book.sheets():
        yield sheet.name, 0, []
        for n in range(sheet.nrows):
            yield sheet.name, n + 1, [[i + 1, str(v)] for i, v in enumerate(sheet.row_values(n)) if v != ""]


def main():
    limits()
    if sys.argv[1].startswith("preview:"):
        _, ext, number = sys.argv[1].split(":")
        print(json.dumps(preview(sys.stdin.buffer.read(), ext, int(number)), ensure_ascii=True))
        return
    sections = []
    size = 0
    for where, value in extract(sys.stdin.buffer.read(), sys.argv[1]):
        value = value.replace("\x00", "").strip()
        if value:
            size += len(value) + 1
            if size > MAX_TEXT or len(sections) >= 12000:
                raise OverflowError
            sections.append((where[:128], value))
    print(json.dumps(sections, ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except OverflowError:
        sys.exit(3)
    except ImportError:
        sys.exit(4)
    except Exception:  # noqa: BLE001 - 第三方原生解析器的异常只返回状态码
        # 解析器可能在异常中包含路径和文件正文，不向宿主透传。
        sys.exit(2)
