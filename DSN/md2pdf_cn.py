#!/usr/bin/env python3
"""把中文 paper.md 转成 PDF（markdown -> HTML -> fpdf2 + 中文字体）。

用法：python3 md2pdf_cn.py [输入md] [输出pdf]
"""
import re
import sys

import markdown
from fpdf import FPDF

# macOS 自带中文字体（单一 ttf，支持 Unicode 与中文）
FONT_PATH = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"


class PaperPDF(FPDF):
    def __init__(self):
        super().__init__()
        # regular / bold / italic 均指向同一文件（该字体无独立变体）
        self.add_font("cn", "", FONT_PATH, uni=True)
        self.add_font("cn", "B", FONT_PATH, uni=True)
        self.add_font("cn", "I", FONT_PATH, uni=True)
        # courier（code/pre 默认字体）等不支持中文时，回落到 cn 字体
        self.set_fallback_fonts(["cn"])

    def footer(self):
        self.set_y(-15)
        self.set_font("cn", "", 8)
        self.cell(0, 10, f"第 {self.page_no()} 页", align="C")


def main():
    md_path = sys.argv[1] if len(sys.argv) > 1 else "paper.md"
    pdf_path = sys.argv[2] if len(sys.argv) > 2 else "paper.pdf"

    with open(md_path, encoding="utf-8") as f:
        md = f.read()

    html = markdown.markdown(md, extensions=["tables", "fenced_code", "sane_lists"])
    # code/pre 默认用 courier 字体（不支持中文），剥掉标签改为普通文本
    html = re.sub(r"<pre><code>(.*?)</code></pre>",
                  lambda m: "<p>" + m.group(1).replace("\n", "<br>") + "</p>",
                  html, flags=re.DOTALL)
    html = re.sub(r"</?code>", "", html)

    pdf = PaperPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(15, 15, 15)
    pdf.add_page()
    pdf.set_font("cn", size=10)
    pdf.write_html(html)
    pdf.output(pdf_path)
    print(f"生成 {pdf_path}，共 {pdf.page_no()} 页")


if __name__ == "__main__":
    main()
