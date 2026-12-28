import io
import json
import unittest
import zipfile

from decode_factory_receipt import MAX_RECEIPT, decode


def archive(entries):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as result:
        for name, body in entries:
            result.writestr(name, body)
    return data.getvalue()


class ReceiptTest(unittest.TestCase):
    def test_reads_expected_single_json_object(self):
        body = json.dumps({"issue": 7, "run": 12})
        self.assertEqual(decode(archive([("admission.json", body)]), "admission.json"),
                         {"issue": 7, "run": 12})
        self.assertEqual(
            decode(archive([("deployment-outcome.json", body)]), "deployment-outcome.json"),
            {"issue": 7, "run": 12},
        )

    def test_rejects_bad_names_contents_and_unbounded_input(self):
        for entries in (
            [("../admission.json", "{}")],
            [("admission.json", "{}"), ("other.json", "{}")],
            [("admission.json", "[]")],
            [("admission.json", '{"run":1,"run":2}')],
            [("admission.json", '{"run":NaN}')],
            [("admission.json", "x" * (MAX_RECEIPT + 1))],
        ):
            with self.subTest(entries=entries[0][0]), self.assertRaises(
                (TypeError, ValueError, zipfile.BadZipFile)
            ):
                decode(archive(entries), "admission.json")
