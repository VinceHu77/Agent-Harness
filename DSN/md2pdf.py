#!/usr/bin/env python3
"""把 paper.md 转成 PDF（markdown -> HTML -> fpdf2）。

用法：python3 md2pdf.py [输入md] [输出pdf]
"""
import sys

import markdown
from fpdf import FPDF

# fpdf2 内置字体仅支持 latin-1，替换论文中的 Unicode 符号为 ASCII 等价物
REPLACEMENTS = {
    "\u2192": "->", "\u2190": "<-", "\u25bc": "v", "\u2502": "|",
    "\u251c": "|", "\u2514": "|", "\u2500": "-", "\u252c": "-",
    "\u2460": "(1)", "\u2461": "(2)", "\u2462": "(3)", "\u2463": "(4)",
    "\u2265": ">=", "\u2264": "<=", "\u00d7": "x", "\u00b7": "-",
    "\u2014": "--", "\u2013": "-", "\u26a0": "[!]",
    "\u300c": '"', "\u300d": '"', "\u2026": "...",
}


def sanitize(text: str) -> str:
    for k, v in REPLACEMENTS.items():
        text = text.replace(k, v)
    # 兜底：替换所有仍无法用 latin-1 编码的字符（如 emoji 变体选择符）
    return text.encode("latin-1", errors="replace").decode("latin-1")


class PaperPDF(FPDF):
    def footer(self):
        self.set_y(-15)
        self.set_font("Helvetica", "I", 8)
        self.cell(0, 10, f"Page {self.page_no()}", align="C")


def main():
    md_path = sys.argv[1] if len(sys.argv) > 1 else "paper.md"
    pdf_path = sys.argv[2] if len(sys.argv) > 2 else "paper.pdf"

    with open(md_path, encoding="utf-8") as f:
        md = sanitize(f.read())

    html = markdown.markdown(md, extensions=["tables", "fenced_code", "sane_lists"])

    pdf = PaperPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(15, 15, 15)
    pdf.add_page()
    pdf.set_font("Helvetica", size=10)
    pdf.write_html(html)
    pdf.output(pdf_path)
    print(f"生成 {pdf_path}，共 {pdf.page_no()} 页")


if __name__ == "__main__":
    main()
