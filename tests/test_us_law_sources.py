"""Offline tests for agreement between the eCFR XML and structure feeds."""

import json
import unittest
from unittest.mock import patch

from tools.clause_sources import us_law

AMENDMENT_LINK = (
    '<XREF ID="20261001" REFID="2" AMDINSN="1">'
    "Link to an amendment published at 91 FR 1000, Oct. 1, 2026.</XREF>"
)


class TestEcfrSections(unittest.TestCase):
    def parse(self, heading, body, description, *, reserved=False, duplicate=False):
        xml = f"""<DIV5>
            <DIV8 N="999.1" TYPE="SECTION"><HEAD>§ 999.1 [Reserved]</HEAD></DIV8>
            <DIV8 N="999.2" TYPE="SECTION"><HEAD>§ 999.2 {heading}</HEAD>{body}</DIV8>
        </DIV5>"""
        structure = {
            "type": "part", "identifier": "999", "children": [
                {"type": "section", "identifier": "999.1", "reserved": True},
                {"type": "section", "identifier": "999.2", "reserved": reserved,
                 "label_description": description},
            ],
        }
        if duplicate:
            structure["children"].insert(1, {
                "type": "section", "identifier": "999.2", "reserved": False,
                "label_description": "Current section.",
            })
        sources = {
            f"{us_law.ECFR}/titles.json": json.dumps({"titles": [
                {"number": 45, "latest_issue_date": "2026-10-01"},
            ]}).encode(),
            f"{us_law.ECFR}/structure/2026-10-01/title-45.json": json.dumps(structure).encode(),
            f"{us_law.ECFR}/full/2026-10-01/title-45.xml?part=999": xml.encode(),
        }
        with patch.object(us_law, "ecfr_get", side_effect=lambda url, cache: sources[url]):
            return us_law.parse_ecfr_part(45, "999", None)

    def test_confirmed_placeholder_is_excluded_separately_from_reserved_section(self):
        parsed = self.parse("xxx", AMENDMENT_LINK, "xxx")
        self.assertEqual(parsed["ids"], [])
        self.assertEqual(parsed["pending"], ["999.2"])
        self.assertEqual(parsed["reserved"], ["999.1 § 999.1 [Reserved]"])

    def test_section_with_amendment_link_and_current_text_is_included(self):
        parsed = self.parse("Current section.", AMENDMENT_LINK + "<P>(a) Text.</P>",
                            "Current section.")
        self.assertEqual(parsed["ids"], ["cfr:999.2", "cfr:999.2(a)"])
        self.assertEqual(parsed["pending"], [])

    def test_placeholder_requires_the_amendment_link_and_an_empty_body(self):
        for body in (
            "",
            "<XREF>See another section.</XREF>",
            AMENDMENT_LINK + "<P>(a) Text.</P>",
            AMENDMENT_LINK + "Text outside an element.",
        ):
            with self.subTest(body=body):
                parsed = self.parse("xxx", body, "Current section.")
                self.assertIn("cfr:999.2", parsed["ids"])
                self.assertEqual(parsed["pending"], [])

    def test_xml_only_placeholder_fails_the_source_check(self):
        with self.assertRaisesRegex(AssertionError, r"XML only \['999\.2'\]"):
            self.parse("xxx", AMENDMENT_LINK, "Current section.")

    def test_structure_only_placeholder_fails_the_source_check(self):
        with self.assertRaisesRegex(AssertionError, r"structure only \['999\.2'\]"):
            self.parse("Current section.", AMENDMENT_LINK + "<P>(a) Text.</P>", "xxx")

    def test_reserved_flag_does_not_confirm_a_pending_placeholder(self):
        with self.assertRaisesRegex(AssertionError, r"XML only \['999\.2'\]"):
            self.parse("xxx", AMENDMENT_LINK, "xxx", reserved=True)

    def test_pending_structure_marker_requires_explicit_false_reserved_flag(self):
        for reserved in (None, 0, "false"):
            with self.subTest(reserved=reserved), self.assertRaisesRegex(
                AssertionError, r"XML only \['999\.2'\]"
            ):
                self.parse("xxx", AMENDMENT_LINK, "xxx", reserved=reserved)

    def test_malformed_amendment_link_does_not_confirm_a_structure_placeholder(self):
        for body in (
            AMENDMENT_LINK.replace("20261001", "link"),
            AMENDMENT_LINK.replace("20261001", "20261099"),
            AMENDMENT_LINK.replace('REFID="2"', 'REFID="0"'),
            AMENDMENT_LINK.replace('AMDINSN="1"', 'AMDINSN="other"'),
            AMENDMENT_LINK.replace("91 FR 1000, Oct. 1, 2026.", "another source."),
            AMENDMENT_LINK.replace("Oct. 1", "Oct. 2"),
        ):
            with self.subTest(body=body), self.assertRaisesRegex(
                AssertionError, r"structure only \['999\.2'\]"
            ):
                self.parse("xxx", body, "xxx")

    def test_duplicate_structure_section_cannot_hide_a_status_mismatch(self):
        with self.assertRaisesRegex(AssertionError, r"duplicate structure section: 999\.2"):
            self.parse("xxx", AMENDMENT_LINK, "xxx", duplicate=True)
