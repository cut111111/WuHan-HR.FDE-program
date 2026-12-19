"""PDF 文本层接入：页码范围、无文本层报 needs_ocr、A1 页码定位。"""

from __future__ import annotations

import pytest

from app import pdftext, units
from app.models import Enterprise, FileObject, Project


def make_pdf(pages: list[str]) -> bytes:
    """用最小合法 PDF（Helvetica + 文本对象）造测试样本，不依赖额外生成库。"""
    n = len(pages)
    font_num = 3 + 2 * n
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs: list[str] = [
        "<</Type/Catalog/Pages 2 0 R>>",
        f"<</Type/Pages/Kids[{kids}]/Count {n}>>",
    ]
    for i, text in enumerate(pages):
        page_num = 3 + 2 * i
        content_num = page_num + 1
        objs.append(
            f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents {content_num} 0 R"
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


def test_pdf_extracts_text_per_page():
    pdf = make_pdf(
        [
            "Monthly attendance is consolidated by hand, about 40 hours per month.",
            "Overtime approval needs two signatures before payroll closing.",
        ]
    )
    result = pdftext.extract_text(pdf)
    assert result.status == "ok"
    assert result.engine in {"pdfplumber", "pypdf"}
    assert [no for no, _ in result.pages] == [1, 2]
    assert "40 hours" in result.pages[0][1]
    assert "two signatures" in result.pages[1][1]


def test_pdf_without_text_layer_reports_needs_ocr():
    pdf = make_pdf(["", ""])
    result = pdftext.extract_text(pdf)
    assert result.status == "needs_ocr"
    assert "扫描件" in result.reason


def _encrypted_pdf() -> bytes:
    import io

    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(make_pdf(["Secret terms are not public."])))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt("pw-123")
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_pdf_over_page_limit_reports_split_hint():
    pdf = make_pdf(["page one text", "page two text", "page three text"])
    result = pdftext.extract_text(pdf, max_pages=2)
    assert result.status == "error"
    assert result.code == "too_many_pages"
    assert result.page_count == 3
    assert "超过单文件上限 2 页" in result.reason
    assert "拆分" in result.reason
    assert pdftext.quick_status(pdf, max_pages=2) == "too_many_pages"


def test_pdf_encrypted_and_corrupt_reason_is_explicit():
    enc = pdftext.extract_text(_encrypted_pdf())
    assert enc.status == "error"
    assert enc.code == "encrypted"
    assert "解密" in enc.reason
    assert pdftext.quick_status(_encrypted_pdf()) == "encrypted"

    bad = pdftext.extract_text(b"%PDF-1.4 broken")
    assert bad.status == "error"
    assert bad.code == "corrupt"
    assert "损坏" in bad.reason
    assert pdftext.quick_status(b"%PDF-1.4 broken") == "corrupt"


class _FakeSettings:
    llm_configured = True
    llm_model = "MiniMax-M3.1-Flash"
    llm_price_label = "测试价"
    llm_run_budget_seconds = 60
    max_pdf_pages = 50

    def effort_for(self, unit: str) -> str:
        return "medium"

    def max_completion_tokens_for(self, unit: str) -> int:
        return 800


class _FakeStorage:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def get_bytes(self, key: str) -> bytes:
        return self.payload


@pytest.fixture()
def pdf_env(db_session, users, monkeypatch):
    user = users["consultant"]
    ent = Enterprise(name="PDF 测试企业", created_by=user.id)
    db_session.add(ent)
    db_session.commit()
    proj = Project(enterprise_id=ent.id, name="P1", created_by=user.id)
    db_session.add(proj)
    db_session.commit()
    prompts: list[str] = []

    class _Client:
        def __init__(self, model=None):
            self.model = model

        def complete_json(self, system, user_prompt, **kwargs):
            prompts.append(user_prompt)
            return (
                {
                    "cards": [
                        {
                            "conclusion": "加班审批需要两次签字",
                            "quote": "Overtime approval needs two signatures",
                            "locator": "",
                            "authorization_status": "internal_only",
                        }
                    ]
                },
                {
                    "model": "MiniMax-M3.1-Flash",
                    "finish_reason": "stop",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "duration_ms": 3,
                    "requests": 1,
                },
            )

    monkeypatch.setattr(units, "LLMClient", _Client)
    monkeypatch.setattr(units, "get_settings", lambda: _FakeSettings())
    return {"db": db_session, "user": user, "ent": ent, "proj": proj, "prompts": prompts}


def _file(db, ent, proj, user, name: str) -> FileObject:
    f = FileObject(
        enterprise_id=ent.id,
        project_id=proj.id,
        filename=name,
        content_type="application/pdf",
        size_bytes=10,
        sha256="x" * 64,
        bucket="b",
        object_key=f"k/{name}",
        parse_status="pdf",
        uploaded_by=user.id,
    )
    db.add(f)
    db.commit()
    return f


def test_a1_pdf_keeps_page_locator(pdf_env, monkeypatch):
    pdf = make_pdf(
        [
            "Attendance is consolidated by hand every month.",
            "Overtime approval needs two signatures before payroll closing.",
        ]
    )
    f = _file(pdf_env["db"], pdf_env["ent"], pdf_env["proj"], pdf_env["user"], "sample.pdf")
    monkeypatch.setattr(units, "ObjectStorage", lambda: _FakeStorage(pdf))

    result = units.run_a1(
        pdf_env["db"],
        storage=_FakeStorage(pdf),
        enterprise_id=pdf_env["ent"].id,
        project_id=pdf_env["proj"].id,
        file_ids=[f.id],
        user=pdf_env["user"],
    )
    # 第 2 页才出现该句：卡片定位必须是第 2 页，且提示词里带页码
    assert any("第 2 页" in p for p in pdf_env["prompts"])
    card = pdf_env["db"].get(units.EvidenceCard, result.evidence_refs[0])
    assert card.quote_locator == "第 2 页"


def test_a1_pdf_without_text_layer_raises_needs_ocr(pdf_env):
    pdf = make_pdf(["", ""])
    f = _file(pdf_env["db"], pdf_env["ent"], pdf_env["proj"], pdf_env["user"], "scan.pdf")
    with pytest.raises(ValueError) as exc:
        units.run_a1(
            pdf_env["db"],
            storage=_FakeStorage(pdf),
            enterprise_id=pdf_env["ent"].id,
            project_id=pdf_env["proj"].id,
            file_ids=[f.id],
            user=pdf_env["user"],
        )
    assert str(exc.value).startswith("needs_ocr")
    assert "OCR" in str(exc.value)


def test_a1_pdf_over_limit_reports_reason(pdf_env):
    import app.config as cfg

    pdf = make_pdf(["a text", "b text", "c text"])
    f = _file(pdf_env["db"], pdf_env["ent"], pdf_env["proj"], pdf_env["user"], "big.pdf")

    class _S(_FakeSettings):
        max_pdf_pages = 2

    pdf_env["orig_get_settings"] = units.get_settings
    units.get_settings = lambda: _S()
    try:
        with pytest.raises(ValueError) as exc:
            units.run_a1(
                pdf_env["db"],
                storage=_FakeStorage(pdf),
                enterprise_id=pdf_env["ent"].id,
                project_id=pdf_env["proj"].id,
                file_ids=[f.id],
                user=pdf_env["user"],
            )
    finally:
        units.get_settings = pdf_env["orig_get_settings"]
    assert str(exc.value).startswith("pdf_unreadable")
    assert "超过单文件上限 2 页" in str(exc.value)
