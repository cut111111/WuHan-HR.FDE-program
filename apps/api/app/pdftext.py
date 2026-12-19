"""PDF 文本层提取。

原则：只做文本层，不做 OCR，不假装成功。
- 有文本层：返回按页切分的文本，页码保留，供 A1 引用定位；
- 无文本层（扫描件）：返回 needs_ocr，由调用方明确报错，不生成任何证据卡；
- 解析异常：返回 error，由调用方记录原因。

引擎：pdfplumber 优先（版面感知更好），失败回退 pypdf；两者均为 MIT/BSD 系许可。
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

# 低于这个字符数视为「没有可用文本层」，避免把页眉页脚当正文
MIN_TEXT_CHARS = 20


@dataclass
class PdfText:
    status: str  # ok | needs_ocr | error
    pages: list[tuple[int, str]] = field(default_factory=list)
    engine: str = ""
    reason: str = ""

    @property
    def total_chars(self) -> int:
        return sum(len(t) for _, t in self.pages)


def _by_pdfplumber(data: bytes) -> list[tuple[int, str]]:
    import pdfplumber

    pages: list[tuple[int, str]] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            pages.append((i, page.extract_text() or ""))
    return pages


def _by_pypdf(data: bytes) -> list[tuple[int, str]]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages: list[tuple[int, str]] = []
    for i, page in enumerate(reader.pages, start=1):
        pages.append((i, page.extract_text() or ""))
    return pages


def extract_text(data: bytes) -> PdfText:
    errors: list[str] = []
    for engine, fn in (("pdfplumber", _by_pdfplumber), ("pypdf", _by_pypdf)):
        try:
            pages = fn(data)
        except Exception as exc:  # noqa: BLE001 - 解析失败要如实返回，不吞成空
            errors.append(f"{engine}: {type(exc).__name__}")
            continue
        total = sum(len(t) for _, t in pages)
        if total < MIN_TEXT_CHARS:
            return PdfText(
                status="needs_ocr",
                pages=pages,
                engine=engine,
                reason=f"文本层字符数 {total} < {MIN_TEXT_CHARS}，疑似扫描件",
            )
        return PdfText(status="ok", pages=pages, engine=engine)
    return PdfText(status="error", engine="", reason="；".join(errors) or "unknown")


def quick_status(data: bytes) -> str:
    """上传时快速判断：有文本层返回 pdf，否则 needs_ocr；异常时交给 A1 再判。"""
    try:
        pages = _by_pypdf(data)
    except Exception:  # noqa: BLE001
        return "pdf"
    total = sum(len(t) for _, t in pages[:3])
    return "pdf" if total >= MIN_TEXT_CHARS else "needs_ocr"
