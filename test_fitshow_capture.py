import io
import json
import unittest

from fitshow_capture import likely_treadmill, short_uuid, write_json_line


class FitShowCaptureHelpers(unittest.TestCase):
    def test_short_uuid(self):
        self.assertEqual(
            short_uuid("0000fff0-0000-1000-8000-00805f9b34fb"),
            "fff0",
        )
        self.assertEqual(short_uuid("12345678-1234-5678-1234-567812345678"), "12345678-1234-5678-1234-567812345678")

    def test_likely_treadmill_name_and_service_matches(self):
        self.assertTrue(likely_treadmill("S7Y", []))
        self.assertTrue(
            likely_treadmill("", ["0000fff0-0000-1000-8000-00805f9b34fb"])
        )
        self.assertFalse(
            likely_treadmill(
                "Speaker", ["0000180d-0000-1000-8000-00805f9b34fb"]
            )
        )

    def test_write_json_line_allows_a_handle_field(self):
        output = io.StringIO()
        write_json_line(output, "notification", handle=42, hex="01 02")
        self.assertEqual(
            json.loads(output.getvalue()),
            {"kind": "notification", "handle": 42, "hex": "01 02"},
        )


if __name__ == "__main__":
    unittest.main()
