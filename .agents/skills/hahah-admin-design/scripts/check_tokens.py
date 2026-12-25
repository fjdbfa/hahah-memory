"""校验 Hahah 内嵌样式和模板的设计变量，测试只读，无第三方依赖。"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

WIDTHS = {576, 768, 992, 1200, 1600}
SPACES = (2, 4, 8, 12, 16, 24, 32, 40, 48, 64)
RAW = re.compile(
    r"(?<![\w-])(?:\d*\.?\d+)(?:px|rem|em|pt)\b|#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?|oklch)\(", re.IGNORECASE
)
BLOCK = re.compile(r"([^{}]+)\{([^{}]*)\}")
TOKEN = re.compile(r"(--[\w-]+)\s*:\s*([^;{}]+)")
REFERENCE = re.compile(r"var\(\s*(--[\w-]+)\s*[,)]")
BREAKPOINT = re.compile(r"(?:min-width\s*:\s*|width\s*<\s*)(\d+)px")
INLINE = re.compile(r"""\bstyle\s*=\s*["']([^"']*)["']""")
LENGTH_PROPERTY = re.compile(
    r"^(?:padding|margin|gap|row-gap|column-gap|inset|top|right|bottom|left|font-size|border-radius|(?:min-|max-)?(?:width|height))(?:-|$)"
)


def audit(source: str) -> list[str]:
    """检查固定视觉值、内联样式、断点契约及缺失的变量引用。"""
    issues = []
    styles = re.findall(r"<style\b[^>]*>(.*?)</style>", source, re.DOTALL)
    if len(styles) != 1:
        return ["管理页应有一份内嵌样式表"]
    css = re.sub(r"/\*.*?\*/", "", styles[0], flags=re.DOTALL)
    declared = {}
    base = {}
    for match in BLOCK.finditer(css):
        selector, body = match.group(1).strip(), match.group(2)
        if selector in {":root", ":root.dark"}:
            for key, value in TOKEN.findall(body):
                declared[key] = value.strip()
                if selector == ":root":
                    base.setdefault(key, value.strip())
            continue
        for declaration in body.split(";"):
            name, _, value = declaration.partition(":")
            if not name.strip():
                continue
            if RAW.search(value) or (
                LENGTH_PROPERTY.match(name.strip())
                and value.strip() in {"small", "large", "medium", "thin", "thick"}
            ):
                issues.append(f"{selector} 中 {name.strip()} 存在未使用变量的固定值")
    for i, px in enumerate(SPACES, 1):
        name = f"--space-{i:02d}"
        if base.get(name) != f"{px}px":
            issues.append(f"{name} 应为 {px}px")
    for key, value in {
        "--radius-sm": "4px",
        "--radius-control": "8px",
        "--radius-panel": "12px",
        "--radius-dialog": "16px",
        "--control": "40px",
        "--touch": "44px",
    }.items():
        if base.get(key) != value:
            issues.append(f"{key} 与项目契约 {value} 不符")
    for name in sorted(
        (set(REFERENCE.findall(source)) | {f"--node-{i}" for i in range(1, 9)}) - set(declared)
    ):
        issues.append(f"{name} 缺少定义")
    if set(map(int, BREAKPOINT.findall(css))) != WIDTHS:
        issues.append("断点与 DESIGN.md 不一致")
    for cond in re.findall(r"@media([^{]+)", css):
        if RAW.search(BREAKPOINT.sub("", cond)):
            issues.append("查询中出现未登记的尺寸断点")
    markup = source.replace(styles[0], "")
    for item in INLINE.findall(markup):
        if RAW.search(item):
            issues.append("模板 style 存在固定视觉值")
    if re.search(r"\bmatchMedia\([^)]*\d+(?:px|rem)", markup):
        issues.append("脚本包含独立断点")
    if re.search(r"\b(?:fill|stroke|stop-color)=['\"]#[a-fA-F0-9]{3,8}['\"]", markup):
        issues.append("SVG 使用未经定义的颜色")
    return issues


def main():
    """返回非零退出码用于阻止不符合设计契约的提交。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("file", nargs="?", default="admin.html", type=Path)
    args = parser.parse_args()
    issues = audit(args.file.read_text(encoding="utf-8-sig"))
    for text in issues:
        print(text)
    if issues:
        raise SystemExit(1)
    print("PASS design tokens, responsive widths and inline styles")


if __name__ == "__main__":
    main()
