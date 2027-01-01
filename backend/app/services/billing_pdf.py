"""Printable billing statements and individual receipts."""

from collections import defaultdict
from datetime import timedelta, timezone
from decimal import Decimal
from html import escape
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, A5
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    CondPageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.schemas.billing import PaymentResponse
from app.services.finance import document_label
from app.services.letterhead import banner, demographics


def ipd_statement(hospital: str, patient: dict, bill: dict) -> bytes:
    stream = BytesIO()
    styles = getSampleStyleSheet()
    styles["Heading2"].textColor = colors.HexColor("#075985")
    ist = timezone(timedelta(hours=5, minutes=30))
    summary = bill["settlement"]
    status = "SETTLED" if summary["ready"] else "INTERIM"
    doc = SimpleDocTemplate(stream, pagesize=A4, title="IPD financial statement",
                            leftMargin=37, rightMargin=37, topMargin=39, bottomMargin=36)
    navy = colors.HexColor("#075985")
    tint = colors.HexColor("#eef7ff")
    accent = colors.HexColor("#047857" if summary["ready"] else "#92400e")
    styles["Normal"].fontSize = 9
    styles["Normal"].leading = 11
    styles["Heading2"].fontSize = 11
    styles["Heading2"].leading = 13
    styles["Heading2"].spaceBefore = 7
    styles["Heading2"].spaceAfter = 3
    styles["Heading2"].keepWithNext = False

    def para(value, style="Normal"):
        return Paragraph(escape(str(value)), styles[style])

    def stamp(value):
        return value.astimezone(ist).strftime("%d %b %Y %H:%M")

    def money(value):
        return f"{value:,.2f}"

    def label(value):
        return str(value).replace("_", " ").title().replace("Tpa", "TPA")

    discharge = ("Discharged " + stamp(bill["actual_discharge"]) + " IST" if bill["actual_discharge"]
                 else "Admission open - clinical discharge pending")
    details = demographics(patient.get("date_of_birth"), patient.get("gender"),
                           bill["admission_date"].astimezone(timezone(timedelta(hours=5, minutes=30))).date())
    story = [
        *banner(patient.get("header"), doc, max_height=72),
        para(hospital, "Normal" if patient.get("header") else "Title"),
        Table([["IPD financial statement", status]], colWidths=[386, 122], style=TableStyle([
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("BACKGROUND", (0, 0), (0, 0), navy), ("BACKGROUND", (1, 0), (1, 0), accent),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("ALIGN", (1, 0), (1, 0), "CENTER"),
            ("TOPPADDING", (0, 0), (-1, 0), 6), ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
        ])),
        Table([[para("Patient  /  " + patient["full_name"]), para("Admitted " + stamp(bill["admission_date"]) + " IST")],
               [para(" / ".join(filter(None, [patient["registration_number"], details]))), para(discharge)],
               [para("Invoice  /  " + bill["bill_number"]), para("Issued " + stamp(bill["estimated_at"]) + " IST")]],
              colWidths=[254, 254], style=TableStyle([
                  ("BACKGROUND", (0, 0), (-1, -1), tint), ("VALIGN", (0, 0), (-1, -1), "TOP"),
              ])),
    ]
    if summary["steps"]:
        story.append(para("Remaining steps: " + ". ".join(summary["steps"])))

    padding = 1 if patient.get("header") else 2

    def section(title, headings, rows, widths, numeric=1):
        if not rows:
            return
        story.append(CondPageBreak(95 if title == "Transaction history (IST)" else 72))
        story.append(para(title, "Heading2"))
        table = Table([headings, *[[para(x) if j < len(row) - numeric
                                   else x for j, x in enumerate(row)] for row in rows]],
                      colWidths=widths, repeatRows=1)
        table.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 9), ("LEADING", (0, 0), (-1, -1), 11),
            ("TOPPADDING", (0, 0), (-1, -1), padding), ("BOTTOMPADDING", (0, 0), (-1, -1), padding),
            ("BACKGROUND", (0, 0), (-1, 0), navy),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.HexColor("#eef7ff"), colors.white]),
            ("ALIGN", (-numeric, 0), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        if title == "Reconciliation (INR)":
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#d1fae5" if summary["ready"] else "#fef3c7")),
                ("TEXTCOLOR", (0, -1), (-1, -1), accent),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
            ]))
        story.append(table)

    section("Reconciliation (INR)", ["Category", "Amount"], [
        ["Posted invoice after adjustments", money(bill["total_amount"])],
        ["Net direct payments", money(summary["direct"])],
        ["Advance applied to invoice", money(summary["applied"])],
        ["Unposted stay estimate", money(bill["estimated_unposted_stay"])],
        ["Advances deposited", money(summary["deposits"])],
        ["Advances returned", money(summary["returned"])],
        ["Unapplied credit", money(bill["advance_balance"])],
        ["Posted balance due", money(summary["due"])]], [368, 140])
    section("Stay intervals (IST, included in charges or estimate)", ["Ward / bed", "From", "To", "INR"],
            [[f"{s['ward']} / {s['bed_number']}", stamp(s["started_at"]),
              stamp(s["ended_at"]) if s["ended_at"] else "Estimate",
              money(sum(i["total"] for i in s["lines"])) if s["lines"] else "Unavailable"]
             for s in bill["stays"]], [156, 126, 126, 100])
    charges = []
    zero_stays = 0
    for item in bill["items"]:
        if (item["description"] in ("Pro-rated bed stay", "Pro-rated nursing") and not item["total"]
                and not item["ipd_unpriced"] and not item["is_package_included"]):
            zero_stays += 1
            continue
        amount = ("Unpriced" if item["ipd_unpriced"] else
                  "Package" if item["is_package_included"] else money(item["total"]))
        charges.append([item["description"], item["quantity"], amount])
    if zero_stays:
        charges.append([f"Bed and nursing (zero charge, {zero_stays} entries)", "-", "0.00"])
    section("Posted charges", ["Service", "Qty", "INR"], charges, [318, 70, 120])
    story.append(para(f"Subtotal {money(bill['subtotal'])} / Discount {money(bill['discount_amount'])} / "
                      f"GST {money(bill['tax_amount'])} / Credits {money(sum(p['credit'] for p in bill['payments']))}"))
    section("Payer balances", ["Payer", "Allocated", "Net paid", "Due"],
            [[label(p["payer"]), money(p["allocated"]), money(p["paid"]), money(p["balance_due"])]
             for p in bill["payers"]], [178, 110, 110, 110], numeric=3)
    events = [(a["received_at"], a["receipt_number"], "Deposit", a["method"], a["amount"])
              for a in bill["advances"]]
    events += [(m["recorded_at"], m["document_number"], ("Advance adjustment" if m["kind"] == "APPLY" else "Refund") + " / " + m["receipt_number"],
                "Credit" if m["kind"] == "APPLY" else m["method"], m["amount"]) for m in bill["movements"]]
    events += [(p["at_time"], document_label(p["document_number"]), label(p["kind"])+" / "+label(p["payer"]),
                p["method"], p["amount"]) for p in bill["payments"] if p["method"] != "ADVANCE"]
    section("Transaction history (IST)", ["Date", "Document", "Event", "Mode", "INR"],
            [[stamp(at), number, kind, method, money(amount)] for at, number, kind, method, amount in sorted(events, key=lambda event: event[0])],
            [100, 128, 134, 68, 78])
    story.append(para("Applications use existing deposits. Refunds and returns are outflows. "
                      "This statement is not a tax invoice or a new receipt."))

    story.append(Table([["", "", ""], ["Authorised signatory", "", "Patient / attendant acknowledgement"]],
                       colWidths=[178, 152, 178], style=TableStyle([
                           ("TOPPADDING", (0, 0), (-1, 0), 19),
                           ("LINEABOVE", (0, 1), (0, 1), 0.5, navy),
                           ("LINEABOVE", (2, 1), (2, 1), 0.5, navy),
                           ("FONTSIZE", (0, 0), (-1, -1), 9), ("ALIGN", (0, 1), (-1, 1), "CENTER"),
                       ])))

    def footer(canvas, document):
        if document.page > 1:
            header = para(f"{hospital} / {patient['full_name']} / {patient['registration_number']}")
            _, height = header.wrap(508, 34)
            if height > 33:
                header = para(f"IPD statement / {patient['registration_number']}")
                _, height = header.wrap(508, 34)
            header.drawOn(canvas, 44, A4[1] - height - 9)
        canvas.setFont("Helvetica", 9)
        canvas.drawString(46, 26, f"{bill['bill_number']} / {status}")
        canvas.drawRightString(550, 26, f"Page {document.page}")

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return stream.getvalue()


def advance_pdf(record: dict, patient: dict) -> bytes:
    output = BytesIO()
    styles = getSampleStyleSheet()
    returned = record.get("original")
    title = "IPD advance refund" if returned else "IPD advance receipt"
    snap = record.get("snapshot", {})
    who = snap.get("depositor", {})
    issued = record["received_at"].astimezone(timezone(timedelta(hours=5, minutes=30)))
    name = snap.get("patient", patient["full_name"])
    depositor = name if record["depositor"] == "PATIENT" else who.get("name") or record["depositor"].title()
    doc = SimpleDocTemplate(output, pagesize=A5, title=title,
                            leftMargin=24, rightMargin=24, topMargin=22, bottomMargin=22)
    def para(value, style="Normal"):
        return Paragraph(escape(str(value)), styles[style])

    fields = [
        ("Receipt", record["receipt_number"]),
        ("Original deposit", returned),
        ("Refunded" if returned else "Received", issued.strftime("%d %b %Y, %I:%M %p IST")),
        ("Patient", name),
        ("Age / gender", demographics(patient.get("date_of_birth"), patient.get("gender"), issued.date())),
        ("Identifier", snap.get("uhid", patient["registration_number"])),
        ("Ward / bed", " / ".join(filter(None, [snap.get("ward"), snap.get("bed_number")]))),
        ("Deposited by", " / ".join(filter(None, [depositor, who.get("relation"), who.get("phone")]))),
        ("Method", record["method"]), ("Refunded by" if returned else "Received by", record.get("cashier") or snap.get("cashier")),
    ]
    table = Table([[key, para(value)] for key, value in fields if value], colWidths=[94, 260])
    table.setStyle(TableStyle([
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.HexColor("#eef7ff"), colors.white]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    styles["Heading2"].textColor = colors.HexColor("#075985")
    doc.build([*banner(patient.get("header"), doc), para(snap.get("hospital", record["hospital"]), "Title"), para(snap.get("contact", "")),
               para(title.upper(), "Heading2"), table,
               para(("Amount returned" if returned else "Amount received") + f"   INR {record['amount']:,.2f}", "Heading2"),
               para(in_words(record["amount"])), Spacer(1, 12),
               para("Return of unapplied credit. No invoice credit issued." if returned else "Deposit only. Invoice adjustment and any refund are recorded separately."),
               Spacer(1, 24), Table([["Recipient signature" if returned else "Depositor signature", "Authorised signatory"]], colWidths=[177,177]),
               para("Computer-generated receipt", "Italic")])
    return output.getvalue()


def in_words(value):
    small = [
        "Zero",
        "One",
        "Two",
        "Three",
        "Four",
        "Five",
        "Six",
        "Seven",
        "Eight",
        "Nine",
        "Ten",
        "Eleven",
        "Twelve",
        "Thirteen",
        "Fourteen",
        "Fifteen",
        "Sixteen",
        "Seventeen",
        "Eighteen",
        "Nineteen",
    ]
    tens = [
        "Zero",
        "Ten",
        "Twenty",
        "Thirty",
        "Forty",
        "Fifty",
        "Sixty",
        "Seventy",
        "Eighty",
        "Ninety",
    ]

    def say(n: int) -> str:
        if n < 20:
            return small[n]
        if n < 100:
            return tens[n // 10] + (" " + say(n % 10) if n % 10 else "")
        for divisor, label in [
            (10000000, "Crore"),
            (100000, "Lakh"),
            (1000, "Thousand"),
            (100, "Hundred"),
        ]:
            if n >= divisor:
                q, r = divmod(n, divisor)
                return say(q) + " " + label + (" " + say(r) if r else "")
        raise ValueError()

    rupees, paise = divmod(int(Decimal(value) * 100), 100)
    return "Rupees " + say(rupees) + (" and " + say(paise) + " Paise" if paise else "") + " Only"


def currency(number: Decimal) -> str:
    return f"INR {number:,.2f}"


def render_invoice(
    ledger: dict,
    context: dict,
    receipt: PaymentResponse | None = None,
    credit: dict | None = None,
) -> bytes:
    bill = ledger["bill"]
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    title = "Payment receipt" if receipt else "Itemized invoice"
    if credit:
        title = "Invoice credit note" if credit["credit_amount"] else "Refund receipt"
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        title=title,
        leftMargin=42,
        rightMargin=42,
        topMargin=40,
        bottomMargin=40,
    )

    def para(value, style="Normal"):
        return Paragraph(escape(str(value)), styles[style])

    def table(rows, widths=None):
        return Table(
            rows,
            colWidths=widths,
            repeatRows=1,
            hAlign="LEFT",
            style=TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0c4a6e")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.white, colors.HexColor("#f1f5f9")],
                    ),
                    ("ALIGN", (-1, 0), (-1, -1), "RIGHT"),
                    ("ALIGN", (3 if len(rows[0]) == 8 else len(rows[0]) - 1, 0), (-1, -1), "RIGHT"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                    ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#64748b")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]
            ),
        )

    ist = timezone(timedelta(hours=5, minutes=30))
    applied = receipt and receipt.payment_method.value == "ADVANCE"
    cancelled = bill.payment_status == "CANCELLED" and not (receipt or credit)

    def page(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(colors.HexColor("#334155"))
        canvas.setFont("Helvetica", 9)
        canvas.drawRightString(A4[0] - 42, 22, f"Page {doc.page}")
        if cancelled:
            canvas.setFillColor(colors.HexColor("#e2e2e2"))
            canvas.setFont("Helvetica-Bold", 62)
            canvas.translate(A4[0] / 2, A4[1] / 2)
            canvas.rotate(35)
            canvas.drawCentredString(0, 0, "CANCELLED")
        canvas.restoreState()

    styles["Normal"].fontSize = 9
    styles["Heading2"].textColor = colors.HexColor("#075985")
    label = "ADVANCE APPLIED" if applied else "RECEIPT" if receipt else "TAX INVOICE" if not credit else title.upper()
    contact = " | ".join(str(context[k]) for k in ("address", "phone", "email") if context.get(k))
    if context.get("gstin"):
        contact += " GSTIN " + context["gstin"]
    demo = " | ".join(
        str(v)
        for v in (
            str(context["age"]) + " yrs" if context.get("age") is not None else "",
            context.get("gender"),
        )
        if v
    )
    uhid = bill.uhid or "Unavailable"
    content = [
        *banner(context.get("header"), document),
        Table(
            [
                [para(context["hospital"], "Heading2"), label],
                [para(contact), "Status: " + str(bill.payment_status)],
            ],
            colWidths=[330, 180],
            style=TableStyle(
                [
                    ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                    ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#075985")),
                    ("TEXTCOLOR", (1, 0), (1, 0), colors.white),
                    ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ]
            ),
        ),
        Spacer(1, 10),
        para(
            f"Invoice No. {document_label(bill.bill_number)} | Issued {bill.created_at.astimezone(ist):%d %b %Y %I:%M %p} IST"
        ),
        Spacer(1, 6),
        Table([
            [para("Patient", "Heading3"), para("Consulting doctor", "Heading3")],
            [para(bill.patient_name or "Unavailable"), para(bill.visit_doctor or context.get("doctor") or "Unavailable")],
            [para(uhid if uhid.upper().startswith("UHID-") else "UHID: " + uhid),
             para(bill.visit_department or context.get("department") or bill.bill_type)],
            [para(demo), para(f"Visit: {bill.visit_at.astimezone(ist):%d %b %Y %I:%M %p} IST" if bill.visit_at else "")],
        ], colWidths=[255, 255], style=TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f0f9ff")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ])),
    ]
    if context["abha"]:
        content.append(para(f"ABHA: {context['abha']}"))
    if credit:
        original = next((p for p in ledger["payments"] if p.id == credit["payment_id"]), None)
        content.extend(
            [
                para(credit["credit_note_number"], "Heading2"),
                para(f"Refund method: {credit['refund_method']}"),
                para(f"Returned: {currency(credit['amount'])}"),
                para(f"Applied credit: {currency(credit['credit_amount'])}"),
            ]
        )
        if original:
            content.append(para(f"Original receipt: {original.receipt_number}"))
    elif receipt:
        content.extend(
            [
                para(f"Receipt {receipt.receipt_number}", "Heading2"),
                *([para("Applied from existing IPD credit. No new funds received.")] if applied else []),
                para(
                    f"{receipt.payment_date.astimezone(ist):%d %b %Y %I:%M %p IST} | {receipt.payment_method.value} | {currency(receipt.amount)}"
                ),
            ]
        )
    else:
        if bill.has_unpriced_items:
            content.append(para("Draft: one or more captured charges require pricing."))
        grouped: dict[str, list] = defaultdict(list)
        for item in bill.items:
            grouped[item.rcm_department or bill.bill_type].append(item)
        for department, items in grouped.items():
            content.append(para(department, "Heading2"))
            lines = [
                ["#", "Service / HSN", "Dept", "Qty", "Rate (INR)", "Disc", "GST", "Amount (INR)"]
            ]
            for idx, item in enumerate(items, 1):
                amount = (
                    "Included"
                    if item.is_package_included
                    else ("Unpriced" if item.ipd_unpriced else currency(item.total))
                )
                lines.append(
                    [
                        str(idx),
                        para(
                            item.description
                            + (" [Package Included]" if item.is_package_included else "")
                            + (" / " + item.hsn_sac_code if item.hsn_sac_code else "")
                        ),
                        para(department),
                        str(item.quantity),
                        f"{item.unit_price:,.2f}",
                        f"{getattr(item, 'discount_percent', 0):.2f}%",
                        f"{item.tax_percent:g}%",
                        amount,
                    ]
                )
            content.append(table(lines, [20, 155, 75, 30, 65, 42, 38, 85]))
        if context["tax_breakdown"]:
            content.append(para("GST on original charges", "Heading2"))
            content.append(
                table(
                    [["Rate", "Taxable or exempt value", "GST amount"]]
                    + [
                        [f"{row['rate']:g}%", currency(row["taxable"]), currency(row["tax"])]
                        for row in context["tax_breakdown"]
                    ]
                )
            )
        content.append(Spacer(1, 12))
        cgst = Decimal(bill.tax_amount) // Decimal("0.02") / 100
        waived = sum(i.quantity * i.unit_price for i in bill.items if i.is_package_included)
        summary = [
            ("Subtotal", bill.subtotal),
            ("Discount", bill.discount_amount),
            ("Original GST", bill.tax_amount),
            ("CGST (intra-state)", cgst),
            (
                "SGST (intra-state)",
                Decimal(bill.tax_amount) - cgst,
            ),
            ("Package waiver (already excluded)", waived),
            ("Credit adjustments", sum(r["credit_amount"] for r in ledger["refunds"])),
            ("Grand total", bill.total_amount),
            ("Amount paid (net)", bill.paid_amount),
            ("Balance due", bill.balance_due),
        ]
        content.append(
            Table(
                [[label, currency(amount)] for label, amount in summary],
                colWidths=[210, 110],
                hAlign="RIGHT",
                style=TableStyle(
                    [
                        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                        ("FONTSIZE", (0, 0), (-1, -1), 9),
                        ("FONTNAME", (0, -3), (-1, -1), "Helvetica-Bold"),
                        ("BACKGROUND", (0, -3), (-1, -1), colors.HexColor("#e0f2fe")),
                    ]
                ),
            )
        )
    if ledger["payments"] and not receipt and not credit:
        content.append(para("Payment history", "Heading2"))
        content.append(
            table(
                [["Receipt", "Date", "Mode", "Reference", "Amount"]]
                + [
                    [
                        p.receipt_number,
                        p.payment_date.astimezone(ist).strftime("%d %b %Y"),
                        p.payment_method.value,
                        p.transaction_reference or "-",
                        currency(p.amount),
                    ]
                    for p in ledger["payments"]
                ]
            )
        )
    refunds = [r for r in ledger["refunds"] if not receipt or r["payment_id"] == receipt.id]
    if refunds and not credit:
        content.append(para("Refunds and invoice credits", "Heading2"))
        content.append(
            table(
                [["Reference", "Mode", "Returned", "Invoice credit"]]
                + [
                    [
                        r["credit_note_number"],
                        r["refund_method"],
                        currency(r["amount"]),
                        currency(r["credit_amount"]),
                    ]
                    for r in refunds
                ]
            )
        )

    if cancelled:
        content.append(para("Cancelled - No payment due", "Heading2"))
    value = receipt.amount if receipt else credit["amount"] if credit else bill.total_amount
    content.extend(
        [
            Spacer(1, 14),
            para(in_words(value), "Heading2"),
            para("Computer-generated document. Please quote the invoice number for enquiries."),
            Spacer(1, 20),
            para("________________________   Authorised signatory"),
        ]
    )
    document.build(content, onFirstPage=page, onLaterPages=page)
    return buffer.getvalue()
