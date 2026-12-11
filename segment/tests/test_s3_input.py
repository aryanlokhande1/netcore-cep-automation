"""S3 retrieval with botocore's Stubber: no network, no credentials, synthetic data."""
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from segment.s3_input import S3InputError, SettingsError, load_settings, parse_s3_uri  # noqa: E402

try:
    import boto3
    from botocore.response import StreamingBody
    from botocore.stub import Stubber
except ImportError:
    boto3 = None

DATA = b"CUSTID,EMAIL,MOBILE,FIRSTNAME\nT1,a@example.com,,A\nT2,,0000000002,B\n"
URI = "s3://test-bucket/segments/test.csv"


class SettingsTests(unittest.TestCase):
    def test_uri_parsing(self):
        location = parse_s3_uri(URI)
        self.assertEqual((location.bucket, location.key), ("test-bucket", "segments/test.csv"))
        for bad in ("", "https://x/y", "s3://bucket", "s3://bucket/", "s3:///key", "s3://bu cket/k"):
            with self.assertRaises(SettingsError):
                parse_s3_uri(bad)

    def test_only_segment_keys_are_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("NETCORE_PASSWORD=never-read\r\nAWS_DEFAULT_REGION=ap-south-1\r\n"
                           f"NETCORE_SEGMENT_S3_URI={URI}\r\n")
            try:
                settings = load_settings(env)
            except ImportError:
                self.skipTest("python-dotenv is not installed")
            self.assertEqual(settings, {"region": "ap-south-1", "uri": URI})
            env.write_text("AWS_DEFAULT_REGION=ap-south-1\nNETCORE_SEGMENT_S3_URI=\n")
            with self.assertRaisesRegex(SettingsError, "NETCORE_SEGMENT_S3_URI is not set"):
                load_settings(env)
        with self.assertRaisesRegex(SettingsError, "not found"):
            load_settings(Path("/nonexistent/.env"))


@unittest.skipIf(boto3 is None, "boto3 is not installed (container test)")
class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.client = boto3.client("s3", region_name="ap-south-1", aws_access_key_id="testing",
                                   aws_secret_access_key="testing")
        self.stub = Stubber(self.client)
        self.addCleanup(self.stub.deactivate)
        self.params = {"Bucket": "test-bucket", "Key": "segments/test.csv"}

    def head(self, size=len(DATA)):
        self.stub.add_response("head_object", {"ContentLength": size, "ETag": '"abc"', "VersionId": "v1"},
                               self.params)

    def get(self, data=DATA):
        self.stub.add_response("get_object", {"Body": StreamingBody(io.BytesIO(data), len(data)),
                                              "ContentLength": len(data)}, {**self.params, "IfMatch": '"abc"'})

    def test_download_is_private_and_deleted(self):
        from segment.s3_input import downloaded
        self.head(); self.get(); self.stub.activate()
        with downloaded(parse_s3_uri(URI), self.client) as obj:
            self.assertEqual(obj.path.read_bytes(), DATA)
            self.assertEqual(obj.path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(obj.path.parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual((obj.etag, obj.version_id, obj.size), ("abc", "v1", len(DATA)))
            directory = obj.path.parent
        self.assertFalse(directory.exists())
        self.stub.assert_no_pending_responses()

    def test_errors_are_classified_and_the_copy_removed(self):
        from segment.s3_input import downloaded
        self.stub.add_client_error("head_object", service_error_code="403", http_status_code=403,
                                   expected_params=self.params)
        self.head(size=len(DATA)); self.get(data=DATA[:-5])
        self.head(size=10**9)
        self.stub.activate()
        before = set(Path(tempfile.gettempdir()).glob("netcore-segment-*"))
        for expected in ("access denied", "incomplete download", "the limit is"):
            with self.assertRaisesRegex(S3InputError, expected):
                with downloaded(parse_s3_uri(URI), self.client):
                    pass
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("netcore-segment-*")), before)

    def test_check_command_summary_has_no_values(self):
        from segment.check_input import run
        self.head(); self.get(); self.stub.activate()
        code, result = run(["--s3-uri", URI, "--region", "ap-south-1"], client=self.client)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["status"], "valid")
        self.assertTrue(result["temporary_copy_deleted"])
        self.assertEqual(result["csv"]["rows"], 2)
        self.assertNotIn("example.com", repr(result))
        self.assertNotIn("0000000002", repr(result))


if __name__ == "__main__":
    unittest.main()
