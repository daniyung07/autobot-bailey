import os
import re
from datetime import datetime
from fpdf import FPDF


class _StyledPDF(FPDF):
    """Clean A4 document layout with subtle navy accent header and running Page X of Y footer."""

    def __init__(self, doc_title=""):
        super().__init__(orientation="P", unit="mm", format="A4")
        self._doc_title = doc_title
        self.alias_nb_pages()

    def footer(self):
        self.set_y(-13)
        self.set_draw_color(203, 213, 225)
        self.set_line_width(0.25)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(2)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(100, 116, 139)
        epw = self.w - self.l_margin - self.r_margin
        self.cell(epw * 0.6, 5, "Project Udo", align="L")
        self.cell(epw * 0.4, 5, f"Page {self.page_no()} of {{nb}}", align="R")


class PDFGenerator:
    # Slate/Navy palette
    ACCENT = (30, 58, 95)        # #1E3A5F
    ACCENT_SOFT = (239, 244, 250)
    RULE = (203, 213, 225)       # #CBD5E1
    ZEBRA = (248, 250, 252)      # #F8FAFC
    CODE_BG = (241, 245, 249)    # #F1F5F9
    TEXT = (30, 41, 59)          # #1E293B
    MUTED = (100, 116, 139)      # #64748B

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
        """Normalizes common Unicode punctuation/symbols to clean printable ASCII for core Helvetica."""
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
            "\u00b7": " | ",
            "\u00a0": " ",
            "\u20a6": "NGN ",
            "\u20ac": "EUR ",
            "\u00a3": "GBP ",
        }
        out = str(text)
        for src, dst in replacements.items():
            out = out.replace(src, dst)
        out = re.sub(r"[^\x09\x0A\x20-\x7E]+", " ", out)
        return out.strip()

    def _safe_filename(self, title):
        slug = re.sub(r"[^A-Za-z0-9]+", "_", self._clean_text(title or "Document")).strip("_")
        slug = slug[:42] or "Document"
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"{slug}_{timestamp}.pdf"

    def _safe_wrap_token(self, tok, max_len=52):
        if len(tok) <= max_len:
            return [tok]
        return [tok[i:i + max_len] for i in range(0, len(tok), max_len)]

    @staticmethod
    def _parse_inline_spans(text):
        """
        Splits text into [(segment, is_bold), ...] supporting BOTH Markdown **bold** and
        WhatsApp *bold* without breaking USSD codes like *347*109*1# or math like 2 * 3.
        """
        if not text:
            return []
        s = re.sub(r"__(.*?)__", r"**\1**", str(text))
        pattern = re.compile(
            r"\*\*([^\*\n]+?)\*\*|"
            r"(?<![A-Za-z0-9\*])\*([^\s\*](?:[^\*\n]*?[^\s\*])?)\*(?![A-Za-z0-9\*])"
        )
        spans = []
        pos = 0
        for m in pattern.finditer(s):
            if m.start() > pos:
                spans.append((s[pos:m.start()].replace("`", ""), False))
            bold_txt = m.group(1) if m.group(1) is not None else m.group(2)
            spans.append((bold_txt.replace("`", ""), True))
            pos = m.end()
        if pos < len(s):
            spans.append((s[pos:].replace("`", ""), False))
        return [(t, b) for t, b in spans if t]

    @staticmethod
    def _strip_inline_markers(text):
        """Returns plain text stripped of bold/code markers for width calculations and headings."""
        return "".join(seg for seg, _ in PDFGenerator._parse_inline_spans(text)).strip()

    @staticmethod
    def _is_md_table_row(line):
        s = line.strip()
        return s.startswith("|") and s.endswith("|") and s.count("|") >= 2

    @staticmethod
    def _is_md_table_sep(line):
        s = line.strip()
        return bool(re.match(r"^\|[\s:\-\|]+\|$", s))

    @staticmethod
    def _split_md_row(line):
        return [c.strip() for c in line.strip().strip("|").split("|")]

    @staticmethod
    def _is_standalone_bold_heading(line):
        s = line.strip()
        if len(s) < 3 or len(s) > 72:
            return False
        if re.match(r"^\*\*[^\*]+\*\*:?$", s):
            return True
        if re.match(r"^\*[^\s\*](?:[^\*]*?[^\s\*])?\*:?$", s):
            return True
        return False

    def _ensure_space(self, pdf, needed_mm):
        if pdf.get_y() + needed_mm > pdf.h - pdf.b_margin:
            pdf.add_page()

    def _render_rich_paragraph(self, pdf, text, x_left, width, line_h=5.6, font_size=10.0, text_color=None, first_prefix=None, prefix_bold=False):
        """
        Renders wrapped text with real bold/regular Helvetica spans and clean hanging indent.
        """
        if text_color is None:
            text_color = self.TEXT
        spans = self._parse_inline_spans(text)
        if not spans:
            return

        # Break spans into word/space tokens while preserving bold style
        tokens = []
        for seg, is_bold in spans:
            for part in re.split(r"(\s+)", seg):
                if not part:
                    continue
                if part.isspace():
                    tokens.append((" ", is_bold, True))
                else:
                    for chunk in self._safe_wrap_token(part, max_len=50):
                        tokens.append((chunk, is_bold, False))

        # Word-wrap tokens into visual lines of [(text, is_bold), ...]
        lines = []
        cur = []
        cur_w = 0.0
        for tok, is_bold, is_space in tokens:
            if is_space and not cur:
                continue
            pdf.set_font("Helvetica", "B" if is_bold else "", font_size)
            tw = pdf.get_string_width(tok)
            if cur and not is_space and (cur_w + tw > width):
                while cur and cur[-1][0] == " ":
                    cur.pop()
                lines.append(cur)
                cur = [(tok, is_bold)]
                cur_w = tw
            else:
                cur.append((tok, is_bold))
                cur_w += tw
        if cur:
            while cur and cur[-1][0] == " ":
                cur.pop()
            if cur:
                lines.append(cur)

        if not lines:
            return

        pdf.set_text_color(*text_color)
        for idx, line_runs in enumerate(lines):
            self._ensure_space(pdf, line_h + 1.0)
            y = pdf.get_y()
            if idx == 0 and first_prefix:
                if first_prefix == "__bullet__":
                    pdf.set_fill_color(*self.ACCENT)
                    dot_d = 1.35
                    pdf.ellipse(pdf.l_margin + 1.2, y + (line_h - dot_d) / 2.0, dot_d, dot_d, style="F")
                else:
                    pdf.set_xy(pdf.l_margin, y)
                    pdf.set_font("Helvetica", "B" if prefix_bold else "", font_size)
                    pdf.set_text_color(*self.ACCENT)
                    pdf.cell(max(4.0, x_left - pdf.l_margin), line_h, first_prefix, align="L")
                pdf.set_text_color(*text_color)
            pdf.set_xy(x_left, y)
            for seg, is_bold in line_runs:
                pdf.set_font("Helvetica", "B" if is_bold else "", font_size)
                pdf.cell(pdf.get_string_width(seg), line_h, seg, ln=0)
            pdf.ln(line_h)
        pdf.set_x(pdf.l_margin)

    def _render_section_heading(self, pdf, text, level=2):
        clean = self._strip_inline_markers(text).rstrip(":")
        if not clean:
            return
        space_before = 4.5 if level <= 2 else 3.0
        font_size = 12.5 if level <= 2 else 11.0
        self._ensure_space(pdf, 24.0)
        if pdf.get_y() > pdf.t_margin + 2:
            pdf.ln(space_before)
        pdf.set_font("Helvetica", "B", font_size)
        pdf.set_text_color(*self.ACCENT)
        pdf.set_x(pdf.l_margin)
        epw = pdf.w - pdf.l_margin - pdf.r_margin
        pdf.multi_cell(epw, 6.8 if level <= 2 else 6.0, clean, align="L")
        if level <= 2:
            pdf.set_draw_color(*self.RULE)
            pdf.set_line_width(0.35)
            pdf.line(pdf.l_margin, pdf.get_y() + 0.4, pdf.w - pdf.r_margin, pdf.get_y() + 0.4)
            pdf.ln(2.6)
        else:
            pdf.ln(1.2)
        pdf.set_text_color(*self.TEXT)
        pdf.set_x(pdf.l_margin)

    def _render_table(self, pdf, rows):
        if not rows:
            return
        epw = pdf.w - pdf.l_margin - pdf.r_margin
        ncols = max(len(r) for r in rows)
        if ncols <= 0:
            return
        norm_rows = [r + [""] * (ncols - len(r)) for r in rows]

        # Estimate proportional column widths cleanly from cell lengths
        max_lens = []
        for c in range(ncols):
            longest = max(len(self._strip_inline_markers(r[c])) for r in norm_rows)
            max_lens.append(max(6, min(42, longest)))
        total_l = sum(max_lens) or 1
        col_widths = [epw * (ml / total_l) for ml in max_lens]

        line_h = 5.0
        pad_x = 2.0
        pad_y = 1.6

        def _wrap_cell_lines(txt, w_mm, bold=False):
            plain = self._strip_inline_markers(txt)
            pdf.set_font("Helvetica", "B" if bold else "", 8.6)
            usable = max(6.0, w_mm - 2 * pad_x)
            out_lines = []
            cur = ""
            for word in plain.split():
                for chunk in self._safe_wrap_token(word, 28):
                    cand = f"{cur} {chunk}".strip()
                    if cur and pdf.get_string_width(cand) > usable:
                        out_lines.append(cur)
                        cur = chunk
                    else:
                        cur = cand
            if cur or not out_lines:
                out_lines.append(cur)
            return out_lines

        def _draw_row(row_vals, is_header=False, shaded=False):
            cell_lines = [
                _wrap_cell_lines(row_vals[i], col_widths[i], bold=is_header)
                for i in range(ncols)
            ]
            row_h = max(len(cl) for cl in cell_lines) * line_h + 2 * pad_y
            self._ensure_space(pdf, row_h + 2.0)
            y0 = pdf.get_y()
            x = pdf.l_margin
            if is_header:
                pdf.set_fill_color(*self.ACCENT)
                pdf.set_text_color(255, 255, 255)
            elif shaded:
                pdf.set_fill_color(*self.ZEBRA)
                pdf.set_text_color(*self.TEXT)
            else:
                pdf.set_fill_color(255, 255, 255)
                pdf.set_text_color(*self.TEXT)
            pdf.set_draw_color(*self.RULE)
            pdf.set_line_width(0.2)
            for i in range(ncols):
                cw = col_widths[i]
                pdf.rect(x, y0, cw, row_h, style="DF")
                pdf.set_font("Helvetica", "B" if is_header else "", 8.6)
                for li, ln_txt in enumerate(cell_lines[i]):
                    pdf.set_xy(x + pad_x, y0 + pad_y + li * line_h)
                    pdf.cell(cw - 2 * pad_x, line_h, ln_txt, align="L")
                x += cw
            pdf.set_xy(pdf.l_margin, y0 + row_h)

        pdf.ln(2)
        _draw_row(norm_rows[0], is_header=True)
        for ri, row_vals in enumerate(norm_rows[1:]):
            _draw_row(row_vals, is_header=False, shaded=(ri % 2 == 1))
        pdf.set_text_color(*self.TEXT)
        pdf.ln(3)

    def _render_code_block(self, pdf, code_lines):
        if not code_lines:
            return
        epw = pdf.w - pdf.l_margin - pdf.r_margin
        pdf.ln(1.5)
        pdf.set_font("Courier", "", 8.5)
        pdf.set_fill_color(*self.CODE_BG)
        pdf.set_draw_color(*self.RULE)
        pdf.set_text_color(*self.TEXT)
        wrapped = []
        max_w = epw - 6.0
        for raw in code_lines:
            line = raw.rstrip("\n")
            if not line:
                wrapped.append("")
                continue
            cur = ""
            for ch in line:
                if cur and pdf.get_string_width(cur + ch) > max_w:
                    wrapped.append(cur)
                    cur = ch
                else:
                    cur += ch
            wrapped.append(cur)
        line_h = 4.4
        pad = 2.5
        box_h = len(wrapped) * line_h + 2 * pad
        if box_h <= 110:
            self._ensure_space(pdf, box_h + 2)
        y = pdf.get_y()
        # Draw line-by-line background if very tall so page breaks never clip
        for i, ln_txt in enumerate(wrapped):
            self._ensure_space(pdf, line_h + pad)
            y = pdf.get_y()
            top_p = pad if i == 0 else 0
            bot_p = pad if i == len(wrapped) - 1 else 0
            step_h = line_h + top_p + bot_p
            pdf.set_fill_color(*self.CODE_BG)
            pdf.rect(pdf.l_margin, y, epw, step_h + (0.25 if i < len(wrapped) - 1 else 0), style="F")
            pdf.set_xy(pdf.l_margin + 3.0, y + top_p)
            pdf.cell(max_w, line_h, ln_txt, align="L")
            pdf.ln(step_h)
        pdf.set_x(pdf.l_margin)
        pdf.ln(2)

    def create_pdf(self, title, content):
        clean_title = self._clean_text(title) or "Document"
        normalized_raw = str(content or "").replace("\\n", "\n")
        clean_content = self._clean_text(normalized_raw) or "(Empty document)"

        pdf = _StyledPDF(doc_title=clean_title)
        pdf.set_margins(18, 16, 18)
        pdf.set_auto_page_break(auto=True, margin=18)
        pdf.add_page()
        epw = pdf.w - pdf.l_margin - pdf.r_margin

        # Top brand accent bar
        pdf.set_fill_color(*self.ACCENT)
        pdf.rect(0, 0, pdf.w, 4.0, style="F")

        # Title Banner
        pdf.set_y(13)
        pdf.set_font("Helvetica", "B", 17)
        pdf.set_text_color(*self.ACCENT)
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(epw, 8.5, clean_title, align="L")

        pdf.set_font("Helvetica", "", 8.8)
        pdf.set_text_color(*self.MUTED)
        pdf.set_x(pdf.l_margin)
        pdf.cell(epw, 5.2, f"Generated {datetime.now().strftime('%d %b %Y, %I:%M %p')}", align="L")
        pdf.ln(6.5)

        pdf.set_draw_color(*self.ACCENT)
        pdf.set_line_width(0.6)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
        pdf.ln(5.0)
        pdf.set_text_color(*self.TEXT)

        raw_lines = clean_content.splitlines()
        i = 0
        while i < len(raw_lines):
            raw = raw_lines[i]
            line = raw.strip()

            if not line:
                pdf.ln(2.6)
                i += 1
                continue

            # Fenced code block
            if line.startswith("```"):
                code_buf = []
                i += 1
                while i < len(raw_lines) and not raw_lines[i].strip().startswith("```"):
                    code_buf.append(raw_lines[i])
                    i += 1
                if i < len(raw_lines):
                    i += 1
                self._render_code_block(pdf, code_buf)
                continue

            # Horizontal rule
            if re.match(r"^[-_*]{3,}$", line):
                pdf.ln(1.5)
                pdf.set_draw_color(*self.RULE)
                pdf.set_line_width(0.3)
                pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
                pdf.ln(3.0)
                i += 1
                continue

            # Markdown table
            if self._is_md_table_row(line):
                tbl_rows = []
                while i < len(raw_lines) and self._is_md_table_row(raw_lines[i]):
                    cur_ln = raw_lines[i].strip()
                    if not self._is_md_table_sep(cur_ln):
                        tbl_rows.append(self._split_md_row(cur_ln))
                    i += 1
                self._render_table(pdf, tbl_rows)
                continue

            # Markdown headings (#, ##, ###)
            if line.startswith("### "):
                self._render_section_heading(pdf, line[4:].strip(), level=3)
                i += 1
                continue
            if line.startswith("## ") or line.startswith("# "):
                self._render_section_heading(pdf, line.lstrip("# ").strip(), level=2)
                i += 1
                continue

            # Standalone WhatsApp/Markdown bold line -> treat as clean section heading
            if self._is_standalone_bold_heading(line):
                self._render_section_heading(pdf, line, level=2)
                i += 1
                continue

            # Numbered list item with optional inline pipe breakdown (e.g. "1. *Math:* Test 10 | Exam 57")
            num_m = re.match(r"^(\d+\.)\s+(.*)$", line)
            if num_m:
                num_lbl, rest = num_m.group(1), num_m.group(2).strip()
                if " | " in rest and ":" in rest:
                    plain_rest = self._strip_inline_markers(rest)
                    head_part, metrics_part = plain_rest.split(":", 1)
                    head_clean = head_part.strip()
                    metrics = [p.strip() for p in metrics_part.split(" | ") if p.strip()]
                    self._render_rich_paragraph(
                        pdf,
                        f"**{head_clean}**",
                        x_left=pdf.l_margin + 7.5,
                        width=epw - 7.5,
                        line_h=5.4,
                        font_size=9.8,
                        first_prefix=num_lbl,
                        prefix_bold=True,
                    )
                    if metrics:
                        self._render_rich_paragraph(
                            pdf,
                            "   |   ".join(metrics),
                            x_left=pdf.l_margin + 7.5,
                            width=epw - 7.5,
                            line_h=4.9,
                            font_size=9.0,
                            text_color=self.MUTED,
                        )
                    pdf.ln(1.3)
                else:
                    self._render_rich_paragraph(
                        pdf,
                        rest,
                        x_left=pdf.l_margin + 7.5,
                        width=epw - 7.5,
                        line_h=5.5,
                        font_size=9.8,
                        first_prefix=num_lbl,
                        prefix_bold=True,
                    )
                i += 1
                continue

            # Bullet list item (hanging indent)
            if line.startswith(("- ", "* ")):
                body = line[2:].strip()
                if body.count(" | ") >= 2:
                    body = "   -   ".join(p.strip() for p in body.split(" | ") if p.strip())
                self._render_rich_paragraph(
                    pdf,
                    body,
                    x_left=pdf.l_margin + 5.5,
                    width=epw - 5.5,
                    line_h=5.5,
                    font_size=9.8,
                    first_prefix="__bullet__",
                    prefix_bold=True,
                )
                pdf.ln(0.5)
                i += 1
                continue

            # Regular paragraph (tidy repeated raw pipes cleanly)
            para = line
            if para.count(" | ") >= 2:
                para = "   /   ".join(p.strip() for p in para.split(" | ") if p.strip())
            self._render_rich_paragraph(pdf, para, x_left=pdf.l_margin, width=epw, line_h=5.6, font_size=10.0)
            i += 1

        filepath = os.path.abspath(os.path.join(self.output_dir, self._safe_filename(clean_title)))
        pdf.output(filepath)
        return filepath
