---
name: documents-office
description: Read, create and edit office documents - PDF (extract text and tables, merge, split, rotate, fill forms), Word .docx (letters, reports, find and replace), Excel .xlsx (read sheets, clean data, formulas, summaries) and PowerPoint .pptx (read or build slides) with python-docx, openpyxl, python-pptx and pypdf, or by driving the Office apps. Use when the user says "summarise this PDF", "merge these PDFs", "write a letter in Word", "fill this form", "update the spreadsheet", "extract the table", "convert to PDF", or mentions a .pdf, .docx, .xlsx or .pptx file.
license: Apache-2.0
allowed-tools: files.search files.open files.copy files.write shell.run apps.open uia.find uia.invoke input.type input.hotkey screen.capture
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: summarise this pdf; summarize this pdf; merge pdfs; split pdf; fill this form; write a letter; word document; docx; update the spreadsheet; excel file; xlsx; extract the table; powerpoint file; pptx; convert to pdf; read this document
  kairo-summary: Find the file, work on a copy (never overwrite the original without a yes), use pypdf/pdfplumber for PDFs, python-docx for Word, openpyxl for Excel (keep formulas; data_only=True only to read values), python-pptx for slides, run Python via shell.run; or drive Word/Excel/PowerPoint with Hands for formatting-heavy edits. Report what changed and open the result.
---

# Documents and office files

Always: locate the file (`files.search`), **work on a copy** named
`<name> (edited).<ext>` unless the user says to overwrite, then open the
result (`files.open`) and summarise what changed. Python snippets run via
`shell.run` (L2, the owner confirms); install missing libraries only with a yes
(`pip install pypdf python-docx openpyxl python-pptx pdfplumber`).

## PDF
- Text: `pypdf.PdfReader(p).pages[i].extract_text()`; tables and layout:
  `pdfplumber` (`page.extract_tables()`).
- Scanned PDF (no text layer): OCR the page images (`screen.ocr` on the opened
  page, or Tesseract if installed) and say quality may vary.
- Merge: `w = PdfWriter(); [w.append(f) for f in files]; w.write(out)`.
- Split / extract pages: `w.add_page(reader.pages[i])`.
- Rotate: `page.rotate(90)`.
- Forms: list fields with `reader.get_fields()`; fill with
  `writer.update_page_form_field_values(writer.pages[0], {...}, auto_regenerate=False)`.
  Show the filled values before saving; never sign for the user.
- Anthropic's `pdf` skill (Apache-2.0) has deeper form recipes; install it with
  `kairo skill install github:pdf --url https://github.com/anthropics/skills`.

## Word (.docx)
- Read: `Document(p).paragraphs` / `.tables`.
- Create: headings (`add_heading`), paragraphs, bullet lists
  (`style="List Bullet"`), tables, page breaks; save as `.docx`; convert to PDF by
  driving Word (File > Save as > PDF) or `docx2pdf` when Word is installed.
- Find/replace: replace inside runs to keep formatting; warn when a phrase is
  split across runs.

## Excel (.xlsx)
- Read values: `load_workbook(p, data_only=True)` (cached values; formulas
  show as None if the file was never opened in Excel).
- Edit: `load_workbook(p)` keeps formulas; write formulas as strings
  (`"=SUM(B2:B20)"`); keep the header row; freeze panes `ws.freeze_panes = "A2"`.
- Analysis and charts: use the `data-analysis-and-charts` skill (pandas).
- Never change the user's source data silently; add new sheets/columns.

## PowerPoint (.pptx)
- Read all text: iterate `prs.slides` and `shape.text_frame` for each shape.
- Build decks: `presentation-builder` skill.

## Driving the apps instead
For formatting-heavy work (styles, track changes, comments), open the app
(`apps.open`), and use Hands: `uia.find` for ribbon buttons, `input.hotkey`
(Ctrl+H replace, Ctrl+S save, F12 Save As), and verify with `screen.capture`.

## Summaries
Lead with what the document is and why it matters, then key points, numbers,
dates and action items; quote exact wording for legal or financial terms.
