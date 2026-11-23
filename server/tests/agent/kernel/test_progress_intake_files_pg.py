"""P149 file intake: a real uploaded Excel or PDF, parsed by the isolated parser, is cited by
cell or page and sealed to the exact parsed line the domain owner accepts. No model."""

import io
from types import SimpleNamespace
from uuid import UUID

import pytest
from originals.test_original_security import parsed, uploaded
from originals.test_original_security import security_work as original_security_work  # noqa: F401

from pdos_next.agent.domain_bindings import intake_candidates as intake
from pdos_next.agent.subtasks.extract_sources import seal_for
from pdos_next.core.database import tenant_session
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import Context
from pdos_next.domain.quality.execution.evidence import check_source
from pdos_next.errors import DomainError
from tests.g0_fixture import create_g0_project


def workbook():
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "交期"
    sheet.append(["物料", "供方回复"])
    sheet.append(["外壳料", "改到 12 月 2 日交，数量不变"])
    sheet.append(["电池盖", "下周一先到 200 套"])
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def pdf(text):
    """A one-page native-text PDF, built by hand so no PDF writer is needed."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n"
              "%%EOF\n".encode())
    return out.getvalue()


@pytest.fixture
def files(original_security_work):  # noqa: F811
    security = original_security_work
    setup = security.setup
    verify_test_target(setup.admin)
    prior, setup.client = setup.client, security.client
    try:
        create_g0_project(setup, visibility="category", name="合成文件进展项目",
                          purpose="合成评测：文件进展整理")
        sheet = parsed(security, uploaded(security, content=workbook(), filename="交期.xlsx",
                                          visibility="category"))
        page = parsed(security, uploaded(security, content=pdf("Pump head moved to March 12"),
                                         filename="reply.pdf", visibility="category"))
        yield SimpleNamespace(setup=setup, sheet=str(sheet), page=str(page))
    finally:
        setup.client = prior


def human(setup):
    ctx = Context(setup.tenant, setup.human, setup.human, category_id=setup.category)
    session = tenant_session(setup.engine, setup.tenant, actor_id=setup.human,
                             requester_id=setup.human, category_id=setup.category)
    return ctx, session


def locator_of(session, ctx, setup, artifact, quote):
    """The location the parser recorded for the parsed line holding ``quote``."""
    seal, _ = seal_for(session, ctx, setup.product, UUID(artifact), 1)
    lines = seal.text.splitlines()
    for entry in seal.locator_map:
        span = lines[entry.derived_line_start - 1:entry.derived_line_end]
        if any(quote in line for line in span):
            return intake._wire(entry.location)
    raise AssertionError(f"{quote!r} is not in the parsed original")


def test_excel_cell_and_pdf_page_citations_seal_to_lines_the_owner_accepts(files):
    setup = files.setup
    ctx, opened = human(setup)
    with opened as session:
        run = SimpleNamespace(product_id=setup.product)
        cell = locator_of(session, ctx, setup, files.sheet, "改到 12 月 2 日交")
        assert cell.startswith("cell:") and "交期" in cell
        page = locator_of(session, ctx, setup, files.page, "March 12")
        assert page == "page:1"
        for artifact, locator, quote in ((files.sheet, cell, "改到 12 月 2 日交，数量不变"),
                                         (files.page, page, "Pump head moved to March 12")):
            rows = [{"artifact_id": artifact, "revision": 1, "locator": locator,
                     "quote": quote, "fields": {"assertion": "claimed"}}]
            arguments = {"sources": [{"id": artifact, "revision": 1, "position": locator}],
                         "record": {"text": quote}}
            sealed, used = intake.seal_citations(
                session, ctx, run, "supply.commitment.record", arguments, rows,
            )
            assert used == rows
            reference = {**sealed["sources"][0], "kind": "artifact"}
            # The domain owner's own exact-line check accepts what the server sealed.
            check_source(session, ctx, setup.product, reference)
            note = {"mode": "observation", "evidence": [
                {"source_type": "original", "source_id": artifact, "locator": {"at": locator}},
            ]}
            observed, _ = intake.seal_citations(
                session, ctx, run, "scope_note.observation.record", note, rows,
            )
            assert observed["evidence"][0]["quote"] == quote
        # Another cell of the same sheet is not this row's citation.
        other = cell.replace("B2", "B3")
        rows = [{"artifact_id": files.sheet, "revision": 1, "locator": cell,
                 "quote": "改到 12 月 2 日交，数量不变", "fields": {}}]
        with pytest.raises(DomainError):
            intake.seal_citations(session, ctx, run, "supply.commitment.record", {
                "sources": [{"id": files.sheet, "revision": 1, "position": other}],
                "record": {"text": "改到 12 月 2 日交，数量不变"},
            }, rows)
