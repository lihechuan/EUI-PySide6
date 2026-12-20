import os
import unittest
import zlib

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication

from eui.component.EQrCodeRenderer import QrCodeRenderer


class QrCodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_module_layout(self):
        # Checksums of row-major moduleAt() output from the C++ EUI renderer.
        qr = QrCodeRenderer()
        for text, correction, side, checksum in (
            ("https://example.com", 1, 25, 0x06567920),
            ("EUI", 1, 21, 0x3D9A42C4),
            ("12345678901234567890", 0, 25, 0x8257F690),
            ("a\0b", 1, 21, 0xEF13B2B9),
            ("桌面组件库", 3, 29, 0x272C0DB3),
            ("Qt Gallery", 2, 21, 0x4C4CD99E),
            ("z" * 208, 2, 69, 0x7D58BFED),
        ):
            with self.subTest(text=text):
                qr.errorCorrection = correction
                qr.text = text
                self.assertTrue(qr.valid)
                self.assertEqual(qr.modules, side)
                bits = bytes(49 if qr.moduleAt(x, y) else 48 for y in range(side) for x in range(side))
                self.assertEqual(zlib.crc32(bits), checksum)
                self.assertFalse(qr.moduleAt(-1, 0))
                self.assertFalse(qr.moduleAt(side, 0))

    def test_bounds_and_overflow(self):
        qr = QrCodeRenderer()
        qr.quietZone = -1
        qr.errorCorrection = -1
        self.assertEqual(qr.quietZone, 4)
        self.assertEqual(qr.errorCorrection, 0)
        qr.text = "B" * 2953
        self.assertEqual(qr.modules, 177)
        qr.text += "B"
        self.assertFalse(qr.valid)
        qr.quietZone = 80
        qr.errorCorrection = 5
        self.assertEqual(qr.quietZone, 32)
        self.assertEqual(qr.errorCorrection, 3)
        qr.text = "x" * 1274
        self.assertFalse(qr.valid)
        qr.text = "EUI"
        self.assertTrue(qr.valid)
        qr.text = ""
        self.assertFalse(qr.valid)
        self.assertEqual(qr.modules, 0)


if __name__ == "__main__":
    unittest.main()
