# -*- coding: utf-8 -*-
# flake8: noqa: E501
# pylint: disable=line-too-long
"""Shared utilities for file and shell tools."""

import io
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any

from ...constant import TRUNCATION_NOTICE_MARKER
from ...utils.io_utils import run_sync_io

logger = logging.getLogger(__name__)


# Default truncation limit
DEFAULT_MAX_BYTES = 50 * 1024

# Maximum file size to read into memory (200MB)
MAX_FILE_READ_BYTES = 200 * 1024 * 1024
TRUNCATION_METADATA_KEY = "aiarb_truncation"
MAX_TRUNCATION_NOTICE_BYTES = 1024


def _fit_truncation_notice(notice: str, info: dict[str, Any]) -> str:
    """Keep the user-facing recovery notice within its byte budget."""
    if len(notice.encode("utf-8")) <= MAX_TRUNCATION_NOTICE_BYTES:
        return notice

    if info.get("continuation_mode") == "artifact":
        compact = (
            TRUNCATION_NOTICE_MARKER
            + "\nOversized single line truncated; recovery details are in "
            "aiarb_truncation metadata."
            f"\nThe {info['excerpt_bytes']}-byte preview starts at line "
            f"{info['start_line']}. Inspect the saved artifact for the full "
            "content."
        )
    else:
        compact = (
            TRUNCATION_NOTICE_MARKER
            + "\nOutput truncated; recovery details are in "
            "aiarb_truncation metadata."
            f"\nTotal lines: {info['total_lines']}; "
            f"excerpt starts at line {info['start_line']} and contains "
            f"{info['excerpt_bytes']} bytes."
            f"\nContinue with read_file at line {info['read_from']}."
        )
    compact_bytes = compact.encode("utf-8")
    if len(compact_bytes) <= MAX_TRUNCATION_NOTICE_BYTES:
        return compact
    return compact_bytes[:MAX_TRUNCATION_NOTICE_BYTES].decode(
        "utf-8",
        errors="ignore",
    )


# pylint: disable=too-many-arguments
def build_truncation_metadata(
    *,
    file_path: str | None,
    file_size_bytes: int | None,
    total_lines: int,
    start_line: int,
    max_bytes: int,
    excerpt_bytes: int,
    read_from: int | None,
    block_index: int = 0,
) -> dict[str, Any]:
    """Build metadata and the matching user-facing truncation notice."""
    info = {
        "version": 1,
        "file_path": file_path,
        "file_size_bytes": file_size_bytes,
        "total_lines": total_lines,
        "start_line": start_line,
        "max_bytes": max_bytes,
        "excerpt_bytes": excerpt_bytes,
        "read_from": read_from,
    }
    if read_from is None:
        info["continuation_mode"] = "artifact"
        notice = (
            TRUNCATION_NOTICE_MARKER + "\nThe output above was truncated."
            f"\nThe full content is saved to the file and contains {total_lines} lines in total."
            f"\nThis excerpt starts at line {start_line} and covers the first {excerpt_bytes} bytes of an oversized line."
            "\nThe remaining content is part of the same oversized line, so line-based continuation is unavailable."
            f'\nInspect the saved artifact at file_path="{file_path or ""}" with a byte- or structure-aware tool.'
        )
    else:
        notice = (
            TRUNCATION_NOTICE_MARKER + "\nThe output above was truncated."
            f"\nThe full content is saved to the file and contains {total_lines} lines in total."
            f"\nThis excerpt starts at line {start_line} and covers the next {excerpt_bytes} bytes."
            "\nIf the current content is not enough, call `read_file` with "
            f'file_path="{file_path or ""}" start_line={read_from} to read more.'
        )
    info["notice"] = _fit_truncation_notice(notice, info)
    return {TRUNCATION_METADATA_KEY: {str(block_index): info}}


def safe_filename_part(value: str | None) -> str:
    """Return a short filesystem-safe filename component."""
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", value or "")[:64].strip("._-")
    return safe or "tool-result"


def save_text_output(
    text: str,
    output_dir: Path | str | None,
    *,
    name_hint: str | None = None,
    encoding: str = "utf-8",
) -> str | None:
    """Save full text output under ``output_dir`` and return its path.

    Raises ``OSError`` if the directory cannot be created or the file cannot
    be written, so callers can log context-specific failure details.
    """
    if output_dir is None:
        return None

    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    safe_id = safe_filename_part(name_hint)
    path = output_path / f"{safe_id}-{uuid.uuid4().hex}.txt"
    path.write_text(text, encoding=encoding)
    return str(path)


class ToolResultPruner:
    """Shared block-aware pruning for fresh and retained tool results."""

    def __init__(self, output_dir: Path | str | None) -> None:
        self._output_dir = output_dir or None

    @staticmethod
    def _block_type(block: Any) -> str | None:
        if isinstance(block, dict):
            return block.get("type")
        return getattr(block, "type", None)

    @staticmethod
    def _block_text(block: Any) -> str:
        if isinstance(block, dict):
            return block.get("text", "")
        return getattr(block, "text", "") or ""

    @staticmethod
    def _set_block_text(block: Any, text: str) -> None:
        if isinstance(block, dict):
            block["text"] = text
        else:
            block.text = text

    @staticmethod
    def _merge_metadata(
        metadata: dict[str, Any],
        patch: dict[str, Any],
    ) -> None:
        patch_by_block = patch.get(TRUNCATION_METADATA_KEY)
        if not isinstance(patch_by_block, dict):
            return
        current = metadata.setdefault(TRUNCATION_METADATA_KEY, {})
        if isinstance(current, dict):
            current.update(patch_by_block)

    @staticmethod
    def _encode_text(text: str, encoding: str) -> bytes | None:
        try:
            return text.encode(encoding)
        except UnicodeEncodeError:
            return None

    def _save_fresh_text(self, text: str, encoding: str) -> str | None:
        try:
            saved_path = save_text_output(
                text,
                self._output_dir,
                encoding=encoding,
            )
        except OSError as exc:
            logger.warning(
                "Failed to save tool result to file; returning the original "
                "result: %s",
                exc,
            )
            return None
        if saved_path is None:
            logger.warning(
                "Tool result exceeds the pruning limit but no artifact "
                "directory is configured; returning the original result",
            )
        return saved_path

    def prune_output(
        self,
        output: Any,
        *,
        max_bytes: int,
        metadata: dict[str, Any],
        encoding: str = "utf-8",
        fresh_size_slack_bytes: int = 0,
    ) -> tuple[Any, bool]:
        """Prune string or text-block output and merge metadata in place."""
        if isinstance(output, str):
            pruned, patch = self.prune_text(
                output,
                max_bytes=max_bytes,
                metadata=metadata,
                encoding=encoding,
                fresh_size_slack_bytes=fresh_size_slack_bytes,
            )
            self._merge_metadata(metadata, patch)
            return pruned, pruned != output
        if not isinstance(output, list):
            return output, False

        changed = False
        for index, block in enumerate(output):
            if self._block_type(block) != "text":
                continue
            text = self._block_text(block)
            pruned, patch = self.prune_text(
                text,
                max_bytes=max_bytes,
                metadata=metadata,
                encoding=encoding,
                block_index=index,
                fresh_size_slack_bytes=fresh_size_slack_bytes,
            )
            self._merge_metadata(metadata, patch)
            if pruned != text:
                self._set_block_text(block, pruned)
                changed = True
        return output, changed

    def prune_text(
        self,
        text: str,
        *,
        max_bytes: int,
        metadata: dict[str, Any] | None = None,
        encoding: str = "utf-8",
        block_index: int = 0,
        fresh_size_slack_bytes: int = 0,
    ) -> tuple[str, dict[str, Any]]:
        """Prune one text block, preserving fresh content unless saved."""
        if not text:
            return text, {}
        if TRUNCATION_NOTICE_MARKER in text:
            return truncate_text_output(
                text,
                max_bytes=max_bytes,
                metadata=metadata,
                encoding=encoding,
                block_index=block_index,
            )

        text_bytes = self._encode_text(text, encoding)
        if text_bytes is None or (
            len(text_bytes) <= max_bytes + fresh_size_slack_bytes
        ):
            return text, {}

        saved_path = self._save_fresh_text(text, encoding)
        if saved_path is None:
            return text, {}

        candidate, patch = truncate_text_output(
            text,
            start_line=1,
            total_lines=text.count("\n") + 1,
            max_bytes=max_bytes,
            file_path=saved_path,
            file_size_bytes=len(text_bytes),
            encoding=encoding,
            block_index=block_index,
        )
        if TRUNCATION_NOTICE_MARKER not in candidate:
            return text, {}
        return candidate, patch


# pylint: disable=too-many-return-statements
# pylint: disable=too-many-arguments
def _truncate_fresh(
    text: str,
    start_line: int,
    total_lines: int,
    max_bytes: int,
    file_path: str | None,
    file_size_bytes: int | None,
    encoding: str,
    block_index: int,
) -> tuple[str, dict[str, Any]]:
    """Truncate fresh text (no prior truncation marker) by bytes with line integrity.

    Slices at the byte boundary and appends a truncation notice with a continuation
    hint so callers know which line to read next.

    An oversized final line gets a bounded preview backed by the saved artifact;
    line-based continuation is intentionally disabled for that preview.
    """
    text_bytes = text.encode(encoding)

    # Under the byte limit — return as-is without any modification.
    if len(text_bytes) <= max_bytes:
        return text, {}

    # Slice at the byte boundary.
    # This can land mid-line. Oversized final lines are kept as bounded,
    # artifact-backed previews below instead of being restored in full.
    truncated = text_bytes[:max_bytes]
    # Decode back to str; errors="ignore" drops any split multi-byte character
    # at the cut boundary without raising an exception.
    result = truncated.decode(encoding, errors="ignore")

    # Count '\n' characters to determine how many complete lines are included.
    # The tail after the final '\n' is a partial line that will be covered by
    # the next read starting at next_line.
    newline_count = result.count("\n")

    # Compute the first line number not yet fully included in this chunk.
    next_line = start_line + max(1, newline_count)

    if newline_count == 0:
        # The preview contains no complete line, even when later lines exist
        # in the source. Advancing to start_line + 1 would silently skip the
        # unshown remainder of the current oversized line, while repeating
        # start_line cannot make progress. Recover from the artifact instead.
        read_from = None
    elif next_line <= total_lines:
        # Truncation fell before the last line — continue reading from next_line.
        read_from = next_line
    elif start_line < total_lines:
        # next_line overshot total_lines, meaning the cut landed inside the last line.
        # Re-read from the start of the last line so the caller gets it in full.
        read_from = total_lines
    else:
        # Keep the bounded preview and direct recovery to the saved artifact;
        # line pagination cannot advance safely from this range.
        read_from = None

    metadata = build_truncation_metadata(
        file_path=file_path,
        file_size_bytes=file_size_bytes or len(text_bytes),
        total_lines=total_lines,
        start_line=start_line,
        max_bytes=max_bytes,
        excerpt_bytes=len(result.encode(encoding)),
        read_from=read_from,
        block_index=block_index,
    )
    info = metadata[TRUNCATION_METADATA_KEY][str(block_index)]
    return result + info["notice"], metadata


def _legacy_truncation_metadata(
    text: str,
    block_index: int,
) -> dict[str, Any]:
    """Recover enough metadata to compact persisted pre-metadata results."""
    notice = text.split(TRUNCATION_NOTICE_MARKER, 1)[1]
    patterns = {
        "total_lines": r"contains (\d+) lines in total",
        "start_line": r"starts at line (\d+)",
        "max_bytes": r"covers the next (\d+) bytes",
        "read_from": r"start_line=(\d+) to read more",
    }
    values = {}
    for key, pattern in patterns.items():
        match = re.search(pattern, notice)
        if not match:
            return {}
        values[key] = int(match.group(1))
    path_match = re.search(
        r'file_path=(?:"(?P<quoted>[^"]*)"|(?P<legacy>.*?)) '
        r"start_line=\d+ to read more",
        notice,
    )
    file_path = None
    if path_match:
        file_path = path_match.group("quoted")
        if file_path is None:
            file_path = path_match.group("legacy")
    return build_truncation_metadata(
        file_path=file_path,
        file_size_bytes=None,
        excerpt_bytes=len(text.split(TRUNCATION_NOTICE_MARKER, 1)[0].encode()),
        total_lines=values["total_lines"],
        start_line=values["start_line"],
        max_bytes=values["max_bytes"],
        read_from=values["read_from"],
        block_index=block_index,
    )


def _retruncate(
    text: str,
    max_bytes: int,
    metadata: dict[str, Any] | None,
    encoding: str,
    block_index: int,
) -> tuple[str, dict[str, Any]]:
    """Re-truncate text that was previously truncated (contains TRUNCATION_NOTICE_MARKER).

    Metadata is authoritative. Text parsing is only used to migrate persisted
    results created before truncation metadata was introduced.
    """
    current = dict(metadata or {})
    by_block = current.get(TRUNCATION_METADATA_KEY)
    if not isinstance(by_block, dict):
        by_block = {}
    info = by_block.get(str(block_index))
    if not isinstance(info, dict):
        legacy = _legacy_truncation_metadata(text, block_index)
        legacy_by_block = legacy.get(TRUNCATION_METADATA_KEY, {})
        info = legacy_by_block.get(str(block_index))
    if not isinstance(info, dict):
        return text, {}

    try:
        start_line = int(str(info.get("start_line")))
        total_lines = int(str(info.get("total_lines")))
    except (TypeError, ValueError):
        return text, {}
    if start_line < 1 or total_lines < start_line:
        return text, {}

    old_notice = info.get("notice", "")
    original_content = (
        text[: -len(old_notice)]
        if old_notice and text.endswith(old_notice)
        else text.split(TRUNCATION_NOTICE_MARKER, 1)[0]
    )

    text_bytes = original_content.encode(encoding)

    if len(text_bytes) <= max_bytes:
        return text, {}

    # Re-slice to the new byte limit.
    # Because every line is assumed to be shorter than DEFAULT_MAX_BYTES, the cut
    # always falls somewhere mid-line, so at least one complete line is preserved.
    truncated_bytes = text_bytes[:max_bytes]
    # errors="ignore" silently drops any incomplete multi-byte character at the cut boundary.
    result = truncated_bytes.decode(encoding, errors="ignore")
    # Each '\n' in result corresponds to one fully-included line;
    # anything after the last '\n' is a partial line that was cut off.
    newline_count = result.count("\n")

    # The next read should start at the line immediately after all complete lines.
    # max(1, ...) guards against a zero-newline preview.
    next_line = start_line + max(1, newline_count)
    read_from = (
        None if info.get("continuation_mode") == "artifact" else next_line
    )
    updated = build_truncation_metadata(
        file_path=info.get("file_path"),
        file_size_bytes=info.get("file_size_bytes"),
        total_lines=total_lines,
        start_line=start_line,
        max_bytes=max_bytes,
        excerpt_bytes=len(result.encode(encoding)),
        read_from=read_from,
        block_index=block_index,
    )
    updated_info = updated[TRUNCATION_METADATA_KEY][str(block_index)]
    return result + updated_info["notice"], updated


# pylint: disable=too-many-arguments
def truncate_text_output(
    text: str,
    start_line: int = 1,
    total_lines: int = 0,
    max_bytes: int = DEFAULT_MAX_BYTES,
    file_path: str | None = None,
    file_size_bytes: int | None = None,
    metadata: dict[str, Any] | None = None,
    encoding: str = "utf-8",
    block_index: int = 0,
) -> tuple[str, dict[str, Any]]:
    """Truncate file output by bytes with line integrity.

    If text is under byte limit, return as-is.
    If over limit, truncate at the last complete line that fits,
    allowing the next read to start from a fresh line.

    Dispatches to :func:`_truncate_fresh` for text seen for the first time, or to
    :func:`_retruncate` when the text already contains a TRUNCATION_NOTICE_MARKER
    from a previous pass.

    Args:
        text: The output text to truncate.
        start_line: The starting line number (1-based). Ignored when text already
            contains a truncation notice (values are parsed from the notice instead).
        total_lines: Total lines in the original file. Ignored when text already
            contains a truncation notice (values are parsed from the notice instead).
        max_bytes: Maximum size in bytes.
        file_path: Optional file path to include in the truncation notice.
        encoding: Character encoding used for byte-length calculation and decoding.

    Returns:
        A ``(text, metadata_patch)`` tuple. The patch is empty when no
        truncation was needed.
    """
    if not text:
        return text, {}
    if max_bytes <= 0:
        return text, {}

    try:
        if TRUNCATION_NOTICE_MARKER in text:
            return _retruncate(
                text,
                max_bytes=max_bytes,
                metadata=metadata,
                encoding=encoding,
                block_index=block_index,
            )
        else:
            return _truncate_fresh(
                text,
                start_line=start_line,
                total_lines=total_lines,
                max_bytes=max_bytes,
                file_path=file_path,
                file_size_bytes=file_size_bytes,
                encoding=encoding,
                block_index=block_index,
            )
    except Exception:
        logger.warning(
            "truncate_text_output failed, returning original text",
            exc_info=True,
        )
        return text, {}


#: File extensions that are binary document formats requiring
#: dedicated extraction rather than raw byte decoding.
_BINARY_DOC_SUFFIXES = frozenset({
    ".docx", ".doc", ".pdf", ".xlsx", ".xls", ".pptx", ".ppt",
    ".odt", ".ods", ".odp", ".rtf",
})


def _try_extract_binary_doc(path: Path) -> str | None:
    """Extract text from a binary document.

    Degradation chain (each step tried only if the previous yields no
    usable text):

    1. **markitdown** — covers .docx, .pdf, .xlsx, .pptx, …
    2. **stdlib .docx** — zipfile + XML extraction (no extra deps)
    3. **PyMuPDF text-layer** — direct PDF text-block extraction
    4. **OCR fallback** — PaddleOCR > EasyOCR > Tesseract > Cloud
       (only for PDFs whose text layer is empty or near-empty)

    Returns ``None`` when extraction is not applicable (non-binary
    suffix) so the caller falls back to the raw byte read path.
    For binary formats where all extraction methods fail, returns a
    human-readable hint string instead of ``None`` to prevent the
    caller from returning garbled bytes to the agent.
    """
    suffix = path.suffix.lower()
    if suffix not in _BINARY_DOC_SUFFIXES:
        return None

    # --- Step 1: markitdown (covers all supported formats) ---
    try:
        from markitdown import MarkItDown

        converter = MarkItDown()
        result = converter.convert(str(path))
        text = result.text_content or ""
        if text.strip():
            return text.replace("\r\n", "\n").replace("\r", "\n")
    except ImportError:
        # markitdown not installed — continue to fallback below.
        pass
    except Exception:
        logger.debug(
            "markitdown extraction failed for %s, trying fallback",
            path,
            exc_info=True,
        )

    # --- Step 2: stdlib-only .docx extraction (no extra deps) ---
    if suffix == ".docx":
        extracted = _extract_docx_stdlib(path)
        if extracted:
            return extracted
        return _build_extraction_failed_hint(path)

    # --- Step 3 & 4: PDF → PyMuPDF text-layer → OCR fallback ---
    if suffix == ".pdf":
        return _try_extract_pdf_with_ocr(path)

    # --- Other binary formats (xlsx, pptx, etc.) — no more fallbacks ---
    logger.warning(
        "Cannot extract %s: markitdown is not installed or failed. "
        "Install with: pip install markitdown",
        path,
    )
    return _build_extraction_failed_hint(path)


# -- PDF extraction with OCR fallback ---------------------------------------

#: Maximum pages to OCR in a single read_file call.  Prevents multi-hundred
#: page PDFs from blocking the agent for tens of minutes.
_OCR_MAX_PAGES = 50

#: Minimum text length (chars) for text-layer extraction to be considered
#: successful.  Below this threshold the PDF is treated as a scanned doc.
_PDF_TEXT_LAYER_MIN_CHARS = 100


def _try_extract_pdf_with_ocr(path: Path) -> str | None:
    """Unified PDF extraction gateway: text-layer → OCR → friendly hint.

    Reuses ``aiarb.document.intake._extract_pdf`` for text-layer
    extraction and ``aiarb.document.ocr.OCREngine`` for OCR fallback,
    so the agent's ``read_file`` tool benefits from the same OCR
    pipeline already used by the DocumentTools REST API.
    """
    # 3a: Try PyMuPDF text-layer extraction (no OCR yet)
    try:
        from aiarb.document.intake import _extract_pdf

        pages, _confidence, _ocr_engine, _used_ocr = _extract_pdf(
            path, enable_ocr=False,
        )
        # Collect text from non-flagged blocks only
        text_parts = [
            block.text
            for page in pages
            for block in page.blocks
            if block.block_type not in ("ocr_needed", "empty")
            and block.text.strip()
        ]
        full_text = "\n\n".join(text_parts)

        if len(full_text.strip()) >= _PDF_TEXT_LAYER_MIN_CHARS:
            # Text-layer extraction succeeded
            return full_text

        # Text layer exists but is very thin — might be a mixed PDF.
        # If we got *some* text, return it and note possible missing content.
        if full_text.strip() and not any(
            block.block_type == "ocr_needed"
            for page in pages
            for block in page.blocks
        ):
            return full_text
    except Exception:
        logger.debug(
            "PyMuPDF text extraction failed for %s", path, exc_info=True,
        )

    # 3b: Text layer empty or near-empty → try OCR
    return _try_ocr_fallback(path)


def _try_ocr_fallback(path: Path) -> str | None:
    """Use the project's built-in OCR engine to extract text from a PDF.

    Delegates to ``aiarb.document.ocr.OCREngine`` which auto-detects
    the best available engine (PaddleOCR > EasyOCR > Tesseract > Cloud).
    Limits OCR to the first ``_OCR_MAX_PAGES`` pages to prevent
    blocking on very large documents.

    If no OCR engine is installed, **automatically installs** the
    recommended engine (PaddleOCR first, then EasyOCR, then Tesseract)
    following the same priority order as the DocumentTools OCR config
    page, then retries OCR.
    """
    try:
        from aiarb.document.ocr import (
            OCREngine,
            load_default_ocr_config,
        )

        config = load_default_ocr_config()
        if not config.enable_ocr:
            logger.info("OCR is disabled in config; skipping OCR fallback")
            return _build_ocr_disabled_hint(path)

        engine = OCREngine(config)
        available = engine.available_engines()

        if not available:
            # No OCR engine installed — auto-install the recommended one
            logger.info(
                "No OCR engine available; auto-installing recommended engine",
            )
            install_result = _auto_install_ocr_engine()
            if not install_result["success"]:
                return _build_install_failed_hint(
                    path, install_result.get("stderr_tail", ""),
                )

            # Re-check availability after installation
            # Clear any cached availability flags
            config = load_default_ocr_config()
            engine = OCREngine(config)
            available = engine.available_engines()
            if not available:
                return _build_install_failed_hint(
                    path,
                    install_result.get("stderr_tail", ""),
                )
            logger.info(
                "OCR engine auto-installed successfully: %s", available,
            )

        # Determine page count
        total_pages = _get_pdf_page_count(path)
        if total_pages == 0:
            # Page count detection failed (e.g. PyMuPDF not installed).
            # Don't give up — try OCR on the first _OCR_MAX_PAGES pages
            # anyway; the OCR engine may be able to open the PDF itself.
            logger.warning(
                "Could not determine page count for %s; "
                "attempting OCR on first %d pages",
                path, _OCR_MAX_PAGES,
            )
            total_pages = _OCR_MAX_PAGES

        ocr_pages = min(total_pages, _OCR_MAX_PAGES)
        if total_pages > _OCR_MAX_PAGES:
            logger.info(
                "PDF has %d pages; OCR will process first %d only",
                total_pages, ocr_pages,
            )

        # Perform OCR
        page_numbers = list(range(1, ocr_pages + 1))
        results = engine.ocr_pdf(str(path), pages=page_numbers)
        texts = [r.text for r in results if r.text.strip()]

        if texts:
            extracted = "\n\n".join(texts)
            if total_pages > ocr_pages:
                extracted += (
                    f"\n\n[注意：PDF 共 {total_pages} 页，"
                    f"仅对前 {ocr_pages} 页执行了 OCR。"
                    f"如需后续页面内容，请分段上传或告知具体页码。]"
                )
            logger.info(
                "OCR succeeded for %s: %d/%d pages, engine=%s",
                path.name, len(texts), ocr_pages,
                results[0].engine if results else "unknown",
            )
            return extracted
        else:
            logger.warning("OCR returned no usable text for %s", path)
            return _build_ocr_failed_hint(path, available)

    except Exception as exc:
        logger.warning(
            "OCR fallback failed for %s: %s", path, exc, exc_info=True,
        )
        return _build_ocr_error_hint(path, str(exc))


# -- OCR auto-install -------------------------------------------------------

#: Maximum time (seconds) to wait for a single pip install before giving up.
_OCR_INSTALL_TIMEOUT = 300

#: RAM thresholds (GB) for engine selection.
_RAM_MINIMAL = 4       # Below this: only Tesseract is viable
_RAM_MODERATE = 8      # Below this: EasyOCR or Tesseract; no PaddleOCR/MiniCPM
_RAM_COMFORTABLE = 16  # Below this: PaddleOCR OK but MiniCPM only with GPU

#: VRAM thresholds (GB) for GPU-based engine selection.
_VRAM_MINICPM_MIN = 6   # MiniCPM-V needs >=6GB VRAM
_VRAM_PADDLE_GPU = 4    # PaddleOCR GPU mode needs >=4GB VRAM

#: Disk space thresholds (GB) for engine selection.
_DISK_MINICPM = 5   # MiniCPM model weights ~4GB
_DISK_PADDLE = 4    # PaddleOCR packages ~3GB
_DISK_EASYOCR = 2   # EasyOCR + torch ~500MB-1GB
_DISK_TESSERACT = 1  # Tesseract ~50MB


def _detect_hardware() -> dict:
    """Detect hardware capabilities for OCR engine selection.

    Returns a dict with:
        has_gpu: bool — NVIDIA GPU with CUDA detected
        vram_gb: float — GPU VRAM in GB (0 if no GPU)
        ram_gb: float — system RAM in GB
        disk_gb: float — free disk space on the system drive in GB
        platform: str — operating system
    """
    import os as _os
    import shutil as _shutil
    import subprocess as _subprocess

    hw = {
        "has_gpu": False,
        "vram_gb": 0.0,
        "ram_gb": 0.0,
        "disk_gb": 0.0,
        "platform": _os.name,
    }

    # --- Detect GPU (NVIDIA CUDA) ---
    try:
        nvidia_smi = _shutil.which("nvidia-smi")
        if nvidia_smi:
            proc = _subprocess.run(
                [nvidia_smi, "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, timeout=10,
            )
            if proc.returncode == 0:
                output = proc.stdout.decode("utf-8", errors="replace").strip()
                if output:
                    # First line = first GPU's VRAM in MiB
                    vram_mib = float(output.splitlines()[0].strip())
                    hw["vram_gb"] = round(vram_mib / 1024, 1)
                    hw["has_gpu"] = hw["vram_gb"] > 0
    except Exception:
        pass

    # Also check via torch if available (catches CUDA without nvidia-smi)
    if not hw["has_gpu"]:
        try:
            import torch  # noqa: F401
            if torch.cuda.is_available():
                props = torch.cuda.get_device_properties(0)
                hw["vram_gb"] = round(props.total_mem / 1024**3, 1)
                hw["has_gpu"] = True
        except Exception:
            pass

    # --- Detect system RAM ---
    try:
        if _os.name == "nt":
            # Windows: use ctypes to get memory status
            import ctypes
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(stat)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            hw["ram_gb"] = round(stat.ullTotalPhys / 1024**3, 1)
        else:
            # Linux/macOS: read /proc/meminfo or use sysctl
            if _os.path.exists("/proc/meminfo"):
                with open("/proc/meminfo") as f:
                    for line in f:
                        if line.startswith("MemTotal:"):
                            kb = int(line.split()[1])
                            hw["ram_gb"] = round(kb / 1024**2, 1)
                            break
            else:
                proc = _subprocess.run(
                    ["sysctl", "-n", "hw.memsize"],
                    capture_output=True, timeout=5,
                )
                if proc.returncode == 0:
                    bytes_val = int(proc.stdout.decode().strip())
                    hw["ram_gb"] = round(bytes_val / 1024**3, 1)
    except Exception:
        pass

    # --- Detect free disk space on system drive ---
    try:
        if _os.name == "nt":
            import ctypes
            free_bytes = ctypes.c_ulonglong(0)
            ctypes.windll.kernel32.GetDiskFreeSpaceExW(
                ctypes.c_wchar_p(_os.path.abspath("\\")),
                None, None, ctypes.byref(free_bytes),
            )
            hw["disk_gb"] = round(free_bytes.value / 1024**3, 1)
        else:
            statvfs = _os.statvfs("/")
            hw["disk_gb"] = round(statvfs.f_bavail * statvfs.f_frsize / 1024**3, 1)
    except Exception:
        pass

    logger.info(
        "Hardware detected: GPU=%s VRAM=%.1fGB RAM=%.1fGB Disk=%.1fGB",
        hw["has_gpu"], hw["vram_gb"], hw["ram_gb"], hw["disk_gb"],
    )
    return hw


def _select_engine_for_hardware(hw: dict) -> list[tuple[str, list[str], bool]]:
    """Select the best OCR engine install order based on hardware.

    Returns a list of (engine_name, pip_packages, needs_tesseract_binary)
    tuples sorted by priority for the detected hardware.

    Engine profiles:
      - MiniCPM-V: best accuracy, needs GPU (VRAM≥6GB) + disk≥5GB + RAM≥8GB
      - PaddleOCR: high accuracy, CPU-capable, disk≥4GB + RAM≥8GB (4GB GPU)
      - EasyOCR:   medium accuracy, needs torch, disk≥2GB + RAM≥4GB
      - Tesseract: low CJK accuracy, lightweight, any hardware

    Priority logic:
      - With GPU (VRAM≥6GB): MiniCPM > PaddleOCR > EasyOCR > Tesseract
      - With GPU (VRAM≥4GB): PaddleOCR > EasyOCR > Tesseract
      - No GPU, RAM≥8GB:     EasyOCR > PaddleOCR > Tesseract
        (EasyOCR is lighter and faster to install than PaddleOCR;
         PaddleOCR has better CJK accuracy but ~3GB install)
      - No GPU, RAM≥4GB:     EasyOCR > Tesseract
      - Low-resource:         Tesseract
    """
    has_gpu = hw["has_gpu"]
    vram = hw["vram_gb"]
    ram = hw["ram_gb"]
    disk = hw["disk_gb"]

    candidates: list[tuple[str, list[str], bool, int]] = []
    # (engine_name, pip_packages, needs_tess_binary, priority_score)
    # Higher priority_score = try first

    # --- MiniCPM-V: best accuracy, GPU strongly recommended ---
    if has_gpu and vram >= _VRAM_MINICPM_MIN and disk >= _DISK_MINICPM and ram >= _RAM_MODERATE:
        candidates.append((
            "minicpm",
            ["torch", "torchvision", "transformers", "accelerate", "Pillow"],
            False,
            100,  # Highest priority when GPU is available
        ))

    # --- PaddleOCR: best Chinese accuracy ---
    # Only recommend when RAM≥8GB and disk≥4GB (it's a heavyweight install)
    if disk >= _DISK_PADDLE and ram >= _RAM_MODERATE:
        # With GPU (VRAM≥4GB): high priority
        # Without GPU but enough RAM: medium priority (CPU mode works but slower)
        priority = 90 if (has_gpu and vram >= _VRAM_PADDLE_GPU) else 50
        candidates.append((
            "paddleocr",
            ["paddlepaddle", "paddleocr", "paddlex"],
            False,
            priority,
        ))

    # --- EasyOCR: good balance of accuracy and install size ---
    # Lighter than PaddleOCR (~1GB vs ~3GB), good multilingual support.
    # Without GPU: higher priority than PaddleOCR (faster install, less disk).
    if disk >= _DISK_EASYOCR and ram >= _RAM_MINIMAL:
        if has_gpu and vram >= _VRAM_PADDLE_GPU:
            priority = 80  # GPU available but PaddleOCR is better for CJK
        else:
            priority = 70  # No GPU: EasyOCR is the best bang-for-buck
        candidates.append((
            "easyocr",
            ["easyocr"],
            False,
            priority,
        ))

    # --- Tesseract: lightweight, always viable as last resort ---
    candidates.append((
        "tesseract",
        ["pytesseract", "pdf2image", "Pillow"],
        True,  # needs_tess_binary on Windows
        10,  # Lowest priority
    ))

    # Sort by priority descending
    candidates.sort(key=lambda c: c[3], reverse=True)

    # Return without the priority score
    return [(name, pkgs, tess) for name, pkgs, tess, _ in candidates]


def _detect_china_network() -> bool:
    """Detect if the user is likely in China (for pip mirror selection).

    Reuses the same logic as ``document_tools.py:_detect_china_network``.
    """
    import os as _os

    lang = (
        _os.environ.get("LANG", "")
        + _os.environ.get("LC_ALL", "")
        + _os.environ.get("LC_CTYPE", "")
    )
    if "zh_CN" in lang or "zh_HK" in lang or "zh_TW" in lang:
        return True

    region = _os.environ.get("AIARB_REGION", "").lower()
    if region in ("cn", "china", "prc"):
        return True
    if region in ("us", "eu", "global"):
        return False

    try:
        import urllib.request
        req = urllib.request.Request(
            "https://ipapi.co/country/",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            country = resp.read().decode("utf-8", errors="replace").strip().upper()
            if country in ("CN", "HK", "TW", "MO"):
                return True
    except Exception:
        pass

    return False


def _auto_install_ocr_engine() -> dict:
    """Auto-install the best OCR engine based on hardware detection.

    Detects the user's hardware (GPU VRAM, system RAM, disk space) and
    selects the best engine to install:
      - NVIDIA GPU (VRAM≥6GB): MiniCPM-V → PaddleOCR → EasyOCR → Tesseract
      - NVIDIA GPU (VRAM≥4GB): PaddleOCR → EasyOCR → Tesseract
      - No GPU, RAM≥8GB:       PaddleOCR(CPU) → EasyOCR → Tesseract
      - Low-resource:          Tesseract

    Tries engines in priority order; returns immediately after the
    first successful install.

    Returns a dict with:
        success: bool
        engine: str (which engine was installed)
        stderr_tail: str (last 500 chars of stderr, for debugging)
    """
    import shutil
    import subprocess
    import sys as _sys

    # Detect hardware and select engine priority
    hw = _detect_hardware()
    install_order = _select_engine_for_hardware(hw)

    engine_names = [e[0] for e in install_order]
    logger.info(
        "OCR auto-install priority based on hardware: %s",
        " → ".join(engine_names),
    )

    use_mirror = _detect_china_network()

    for engine_name, pip_packages, need_tess_binary in install_order:
        logger.info(
            "Attempting to install OCR engine '%s' (packages: %s)",
            engine_name, pip_packages,
        )

        # Build pip command
        pip_exe = shutil.which("pip") or shutil.which("pip3")
        if pip_exe:
            cmd = [pip_exe, "install", "--disable-pip-version-check", "--no-input"]
        else:
            cmd = [_sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input"]

        if use_mirror:
            cmd += [
                "-i", "https://mirrors.aliyun.com/pypi/simple/",
                "--trusted-host", "mirrors.aliyun.com",
            ]
        cmd += pip_packages

        logger.info("Running: %s", " ".join(cmd))

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=_OCR_INSTALL_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            logger.warning(
                "pip install timed out for '%s' after %ds",
                engine_name, _OCR_INSTALL_TIMEOUT,
            )
            continue
        except Exception as exc:
            logger.warning("pip install failed for '%s': %s", engine_name, exc)
            continue

        if proc.returncode != 0:
            stderr_tail = proc.stderr.decode("utf-8", errors="replace")[-500:] if proc.stderr else ""
            logger.warning(
                "pip install failed for '%s' (exit %d): %s",
                engine_name, proc.returncode, stderr_tail,
            )
            continue

        # pip install succeeded — handle Tesseract binary on Windows
        if need_tess_binary and _sys.platform == "win32":
            tess_result = _install_tesseract_binary_windows_sync()
            if not tess_result["success"]:
                logger.warning(
                    "Tesseract pip packages installed but binary install failed: %s",
                    tess_result.get("message", ""),
                )
                # Still consider it a partial success — pytesseract is
                # installed, user just needs the binary.  But try next engine.
                continue

        logger.info(
            "OCR engine '%s' installed successfully", engine_name,
        )
        return {
            "success": True,
            "engine": engine_name,
            "stderr_tail": "",
        }

    # All engines failed
    return {
        "success": False,
        "engine": "",
        "stderr_tail": "All OCR engine installation attempts failed",
    }


def _install_tesseract_binary_windows_sync() -> dict:
    """Download and install Tesseract OCR binary on Windows (sync version).

    This is a synchronous wrapper around the async version in
    ``document_tools.py``, reused for the ``read_file`` code path
    which runs in a thread pool.
    """
    import os as _os
    import urllib.request

    tess_url = (
        "https://github.com/UB-Mannheim/tesseract/releases/download/"
        "v5.4.0.20240606/tesseract-ocr-w64-setup-v5.4.0.20240606.exe"
    )
    tess_install_dir = _os.environ.get(
        "TESSERACT_HOME",
        _os.path.join(
            _os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            "Tesseract-OCR",
        ),
    )
    tess_exe = _os.path.join(tess_install_dir, "tesseract.exe")

    if _os.path.exists(tess_exe):
        return {"success": True, "message": "Already installed", "tesseract_path": tess_exe}

    import tempfile
    installer_path = _os.path.join(tempfile.gettempdir(), "tesseract-ocr-installer.exe")

    try:
        req = urllib.request.Request(tess_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            with open(installer_path, "wb") as f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
    except Exception as e:
        return {"success": False, "message": f"Download failed: {e}", "tesseract_path": ""}

    import subprocess
    try:
        proc = subprocess.run(
            [installer_path, "/S", f"/D={tess_install_dir}"],
            capture_output=True,
            timeout=120,
        )
    except Exception as e:
        return {"success": False, "message": f"Installer failed: {e}", "tesseract_path": ""}

    try:
        _os.remove(installer_path)
    except OSError:
        pass

    if _os.path.exists(tess_exe):
        return {"success": True, "message": "Installed", "tesseract_path": tess_exe}
    else:
        return {"success": False, "message": "Binary not found after install", "tesseract_path": ""}


def _get_pdf_page_count(path: Path) -> int:
    """Return the number of pages in a PDF file (0 on failure).

    Tries PyMuPDF first, then pypdf as fallback.
    """
    # Try PyMuPDF
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(str(path))
        count = len(doc)
        doc.close()
        return count
    except Exception:
        pass

    # Try pypdf
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        return len(reader.pages)
    except Exception:
        pass

    # Try pdfplumber
    try:
        import pdfplumber
        with pdfplumber.open(str(path)) as pdf:
            return len(pdf.pages)
    except Exception:
        pass

    logger.debug("Failed to get PDF page count for %s", path, exc_info=True)
    return 0


def _build_ocr_disabled_hint(path: Path) -> str:
    """Hint when OCR is explicitly disabled in config."""
    return (
        f"[文件 {path.name} 是扫描版 PDF（无文本层），"
        f"但 OCR 已在配置中禁用。\n"
        f"请在设置 → OCR 配置中启用 OCR 后重试。]"
    )


def _build_install_failed_hint(path: Path, stderr_tail: str) -> str:
    """Hint when all OCR engine auto-install attempts failed."""
    return (
        f"[文件 {path.name} 是扫描版 PDF（无文本层），"
        f"系统已检测硬件配置并尝试自动安装 OCR 引擎，但安装失败。\n"
        f"错误信息: {stderr_tail[-300:] if stderr_tail else '未知错误'}\n"
        f"\n请手动安装 OCR 引擎（推荐顺序）:\n"
        f"  1. pip install easyocr  （轻量级，安装快，中文识别良好）\n"
        f"  2. pip install paddlepaddle paddleocr paddlex  "
        f"（中文精度最高，但安装包约3GB）\n"
        f"  3. pip install pytesseract pdf2image Pillow  "
        f"（最轻量，但需另装 Tesseract 二进制）\n"
        f"\nWindows 安装 Tesseract 二进制:\n"
        f"  winget install --id UB-Mannheim.TesseractOCR\n"
        f"  下载中文语言包 chi_sim.traineddata 到 tessdata 目录\n"
        f"\n有 NVIDIA GPU (VRAM≥6GB) 可安装 MiniCPM 获得最高精度:\n"
        f"  pip install torch transformers accelerate\n"
        f"  或通过 Ollama: ollama pull minicpm-v\n"
        f"\n安装后重新上传文件即可自动提取。]"
    )


def _build_ocr_failed_hint(
    path: Path,
    engines_tried: list[str] | None = None,
) -> str:
    """Hint when OCR was attempted but produced no usable text."""
    engines_str = ", ".join(engines_tried) if engines_tried else "unknown"
    return (
        f"[文件 {path.name} 的 OCR 提取完成但结果质量较低。\n"
        f"使用的引擎: {engines_str}\n"
        f"可能原因：图片质量低、分辨率不足、中文语言包缺失。\n"
        f"\n提升识别质量的建议:\n"
        f"  1. 安装更强大的 OCR 引擎: pip install paddlepaddle paddleocr\n"
        f"  2. 有 GPU 可安装: pip install torch transformers accelerate\n"
        f"  3. Tesseract 用户请确保已安装 chi_sim 中文语言包\n"
        f"  4. 在设置 → OCR 配置中切换引擎或配置云端 OCR API\n"
        f"\n已提取的文本虽不完美，仍可用于大致内容了解。]"
    )


def _build_ocr_error_hint(path: Path, error_detail: str = "") -> str:
    """Hint when an unexpected error occurred during OCR processing."""
    detail_line = f"\n错误详情: {error_detail[:400]}" if error_detail else ""
    return (
        f"[文件 {path.name} 的 OCR 处理过程中发生错误。{detail_line}\n"
        f"\n可能原因及解决方案:\n"
        f"  • MiniCPM: 模型为受限仓库，需在 HuggingFace 申请访问权限\n"
        f"    或通过 Ollama 使用: ollama pull minicpm-v\n"
        f"  • Tesseract: 请确保已安装中文语言包 chi_sim\n"
        f"  • 网络问题: 模型下载超时，请检查网络或设置 HF_ENDPOINT 镜像\n"
        f"\n请检查 OCR 引擎配置或尝试其他引擎。]"
    )


def _build_extraction_failed_hint(path: Path) -> str:
    """Generic hint when all extraction methods fail for a binary doc."""
    return (
        f"[文件 {path.name} 无法提取文本。\n"
        f"可能原因：文件损坏、格式不支持、或缺少必要的解析库。\n"
        f"\n建议:\n"
        f"  1. 安装 PyMuPDF（PDF 解析核心依赖）: pip install pymupdf\n"
        f"  2. 安装 markitdown: pip install markitdown\n"
        f"  3. 尝试用其他格式提供（如 .txt 或 .docx）\n"
        f"  4. 如果是扫描件，请确保 OCR 引擎已安装（参考错误提示中的指引）]"
    )


def _extract_docx_stdlib(path: Path) -> str | None:
    """Extract plain text from a .docx using only the stdlib.

    ``.docx`` is a ZIP archive; the main text lives in
    ``word/document.xml`` as ``<w:t>`` elements. This fallback is
    deliberately simple — it does not preserve tables, headers,
    footers, or formatting, but it makes the text readable so the
    agent can work with it.
    """
    import re
    import zipfile

    try:
        with zipfile.ZipFile(str(path)) as zf:
            try:
                xml = zf.read("word/document.xml").decode("utf-8")
            except KeyError:
                return None
        # Extract text from <w:t>...</w:t> elements.
        texts = re.findall(r"<w:t[^>]*>(.*?)</w:t>", xml, re.DOTALL)
        if not texts:
            return None
        # Unescape XML entities and join paragraphs with newlines.
        joined = "\n".join(t.strip() for t in texts if t.strip())
        # Basic XML entity unescaping.
        joined = (
            joined.replace("&amp;", "&")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&quot;", '"')
            .replace("&apos;", "'")
        )
        return joined if joined.strip() else None
    except Exception:
        logger.debug("stdlib .docx extraction failed for %s", path, exc_info=True)
        return None


def _read_file_safe_sync(
    file_path: str,
    max_bytes: int,
) -> str:
    """Read one byte snapshot and normalize newlines to LF.

    Binary document formats (.docx, .pdf, .xlsx, etc.) are
    automatically extracted to text.  For PDFs this includes
    OCR fallback when the text layer is empty (scanned docs).
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(file_path)
    if not path.is_file():
        raise IsADirectoryError(file_path)

    # Try binary document extraction first — if the file is a .docx,
    # .pdf, .xlsx, etc., raw byte decoding produces unusable garbage.
    # For PDFs this now includes OCR fallback for scanned documents.
    extracted = _try_extract_binary_doc(path)
    if extracted is not None:
        return extracted.replace("\r\n", "\n").replace("\r", "\n")

    with path.open("rb") as file:
        read_size = min(os.fstat(file.fileno()).st_size, max_bytes)
        raw = file.read(read_size)
    text = raw.decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _read_file_native_sync(
    file_path: str,
    max_bytes: int,
) -> str:
    """Read one byte snapshot and keep ``\\n``, ``\\r\\n``, and ``\\r``."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(file_path)
    if not path.is_file():
        raise IsADirectoryError(file_path)

    # Try binary document extraction (returns text with native newlines)
    extracted = _try_extract_binary_doc(path)
    if extracted is not None:
        return extracted

    with path.open("rb") as file:
        read_size = min(os.fstat(file.fileno()).st_size, max_bytes)
        raw = file.read(read_size)
    return raw.decode("utf-8", errors="replace")


async def read_file_safe(
    file_path: str,
    max_bytes: int = MAX_FILE_READ_BYTES,
) -> str:
    """Read one consistent file snapshot without blocking the event loop.

    Args:
        file_path: Path to the file.
        max_bytes: Maximum bytes to read into memory (default 1GB).

    Returns:
        File content as string (up to max_bytes).
    """
    return await run_sync_io(_read_file_safe_sync, file_path, max_bytes)


async def read_file_native(
    file_path: str,
    max_bytes: int = MAX_FILE_READ_BYTES,
) -> str:
    """Read a snapshot without collapsing newline sequences.

    ``read_file_safe`` folds every ending to ``\\n`` for callers that show
    text to the model. ``edit_file`` uses this form so untouched lines can
    be written back with the endings they had on disk.
    """
    return await run_sync_io(_read_file_native_sync, file_path, max_bytes)


def _to_lf(text: str) -> str:
    """Fold ``\\r\\n`` and lone ``\\r`` to ``\\n``."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _single_newline_style(text: str) -> str | None:
    """Return the only line ending in *text*, or None when styles mix.

    A file with no line endings reports ``\\n``. Callers can then keep
    using one style for the whole snapshot, which matches a uniform
    LF, CRLF, or CR file after a find-and-replace.
    """
    if "\r" not in text:
        return "\n"
    stripped = text.replace("\r\n", "")
    has_crlf = len(stripped) != len(text)
    has_lone_cr = "\r" in stripped
    has_lone_lf = "\n" in stripped
    if has_crlf + has_lone_cr + has_lone_lf > 1:
        return None
    if has_crlf:
        return "\r\n"
    if has_lone_cr:
        return "\r"
    return "\n"


def _apply_newline_style(text: str, newline: str) -> str:
    """Rewrite LF-oriented *text* so every break uses *newline*."""
    normalized = _to_lf(text)
    if newline == "\n":
        return normalized
    return normalized.replace("\n", newline)


def _next_line_ending(text: str, start: int) -> tuple[int, str] | None:
    """First line ending at or after *start*, as ``(index, ending)``."""
    limit = len(text)
    carriage = text.find("\r", start)
    line_feed = text.find("\n", start)
    if carriage < 0 and line_feed < 0:
        return None
    if carriage < 0 or (line_feed >= 0 and line_feed < carriage):
        return line_feed, "\n"
    if carriage + 1 < limit and text[carriage + 1] == "\n":
        return carriage, "\r\n"
    return carriage, "\r"


def _first_line_ending(text: str, start: int, end: int) -> str | None:
    """First line ending that starts in ``text[start:end]``."""
    found = _next_line_ending(text, start)
    if found is None or found[0] >= end:
        return None
    return found[1]


def _last_line_ending(text: str, end: int) -> str | None:
    """Rightmost line ending that starts before *end*."""
    carriage = text.rfind("\r", 0, end)
    line_feed = text.rfind("\n", 0, end)
    if carriage < 0 and line_feed < 0:
        return None
    if line_feed > carriage:
        if line_feed > 0 and text[line_feed - 1] == "\r":
            return "\r\n"
        return "\n"
    if carriage + 1 < len(text) and text[carriage + 1] == "\n":
        return "\r\n"
    return "\r"


def _newline_style_for_span(original: str, start: int, end: int) -> str:
    """Choose the line ending for breaks introduced by a replacement.

    Use the first line ending inside ``original[start:end]``. If that
    span has none, use the ending of the line that contains the match
    (the next ending after *end*, else the previous one). A pure CRLF
    or CR file therefore stays uniform when the match itself has no
    break. A file with no line endings uses LF.
    """
    found = _first_line_ending(original, start, end)
    if found:
        return found
    found = _first_line_ending(original, end, len(original))
    if found:
        return found
    return _last_line_ending(original, start) or "\n"


class _LineEndingCursor:
    """Remember the next line ending while spans move left to right.

    :meth:`style_for` matches :func:`_newline_style_for_span`. The first
    ending at or after a span start decides the style, and that answer
    stays valid through the ending's index. Matches on one line then
    reuse it instead of scanning the suffix again.
    """

    def __init__(self, text: str) -> None:
        self._text = text
        self._limit = len(text)
        self._from = 0
        self._pos = -1
        self._style = "\n"
        self._cached = False

    def style_for(self, start: int, end: int) -> str:
        """Return the line ending to use for ``text[start:end]``."""
        if self._cached and self._from <= start <= self._pos:
            return self._style
        self._style = _newline_style_for_span(self._text, start, end)
        found = _next_line_ending(self._text, start)
        if found is None:
            self._pos = self._limit
        else:
            self._pos = found[0]
        self._from = start
        self._cached = True
        return self._style


def _restyle_newlines(new_text: str, newline: str) -> str:
    """Apply *newline* to breaks inside *new_text*.

    *new_text* is LF-oriented: existing ``\r\n`` and lone ``\r`` are
    folded to ``\n`` first so one intended break cannot become two.
    """
    return _apply_newline_style(new_text, newline)


def _split_line_at(text: str, start: int) -> tuple[str, str, int]:
    """Return ``(content, ending, next_index)`` for the line at *start*."""
    carriage = text.find("\r", start)
    line_feed = text.find("\n", start)
    if carriage < 0 and line_feed < 0:
        return text[start:], "", len(text)
    if carriage < 0 or (line_feed >= 0 and line_feed < carriage):
        return text[start:line_feed], "\n", line_feed + 1
    if carriage + 1 < len(text) and text[carriage + 1] == "\n":
        return text[start:carriage], "\r\n", carriage + 2
    return text[start:carriage], "\r", carriage + 1


def _advance_lf_offset(
    original: str,
    orig_index: int,
    norm_index: int,
    target: int,
) -> tuple[int, int]:
    """Advance an LF-view cursor to *target* and return the new indexes.

    ``\\r\\n`` counts as one character on the LF view. *target* is an
    offset in ``0..len(lf_view)`` and must not precede *norm_index*.
    Runs without ``\\r`` are skipped in one search because those
    characters are one-to-one. The cursor moves forward only, so one
    replace can map each match as it is found.
    """
    limit = len(original)
    while norm_index < target and orig_index < limit:
        if original[orig_index] != "\r":
            budget = target - norm_index
            window_end = orig_index + budget
            next_cr = original.find("\r", orig_index, window_end)
            if next_cr < 0:
                step = min(budget, limit - orig_index)
                orig_index += step
                norm_index += step
            else:
                gap = next_cr - orig_index
                orig_index = next_cr
                norm_index += gap
            continue
        if orig_index + 1 < limit and original[orig_index + 1] == "\n":
            orig_index += 2
        else:
            orig_index += 1
        norm_index += 1
    return orig_index, norm_index


def _join_preserving_lf_breaks(left: str, right: str) -> str:
    """Join *left* and *right* without collapsing a lone CR and a lone LF.

    A real CRLF is never split, so a span ending in ``\\r`` is a lone CR
    and a span starting with ``\\n`` is a lone LF. Insert one ``\\n``
    between them so the LF view keeps both breaks.
    """
    if left.endswith("\r") and right.startswith("\n"):
        return left + "\n" + right
    return left + right


def _write_preserving_lf_breaks(
    buffer: io.StringIO,
    tail: str,
    part: str,
) -> str:
    """Write *part* and return the last character now at the end.

    Empty parts are skipped so a deleted match cannot hide a lone CR
    from the following LF. The inserted break comes from
    :func:`_join_preserving_lf_breaks` and is decided from the touching
    characters only.
    """
    if not part:
        return tail
    head = part[:1]
    boundary = _join_preserving_lf_breaks(tail, head)
    inserted = boundary[len(tail) : len(boundary) - len(head)]
    if inserted:
        buffer.write(inserted)
    buffer.write(part)
    return part[-1]


def _concat_preserving_lf_breaks(parts: list[str]) -> str:
    """Join *parts* in order with :func:`_join_preserving_lf_breaks`.

    Empty parts are skipped. Otherwise a deleted match would hide a lone
    CR from the following LF and ``"".join`` would merge them into one
    CRLF.
    """
    buffer = io.StringIO()
    tail = ""
    for part in parts:
        tail = _write_preserving_lf_breaks(buffer, tail, part)
    text = buffer.getvalue()
    buffer.close()
    return text


def _line_endings_in_span(text: str, start: int, end: int) -> list[str]:
    """Line endings that start in ``text[start:end]``, in order.

    ``\\r\\n`` is one ending. A CR at the last index stays a lone CR
    when the following LF lies outside the span.
    """
    endings: list[str] = []
    index = start
    while index < end:
        carriage = text.find("\r", index, end)
        line_feed = text.find("\n", index, end)
        if carriage < 0 and line_feed < 0:
            break
        if carriage < 0 or (line_feed >= 0 and line_feed < carriage):
            endings.append("\n")
            index = line_feed + 1
            continue
        if carriage + 1 < end and text[carriage + 1] == "\n":
            endings.append("\r\n")
            index = carriage + 2
            continue
        endings.append("\r")
        index = carriage + 1
    return endings


def _apply_positional_endings(normalized_new: str, endings: list[str]) -> str:
    """Give each LF in *normalized_new* the ending in the same position.

    A lone CR must not join the next LF into one CRLF. That happens
    when an ending is ``\\r`` and the next piece starts with ``\\n``,
    including consecutive endings ``\\r`` then ``\\n``. The same
    boundary rule as :func:`_join_preserving_lf_breaks` keeps both.
    """
    if all(ending == "\n" for ending in endings):
        return normalized_new
    pieces = normalized_new.split("\n")
    parts: list[str] = []
    for index, piece in enumerate(pieces):
        if index:
            parts.append(endings[index - 1])
        parts.append(piece)
    return _concat_preserving_lf_breaks(parts)


def _cached_restyle(
    normalized_new: str,
    style: str,
    cache: dict[str, str],
) -> str:
    """Rewrite every break in *normalized_new* as *style*, reusing *cache*."""
    cached = cache.get(style)
    if cached is not None:
        return cached
    if style == "\n" or "\n" not in normalized_new:
        cached = normalized_new
    else:
        cached = normalized_new.replace("\n", style)
    cache[style] = cached
    return cached


def _restyle_mixed_replacement(
    original: str,
    start: int,
    end: int,
    normalized_new: str,
    old_breaks: int,
    new_breaks: int,
    cache: dict[str, str],
    styles: _LineEndingCursor,
) -> str:
    """Style *normalized_new* for the match ``original[start:end]``.

    The same LF-view break count reuses that span's endings in order.
    The first break in the replacement takes the first original ending.
    A different count uses one style from *styles*. That lookup matches
    :func:`_newline_style_for_span` and keeps the current line's ending
    so later matches on the line do not scan the suffix again.
    """
    if new_breaks == old_breaks:
        if new_breaks == 0:
            return normalized_new
        endings = _line_endings_in_span(original, start, end)
        if len(endings) == new_breaks:
            return _apply_positional_endings(normalized_new, endings)
    style = styles.style_for(start, end)
    return _cached_restyle(normalized_new, style, cache)


def _replace_empty_pattern(original: str, new_text: str) -> str:
    """Insert *new_text* at every LF-view boundary.

    Matches ``str.replace("", new_text)`` on the LF view. ``\\r\\n`` is
    a single boundary, so nothing is inserted between CR and LF.
    Inserted breaks use the ending of the line that contains the point.
    """
    if new_text == "":
        return original
    if original == "":
        return _restyle_newlines(new_text, "\n")

    parts: list[str] = []
    last_style = "\n"
    index = 0
    limit = len(original)
    while index < limit:
        content, ending, index = _split_line_at(original, index)
        style = ending or last_style
        if ending:
            last_style = ending
        styled = _restyle_newlines(new_text, style)
        for char in content:
            parts.append(styled)
            parts.append(char)
        parts.append(styled)
        if ending:
            parts.append(ending)
    if original.endswith(("\n", "\r")):
        parts.append(_restyle_newlines(new_text, last_style))
    return _concat_preserving_lf_breaks(parts)


def _replace_mixed_newlines(
    original: str,
    old_text: str,
    new_text: str,
) -> str | None:
    """Replace *old_text* without rewriting untouched line endings.

    Each LF-view match is mapped and emitted before the next one is
    found, so the match list and offset table are not retained. A
    replacement with the same number of breaks reuses the matched
    span's endings in order. A different count looks up the line's
    ending once per line instead of rescanning the suffix per match.
    """
    normalized = _to_lf(original)
    if old_text == "":
        return _replace_empty_pattern(original, new_text)

    old_len = len(old_text)
    found_at = normalized.find(old_text)
    if found_at < 0:
        return None

    normalized_new = _to_lf(new_text)
    new_breaks = normalized_new.count("\n")
    old_breaks = old_text.count("\n")
    fallback_styles: dict[str, str] = {}
    styles = _LineEndingCursor(original)
    buffer = io.StringIO()
    tail = ""
    orig_index = 0
    norm_index = 0
    while found_at >= 0:
        gap_start = orig_index
        orig_index, norm_index = _advance_lf_offset(
            original,
            orig_index,
            norm_index,
            found_at,
        )
        orig_start = orig_index
        match_end = found_at + old_len
        orig_index, norm_index = _advance_lf_offset(
            original,
            orig_index,
            norm_index,
            match_end,
        )
        tail = _write_preserving_lf_breaks(
            buffer,
            tail,
            original[gap_start:orig_start],
        )
        tail = _write_preserving_lf_breaks(
            buffer,
            tail,
            _restyle_mixed_replacement(
                original,
                orig_start,
                orig_index,
                normalized_new,
                old_breaks,
                new_breaks,
                fallback_styles,
                styles,
            ),
        )
        found_at = normalized.find(old_text, match_end)
    _write_preserving_lf_breaks(
        buffer,
        tail,
        original[orig_index:],
    )
    text = buffer.getvalue()
    buffer.close()
    return text


def replace_text_preserving_newlines(
    original: str,
    old_text: str,
    new_text: str,
) -> str | None:
    """Replace *old_text* and keep each untouched line's ending.

    *old_text* is matched against an LF view, because model text uses
    ``\\n`` the same way ``read_file`` reports it. Untouched regions are
    copied from *original*. Returns None when *old_text* is absent.

    A file that already uses a single ending (or none) is rewritten with
    that ending, including breaks inside *new_text*. A mixed file keeps
    each original ending. When *new_text* has the same number of LF-view
    breaks as the match, those endings are reused in order. A different
    count styles every new break from the replaced span.
    """
    style = _single_newline_style(original)
    if style is None:
        return _replace_mixed_newlines(original, old_text, new_text)

    normalized = _to_lf(original)
    if old_text not in normalized:
        return None
    # Fold new_text before replace. A trailing lone CR must not join the
    # next untouched LF and collapse into one break inside _to_lf.
    replaced = normalized.replace(old_text, _to_lf(new_text))
    return _apply_newline_style(replaced, style)
