"""Image attachment conversion: orientation, paper appearance and no silent loss."""
import hashlib
import io
from unittest import TestCase
from unittest.mock import patch

from django.core.exceptions import ValidationError
from PIL import Image, ImageDraw
from pypdf import PdfReader

from .invitation_packets import attachment_pdf, packet


def image_bytes(image, kind, **options):
    output = io.BytesIO()
    image.save(output, format=kind, **options)
    return output.getvalue()


def quadrant_image():
    image = Image.new("RGB", (240, 144))
    draw = ImageDraw.Draw(image)
    for box, color in [
        ((0, 0, 119, 71), (235, 40, 30)),
        ((120, 0, 239, 71), (30, 210, 35)),
        ((0, 72, 119, 143), (25, 40, 235)),
        ((120, 72, 239, 143), (245, 210, 20)),
    ]:
        draw.rectangle(box, fill=color)
    return image


class ImageAttachmentTests(TestCase):
    def assert_image(self, binary, media, expected):
        reader = PdfReader(io.BytesIO(attachment_pdf(binary, "Testanlage", media)))
        self.assertEqual(len(reader.pages), 1)
        page = reader.pages[0]
        self.assertEqual((float(page.mediabox.width), float(page.mediabox.height)),
                         expected.size)
        embedded = page.images[0].image.convert("RGB")
        self.assertEqual(embedded.size, expected.size)
        for x, y in ((.25, .25), (.75, .25), (.25, .75), (.75, .75)):
            point = (int(expected.width*x), int(expected.height*y))
            self.assertLess(max(abs(a-b) for a, b in zip(
                embedded.getpixel(point), expected.getpixel(point))), 18)

    def test_all_exif_orientations(self):
        operations = (None, Image.Transpose.FLIP_LEFT_RIGHT, Image.Transpose.ROTATE_180,
                      Image.Transpose.FLIP_TOP_BOTTOM, Image.Transpose.TRANSPOSE,
                      Image.Transpose.ROTATE_270, Image.Transpose.TRANSVERSE,
                      Image.Transpose.ROTATE_90)
        source = quadrant_image()
        for orientation, operation in enumerate(operations, 1):
            with self.subTest(orientation=orientation):
                exif = source.getexif()
                exif[274] = orientation
                data = image_bytes(source, "JPEG", exif=exif, quality=95, subsampling=0)
                expected = source if operation is None else source.transpose(operation)
                self.assert_image(data, "image/jpeg", expected)

    def test_opaque_png(self):
        source = quadrant_image()
        self.assert_image(image_bytes(source, "PNG"), "image/png", source)

    def test_rgba_and_palette_transparency_on_white(self):
        rgba = Image.new("RGBA", (240, 144), (0, 0, 0, 0))
        ImageDraw.Draw(rgba).rectangle((120, 0, 239, 143), fill=(240, 20, 20, 128))
        palette = Image.new("P", rgba.size, 0)
        palette.putpalette([0, 0, 0, 245, 30, 30] + [0]*762)
        ImageDraw.Draw(palette).rectangle((120, 0, 239, 143), fill=1)
        for source, options in ((rgba, {}), (palette, {"transparency": 0})):
            with self.subTest(mode=source.mode):
                binary = image_bytes(source, "PNG", **options)
                paper = Image.new("RGB", source.size, "white")
                layer = Image.open(io.BytesIO(binary)).convert("RGBA")
                paper.paste(layer, mask=layer.getchannel("A"))
                self.assert_image(binary, "image/png", paper)

    def test_multiframe_image_rejects_complete_packet_before_rendering(self):
        source = quadrant_image()
        binary = image_bytes(source, "PNG", save_all=True,
                             append_images=[Image.new("RGB", source.size, "cyan")],
                             duration=500, loop=0)
        with Image.open(io.BytesIO(binary)) as image:
            self.assertEqual(image.n_frames, 2)
        with self.assertRaisesRegex(ValidationError, "Mehrbildanlage"):
            attachment_pdf(binary, "Testanlage", "image/png")
        metadata = {"id": 1, "checked": True, "name": "Testanlage",
                    "media_type": "image/png", "digest": hashlib.sha256(binary).hexdigest()}
        data = {"items": [{"template": {"attachments": [metadata]}}]}
        with patch(__package__ + ".invitation_packets.export") as export:
            with self.assertRaisesRegex(ValidationError, "Mehrbildanlage"):
                packet(data, asset_loader=lambda _: binary)
            export.assert_not_called()

    def test_pixel_limit_is_checked_before_conversion(self):
        with patch(__package__ + ".invitation_packets.Image.open") as opener:
            source = opener.return_value.__enter__.return_value
            source.width, source.height = 5000, 3001
            with self.assertRaisesRegex(ValidationError, "Pixelzahl"):
                attachment_pdf(b"", "Testanlage", "image/png")
            source.convert.assert_not_called()
