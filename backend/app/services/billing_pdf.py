"""Printable billing statements and individual receipts."""

from collections import defaultdict
from datetime import timedelta, timezone
from decimal import Decimal
from html import escape
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.schemas.billing import PaymentResponse


def currency(number: Decimal) -> str:
    return f"INR {number:,.2f}"


def render_invoice(
    ledger: dict, context: dict, receipt: PaymentResponse | None = None, credit: dict | None = None,
) -> bytes:
    bill = ledger["bill"]
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    title = "Payment receipt" if receipt else "Itemized invoice"
    if credit:
        title = "Invoice credit note" if credit["credit_amount"] else "Refund receipt"
    document = SimpleDocTemplate(
        buffer, pagesize=A4, title=title, leftMargin=42, rightMargin=42,
        topMargin=40, bottomMargin=40,
    )

    def para(value, style="Normal"):
        return Paragraph(escape(str(value)), styles[style])

    def table(rows, widths=None):
        return Table(rows, colWidths=widths, repeatRows=1, hAlign="LEFT", style=TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
            ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#64748b")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))

    ist = timezone(timedelta(hours=5, minutes=30))
    cancelled = bill.payment_status == "CANCELLED" and not (receipt or credit)

    def page(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(colors.HexColor("#334155"))
        canvas.setFont("Helvetica", 9)
        canvas.drawRightString(A4[0]-42, 22, f"Page {doc.page}")
        if cancelled:
            canvas.setFillColor(colors.HexColor("#e2e2e2"))
            canvas.setFont("Helvetica-Bold", 62)
            canvas.translate(A4[0]/2, A4[1]/2)
            canvas.rotate(35)
            canvas.drawCentredString(0, 0, "CANCELLED")
        canvas.restoreState()

    content = [
        para(context["hospital"], "Title"), para(title, "Heading1"),
        para(f"{bill.bill_number} | Issued {bill.created_at.astimezone(ist):%d %b %Y} | {bill.payment_status}"),
        para(f"Patient: {bill.patient_name or 'Unavailable'} | UHID: {bill.uhid or 'Unavailable'}"),
    ]
    if bill.visit_at:
        content.append(para(f"Visit: {bill.visit_at.astimezone(ist):%d %b %Y %I:%M %p} IST"))
        content.append(para(f"{bill.visit_doctor or ''} | {bill.visit_department or ''}"))
    if context["abha"]:
        content.append(para(f"ABHA: {context['abha']}"))
    if credit:
        original = next((p for p in ledger["payments"] if p.id == credit["payment_id"]), None)
        content.extend([
            para(credit["credit_note_number"], "Heading2"),
            para(f"Refund method: {credit['refund_method']}"),
            para(f"Returned: {currency(credit['amount'])}"),
            para(f"Applied credit: {currency(credit['credit_amount'])}"),
        ])
        if original:
            content.append(para(f"Original receipt: {original.receipt_number}"))
    elif receipt:
        content.extend([
            para(f"Receipt {receipt.receipt_number}", "Heading2"),
            para(f"{receipt.payment_date:%d %b %Y} | {receipt.payment_method.value} | {currency(receipt.amount)}"),
        ])
    else:
        if bill.has_unpriced_items:
            content.append(para("Draft: one or more captured charges require pricing."))
        grouped: dict[str, list] = defaultdict(list)
        for item in bill.items:
            grouped[item.rcm_department or bill.bill_type].append(item)
        for department, items in grouped.items():
            content.append(para(department, "Heading2"))
            lines = [["Description", "HSN/SAC", "Qty", "Unit price", "GST", "Amount"]]
            for item in items:
                amount = "Included" if item.is_package_included else (
                    "Unpriced" if item.ipd_unpriced else currency(item.total)
                )
                lines.append([
                    para(item.description), item.hsn_sac_code or "—", str(item.quantity),
                    currency(item.unit_price), f"{item.tax_percent:g}%", amount,
                ])
            content.append(table(lines, [191, 55, 32, 86, 54, 92]))
        if context["tax_breakdown"]:
            content.append(para("GST on original charges", "Heading2"))
            content.append(table([["Rate", "Taxable or exempt value", "GST amount"]] + [
                [f"{row['rate']:g}%", currency(row["taxable"]), currency(row["tax"])]
                for row in context["tax_breakdown"]
            ]))
        content.append(Spacer(1, 12))
        content.extend(para(f"{label}: {currency(value)}") for label, value in (
            ("Subtotal", bill.subtotal), ("Discount", bill.discount_amount),
            ("Original GST", bill.tax_amount), ("Invoice balance before payments", bill.total_amount),
            ("Net received", bill.paid_amount), ("Balance due", bill.balance_due),
        ))
    if ledger["payments"] and not receipt and not credit:
        content.append(para("Payment history", "Heading2"))
        content.append(table([["Receipt", "Date", "Mode", "Payer", "Amount"]] + [
            [p.receipt_number, p.payment_date.strftime("%d %b %Y"), p.payment_method.value,
             p.payer.value if p.payer else "SELF_PAY", currency(p.amount)]
            for p in ledger["payments"]
        ]))
    refunds = [r for r in ledger["refunds"] if not receipt or r["payment_id"] == receipt.id]
    if refunds and not credit:
        content.append(para("Refunds and invoice credits", "Heading2"))
        content.append(table([["Reference", "Mode", "Returned", "Invoice credit"]] + [
            [r["credit_note_number"], r["refund_method"], currency(r["amount"]), currency(r["credit_amount"])]
            for r in refunds
        ]))

    if cancelled:
        content.append(para("Cancelled - No payment due", "Heading2"))
    document.build(content, onFirstPage=page, onLaterPages=page)
    return buffer.getvalue()
