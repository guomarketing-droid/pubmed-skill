#!/usr/bin/env python3
"""
Benchmark 风格 docx 样式模块（skill-creator 评审页同款设计令牌）
所有 skill 的 word 输出统一用此格式（2026-12-11 大侠定）

设计令牌（源自 eval-viewer :root 变量）：
  表头    黑底 #141413 + 米白字 #FAF9F5（500 字重）
  边框    暖灰细线 #E8E6DC
  斑马纹  纸白 #FAF9F5 隔行
  正文    近黑 #141413，弱化 #B0AEA5（元信息）
  强调    陶土橙 #D97757；通过绿 #788C5D；失败红 #C44444
  正文衬线（Lora/Times New Roman）→ docx 对应宋体；标题 → 黑体
"""

from docx.shared import Pt, RGBColor, Cm
from docx.enum.table import WD_ROW_HEIGHT_RULE
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.enum.table import WD_ALIGN_VERTICAL

# 设计令牌
C_HEADER_BG = "141413"
C_HEADER_TEXT = RGBColor(0xFA, 0xF9, 0xF5)
C_BORDER = RGBColor(0xE8, 0xE6, 0xDC)
C_TEXT = RGBColor(0x14, 0x14, 0x13)
C_TEXT_MUTED = RGBColor(0xB0, 0xAE, 0xA5)
C_ACCENT = RGBColor(0xD9, 0x77, 0x57)
C_GREEN = RGBColor(0x78, 0x8C, 0x5D)
C_RED = RGBColor(0xC4, 0x44, 0x44)
C_ZEBRA = "FAF9F5"

def _set_cell_bg(cell, hex_color):
    """单元格底纹"""
    shading = OxmlElement('w:shd')
    shading.set(qn('w:val'), 'clear')
    shading.set(qn('w:fill'), hex_color)
    cell._tc.get_or_add_tcPr().append(shading)

def _set_cell_borders(cell, color="E8E6DC", size="4"):
    """单元格四边细边框"""
    tcPr = cell._tc.get_or_add_tcPr()
    borders = OxmlElement('w:tcBorders')
    for edge in ('top', 'left', 'bottom', 'right'):
        el = OxmlElement(f'w:{edge}')
        el.set(qn('w:val'), 'single')
        el.set(qn('w:sz'), size)
        el.set(qn('w:color'), color)
        borders.append(el)
    tcPr.append(borders)

def _cjk(run, east='宋体', ascii_f='Times New Roman'):
    run.font.name = ascii_f
    run._element.rPr.rFonts.set(qn('w:eastAsia'), east)

def style_document(doc):
    """文档级基础样式：正文宋体衬线气质 + 近黑色（Benchmark body 风格）"""
    normal = doc.styles['Normal']
    normal.font.name = 'Times New Roman'
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = C_TEXT
    rpr = normal.element.get_or_add_rPr()
    rf = rpr.get_or_add_rFonts()
    rf.set(qn('w:eastAsia'), '宋体')
    for sname in ('Title', 'Heading 1', 'Heading 2'):
        try:
            st = doc.styles[sname]
            st.font.name = 'Times New Roman'
            st.font.color.rgb = C_TEXT
            srf = st.element.get_or_add_rPr().get_or_add_rFonts()
            srf.set(qn('w:eastAsia'), '黑体')
        except KeyError:
            pass

def add_benchmark_table(doc, headers, rows, col_widths=None, zebra=True):
    """Benchmark 风格表格：黑底米白表头 + 暖灰细边框 + 纸白斑马纹"""
    t = doc.add_table(rows=1, cols=len(headers))
    # 表头
    for i, h in enumerate(headers):
        cell = t.rows[0].cells[i]
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        for _p in cell.paragraphs:
            _p.paragraph_format.space_before = Pt(0)
            _p.paragraph_format.space_after = Pt(0)  # 清除段后10磅（垂直居中视觉修复）
        _set_cell_bg(cell, C_HEADER_BG)
        _set_cell_borders(cell)
        p = cell.paragraphs[0]
        r = p.add_run(str(h))
        r.font.color.rgb = C_HEADER_TEXT
        r.font.size = Pt(9.5)
        r.bold = False  # 500 字重≈不加粗，靠黑底对比
        _cjk(r, '黑体')
    # 数据行
    for ri, row in enumerate(rows):
        cells = t.add_row().cells
        for ci, v in enumerate(row):
            cell = cells[ci]
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            for _p in cell.paragraphs:
                _p.paragraph_format.space_before = Pt(0)
                _p.paragraph_format.space_after = Pt(0)
            _set_cell_borders(cell)
            if zebra and ri % 2 == 1:
                _set_cell_bg(cell, C_ZEBRA)
            r = cell.paragraphs[0].add_run(str(v))
            r.font.size = Pt(9.5)
            r.font.color.rgb = C_TEXT
            _cjk(r)
    for row in t.rows:
        row.height = Cm(0.6)
        row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
    if col_widths:
        for ci, w in enumerate(col_widths):
            for row in t.rows:
                row.cells[ci].width = w
    return t

def add_meta_line(doc, text):
    """元信息行（弱化灰，Benchmark 页头的 model/date 行气质）"""
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.font.size = Pt(9)
    r.font.color.rgb = C_TEXT_MUTED
    _cjk(r)
    return p
