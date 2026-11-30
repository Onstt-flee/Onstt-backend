"""Render the hierarchical RAG dual-model architecture Markdown as a CJK-safe PDF."""

from __future__ import annotations

import argparse
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.platypus import SimpleDocTemplate

from docs.architecture.generate_system_architecture_pdf import (
    KR_FONT,
    build_styles,
    markdown_to_story,
    register_fonts,
)


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_SOURCE = BASE_DIR / "HIERARCHICAL_RAG_DUAL_MODEL_ARCHITECTURE.md"
DEFAULT_OUTPUT = BASE_DIR / "hierarchical_rag_dual_model_architecture.pdf"


def footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setStrokeColor(colors.HexColor("#D5DEE5"))
    canvas.line(17 * mm, 13 * mm, A4[0] - 17 * mm, 13 * mm)
    canvas.setFont(KR_FONT, 7)
    canvas.setFillColor(colors.HexColor("#687781"))
    canvas.drawString(
        17 * mm,
        9 * mm,
        "계층형 Linguistic RAG 기반 듀얼모델 아키텍처",
    )
    canvas.drawRightString(A4[0] - 17 * mm, 9 * mm, str(doc.page))
    canvas.restoreState()


def build_pdf(source_path: Path, output_path: Path) -> None:
    register_fonts()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        leftMargin=17 * mm,
        rightMargin=17 * mm,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title="계층형 Linguistic RAG 기반 듀얼모델 아키텍처 및 데이터 흐름",
        author="Onstt-backend architecture working document",
        subject="일본어 판단모델, 계층형 RAG, 비동기 피드백 검수 데이터 흐름",
        creator="ReportLab",
    )
    styles = build_styles()
    source = source_path.read_text(encoding="utf-8")
    story = markdown_to_story(source, styles, doc.width)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    source = args.source.resolve()
    output = args.output.resolve()
    build_pdf(source, output)
    print(f"source: {source}")
    print(f"pdf: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
