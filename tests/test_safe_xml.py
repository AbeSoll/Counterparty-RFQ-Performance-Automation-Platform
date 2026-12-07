from __future__ import annotations

import unittest

from rfq_platform.infrastructure.safe_xml import UnsafeXmlError, fromstring


class SafeXmlTests(unittest.TestCase):
    def test_plain_spreadsheet_xml_parses(self):
        root = fromstring('<?xml version="1.0"?><sst count="1"><si><t>CITI</t></si></sst>')
        self.assertEqual(root.find("si/t").text, "CITI")

    def test_bytes_input_parses(self):
        self.assertEqual(fromstring(b"<a><b/></a>").tag, "a")

    def test_doctype_and_entities_are_rejected(self):
        evil = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "boom">]><x>&a;</x>'
        with self.assertRaises(UnsafeXmlError):
            fromstring(evil)
        with self.assertRaises(UnsafeXmlError):
            fromstring(evil.encode())


if __name__ == "__main__":
    unittest.main()
