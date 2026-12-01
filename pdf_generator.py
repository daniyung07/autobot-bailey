import os
import re
from fpdf import FPDF
from datetime import datetime

class PDFGenerator:
    def __init__(self, output_dir="downloads"):
        self.output_dir = output_dir
        if not os.path.exists(self.output_dir):
            os.makedirs(self.output_dir)

    def _clean_text(self, text):
        # FPDF default font only supports latin-1. Strip emojis/unsupported chars.
        text = re.sub(r'[^\x00-\x7F]+', ' ', text)
        return text

    def create_pdf(self, title, content):
        clean_title = self._clean_text(title)
        clean_content = self._clean_text(content)
        
        pdf = FPDF()
        pdf.add_page()
        
        # Add Title
        pdf.set_font("Arial", 'B', 16)
        pdf.multi_cell(0, 10, clean_title, align='C')
        pdf.ln(10)
        
        # Add Content
        pdf.set_font("Arial", size=12)
        pdf.multi_cell(0, 8, clean_content)
        
        # Save file
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"Assignment_Response_{timestamp}.pdf"
        filepath = os.path.abspath(os.path.join(self.output_dir, filename))
        
        pdf.output(filepath)
        return filepath
