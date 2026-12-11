"""CSV validation with synthetic data only (example.com addresses, placeholder numbers)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from segment.csv_check import CsvInputError, check_bytes  # noqa: E402

HEADER = b"CUSTID,EMAIL,MOBILE,FIRSTNAME\n"
GOOD = HEADER + b"T1,a.one@example.com,,One\nT2,,0000000002,Two\nT3,c.three@example.com,+910000000003,Three\n"


class CsvCheckTests(unittest.TestCase):
    def test_valid_file_reports_counts_and_no_values(self):
        report = check_bytes(GOOD)
        self.assertTrue(report.valid, report.errors)
        summary = report.as_dict()
        self.assertEqual((summary["rows"], summary["email_present"], summary["mobile_present"]), (3, 2, 2))
        self.assertEqual(summary["mobile_digit_lengths"], {"10": 1, "12": 1})
        self.assertEqual(summary["line_endings"], "LF")
        text = repr(summary)
        for value in ("example.com", "0000000002", "One", "T1"):
            self.assertNotIn(value, text)

    def test_header_must_match_exactly(self):
        with self.assertRaisesRegex(CsvInputError, "header"):
            check_bytes(b"EMAIL,CUSTID,MOBILE,FIRSTNAME\nx,y,,z\n")
        with self.assertRaisesRegex(CsvInputError, "unexpected: PHONE"):
            check_bytes(b"CUSTID,EMAIL,PHONE,FIRSTNAME\n")

    def test_row_errors_name_rows_and_columns_but_not_values(self):
        data = HEADER + (b"T1,bad-address,,A\nT1,b@example.com,12345,B\nT3,,,C\n"
                         b"T4,d@example.com,9.18E+11,D\nT5,e@example.com,0000000005\n")
        report = check_bytes(data)
        self.assertFalse(report.valid)
        self.assertEqual(report.errors, [
            "row 2: EMAIL is not a valid address",
            "row 3: CUSTID repeats an earlier row",
            "row 3: MOBILE must be 10 to 15 digits, optionally with a leading +",
            "row 4: neither EMAIL nor MOBILE is set",
            "row 5: MOBILE is in scientific notation (re-saved by a spreadsheet)",
            "row 6: 3 fields, expected 4"])
        self.assertNotIn("bad-address", repr(report.as_dict()))

    def test_encoding_bom_crlf_and_blank_rows(self):
        report = check_bytes(b"\xef\xbb\xbf" + GOOD.replace(b"\n", b"\r\n") + b"\r\n")
        self.assertTrue(report.valid, report.errors)
        self.assertTrue(report.bom)
        self.assertEqual(report.line_endings, "CRLF")
        self.assertIn("blank row", check_bytes(HEADER + b"T1,a@example.com,,A\n\nT2,b@example.com,,B\n").errors[0])
        with self.assertRaisesRegex(CsvInputError, "not UTF-8"):
            check_bytes(HEADER + b"T1,a@example.com,,\xff\n")
        with self.assertRaisesRegex(CsvInputError, "empty"):
            check_bytes(b"")
        self.assertEqual(check_bytes(HEADER).errors, ["no data rows"])

    def test_duplicates_and_spacing_are_warnings(self):
        report = check_bytes(HEADER + b"T1, a@example.com ,0000000001,A\nT2,A@example.com,0000000001,B\n")
        self.assertTrue(report.valid, report.errors)
        self.assertEqual(report.warnings, ["1 row(s) have values with surrounding spaces",
                                           "1 row(s) repeat an earlier EMAIL", "1 row(s) repeat an earlier MOBILE"])


if __name__ == "__main__":
    unittest.main()
