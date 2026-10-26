"""Real PDF/image fixtures for dependency-sensitive adapter contracts."""
import base64
from contextlib import contextmanager
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from artifacts import artifacts_mcp as artifacts
from mobile import artemis_mcp as mobile


@unittest.skipUnless(importlib.util.find_spec("pypdf"), "optional pypdf is unavailable")
class PdfDependencyCompatibilityTests(unittest.TestCase):
    def test_encrypted_pdf_is_rejected_even_with_an_empty_password(self):
        from pypdf import PdfWriter

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "encrypted.pdf"
            for password in ("", "synthetic fixture password"):
                with self.subTest(empty_password=not password), PdfWriter() as writer:
                    writer.add_blank_page(width=72, height=72)
                    writer.encrypt(password, algorithm="RC4-128")
                    writer.write(path)
                    with self.assertRaises(artifacts.ArtifactError) as error:
                        artifacts.pdf_reader(path)
                    self.assertEqual(error.exception.code, "ENCRYPTED_INPUT")

    def test_real_pdf_page_count_respects_the_inspection_limit(self):
        from pypdf import PdfWriter

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "pages.pdf"
            with PdfWriter() as writer:
                for _ in range(300):
                    writer.add_blank_page(width=72, height=72)
                writer.write(path)
                reader = artifacts.pdf_reader(path)
                try:
                    self.assertEqual(len(reader.pages), 300)
                finally:
                    reader.close()
                writer.add_blank_page(width=72, height=72)
                writer.write(path)
                with self.assertRaises(artifacts.ArtifactError) as error:
                    artifacts.pdf_reader(path)
                self.assertEqual(error.exception.code, "TOO_MANY_PAGES")


@unittest.skipUnless(importlib.util.find_spec("PIL"), "optional Pillow is unavailable")
class ImageDependencyCompatibilityTests(unittest.TestCase):
    @staticmethod
    def rgba_png():
        from PIL import Image

        buffer = io.BytesIO()
        with Image.new("RGBA", (7, 3), (12, 34, 56, 78)) as image:
            image.save(buffer, format="PNG")
        return buffer.getvalue()

    def screenshot(self, data):
        # The decoder receives a real PNG through an in-memory transport. This
        # does not discover, connect to, or issue commands to any device.
        @contextmanager
        def connection(service):
            self.assertEqual(service, "exec:screencap -p")
            with io.BytesIO(data) as stream:
                class Frame:
                    recv = staticmethod(stream.read)
                yield Frame()

        target = mobile.Target({})
        with patch.object(target, "connection", connection):
            return target.screenshot()

    def test_png_payload_and_alpha_are_preserved(self):
        from PIL import Image

        original = self.rgba_png()
        image, width, height = self.screenshot(original)
        returned = base64.b64decode(image["data"], validate=True)
        self.assertEqual(returned, original)
        self.assertEqual((width, height), (7, 3))
        with Image.open(io.BytesIO(returned)) as decoded:
            self.assertEqual(decoded.getpixel((6, 2)), (12, 34, 56, 78))

    def test_png_with_corrupt_data_checksum_is_rejected(self):
        data = bytearray(self.rgba_png())
        offset = 8
        while offset < len(data):
            length = int.from_bytes(data[offset:offset + 4], "big")
            if data[offset + 4:offset + 8] == b"IDAT":
                data[offset + 8 + length] ^= 1
                break
            offset += 12 + length
        else:
            self.fail("Fixture has no PNG image-data chunk")
        with self.assertRaises((SyntaxError, OSError, ValueError)):
            self.screenshot(bytes(data))


if __name__ == "__main__":
    unittest.main()
