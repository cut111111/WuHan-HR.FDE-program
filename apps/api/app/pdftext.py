"""PDF 文本层提取。

原则：只做文本层，不做 OCR，不假装成功。
- 有文本层：返回按页切分的文本，页码保留，供 A1 引用定位；
- 无文本层（扫描件）：返回 needs_ocr，由调用方明确报错，不生成任何证据卡；
- 加密 / 损坏 / 超页数：返回 error + 可读原因，由调用方把原因展示给用户。

引擎：pdfplumber 优先（版面感知更好），失败回退 pypdf；两者均为 MIT/BSD 系许可。
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

# 低于这个字符数视为「没有可用文本层」，避免把页眉页脚当正文
MIN_TEXT_CHARS = 20
# 单文件页数上限默认值；实际以配置 settings.max_pdf_pages 为准
DEFAULT_MAX_PAGES = 50


@dataclass
class PdfText:
    status: str  # ok | needs_ocr | error
    pages: list[tuple[int, str]] = field(default_factory=list)
    engine: str = ""
    reason: str = ""
    code: str = ""  # too_many_pages | encrypted | corrupt
    page_count: int = 0

    @property
    def total_chars(self) -> int:
        return sum(len(t) for _, t in self.pages)


def _is_encrypted_error(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    return any(k in name for k in ("password", "encrypt")) or any(
        k in msg for k in ("password", "encrypt", "decrypt")
    )


def count_pages(data: bytes) -> tuple[int, str]:
    """只读页数，不做全文抽取。返回 (页数, 错误码)；错误码为空表示成功。"""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return len(reader.pages), ""
    except Exception as exc:  # noqa: BLE001 - 分类后交给调用方展示
        return 0, "encrypted" if _is_encrypted_error(exc) else "corrupt"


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


def extract_text(data: bytes, max_pages: int = DEFAULT_MAX_PAGES) -> PdfText:
    """抽取文本层。max_pages<=0 表示不限制页数。"""
    total_pages, code = count_pages(data)
    if code == "encrypted":
        return PdfText(
            status="error",
            code="encrypted",
            reason="PDF 已加密，需先解密后再上传",
        )
    if code == "corrupt":
        return PdfText(
            status="error",
            code="corrupt",
            reason="PDF 无法解析，文件可能损坏或格式异常",
        )
    if max_pages and total_pages > max_pages:
        return PdfText(
            status="error",
            code="too_many_pages",
            page_count=total_pages,
            reason=f"共 {total_pages} 页，超过单文件上限 {max_pages} 页，请拆分后上传",
        )

    errors: list[str] = []
    for engine, fn in (("pdfplumber", _by_pdfplumber), ("pypdf", _by_pypdf)):
        try:
            pages = fn(data)
        except Exception as exc:  # noqa: BLE001 - 解析失败要如实返回，不吞成空
            if _is_encrypted_error(exc):
                return PdfText(status="error", code="encrypted", reason="PDF 已加密，需先解密后再上传")
            errors.append(f"{engine}: {type(exc).__name__}")
            continue
        total = sum(len(t) for _, t in pages)
        if total < MIN_TEXT_CHARS:
            return PdfText(
                status="needs_ocr",
                pages=pages,
                engine=engine,
                code="no_text_layer",
                page_count=len(pages),
                reason=f"文本层字符数 {total} < {MIN_TEXT_CHARS}，疑似扫描件",
            )
        return PdfText(status="ok", pages=pages, engine=engine, page_count=len(pages))
    return PdfText(
        status="error",
        code="corrupt",
        reason="PDF 无法解析，文件可能损坏或格式异常（" + ("；".join(errors) or "unknown") + "）",
    )


def quick_status(data: bytes, max_pages: int = DEFAULT_MAX_PAGES) -> str:
    """上传时快速判断 parse_status：pdf / needs_ocr / too_many_pages / encrypted / corrupt。"""
    total_pages, code = count_pages(data)
    if code:
        return code
    if max_pages and total_pages > max_pages:
        return "too_many_pages"
    try:
        pages = _by_pypdf(data)
    except Exception as exc:  # noqa: BLE001
        return "encrypted" if _is_encrypted_error(exc) else "corrupt"
    total = sum(len(t) for _, t in pages[:3])
    return "pdf" if total >= MIN_TEXT_CHARS else "needs_ocr"
