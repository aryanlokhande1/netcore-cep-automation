"""The agent's CSV helper: botocore's Stubber, no network, invented data."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from segment.handoff import prepare_input  # noqa: E402

try:
    import boto3
    from botocore.response import StreamingBody
    from botocore.stub import Stubber
except ImportError:
    boto3 = None

HEADER = b"CUSTID,EMAIL,MOBILE,FIRSTNAME\n"
GOOD = HEADER + b"T1,invented@example.com,9000000001,Invented\n"


class Findings(unittest.TestCase):
    def test_counts_only(self):
        found = prepare_input.cell_findings(HEADER + b"T1,,+919000000001,Invented\nT2,invented@example.com,, \n")
        self.assertEqual(found, {"blank": {"EMAIL": 1, "MOBILE": 1, "FIRSTNAME": 1}, "plus_mobile": 1})


@unittest.skipIf(boto3 is None, "Boto3 is not installed here")
class Main(unittest.TestCase):
    def run_main(self, data, *extra):
        client = boto3.client("s3", region_name="ap-south-1", aws_access_key_id="x", aws_secret_access_key="x")
        stub = Stubber(client)
        stub.add_response("head_object", {"ContentLength": len(data), "ETag": '"e"'})
        stub.add_response("get_object", {"Body": StreamingBody(io.BytesIO(data), len(data)), "ContentLength": len(data),
                                         "ETag": '"e"'})
        seen = {}

        class Pipe:
            """Looks at the file at the moment the helper is holding it."""
            def read(self):
                line = json.loads(out.getvalue())
                seen["held"] = Path(line["path"]).read_bytes() if line.get("ok") else None
                return b""

        out = io.StringIO()
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(out):
            settings = Path(folder) / "settings"
            settings.write_text("AWS_DEFAULT_REGION=ap-south-1\nNETCORE_SEGMENT_S3_URI=s3://bucket/key.csv\n")
            with stub:
                code = prepare_input.main(["--name", "atto-1.csv", *extra], client=client, settings_path=settings,
                                          stdin=Pipe())
        return code, json.loads(out.getvalue()), seen.get("held"), out.getvalue()

    def test_good_file_is_held_then_deleted(self):
        code, line, held, text = self.run_main(GOOD)
        self.assertEqual((code, line["ok"], line["rows"], held), (0, True, 1, GOOD), line)
        self.assertEqual(Path(line["path"]).name, "atto-1.csv")
        self.assertFalse(Path(line["path"]).exists())
        self.assertNotIn("invented", text.lower())

    def test_blank_cells_need_this_exact_file_approved(self):
        data = HEADER + b"T1,invented@example.com,,Invented\n"
        code, line, _, _ = self.run_main(data)
        self.assertEqual((code, line["code"]), (2, "SEGMENT_CSV_BLANK_CELLS"))
        code, line, _, _ = self.run_main(data, "--allow-blank-sha256", "0" * 64)
        self.assertEqual(code, 2)
        import hashlib
        code, line, held, _ = self.run_main(data, "--allow-blank-sha256", hashlib.sha256(data).hexdigest())
        self.assertEqual((code, held), (0, data), line)

    def test_other_refusals(self):
        code, line, _, _ = self.run_main(HEADER + b"T1,invented@example.com,+919000000001,Invented\n")
        self.assertEqual((code, line["code"]), (2, "SEGMENT_CSV_MOBILE_PLUS"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(prepare_input.main(["--name", "../x.csv"]), 2)
        self.assertEqual(json.loads(out.getvalue())["code"], "SEGMENT_UPLOAD_NAME_INVALID")


if __name__ == "__main__":
    unittest.main()
