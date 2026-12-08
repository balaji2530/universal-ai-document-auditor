"""Document Intelligence agent: page-aware invoice extraction.

Turns the text of each page into structured invoice JSON. Every field keeps the
raw text it came from and its page number so later findings can be traced back
to the document (the locator in ``documents.py`` turns that raw text into
highlight boxes).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

STATE_CODES = {
    "01": "JAMMU AND KASHMIR", "02": "HIMACHAL PRADESH", "03": "PUNJAB", "04": "CHANDIGARH", "05": "UTTARAKHAND",
    "06": "HARYANA", "07": "DELHI", "08": "RAJASTHAN", "09": "UTTAR PRADESH", "10": "BIHAR", "11": "SIKKIM",
    "12": "ARUNACHAL PRADESH", "13": "NAGALAND", "14": "MANIPUR", "15": "MIZORAM", "16": "TRIPURA", "17": "MEGHALAYA",
    "18": "ASSAM", "19": "WEST BENGAL", "20": "JHARKHAND", "21": "ODISHA", "22": "CHHATTISGARH", "23": "MADHYA PRADESH",
    "24": "GUJARAT", "25": "DAMAN AND DIU", "26": "DADRA AND NAGAR HAVELI AND DAMAN AND DIU", "27": "MAHARASHTRA",
    "28": "ANDHRA PRADESH (OLD)", "29": "KARNATAKA", "30": "GOA", "31": "LAKSHADWEEP", "32": "KERALA", "33": "TAMIL NADU",
    "34": "PUDUCHERRY", "35": "ANDAMAN AND NICOBAR ISLANDS", "36": "TELANGANA", "37": "ANDHRA PRADESH", "38": "LADAKH",
    "97": "OTHER TERRITORY",
}
STATE_ALIASES = {"ORISSA": "ODISHA", "PONDICHERRY": "PUDUCHERRY", "NEW DELHI": "DELHI", "BANGALORE": "KARNATAKA",
                 "BENGALURU": "KARNATAKA", "J&K": "JAMMU AND KASHMIR"}
UNION_TERRITORIES = {"04", "25", "26", "31", "35", "38", "97"}


def normalize_state(value: str | None) -> str | None:
    if not value:
        return None
    text = re.sub(r"[^A-Z& ]", " ", value.upper())
    text = re.sub(r"\s+", " ", text).strip()
    if text in STATE_ALIASES:
        return STATE_ALIASES[text]
    for name in sorted(STATE_CODES.values(), key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", text):
            return "ANDHRA PRADESH" if name == "ANDHRA PRADESH (OLD)" else name
    for alias, name in STATE_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", text):
            return name
    return None


def state_code_for(name: str | None) -> str | None:
    if not name:
        return None
    for code, state in STATE_CODES.items():
        if state == name and code != "28":
            return code
    return None


def money(value: str | None) -> Decimal | None:
    if value is None:
        return None
    cleaned = re.sub(r"[^\d.\-]", "", str(value).replace(",", ""))
    if not cleaned or cleaned in {".", "-"}:
        return None
    try:
        return Decimal(cleaned).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
_TENS = {w: 10 * (i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
_SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100000, "lakhs": 100000, "lac": 100000, "lacs": 100000,
           "crore": 10000000, "crores": 10000000, "million": 1000000, "billion": 1000000000}


def _words_to_int(words: list[str]) -> int | None:
    total, current, seen = 0, 0, False
    for word in words:
        if word in _UNITS:
            current += _UNITS[word]
        elif word in _TENS:
            current += _TENS[word]
        elif word == "hundred":
            current = (current or 1) * 100
        elif word in _SCALES:
            total += (current or 1) * _SCALES[word]
            current = 0
        else:
            continue
        seen = True
    return total + current if seen else None


def words_to_amount(text: str | None) -> Decimal | None:
    """'Ninety-nine only' -> 99; 'Rupees One Thousand and Fifty Paise Only' -> 1000.50."""
    if not text:
        return None
    lowered = re.sub(r"[^a-z ]", " ", text.lower().replace("-", " "))
    parts = re.split(r"\bpaise\b|\bpaisa\b", lowered)
    head = parts[0]
    paise = None
    if re.search(r"\bpaise\b|\bpaisa\b", lowered):
        # "... rupees and fifty paise" -> the words between the last 'and'/'rupees' and 'paise'
        segments = re.split(r"\band\b|\brupees?\b", head)
        paise_words = segments[-1].split()
        paise = _words_to_int(paise_words)
        head = " ".join(re.split(r"\band\b(?!.*\band\b)", head)[0].split()) if len(segments) > 1 else ""
    rupees = _words_to_int(head.split())
    if rupees is None and paise is None:
        return None
    return (Decimal(rupees or 0) + Decimal(paise or 0) / 100).quantize(Decimal("0.01"))


@dataclass
class Field:
    value: object
    raw: str
    page: int

    def as_dict(self) -> dict:
        value = self.value
        if isinstance(value, Decimal):
            value = float(value)
        return {"value": value, "raw": self.raw, "page": self.page}


@dataclass
class ParsedInvoice:
    page: int
    fields: dict[str, Field] = field(default_factory=dict)
    items: list[dict] = field(default_factory=list)
    text: str = ""
    method: str = "deterministic-parser"

    def get(self, name: str):
        item = self.fields.get(name)
        return item.value if item else None


def _label(text: str, pattern: str, value: str, flags=re.I) -> re.Match | None:
    return re.search(rf"{pattern}\s*[:\-]?\s*\n?\s*{value}", text, flags)


_MONEY_TOKEN = r"(?:₹|Rs\.?|INR)\s*-?[\d,]+(?:\.\d{1,2})?"
_TOKEN = re.compile(
    rf"(?P<money>{_MONEY_TOKEN})|(?P<pct>\d+(?:\.\d+)?\s*%)|(?P<tax>\b(?:CGST|SGST|UTGST|IGST|CESS)\b)|(?P<num>\b\d+(?:\.\d+)?\b(?![\w/-]))|(?P<word>\S+)",
    re.I,
)


def _parse_items(region: str, page: int) -> list[dict]:
    items: list[dict] = []
    cur: dict | None = None

    def new_item() -> dict:
        return {"description": [], "pre": [], "qty": None, "taxes": [], "total": None, "hsn": None, "sl": None}

    def complete(item: dict | None) -> bool:
        return bool(item and item["total"] is not None and all(t.get("amount") is not None for t in item["taxes"]))

    for match in _TOKEN.finditer(region):
        kind = match.lastgroup
        raw = match.group(0)
        if kind == "word" and re.match(r"(?i)^(HSN|SAC)\s*:?\s*(\d{4,8})?$", raw):
            if cur is None:
                cur = new_item()
            digits = re.search(r"\d{4,8}", region[match.start():match.start() + 20])
            if digits:
                cur["hsn"] = digits.group(0)
            continue
        if kind in {"word", "num"}:
            if complete(cur) and kind == "word":
                items.append(cur)
                cur = None
            if cur is None:
                cur = new_item()
                if kind == "num" and raw.isdigit() and len(raw) <= 3:
                    cur["sl"] = int(raw)
                    continue
            if not cur["pre"]:
                if not (cur["hsn"] and raw == cur["hsn"]):
                    cur["description"].append(raw)
            elif kind == "num" and not cur["taxes"] and cur["qty"] is None:
                cur["qty"] = Decimal(raw)
            continue
        if cur is None:
            cur = new_item()
        if kind == "money":
            amount = money(raw)
            pending = cur["taxes"][-1] if cur["taxes"] and cur["taxes"][-1].get("amount") is None else None
            if pending is not None:
                pending["amount"], pending["raw_amount"] = amount, raw
            elif not cur["taxes"] and cur["total"] is None:
                cur["pre"].append((amount, raw))
            else:
                cur["total"], cur["raw_total"] = amount, raw
        elif kind == "pct":
            rate = Decimal(re.sub(r"[^\d.]", "", raw))
            last = cur["taxes"][-1] if cur["taxes"] else None
            if last is not None and last.get("rate") is None and last.get("amount") is None:
                last["rate"], last["raw_rate"] = rate, raw
            else:
                cur["taxes"].append({"rate": rate, "raw_rate": raw, "type": None, "amount": None})
        elif kind == "tax":
            last = cur["taxes"][-1] if cur["taxes"] else None
            if last is not None and last.get("type") is None and last.get("amount") is None:
                last["type"] = raw.upper()
            else:
                cur["taxes"].append({"rate": None, "type": raw.upper(), "amount": None})
    if cur and (cur["pre"] or cur["total"] is not None):
        items.append(cur)

    out = []
    for item in items:
        if not item["pre"] and item["total"] is None:
            continue
        pre = item["pre"]
        unit = pre[0] if pre else None
        net = pre[-1] if pre else None
        description = " ".join(item["description"]).strip(" |")
        out.append({
            "description": re.sub(r"\s+", " ", description)[:400],
            "hsn": item["hsn"],
            "unitPrice": float(unit[0]) if unit and unit[0] is not None else None,
            "quantity": float(item["qty"]) if item["qty"] is not None else (1.0 if len(pre) <= 2 else None),
            "quantityStated": item["qty"] is not None,
            "netAmount": float(net[0]) if net and net[0] is not None else None,
            "rawNet": net[1] if net else None,
            "taxes": [{"type": t.get("type"), "rate": float(t["rate"]) if t.get("rate") is not None else None,
                       "amount": float(t["amount"]) if t.get("amount") is not None else None,
                       "raw": t.get("raw_amount")} for t in item["taxes"]],
            "total": float(item["total"]) if item["total"] is not None else None,
            "rawTotal": item.get("raw_total"),
            "page": page,
        })
    return out


def _block(text: str, start_pattern: str, stop_pattern: str) -> tuple[str, int] | None:
    start = re.search(start_pattern, text, re.I)
    if not start:
        return None
    stop = re.search(stop_pattern, text[start.end():], re.I)
    end = start.end() + stop.start() if stop else min(len(text), start.end() + 600)
    return text[start.end():end], start.end()


def _lines(block: str) -> list[str]:
    return [line.strip(" *,\t") for line in block.splitlines() if line.strip(" *,\t")]


def looks_like_invoice(text: str) -> bool:
    lowered = text.lower()
    return "invoice" in lowered and bool(re.search(_MONEY_TOKEN + r"|\b\d+\.\d{2}\b", text, re.I))


def parse_invoice_page(text: str, page: int) -> ParsedInvoice | None:
    """Return a ParsedInvoice when the page carries an invoice number and an amount."""
    inv_no = re.search(r"Invoice\s*(?:Number|No\.?|#)\s*[:\-]?\s*\n?\s*([A-Z0-9][A-Z0-9/\-]{2,})", text, re.I)
    if not inv_no or not looks_like_invoice(text):
        return None
    out = ParsedInvoice(page=page, text=text)
    f = out.fields

    def put(name: str, value, raw: str | None = None) -> None:
        if value not in (None, ""):
            f[name] = Field(value, (raw if raw is not None else str(value)).strip(), page)

    put("invoiceNumber", inv_no.group(1))
    for name, pattern in (
        ("invoiceDate", r"Invoice\s*Date"),
        ("orderDate", r"Order\s*Date"),
    ):
        match = _label(text, pattern, r"(\d{1,2}[./\-]\d{1,2}[./\-]\d{2,4})")
        if match:
            put(name, match.group(1))
    match = _label(text, r"Order\s*(?:Number|No\.?|ID)", r"([0-9][0-9A-Z\-]{5,})")
    if match:
        put("orderNumber", match.group(1))
    match = _label(text, r"Invoice\s*Details", r"([A-Z0-9][A-Z0-9\-/]{3,})")
    if match:
        put("invoiceReference", match.group(1))

    seller_block = _block(text, r"Sold\s*By\s*:", r"PAN\s*No|GST\s*Registration|GSTIN|Billing\s*Address|Order\s*Number")
    seller_lines = _lines(seller_block[0]) if seller_block else []
    signatory = re.search(r"For\s+([^\n:]{3,120}):\s*\n?\s*Authori[sz]ed\s+Signatory", text, re.I)
    if seller_lines:
        put("sellerName", seller_lines[0])
        address = ", ".join(seller_lines[1:])
        if address:
            put("sellerAddress", address, seller_lines[1])
        state = None
        for line in reversed(seller_lines[1:]):
            state = normalize_state(line)
            if state:
                put("sellerState", state, line)
                break
    elif signatory:
        put("sellerName", signatory.group(1).strip())
    if signatory:
        put("signatoryFor", signatory.group(1).strip())

    seller_region = text[seller_block[1]:] if seller_block else text
    for name, pattern, value in (
        ("sellerPan", r"PAN\s*(?:No\.?|Number)?", r"([A-Z]{5}\d{4}[A-Z])"),
        ("sellerGstin", r"(?:GSTIN|GST\s*(?:Registration\s*)?(?:No\.?|Number))", r"(\d{2}[A-Z0-9]{13})"),
        ("sellerCin", r"CIN\s*(?:No\.?)?", r"([LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})"),
    ):
        match = _label(seller_region, pattern, value) or _label(text, pattern, value)
        if match:
            put(name, match.group(1))

    billing = _block(text, r"Billing\s*Address\s*:", r"State/UT\s*Code|Shipping\s*Address|Place\s*of\s*supply")
    if billing:
        lines = _lines(billing[0])
        if lines:
            put("buyerName", lines[0])
            if len(lines) > 1:
                put("buyerAddress", ", ".join(lines[1:]), lines[1])
            for line in reversed(lines):
                state = normalize_state(line)
                if state:
                    put("buyerState", state, line)
                    break
    match = re.search(r"State/UT\s*Code\s*:\s*(\d{2})", text, re.I)
    if match:
        put("buyerStateCode", match.group(1), match.group(0))
    for name, pattern in (("placeOfSupply", r"Place\s*of\s*supply"), ("placeOfDelivery", r"Place\s*of\s*delivery")):
        match = re.search(rf"{pattern}\s*:\s*([A-Za-z &]+)", text, re.I)
        if match:
            state = normalize_state(match.group(1)) or match.group(1).strip().upper()
            put(name, state, match.group(1).strip())

    match = re.search(r"reverse\s+charge\s*[-:]\s*(Yes|No)", text, re.I)
    if match:
        put("reverseCharge", match.group(1).capitalize(), match.group(0))
    match = re.search(r"(?:Service\s+Accounting\s+Code|SAC)\s*:?\s*(\d{6})", text, re.I)
    if match:
        put("sac", match.group(1))
    match = re.search(r"HSN\s*:?\s*(\d{4,8})", text, re.I)
    if match:
        put("hsn", match.group(1))

    match = re.search(r"Payment\s*Transaction\s*ID\s*:?\s*\n?\s*([A-Za-z0-9]{8,})", text, re.I)
    if match:
        put("paymentTransactionId", match.group(1))
    match = re.search(r"Date\s*&\s*Time\s*:\s*(\d{1,2}/\d{1,2}/\d{4},?\s*\d{1,2}:\d{2}(?::\d{2})?)", text, re.I)
    if match:
        put("paymentDateTime", match.group(1))
    match = re.search(r"Invoice\s*Value\s*:?\s*\n?\s*(?:₹\s*)?([\d,]+\.\d{2})", text, re.I)
    if match:
        put("paymentInvoiceValue", money(match.group(1)), match.group(1))
    match = re.search(r"Mode\s*of\s*Payment\s*:?\s*\n?\s*([A-Za-z][A-Za-z ]{1,30})", text, re.I)
    if match:
        put("paymentMode", match.group(1).strip().split("\n")[0])

    match = re.search(r"Amount\s*in\s*Words\s*:?\s*\n?\s*([^\n]+)", text, re.I)
    if match:
        put("amountInWords", match.group(1).strip())

    match = re.search(r"Digitally\s+signed\s+by\s+([^\n]+)", text, re.I)
    if match:
        put("signatureSigner", match.group(1).strip())
    match = re.search(r"Date\s*:\s*(\d{4}\.\d{2}\.\d{2}\s+\d{2}:\d{2}:\d{2}\s*(?:UTC|IST|[+\-]\d{2}'?\d{2}'?)?)", text, re.I)
    if match:
        put("signatureDate", match.group(1).strip())
    match = re.search(r"Signature\s+(valid|verified|not\s+verified|unknown)", text, re.I)
    if match:
        put("signatureStatusText", match.group(0).strip())
    if re.search(r"Authori[sz]ed\s+Signatory", text, re.I):
        put("authorizedSignatory", True, re.search(r"Authori[sz]ed\s+Signatory", text, re.I).group(0))

    total_match = re.search(r"\bTOTAL\s*:", text)
    if total_match:
        tail = re.split(r"(?i)Amount\s*in\s*Words", text[total_match.end():], maxsplit=1)[0]
        amounts = [(money(m.group(0)), m.group(0)) for m in re.finditer(_MONEY_TOKEN, tail, re.I)]
        if amounts:
            put("grandTotal", amounts[-1][0], amounts[-1][1])
            if len(amounts) >= 2:
                put("totalTax", amounts[0][0], amounts[0][1])
        header = None
        for header in re.finditer(r"Total\s*\n?\s*Amount", text[:total_match.start()], re.I):
            pass
        start = header.end() if header else 0
        out.items = _parse_items(text[start:total_match.start()], page)
    return out


def parsed_to_dict(invoice: ParsedInvoice) -> dict:
    return {
        "page": invoice.page,
        "method": invoice.method,
        "fields": {name: value.as_dict() for name, value in invoice.fields.items()},
        "items": invoice.items,
    }
