import tempfile
import unittest
import zipfile
from pathlib import Path

from PySide6.QtCore import QUrl

from eui.utils.ETableIO import TableIO


class TableIOTests(unittest.TestCase):
    def test_local_file_urls_cannot_discard_a_query_or_fragment(self):
        table = TableIO()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rows #1.csv"
            url = QUrl.fromLocalFile(str(path))
            self.assertTrue(table.writeText(url, "original")["ok"])
            for suffix in ("?version=2", "#copy"):
                with self.subTest(suffix=suffix):
                    invalid = QUrl(url.toString() + suffix)
                    self.assertFalse(table.readText(invalid)["ok"])
                    self.assertFalse(table.writeText(invalid, "new")["ok"])
                    self.assertFalse(table.writeWorkbook(invalid, [["new"]])["ok"])
                    self.assertFalse(table.printHtml("<p>new</p>", invalid)["ok"])
                    self.assertEqual(path.read_bytes(), b"original")

    def test_workbook_preserves_text_and_rejects_invalid_xml_before_saving(self):
        table = TableIO()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workbook.xlsx"
            url = QUrl.fromLocalFile(str(path))
            for char in ("\x00", "\x01", "\x0b", "\x0c", "\x1f", "\ud800", "\ufffe", "\uffff"):
                with self.subTest(char=repr(char)):
                    self.assertFalse(table.writeWorkbook(url, [["ok", "bad" + char]])["ok"])
                    self.assertFalse(path.exists())
                    path.write_bytes(b"original")
                    self.assertFalse(table.writeWorkbook(url, [[char]])["ok"])
                    self.assertEqual(path.read_bytes(), b"original")
                    path.unlink()
            matrix = [[" 前\r\n中\r后\n\t😀 ", "<&> &#13;", "\ud7ff\ue000\ufffd"]]
            self.assertTrue(table.writeWorkbook(url, matrix)["ok"])
            self.assertEqual(table.readWorkbook(url)["matrix"], matrix)

    def test_csv_preserves_record_and_quoted_field_line_endings(self):
        table = TableIO()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "table.csv"
            url = QUrl.fromLocalFile(str(path))
            text = 'name,notes\r\nA,"one\rtwo\r\nthree\nfour"\r\n'
            self.assertTrue(table.writeText(url, text)["ok"])
            self.assertEqual(path.read_bytes(), text.encode())
            self.assertEqual(table.readText(url)["text"], text)
            path.write_bytes(b"\xef\xbb\xbf" + text.encode() + b"\xff")
            self.assertEqual(table.readText(url)["text"], text + "\ufffd")

    def test_workbook_uses_first_local_worksheet_in_tab_order(self):
        ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
        chart = f'<Relationship Id="chart" Type="{rel}/chartsheet" Target="chartsheets/plot.xml"/>'
        worksheet = f'<Relationship Id="data" Type="{rel}/worksheet" Target="/xl/worksheets/data.xml"/>'
        later = f'<Relationship Id="later" Type="{rel}/worksheet" Target="worksheets/later.xml"/>'
        empty = f'<worksheet xmlns="{ns}"><sheetData/></worksheet>'
        filled = empty.replace(
            "<sheetData/>", '<sheetData><row r="1"><c r="A1"><v>42</v></c></row></sheetData>'
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workbook.xlsx"
            table = TableIO()

            def read(tabs, relationships, data=filled):
                sheets = "".join(
                    f'<sheet name="{name}" sheetId="{i}" r:id="{name}"/>' for i, name in enumerate(tabs, 1)
                )
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr(
                        "xl/workbook.xml",
                        f'<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets>{sheets}</sheets></workbook>',
                    )
                    archive.writestr(
                        "xl/_rels/workbook.xml.rels",
                        f'<Relationships xmlns="{pkg}">{relationships}</Relationships>',
                    )
                    archive.writestr("xl/chartsheets/plot.xml", f'<chartsheet xmlns="{ns}"/>')
                    archive.writestr("xl/worksheets/later.xml", empty)
                    archive.writestr("xl/worksheets/data.xml", data)
                return table.readWorkbook(QUrl.fromLocalFile(str(path)))

            result = read(["chart", "data", "later"], later + worksheet + chart)
            self.assertTrue(result["ok"], result.get("message"))
            self.assertEqual(result["matrix"], [[42]])
            dates = ["1995-03-10", "2026-01-02T03:04:05", "14:30:00"]
            cells = "".join(f'<c t="d"><v>{value}</v></c>' for value in dates)
            sparse = filled.replace('r="A1"', 'r="B1"').replace("</row>", cells + "</row>")
            result = read(["data"], worksheet, sparse)
            self.assertTrue(result["ok"], result.get("message"))
            self.assertEqual(result["matrix"], [["", 42, *dates]])
            self.assertEqual(read(["data"], worksheet, filled.replace(' r="A1"', ""))["matrix"], [[42]])
            for text, expected in (("1", True), ("0", False), ("true", True), ("false", False), ("", "")):
                boolean = filled.replace('<c r="A1">', '<c t="b">').replace("42", text)
                self.assertEqual(read(["data"], worksheet, boolean)["matrix"], [[expected]])
            invalid = filled.replace('<c r="A1">', '<c t="b">').replace("42", "abc")
            self.assertFalse(read(["data"], worksheet, invalid)["ok"])
            for reference in ("", "invalid", "XFE1", "B0", "B2", "A1x", "A01"):
                with self.subTest(reference=reference):
                    self.assertFalse(read(["data"], worksheet, filled.replace("A1", reference))["ok"])
            for number in ("0", "+1", "1_2", "1048577"):
                with self.subTest(row=number):
                    self.assertFalse(
                        read(["data"], worksheet, filled.replace('r="1"', f'r="{number}"'))["ok"]
                    )
            for duplicate in ('<c r="A1"><v>99</v></c>', '<c r="C1"/><c r="B1"/>'):
                with self.subTest(duplicate=duplicate):
                    self.assertFalse(
                        read(["data"], worksheet, filled.replace("</row>", duplicate + "</row>"))["ok"]
                    )
            self.assertFalse(
                read(["data"], worksheet, filled.replace("</sheetData>", '<row r="1"/></sheetData>'))["ok"]
            )
            result = read(["chart", "data"], chart + worksheet, empty)
            self.assertTrue(result["ok"], result.get("message"))
            self.assertEqual(result["matrix"], [])
            self.assertFalse(read(["chart"], chart)["ok"])
            for broken in [
                "",
                worksheet + worksheet,
                worksheet.replace("Target=", 'TargetMode="External" Target='),
                worksheet.replace("data.xml", "missing.xml"),
                worksheet.replace("Type=", "MissingType="),
            ]:
                with self.subTest(relationship=broken):
                    self.assertFalse(read(["chart", "data", "later"], chart + broken + later)["ok"])
            self.assertFalse(read(["data"], worksheet, f'<chartsheet xmlns="{ns}"/>')["ok"])
            self.assertFalse(read(["data"], worksheet, f'<worksheet xmlns="{ns}"/>')["ok"])


if __name__ == "__main__":
    unittest.main()
