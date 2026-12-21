import os
import sys

# Ensure project root is importable when running directly
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from lib.cert import render_certificate_image, generate_certificate_pdf


def main():
    img = render_certificate_image("Ma Hnin Wai", "50000", "2026-08-12 01:19:00 PM MMT")
    preview = img.resize((1250, 884))
    out_jpg = os.path.join("lib", "fonts", "test_cert.jpg")
    preview.save(out_jpg, "JPEG", quality=88)
    print(f"Saved: {out_jpg}")

    pdf = generate_certificate_pdf("Ma Hnin Wai", "50000", "2026-08-12 01:19:00 PM MMT")
    assert pdf.startswith(b"%PDF"), "PDF output invalid"
    print(f"PDF generated: {len(pdf):,} bytes")


if __name__ == "__main__":
    main()
