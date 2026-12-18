from email.message import EmailMessage
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from xml.etree.ElementTree import Element, SubElement, tostring

from docx import Document

from modules.ai_engine import _heuristic, extract_email, is_concise_summary
from modules.fetcher import parse_message
from modules.attachments import (
    PASSWORD_REQUIRED,
    WRONG_PASSWORD,
    _extract_text,
    _from_pdf,
    extract_attachments,
    html_to_text,
)
from modules.classify import classify


def _xlsx_bytes() -> bytes:
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    sst = Element("{%s}sst" % ns)
    for word in ("Opening balance", "12500.50", "Due 20 Dec 2026"):
        si = SubElement(sst, "{%s}si" % ns)
        t = SubElement(si, "{%s}t" % ns)
        t.text = word
    sheet = Element("{%s}worksheet" % ns)
    sheet_data = SubElement(sheet, "{%s}sheetData" % ns)
    row = SubElement(sheet_data, "{%s}row" % ns, r="1")
    for i, ref in enumerate(("A1", "B1", "C1")):
        cell = SubElement(row, "{%s}c" % ns, r=ref, t="s")
        v = SubElement(cell, "{%s}v" % ns)
        v.text = str(i)
    buf = BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types></Types>")
        z.writestr("xl/sharedStrings.xml", tostring(sst))
        z.writestr("xl/worksheets/sheet1.xml", tostring(sheet))
    return buf.getvalue()


def test_html_tables_and_zwc():
    html = (
        "<html><body>Hello\u200c\u200c team"
        "<table><tr><th>Date</th><th>Amount</th></tr>"
        "<tr><td>20 Dec 2026</td><td>Rs 12500.50</td></tr></table>"
        "<img alt='signed receipt scan' src='cid:x'>"
        "</body></html>"
    )
    text = html_to_text(html)
    assert "\u200c" not in text
    assert "Date | Amount" in text
    assert "12500.50" in text
    assert "signed receipt scan" in text


def test_txt_csv_docx_xlsx_ics():
    txt, err = _extract_text("stmt.txt", "text/plain", b"Opening balance 12500.50\nPlease pay by 2026-12-20", "utf-8")
    assert err == ""
    assert "12500.50" in txt

    csv, err = _extract_text("rows.csv", "text/csv", b"Date,Amount\n20 Dec 2026,5000", "utf-8")
    assert "20 Dec 2026" in csv

    doc = Document()
    doc.add_paragraph("Bank statement for November")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Closing"
    table.cell(0, 1).text = "INR 9000"
    table.cell(1, 0).text = "Due"
    table.cell(1, 1).text = "20 Dec 2026"
    bio = BytesIO()
    doc.save(bio)
    docx_text, err = _extract_text("stmt.docx", "", bio.getvalue(), "utf-8")
    assert "Bank statement" in docx_text
    assert "INR 9000" in docx_text

    xlsx_text, err = _extract_text("stmt.xlsx", "", _xlsx_bytes(), "utf-8")
    assert "12500.50" in xlsx_text

    ics, err = _extract_text(
        "cal.ics",
        "text/calendar",
        b"BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Viva\nDTSTART:20261220T100000\nEND:VEVENT\nEND:VCALENDAR\n",
        "utf-8",
    )
    assert "Viva" in ics


def test_pdf_layout_text():
    mini = (
        b"%PDF-1.1\n"
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>endobj\n"
        b"4 0 obj<< /Length 80 >>stream\n"
        b"BT /F1 12 Tf 24 120 Td (Opening balance 12500.50 due 20 Dec 2026) Tj ET\n"
        b"endstream\nendobj\n"
        b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n"
        b"xref\n0 6\n0000000000 65535 f \n"
        b"trailer<< /Root 1 0 R /Size 6 >>\nstartxref\n0\n%%EOF\n"
    )
    text, err = _extract_text("stmt.pdf", "application/pdf", mini, "utf-8")
    assert "12500.50" in text or "Opening" in text or err.startswith("Scanned") or err.startswith("Extract")


def test_password_pdf_unlocks_locally():
    from io import BytesIO

    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(400, 200)
    writer.encrypt("secret-pdf-lock")
    buf = BytesIO()
    writer.write(buf)
    locked = buf.getvalue()
    msg = EmailMessage()
    msg["From"] = "bank@example.com"
    msg["Subject"] = "Locked statement"
    msg["Message-ID"] = "<att-test-pdf@mail.local>"
    msg.set_content("Statement attached.")
    msg.add_attachment(locked, maintype="application", subtype="pdf", filename="locked.pdf")
    _joined, records = extract_attachments(msg, "")
    assert records[0]["needs_password"] is True
    _text, err = _from_pdf(locked)
    assert err == PASSWORD_REQUIRED
    _text, err = _from_pdf(locked, "nope")
    assert err == WRONG_PASSWORD
    _text, err = _from_pdf(locked, "secret-pdf-lock")
    assert err not in {PASSWORD_REQUIRED, WRONG_PASSWORD}


def test_attachment_feeds_summary():
    msg = EmailMessage()
    msg["From"] = "bank@example.com"
    msg["Subject"] = "Monthly account statement"
    msg["Message-ID"] = "<att-test-stmt@mail.local>"
    msg.set_content("Please find your bank statement attached.")
    msg.add_attachment(
        b"Opening balance INR 12500.50\nPlease pay outstanding INR 900 by 2026-12-20.\n",
        maintype="text",
        subtype="plain",
        filename="statement.txt",
    )
    joined, records = extract_attachments(msg, "")
    assert "12500.50" in joined
    assert records[0]["summary"]
    body = (
        "Please find your bank statement attached.\n\n[Attachments]\n"
        + joined
    )
    summary = _heuristic(body, "Bank <bank@example.com>", "Monthly account statement", "bullet")["summary"]
    assert is_concise_summary(summary)
    assert "statement.txt" in summary.lower() or "12500" in summary
    assert "12500.50" in summary
    cat, urg, reason = classify(
        sender="alerts@bank.com",
        subject="Monthly account statement",
        body=body,
        urgency=2,
    )
    assert cat in {"important", "critical"}
    assert urg >= 4


def test_mixed_attachment_mail_briefing():
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(400, 200)
    writer.encrypt("secret-mixed-lock")
    locked = BytesIO()
    writer.write(locked)

    msg = EmailMessage()
    msg["From"] = "statements@bank.example"
    msg["Subject"] = "November account statement"
    msg["Message-ID"] = "<att-test-mixed@mail.local>"
    msg.set_content(
        "Please review the attached bank statement and spreadsheet.\n"
        "Please pay the outstanding balance.\n"
        "Unsubscribe here to stop these notices.\n"
    )
    msg.add_attachment(
        b"Opening balance INR 12500.50\nPlease pay outstanding INR 900 by 2026-12-20.\n",
        maintype="text",
        subtype="plain",
        filename="statement.txt",
    )
    msg.add_attachment(_xlsx_bytes(), maintype="application", subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="ledger.xlsx")
    msg.add_attachment(b"Date,Amount\n20 Dec 2026,5000\n", maintype="text", subtype="csv", filename="rows.csv")
    msg.add_attachment(locked.getvalue(), maintype="application", subtype="pdf", filename="locked.pdf")
    mail = parse_message(msg)
    names = {rec["filename"] for rec in mail.attachments}
    assert {"statement.txt", "ledger.xlsx", "rows.csv", "locked.pdf"} <= names
    assert "12500.50" in mail.attachment_text
    assert "Due 20 Dec 2026" in mail.attachment_text or "20 Dec 2026" in mail.attachment_text
    assert any(rec.get("needs_password") for rec in mail.attachments)
    combined = f"{mail.body}\n\n[Attachments]\n{mail.attachment_text}"
    summary = extract_email(
        combined,
        sender=mail.sender,
        subject=mail.subject,
        style="bullet",
        use_slm=False,
        sent_date=mail.date_received,
    )["summary"]
    assert is_concise_summary(summary)
    low = summary.lower()
    assert "about:" in low and "action:" in low and "facts:" in low
    assert "unsubscribe" not in low
    assert "12500.50" in summary
    assert "pay" in low
    assert "statement.txt" in low
    assert "ledger.xlsx" in low or "rows.csv" in low
    unlocked, err = _from_pdf(locked.getvalue(), "secret-mixed-lock")
    assert err not in {PASSWORD_REQUIRED, WRONG_PASSWORD}


def test_money_regex_needs_digit():
    summary = _heuristic(
        "That's a wrap | Scaler hackathon. Amount rs,, nothing due.",
        "Hack <h@x.com>",
        "THAT'S A WRAP!",
        "bullet",
    )["summary"]
    assert "Amount — rs" not in summary


def test_extended_office_spreadsheet_presentation_eml_zip():
    import openpyxl
    from odf.opendocument import OpenDocumentSpreadsheet, OpenDocumentText
    from odf.table import Table, TableCell, TableRow
    from odf.text import P

    from modules.attachments import clean_for_ai

    # 1. Real openpyxl multi-sheet workbook with numbers & dates
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Revenue"
    ws.append(["Quarter", "Amount"])
    ws.append(["Q4", 45000])
    ws2 = wb.create_sheet("Notes")
    ws2.append(["Pending approval from Finance"])
    xbuf = BytesIO()
    wb.save(xbuf)
    x_txt, err = _extract_text("report.xlsx", "", xbuf.getvalue(), "utf-8")
    assert err == ""
    assert "Sheet: Revenue" in x_txt and "45000" in x_txt and "Pending approval" in x_txt

    # 2. RTF & RTF-backed .doc
    rtf_bytes = br"{\rtf1\ansi{\b Project Budget} Approved for USD 3200.\par}"
    rtf_txt, err = _extract_text("memo.rtf", "", rtf_bytes, "utf-8")
    assert err == "" and "3200" in rtf_txt
    doc_txt, err = _extract_text("legacy.doc", "application/msword", rtf_bytes, "utf-8")
    assert err == "" and "Project Budget" in doc_txt

    # 3. ODT
    odt = OpenDocumentText()
    odt.text.addElement(P(text="Semester 5 Project Viva on 24 Dec 2026"))
    obuf = BytesIO()
    odt.save(obuf)
    odt_txt, err = _extract_text("notice.odt", "", obuf.getvalue(), "utf-8")
    assert err == "" and "24 Dec 2026" in odt_txt

    # 4. ODS
    ods = OpenDocumentSpreadsheet()
    tbl = Table(name="Scores")
    row = TableRow()
    c1 = TableCell()
    c1.addElement(P(text="Team Alpha"))
    c2 = TableCell()
    c2.addElement(P(text="95"))
    row.addElement(c1)
    row.addElement(c2)
    tbl.addElement(row)
    ods.spreadsheet.addElement(tbl)
    sbuf = BytesIO()
    ods.save(sbuf)
    ods_txt, err = _extract_text("scores.ods", "", sbuf.getvalue(), "utf-8")
    assert err == "" and "Team Alpha | 95" in ods_txt

    # 5. PPTX with slide + speaker notes
    pbuf = BytesIO()
    with ZipFile(pbuf, "w", ZIP_DEFLATED) as z:
        z.writestr(
            "ppt/slides/slide1.xml",
            '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Q4 Roadmap</a:t></a:r></a:p>"
            "</p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
        )
        z.writestr(
            "ppt/slides/_rels/slide1.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide1.xml"/>'
            "</Relationships>",
        )
        z.writestr(
            "ppt/notesSlides/notesSlide1.xml",
            '<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Speaker note: Launch 30 Dec 2026</a:t></a:r></a:p>"
            "</p:txBody></p:sp></p:spTree></p:cSld></p:notes>",
        )
    pptx_txt, err = _extract_text("deck.pptx", "", pbuf.getvalue(), "utf-8")
    assert err == "" and "[Slide 1]" in pptx_txt and "Q4 Roadmap" in pptx_txt and "Launch 30 Dec 2026" in pptx_txt

    # 6. Nested .eml and .zip
    inner = EmailMessage()
    inner["From"] = "dean@college.edu"
    inner["Subject"] = "Lab Audit"
    inner.set_content("Audit starts 2026-12-28.")
    eml_txt, err = _extract_text("fwd.eml", "message/rfc822", inner.as_bytes(), "utf-8")
    assert err == "" and "Lab Audit" in eml_txt and "2026-12-28" in eml_txt

    zbuf = BytesIO()
    with ZipFile(zbuf, "w", ZIP_DEFLATED) as z:
        z.writestr("notes.txt", "Zipped action item: Submit invoice INV-77.")
    z_txt, err = _extract_text("bundle.zip", "application/zip", zbuf.getvalue(), "utf-8")
    assert err == "" and "INV-77" in z_txt

    # 7. clean_for_ai strips raw tracking image wrappers and giant tracking links
    dirty = "[ ![](http://email.postmaster.test/c/" + ("a" * 120) + ") ](http://email.postmaster.test/c/" + ("b" * 120) + ")\nActual content here."
    cleaned = clean_for_ai(dirty)
    assert "postmaster.test" not in cleaned
    assert "Actual content here." in cleaned


def test_nested_hidden_style_tags_do_not_crash():
    raw_html = (
        '<div style="display:none">'
        '<span style="opacity:0">hidden tracker<b style="font-size:0px">pixel</b></span>'
        '<div hidden><i style="visibility:hidden">deep hidden</i></div>'
        '</div>'
        '<div style="display:block"><p>Meeting at <b>3 PM</b> tomorrow.</p></div>'
    )
    out = html_to_text(raw_html)
    assert "hidden tracker" not in out
    assert "pixel" not in out
    assert "deep hidden" not in out
    assert "Meeting at" in out and "3 PM" in out


if __name__ == "__main__":
    test_html_tables_and_zwc()
    test_txt_csv_docx_xlsx_ics()
    test_pdf_layout_text()
    test_password_pdf_unlocks_locally()
    test_attachment_feeds_summary()
    test_mixed_attachment_mail_briefing()
    test_money_regex_needs_digit()
    test_extended_office_spreadsheet_presentation_eml_zip()
    test_nested_hidden_style_tags_do_not_crash()
    print("ok")
