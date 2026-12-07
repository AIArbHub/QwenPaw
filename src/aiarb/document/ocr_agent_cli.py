# -*- coding: utf-8 -*-
"""CLI entry point for OCR-only document extraction.

A lightweight alternative to ``intake_cli.py`` — runs OCR (or text-layer
extraction) and prints the result as JSON, without producing LDIR or
semantic artifacts.

Usage::

    # Auto mode: try text layer first, fall back to OCR if needed
    python -m aiarb.document.ocr_agent_cli auto <file_path>

    # Scan mode: force OCR (skip text layer)
    python -m aiarb.document.ocr_agent_cli scan <file_path>

    # Specify page range
    python -m aiarb.document.ocr_agent_cli scan <file_path> --pages 1-10

    # Specify page range (comma-separated)
    python -m aiarb.document.ocr_agent_cli scan <file_path> --pages 1,3,5

The SKILL.md ``ocr_extraction-zh`` references an ``ocr_agent.py`` script
that agents can invoke from the workspace root.  This module serves as
that script's canonical implementation — agents can call it via::

    python -m aiarb.document.ocr_agent_cli auto <file_path>

Output is a single JSON object on stdout::

    {
        "text": "...",
        "engine": "paddleocr",
        "pages_processed": 10,
        "total_pages": 384,
        "confidence": 0.92,
        "truncated": false
    }

On error::

    {"error": "message", "available_engines": []}
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


def _parse_pages(spec: str, total: int) -> list[int]:
    """Parse a page spec like '1-10' or '1,3,5' into a list of 1-based page numbers."""
    pages: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(\d+)-(\d+)$", part)
        if m:
            start, end = int(m.group(1)), int(m.group(2))
            pages.extend(range(start, min(end, total) + 1))
        else:
            try:
                p = int(part)
                if 1 <= p <= total:
                    pages.append(p)
            except ValueError:
                pass
    return sorted(set(pages))


def _get_pdf_page_count(file_path: Path) -> int:
    """Return PDF page count (0 on failure)."""
    try:
        import fitz
        doc = fitz.open(str(file_path))
        count = len(doc)
        doc.close()
        return count
    except Exception:
        return 0


def _try_text_layer(file_path: Path) -> str | None:
    """Try PyMuPDF text-layer extraction.  Returns text or None."""
    try:
        from aiarb.document.intake import _extract_pdf

        pages, _conf, _eng, _used_ocr = _extract_pdf(file_path, enable_ocr=False)
        text_parts = [
            block.text
            for page in pages
            for block in page.blocks
            if block.block_type not in ("ocr_needed", "empty")
            and block.text.strip()
        ]
        full_text = "\n\n".join(text_parts)
        if len(full_text.strip()) >= 100:
            return full_text
    except Exception:
        pass
    return None


def _run_ocr(
    file_path: Path,
    page_numbers: list[int] | None = None,
) -> dict[str, Any]:
    """Run OCR on the given PDF.  Returns a result dict."""
    try:
        from aiarb.document.ocr import OCREngine, load_default_ocr_config
    except ImportError as exc:
        return {"error": f"Failed to import OCR module: {exc}", "available_engines": []}

    config = load_default_ocr_config()
    if not config.enable_ocr:
        return {"error": "OCR is disabled in configuration", "available_engines": []}

    engine = OCREngine(config)
    available = engine.available_engines()
    if not available:
        return {
            "error": "No OCR engine available. Install one: pip install paddlepaddle paddleocr",
            "available_engines": [],
        }

    total_pages = _get_pdf_page_count(file_path)
    if total_pages == 0:
        return {"error": "Cannot determine PDF page count", "available_engines": available}

    if page_numbers is None:
        # Default: first 50 pages
        page_numbers = list(range(1, min(total_pages, 50) + 1))

    try:
        results = engine.ocr_pdf(str(file_path), pages=page_numbers)
    except Exception as exc:
        return {
            "error": f"OCR failed: {exc}",
            "available_engines": available,
        }

    texts = [r.text for r in results if r.text.strip()]
    if not texts:
        return {
            "error": "OCR returned no usable text",
            "available_engines": available,
            "pages_processed": len(results),
        }

    avg_conf = sum(r.confidence for r in results) / max(len(results), 1)
    return {
        "text": "\n\n".join(texts),
        "engine": results[0].engine if results else "unknown",
        "pages_processed": len(texts),
        "total_pages": total_pages,
        "confidence": round(avg_conf, 4),
        "truncated": total_pages > len(page_numbers),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="AIArb OCR Agent — extract text from scanned PDFs",
    )
    parser.add_argument(
        "mode",
        choices=["auto", "scan"],
        help="auto = try text layer first, fall back to OCR; scan = force OCR",
    )
    parser.add_argument(
        "file_path",
        type=str,
        help="Path to the PDF file",
    )
    parser.add_argument(
        "--pages",
        type=str,
        default=None,
        help="Page range (e.g. '1-10' or '1,3,5'). Default: first 50 pages.",
    )
    args = parser.parse_args(argv)

    file_path = Path(args.file_path).resolve()
    if not file_path.exists():
        print(json.dumps({"error": f"File not found: {file_path}"}, ensure_ascii=False))
        return 1

    if file_path.suffix.lower() != ".pdf":
        print(json.dumps(
            {"error": f"Only PDF files are supported, got: {file_path.suffix}"},
            ensure_ascii=False,
        ))
        return 1

    # Parse page spec
    page_numbers = None
    if args.pages:
        total = _get_pdf_page_count(file_path)
        page_numbers = _parse_pages(args.pages, total)
        if not page_numbers:
            print(json.dumps(
                {"error": f"Invalid page spec: {args.pages}"},
                ensure_ascii=False,
            ))
            return 1

    # Auto mode: try text layer first
    if args.mode == "auto":
        text = _try_text_layer(file_path)
        if text:
            total_pages = _get_pdf_page_count(file_path)
            result: dict[str, Any] = {
                "text": text,
                "engine": "text-layer",
                "pages_processed": total_pages,
                "total_pages": total_pages,
                "confidence": 1.0,
                "truncated": False,
            }
            print(json.dumps(result, ensure_ascii=False))
            return 0

    # Scan mode or text-layer failed → OCR
    result = _run_ocr(file_path, page_numbers)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if "text" in result else 1


if __name__ == "__main__":
    sys.exit(main())
