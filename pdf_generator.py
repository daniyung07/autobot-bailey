import os
import re
from datetime import datetime
from fpdf import FPDF


class PDFGenerator:
    def __init__(self, output_dir=None):
        if output_dir is None:
            try:
                from config import Config
                output_dir = getattr(Config, "DOCUMENTS_DIR", "downloads")
            except Exception:
                output_dir = "downloads"
        self.output_dir = output_dir
        os.makedirs(self.output_dir, exist_ok=True)

    def _clean_text(self, text):
        """Normalizes common Unicode punctuation/symbols to clean Latin-1 for Helvetica."""
        if not text:
            return ""
        replacements = {
            "\u2018": "'",
            "\u2019": "'",
            "\u201c": '"',
            "\u201d": '"',
            "\u2013": "-",
            "\u2014": " - ",
            "\u2026": "...",
            "\u2022": "- ",
            "\u00a0": " ",
            "\u20a6": "NGN ",
            "\u20ac": "EUR ",
            "\u00a3": "GBP ",
        }
        out = str(text)
        for src, dst in replacements.items():
            out = out.replace(src, dst)
        # Keep printable ASCII + newline/tab so Helvetica never throws FPDFUnicodeEncodingException
        out = re.sub(r"[^\x09\x0A\x20-\x7E]+", " ", out)
        return out.strip()

    def _safe_filename(self, title):
        slug = re.sub(r"[^A-Za-z0-9]+", "_", self._clean_text(title or "Document")).strip("_")
        slug = slug[:42] or "Document"
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"{slug}_{timestamp}.pdf"

    def create_pdf(self, title, content):
        clean_title = self._clean_text(title) or "Document"
        normalized_raw = str(content or "").replace("\\n", "\n")
        clean_content = self._clean_text(normalized_raw) or "(Empty document)"

        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=16)
        pdf.set_margins(16, 16, 16)
        pdf.add_page()

        # Title Banner
        pdf.set_font("Helvetica", "B", 16)
        pdf.multi_cell(0, 9, clean_title, align="L")
        pdf.set_font("Helvetica", "I", 9)
        pdf.set_text_color(100, 110, 120)
        pdf.cell(0, 6, f"Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}", ln=1)
        pdf.set_text_color(20, 20, 20)
        pdf.ln(4)

        # Render paragraphs, headings, and bullet lists cleanly
        for raw_line in clean_content.splitlines():
            line = raw_line.strip()
            if not line:
                pdf.ln(3)
                continue
            if line.startswith("### "):
                pdf.ln(1.5)
                pdf.set_font("Helvetica", "B", 11.5)
                pdf.multi_cell(0, 6.8, line[4:].strip())
                pdf.set_font("Helvetica", "", 10.5)
            elif line.startswith("## ") or line.startswith("# "):
                pdf.ln(2)
                pdf.set_font("Helvetica", "B", 13)
                pdf.multi_cell(0, 7.5, line.lstrip("# ").strip())
                pdf.set_font("Helvetica", "", 10.5)
            elif line.startswith(("- ", "* ")):
                clean_line = re.sub(r"\*\*(.*?)\*\*", r"\1", line[2:].strip())
                clean_line = re.sub(r"__(.*?)__", r"\1", clean_line)
                pdf.set_font("Helvetica", "", 10.5)
                pdf.multi_cell(0, 6.2, f"  - {clean_line}")
            else:
                clean_line = re.sub(r"\*\*(.*?)\*\*", r"\1", line)
                clean_line = re.sub(r"__(.*?)__", r"\1", clean_line)
                pdf.set_font("Helvetica", "", 10.5)
                pdf.multi_cell(0, 6.2, clean_line)

        filepath = os.path.abspath(os.path.join(self.output_dir, self._safe_filename(clean_title)))
        pdf.output(filepath)
        return filepath

