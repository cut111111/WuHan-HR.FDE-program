r"""PDF 文本提取基准：耗时与内存峰值（本机实测，非估算）。

用法：cd apps/api && .\.venv\Scripts\python.exe scripts\pdf_bench.py
"""

from __future__ import annotations

import json
import statistics
import sys
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import pdftext  # noqa: E402

PAGE_TEXT = (
    "Attendance is consolidated by hand every month; overtime approval needs two signatures "
    "before payroll closing, and shift swaps are tracked in a shared spreadsheet. "
)


def make_pdf(pages: list[str]) -> bytes:
    """最小合法 PDF（Helvetica 文本层），用于基准测试。"""
    n = len(pages)
    font_num = 3 + 2 * n
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs: list[str] = [
        "<</Type/Catalog/Pages 2 0 R>>",
        f"<</Type/Pages/Kids[{kids}]/Count {n}>>",
    ]
    for i, text in enumerate(pages):
        page_num = 3 + 2 * i
        objs.append(
            f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents {page_num + 1} 0 R"
            f"/Resources<</Font<</F1 {font_num} 0 R>>>>>>"
        )
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET" if text else ""
        objs.append(f"<</Length {len(stream)}>>\nstream\n{stream}\nendstream")
    objs.append("<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
    out = "%PDF-1.4\n"
    offsets = []
    for idx, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{idx} 0 obj\n{body}\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n"
    out += f"trailer\n<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{xref_at}\n%%EOF\n"
    return out.encode("latin-1")


def build(pages: int) -> bytes:
    return make_pdf([PAGE_TEXT * 6 for _ in range(pages)])


def bench(pages: int, rounds: int = 5) -> dict:
    data = build(pages)
    pdftext.extract_text(data)  # 预热
    times: list[float] = []
    peaks: list[int] = []
    for _ in range(rounds):
        tracemalloc.start()
        t0 = time.perf_counter()
        result = pdftext.extract_text(data)
        dt = (time.perf_counter() - t0) * 1000
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        times.append(dt)
        peaks.append(peak)
    return {
        "pages": pages,
        "bytes": len(data),
        "status": result.status,
        "engine": result.engine,
        "chars": sum(len(t) for _, t in result.pages),
        "median_ms": round(statistics.median(times), 1),
        "max_ms": round(max(times), 1),
        "peak_kb": round(statistics.median(peaks) / 1024, 1),
    }


def main() -> None:
    rows = [bench(n) for n in (1, 5, 20)]
    print(json.dumps(rows, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
