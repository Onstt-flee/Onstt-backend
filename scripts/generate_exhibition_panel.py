#!/usr/bin/env python3
"""Generate an editable DOCX and a print-friendly PDF exhibition panel."""

from __future__ import annotations

import argparse
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from reportlab.lib.colors import HexColor, white
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, Table, TableStyle
from reportlab.pdfgen.canvas import Canvas


TITLE = "이중 모델 기반 일본어 문법 판단·검수 튜터"
SUBTITLE = "작은 판단모델과 독립 검수모델로 과교정과 환각을 줄이는 안전 중심 일본어 학습 백엔드"
TEAM = "팀명  적재적소   |   지도교수  최창범   |   참여학생  이종훈 · 정민성 · 박시은 · 강유진"

OVERVIEW = [
    "Qwen3-4B + judgment-v0.2-D LoRA가 일본어 문장을 허용·교정 필요·판단 불충분으로 구분하고 최소 교정문과 한국어 근거를 생성합니다.",
    "Qwen3-8B + feedback-v0.8 LoRA는 판단을 동의·불일치·검수 불가로 비동기 재검토하며 기존 판단을 덮어쓰지 않습니다.",
    "음성 근거가 없으면 발음 오류로 단정하지 않으며, 현재 범위는 전사 텍스트의 문법·표기·문맥 판단입니다.",
]

PROCESS = [
    ("01", "기준·데이터", "72문항 대조 검수와 문법·문체·표기·보류 경계 분리"),
    ("02", "경량 판단모델", "0.8B~14B 비교 후 Qwen3-4B LoRA 선택·학습"),
    ("03", "안전 계약", "구조화 JSON, 원문 보존, Unicode diff, 실패 시 503"),
    ("04", "독립 검수", "Qwen3-8B LoRA와 불변 audit/job 저장 구조 구현"),
    ("05", "봉인 평가", "재사용하지 않는 holdout과 실패 유형 중심 비교"),
    ("06", "통제 학습", "반복 비동의 100건 전 자동 학습 차단·승격은 관리자 승인"),
]

RESULTS = [
    ["판단 v0.2-D", "109/120", "정밀도 97.73% · 재현율 86% · 과교정 0/50"],
    ["비중복 STT 제한 배치", "15/15", "판단 계약·피드백 audit 모두 성공 (라벨 없는 운영 점검)"],
    ["feedback-v0.8", "기준 통과", "내부 shadow 후보, 학습자 비노출"],
    ["feedback-v0.9", "미채택", "Stage 2 계약 76/80(95%) · 필수 99% 미달"],
    ["회귀 테스트", "509/509", "기능 플래그 OFF · 서비스 비활성 확인"],
]

DIFFERENTIATORS = [
    ("역할 분리", "4B 판단 + 8B 검수로 생성과 평가 책임을 분리"),
    ("최소 교정", "문법 오류만 수정하고 문체·번역·복구 조언은 분리"),
    ("원본 보존", "검수결과가 기존 판단을 자동 변경하지 않음"),
    ("실패 폐쇄", "계약 위반을 정상 결과로 보정하지 않고 차단"),
]

LIMITS = [
    "현재 모델은 제한적 staging/shadow 연구 후보이며 운영 기본값과 학습자 노출은 비활성입니다.",
    "사용자 검수·자동 생성 자료는 일본어 전문가 인증으로 표현하지 않습니다.",
    "Raspberry Pi 경로와 음성 발음 평가는 후속 과제로 분리했습니다.",
]


def set_cell_shading(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=90, start=110, bottom=90, end=110) -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for edge, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        tag = "w:" + edge
        node = tc_mar.find(qn(tag))
        if node is None:
            node = OxmlElement(tag)
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_run_font(run, name="맑은 고딕", size=9, bold=False, color="17233C") -> None:
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)


def add_docx_heading(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(3)
    r = p.add_run(text)
    set_run_font(r, size=13, bold=True, color="146C73")


def add_docx_bullets(cell, items: list[str], size=8.2) -> None:
    cell.text = ""
    for item in items:
        p = cell.add_paragraph(style=None) if cell.paragraphs[0].text else cell.paragraphs[0]
        p.paragraph_format.left_indent = Cm(0.15)
        p.paragraph_format.first_line_indent = Cm(-0.15)
        p.paragraph_format.space_after = Pt(2)
        r = p.add_run("• " + item)
        set_run_font(r, size=size)


def build_docx(path: Path) -> None:
    doc = Document()
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(0.9)
    section.bottom_margin = Cm(0.8)
    section.left_margin = Cm(1.1)
    section.right_margin = Cm(1.1)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(2)
    r = p.add_run(TITLE)
    set_run_font(r, size=24, bold=True, color="0B4F56")
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(SUBTITLE)
    set_run_font(r, size=9.5, color="49636A")
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(5)
    r = p.add_run(TEAM)
    set_run_font(r, size=8.5, bold=True, color="17233C")

    info = doc.add_table(rows=1, cols=2)
    info.alignment = WD_TABLE_ALIGNMENT.CENTER
    info.autofit = False
    info.columns[0].width = Cm(9.1)
    info.columns[1].width = Cm(9.1)
    left, right = info.rows[0].cells
    for cell in (left, right):
        set_cell_shading(cell, "EFF8F7")
        set_cell_margins(cell)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
    add_docx_bullets(left, OVERVIEW, 8.0)
    right.text = ""
    arch = [
        "STT/텍스트 → 판단 Qwen3-4B",
        "→ 불변 저장 → 비동기 검수 Qwen3-8B",
        "→ 관리자 집계 → 신규 holdout 검증",
        "→ 관리자 승인 후에만 모델 승격",
    ]
    add_docx_bullets(right, arch, 8.2)

    add_docx_heading(doc, "작품 추진과정")
    t = doc.add_table(rows=3, cols=2)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for row_idx, row in enumerate(t.rows):
        for col_idx, cell in enumerate(row.cells):
            idx = row_idx * 2 + col_idx
            no, label, desc = PROCESS[idx]
            set_cell_shading(cell, "F6FAFB" if idx % 2 == 0 else "FFFFFF")
            set_cell_margins(cell, top=65, bottom=65)
            cell.text = ""
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(1)
            r = p.add_run(f"{no}  {label}")
            set_run_font(r, size=8.4, bold=True, color="146C73")
            p = cell.add_paragraph()
            p.paragraph_format.space_after = Pt(0)
            r = p.add_run(desc)
            set_run_font(r, size=7.5)

    add_docx_heading(doc, "핵심 평가 결과")
    table = doc.add_table(rows=1, cols=3)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    hdr = table.rows[0].cells
    for i, text in enumerate(("평가 항목", "결과", "의미")):
        set_cell_shading(hdr[i], "146C73")
        hdr[i].text = ""
        p = hdr[i].paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(text)
        set_run_font(r, size=7.8, bold=True, color="FFFFFF")
    for idx, row in enumerate(RESULTS):
        cells = table.add_row().cells
        for i, text in enumerate(row):
            set_cell_shading(cells[i], "F4F8F8" if idx % 2 == 0 else "FFFFFF")
            set_cell_margins(cells[i], top=45, bottom=45)
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER if i == 1 else WD_ALIGN_PARAGRAPH.LEFT
            r = p.add_run(text)
            set_run_font(r, size=7.2, bold=(i == 1), color="17233C")

    add_docx_heading(doc, "차별점과 안전 원칙")
    grid = doc.add_table(rows=2, cols=2)
    grid.alignment = WD_TABLE_ALIGNMENT.CENTER
    for idx, (label, desc) in enumerate(DIFFERENTIATORS):
        cell = grid.cell(idx // 2, idx % 2)
        set_cell_shading(cell, "FFF7E9" if idx % 2 == 0 else "F5F1FB")
        set_cell_margins(cell, top=60, bottom=60)
        cell.text = ""
        p = cell.paragraphs[0]
        r = p.add_run(label + "  ")
        set_run_font(r, size=8.0, bold=True, color="A35B12")
        r = p.add_run(desc)
        set_run_font(r, size=7.4)

    add_docx_heading(doc, "기대효과 · 완성품 · 현재 경계")
    bottom = doc.add_table(rows=1, cols=2)
    bottom.alignment = WD_TABLE_ALIGNMENT.CENTER
    c1, c2 = bottom.rows[0].cells
    for c in (c1, c2):
        set_cell_margins(c, top=60, bottom=60)
    add_docx_bullets(c1, [
        "대형 API 의존을 낮춘 LoRA 기반 GPU 추론",
        "FastAPI·SQLite/SQLAlchemy·vLLM·Swagger",
        "구조 검증·Unicode diff·비동기 audit worker",
        "데이터/모델/결과 해시와 재현 가능한 runbook",
    ], 7.4)
    add_docx_bullets(c2, LIMITS, 7.4)

    for paragraph in doc.paragraphs:
        paragraph.paragraph_format.line_spacing = 1.0
    doc.save(path)


def pdf_styles(font_regular: str, font_bold: str):
    return {
        "body": ParagraphStyle("body", fontName=font_regular, fontSize=6.6, leading=9.0, textColor=HexColor("#17233C")),
        "small": ParagraphStyle("small", fontName=font_regular, fontSize=5.8, leading=7.5, textColor=HexColor("#44575C")),
        "head": ParagraphStyle("head", fontName=font_bold, fontSize=11, leading=13, textColor=HexColor("#0B4F56"), spaceAfter=3),
        "center": ParagraphStyle("center", fontName=font_bold, fontSize=6.5, leading=8, textColor=white, alignment=TA_CENTER),
        "card": ParagraphStyle("card", fontName=font_regular, fontSize=6.2, leading=8, textColor=HexColor("#17233C")),
    }


def draw_paragraph(c: Canvas, text: str, style, x: float, y_top: float, width: float, max_height: float) -> float:
    p = Paragraph(text, style)
    _, h = p.wrap(width, max_height)
    p.drawOn(c, x, y_top - h)
    return h


def build_pdf(path: Path, regular_font: Path, bold_font: Path) -> None:
    pdfmetrics.registerFont(TTFont("PanelKR", str(regular_font)))
    pdfmetrics.registerFont(TTFont("PanelKRBold", str(bold_font)))
    styles = pdf_styles("PanelKR", "PanelKRBold")
    c = Canvas(str(path), pagesize=A4)
    width, height = A4
    navy = HexColor("#0B4F56")
    teal = HexColor("#146C73")
    pale = HexColor("#EFF8F7")
    ink = HexColor("#17233C")
    orange = HexColor("#E99739")

    c.setFillColor(navy)
    c.rect(0, height - 43 * mm, width, 43 * mm, stroke=0, fill=1)
    c.setFillColor(HexColor("#37B7A5"))
    c.circle(width - 19 * mm, height - 14 * mm, 18 * mm, stroke=0, fill=1)
    c.setFillColor(HexColor("#0E5C64"))
    c.circle(width - 5 * mm, height - 33 * mm, 24 * mm, stroke=0, fill=1)
    c.setFillColor(white)
    c.setFont("PanelKRBold", 20)
    c.drawString(13 * mm, height - 17 * mm, TITLE)
    c.setFont("PanelKR", 7.5)
    c.drawString(13 * mm, height - 25 * mm, SUBTITLE)
    c.setFont("PanelKRBold", 6.5)
    c.drawString(13 * mm, height - 34 * mm, TEAM)

    margin = 12 * mm
    gap = 5 * mm
    col = (width - 2 * margin - gap) / 2
    y = height - 48 * mm

    c.setFillColor(pale)
    c.roundRect(margin, y - 38 * mm, col, 38 * mm, 3 * mm, stroke=0, fill=1)
    c.setFillColor(navy)
    c.setFont("PanelKRBold", 11)
    c.drawString(margin + 4 * mm, y - 7 * mm, "작품 개요")
    bullet_text = "<br/>".join([f"• {x}" for x in OVERVIEW])
    draw_paragraph(c, bullet_text, styles["body"], margin + 4 * mm, y - 11 * mm, col - 8 * mm, 24 * mm)

    x2 = margin + col + gap
    c.setFillColor(HexColor("#F5F1FB"))
    c.roundRect(x2, y - 38 * mm, col, 38 * mm, 3 * mm, stroke=0, fill=1)
    c.setFillColor(navy)
    c.setFont("PanelKRBold", 11)
    c.drawString(x2 + 4 * mm, y - 7 * mm, "듀얼모델 파이프라인")
    nodes = ["STT / 텍스트", "4B 판단 · 불변 저장", "8B 비동기 검수", "관리자 집계 · 승인"]
    nx = x2 + 4 * mm
    nw = (col - 12 * mm) / 4
    for i, node in enumerate(nodes):
        c.setFillColor(teal if i < 2 else HexColor("#66558B"))
        c.roundRect(nx + i * (nw + 1.3 * mm), y - 30 * mm, nw, 13 * mm, 1.5 * mm, stroke=0, fill=1)
        draw_paragraph(c, node, styles["center"], nx + i * (nw + 1.3 * mm), y - 20 * mm, nw, 10 * mm)
        if i < 3:
            c.setStrokeColor(HexColor("#89A4A8"))
            c.line(nx + i * (nw + 1.3 * mm) + nw, y - 23.5 * mm, nx + i * (nw + 1.3 * mm) + nw + 1.2 * mm, y - 23.5 * mm)
    c.setFillColor(HexColor("#5A6E73"))
    c.setFont("PanelKR", 5.6)
    c.drawString(x2 + 4 * mm, y - 35 * mm, "검수는 판단을 자동으로 덮어쓰지 않으며 실패 시 안전하게 차단합니다.")

    y -= 44 * mm
    c.setFillColor(navy)
    c.setFont("PanelKRBold", 11)
    c.drawString(margin, y, "작품 추진과정")
    y -= 5 * mm
    box_gap = 2 * mm
    box_w = (width - 2 * margin - 2 * box_gap) / 3
    box_h = 24 * mm
    for idx, (no, label, desc) in enumerate(PROCESS):
        row, cc = divmod(idx, 3)
        bx = margin + cc * (box_w + box_gap)
        by = y - row * (box_h + box_gap) - box_h
        c.setFillColor(HexColor("#F6FAFB") if idx % 2 == 0 else HexColor("#FFF8EC"))
        c.roundRect(bx, by, box_w, box_h, 2 * mm, stroke=0, fill=1)
        c.setFillColor(teal if idx % 2 == 0 else orange)
        c.setFont("PanelKRBold", 10)
        c.drawString(bx + 3 * mm, by + box_h - 7 * mm, no)
        c.setFillColor(ink)
        c.setFont("PanelKRBold", 7.2)
        c.drawString(bx + 13 * mm, by + box_h - 7 * mm, label)
        draw_paragraph(c, desc, styles["small"], bx + 3 * mm, by + box_h - 10 * mm, box_w - 6 * mm, 11 * mm)

    y = y - 2 * (box_h + box_gap) - 5 * mm
    c.setFillColor(navy)
    c.setFont("PanelKRBold", 11)
    c.drawString(margin, y, "핵심 평가 결과")
    y -= 3 * mm
    data = [[Paragraph("평가 항목", styles["center"]), Paragraph("결과", styles["center"]), Paragraph("해석", styles["center"])]]
    for a, b, d in RESULTS:
        data.append([Paragraph(a, styles["small"]), Paragraph(b, styles["card"]), Paragraph(d, styles["small"])])
    table = Table(data, colWidths=[40 * mm, 27 * mm, width - 2 * margin - 67 * mm], rowHeights=[7 * mm] + [8.2 * mm] * len(RESULTS))
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), teal),
        ("TEXTCOLOR", (0, 0), (-1, 0), white),
        ("BACKGROUND", (0, 1), (-1, -1), HexColor("#F5F8F8")),
        ("BACKGROUND", (0, 2), (-1, 2), white),
        ("BACKGROUND", (0, 4), (-1, 4), white),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 1), (1, -1), "CENTER"),
        ("GRID", (0, 0), (-1, -1), 0.3, HexColor("#C8D7D8")),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    _, th = table.wrap(width - 2 * margin, 55 * mm)
    table.drawOn(c, margin, y - th)
    y = y - th - 7 * mm

    c.setFillColor(navy)
    c.setFont("PanelKRBold", 11)
    c.drawString(margin, y, "차별점과 안전 원칙")
    y -= 5 * mm
    card_w = (width - 2 * margin - 3 * box_gap) / 4
    for idx, (label, desc) in enumerate(DIFFERENTIATORS):
        bx = margin + idx * (card_w + box_gap)
        c.setFillColor(HexColor("#FFF7E9") if idx % 2 == 0 else HexColor("#F5F1FB"))
        c.roundRect(bx, y - 25 * mm, card_w, 25 * mm, 2 * mm, stroke=0, fill=1)
        c.setFillColor(HexColor("#A35B12") if idx % 2 == 0 else HexColor("#66558B"))
        c.setFont("PanelKRBold", 7.5)
        c.drawString(bx + 3 * mm, y - 7 * mm, label)
        draw_paragraph(c, desc, styles["small"], bx + 3 * mm, y - 10 * mm, card_w - 6 * mm, 12 * mm)

    y -= 31 * mm
    c.setFillColor(navy)
    c.setFont("PanelKRBold", 11)
    c.drawString(margin, y, "완성품 · 기대효과 · 현재 경계")
    y -= 5 * mm
    lower_left = [
        "• FastAPI·SQLite/SQLAlchemy·vLLM·Swagger",
        "• 구조 검증·Unicode diff·비동기 audit worker",
        "• 4B 판단 LoRA·8B 검수 LoRA·SHA-256 manifest",
        "• 대형 API 의존을 낮추고 판단 provenance를 보존",
    ]
    lower_right = ["• " + x for x in LIMITS]
    c.setFillColor(pale)
    c.roundRect(margin, y - 31 * mm, col, 31 * mm, 2 * mm, stroke=0, fill=1)
    c.setFillColor(HexColor("#FFF3E3"))
    c.roundRect(x2, y - 31 * mm, col, 31 * mm, 2 * mm, stroke=0, fill=1)
    draw_paragraph(c, "<br/>".join(lower_left), styles["body"], margin + 4 * mm, y - 4 * mm, col - 8 * mm, 24 * mm)
    draw_paragraph(c, "<br/>".join(lower_right), styles["body"], x2 + 4 * mm, y - 4 * mm, col - 8 * mm, 24 * mm)

    c.setFillColor(HexColor("#50666B"))
    c.setFont("PanelKR", 5.6)
    c.drawCentredString(width / 2, 5 * mm, "※ 수치는 봉인 평가·회귀 기록 기준이며 전문가 인증 또는 운영 승인 성능을 의미하지 않습니다.")
    c.save()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=Path("docs/exhibition"))
    parser.add_argument("--regular-font", type=Path, required=True)
    parser.add_argument("--bold-font", type=Path, required=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    build_docx(args.output_dir / "AI_X_작품전시회_패널_적재적소_수정보완본.docx")
    build_pdf(
        args.output_dir / "AI_X_작품전시회_패널_적재적소_수정보완본.pdf",
        args.regular_font,
        args.bold_font,
    )


if __name__ == "__main__":
    main()
