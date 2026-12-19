# 第十阶段 · PDF 文本层接入（A1）

## 结论

- A1 支持 PDF 文本提取（`pdfplumber` 优先，`pypdf` 兜底），**不使用 PyMuPDF**（AGPL 分发风险）。
- 保留页码引用：PDF 按「页」切成独立 segment，`segment` 标签为 `文件名（第 N 页）`；证据卡 `quote_locator` 为空时自动回填 `第 N 页`。
- 扫描件（无文本层，单页可提取字符 < `MIN_TEXT_CHARS = 20`）**不假装成功**：抽取阶段抛 `ValueError("needs_ocr")`，上传阶段 `parse_status = needs_ocr`，界面据此提示需 OCR。
- 本阶段只支持文本层 PDF，OCR / 版面还原 / 表格结构化不在本阶段范围。

## 实现位置

| 位置 | 变更 |
| --- | --- |
| `apps/api/app/pdftext.py` | 新增：`PdfText(status, pages, engine, reason)`、`extract_text()`、`quick_status()` |
| `apps/api/app/units.py` | A1 按 segment 循环：`txt/md/csv` 单段、PDF 按页；`SUPPORTED_PDF={"pdf"}`；`needs_ocr_files` 收尾抛错 |
| `apps/api/app/routers/files.py` | PDF 不再归入 `UNSUPPORTED_EXT`；上传时 `parse_status` 取自 `quick_status()` |

## 本机实测（非估算）

`apps/api/scripts/pdf_bench.py`，本机 Windows / Python 3.12，合成文本 PDF（Helvetica 文本层），5 轮取中位数：

| 页数 | 文件大小 | 提取字符 | 中位耗时 | 峰值内存（tracemalloc） |
| --- | --- | --- | --- | --- |
| 1 | 1.5 KB | 983 | 64 ms | 1.9 MB |
| 5 | 6.3 KB | 4,915 | 370 ms | 9.1 MB |
| 20 | 24.9 KB | 19,660 | 1,651 ms | 36.2 MB |

解读：耗时与页数近似线性（约 80 ms/页），内存约 1.8 MB/页；20 页内单次解析在 2 秒、40 MB 以内，适合 15.8 GB 内存机器上的同步解析。**不含**扫描件 OCR 成本。

## 测试

`apps/api/tests/test_pdf_a1.py`（4 条）：

1. 双页 PDF 逐页提取，页码顺序为 1、2；
2. 空白页 PDF → `status=needs_ocr`；
3. A1 处理 PDF：第 2 页才命中的引文，卡片 `quote_locator == "第 2 页"`，提示词含「第 2 页」；
4. A1 处理无文本层 PDF → `ValueError("needs_ocr")`，不产出证据卡。

## 限制与后续

- PDF 中的表格按纯文本流提取，行列关系可能丢失；需要表格结构化时再评估额外解析组件（本阶段不安装）。
- 加密 / 损坏 PDF 走 `pdf_unreadable` flag，不中断整次运行。
- 扫描件需 OCR；OCR 组件（RapidOCR）按真实样本需求再定，不在本阶段安装。
