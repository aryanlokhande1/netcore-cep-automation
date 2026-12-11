"""Validate a segment CSV before anything is created in Netcore.

Reports contain counts, row numbers and column names only, never cell values: the file holds real
contact details. Standard library only.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

COLUMNS = ("CUSTID", "EMAIL", "MOBILE", "FIRSTNAME")
MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 100_000
MAX_ERRORS = 50

EMAIL = re.compile(r"^[^@\s,;<>\"']+@[^@\s,;<>\"']+\.[A-Za-z]{2,}$")
MOBILE = re.compile(r"^\+?\d{10,15}$")
SCIENTIFIC = re.compile(r"^\d+(\.\d+)?[eE]\+?\d+$")   # a spreadsheet re-saved the number


class CsvInputError(ValueError):
    """The file cannot be read as a segment CSV at all."""


@dataclass
class CsvReport:
    rows: int = 0
    size_bytes: int = 0
    sha256: str = ""
    bom: bool = False
    line_endings: str = "none"
    email_present: int = 0
    mobile_present: int = 0
    mobile_digit_lengths: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors and self.rows > 0

    def as_dict(self) -> dict:
        return {"valid": self.valid, "rows": self.rows, "columns": list(COLUMNS), "size_bytes": self.size_bytes,
                "sha256": self.sha256, "encoding": "utf-8", "bom": self.bom, "line_endings": self.line_endings,
                "email_present": self.email_present, "mobile_present": self.mobile_present,
                "mobile_digit_lengths": dict(sorted(self.mobile_digit_lengths.items())),
                "errors": self.errors, "warnings": self.warnings}


def _line_endings(data: bytes) -> str:
    crlf = data.count(b"\r\n")
    lf = data.count(b"\n") - crlf
    cr = data.count(b"\r") - crlf
    kinds = [name for name, count in (("CRLF", crlf), ("LF", lf), ("CR", cr)) if count]
    return "mixed" if len(kinds) > 1 else (kinds[0] if kinds else "none")


def check_bytes(data: bytes) -> CsvReport:
    report = CsvReport(size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    if len(data) > MAX_BYTES:
        raise CsvInputError(f"the file is {len(data)} bytes; the limit is {MAX_BYTES}")
    report.bom = data.startswith(b"\xef\xbb\xbf")
    report.line_endings = _line_endings(data)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvInputError(f"the file is not UTF-8 text (byte offset {exc.start})") from None
    if "\x00" in text:
        raise CsvInputError("the file contains NUL bytes")

    def error(message: str) -> None:
        if len(report.errors) < MAX_ERRORS:
            report.errors.append(message)
        elif len(report.errors) == MAX_ERRORS:
            report.errors.append("further errors not listed")

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header = next(reader, None)
        if header is None:
            raise CsvInputError("the file is empty")
        if [h.strip() for h in header] != list(COLUMNS):
            names = [h.strip() for h in header]
            unknown = [h for h in names if h not in COLUMNS]
            raise CsvInputError("the header must be exactly " + ",".join(COLUMNS)
                                + f" in this order; found {len(names)} column(s)"
                                + (f", unexpected: {', '.join(unknown)[:200]}" if unknown else "")
                                + ("" if unknown else " (same names, wrong order or spacing)"))
        if header != list(COLUMNS):
            report.warnings.append("header names have surrounding spaces")
        seen_ids, seen_email, seen_mobile = set(), set(), set()
        dup_email = dup_mobile = padded = 0
        blank_at = None
        for number, row in enumerate(reader, start=2):
            if not any(cell.strip() for cell in row):
                blank_at = blank_at or number
                continue
            if blank_at is not None:
                error(f"row {blank_at}: blank row before the end of the file")
                blank_at = None
            report.rows += 1
            if report.rows > MAX_ROWS:
                raise CsvInputError(f"more than {MAX_ROWS} data rows")
            if len(row) != len(COLUMNS):
                error(f"row {number}: {len(row)} fields, expected {len(COLUMNS)}")
                continue
            if any(cell != cell.strip() for cell in row):
                padded += 1
            custid, email, mobile, _first = (cell.strip() for cell in row)
            if not custid:
                error(f"row {number}: CUSTID is empty")
            elif custid in seen_ids:
                error(f"row {number}: CUSTID repeats an earlier row")
            seen_ids.add(custid)
            if email:
                report.email_present += 1
                if not EMAIL.match(email):
                    error(f"row {number}: EMAIL is not a valid address")
                elif email.lower() in seen_email:
                    dup_email += 1
                seen_email.add(email.lower())
            if mobile:
                report.mobile_present += 1
                if SCIENTIFIC.match(mobile):
                    error(f"row {number}: MOBILE is in scientific notation (re-saved by a spreadsheet)")
                elif not MOBILE.match(mobile):
                    error(f"row {number}: MOBILE must be 10 to 15 digits, optionally with a leading +")
                else:
                    digits = str(len(mobile.lstrip("+")))
                    report.mobile_digit_lengths[digits] = report.mobile_digit_lengths.get(digits, 0) + 1
                    if mobile in seen_mobile:
                        dup_mobile += 1
                    seen_mobile.add(mobile)
            if not email and not mobile:
                error(f"row {number}: neither EMAIL nor MOBILE is set")
    except csv.Error as exc:
        raise CsvInputError(f"malformed CSV near line {reader.line_num}: {str(exc)[:80]}") from None
    if report.rows == 0:
        report.errors.append("no data rows")
    if padded:
        report.warnings.append(f"{padded} row(s) have values with surrounding spaces")
    if dup_email:
        report.warnings.append(f"{dup_email} row(s) repeat an earlier EMAIL")
    if dup_mobile:
        report.warnings.append(f"{dup_mobile} row(s) repeat an earlier MOBILE")
    if report.bom:
        report.warnings.append("the file starts with a UTF-8 byte order mark")
    if len(report.mobile_digit_lengths) > 1:
        report.warnings.append("MOBILE values have different lengths (mixed country-code formats?)")
    return report


def check_file(path: Path) -> CsvReport:
    size = path.stat().st_size
    if size > MAX_BYTES:
        raise CsvInputError(f"the file is {size} bytes; the limit is {MAX_BYTES}")
    return check_bytes(path.read_bytes())
