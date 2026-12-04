import unittest
from io import BytesIO
from zipfile import ZipFile

from fastapi import HTTPException
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from starlette.datastructures import UploadFile

from app.services.knowledge_documents import MAX_FILE_BYTES, parse_document


class KnowledgeDocumentTests(unittest.TestCase):
    def test_extracts_selectable_pdf_text(self):
        pdf = PdfWriter()
        page = pdf.add_blank_page(300, 200)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        contents = DecodedStreamObject()
        contents.set_data(b"BT /F1 12 Tf 10 100 Td (Cancellation fee: 27 EUR.) Tj ET")
        page[NameObject("/Contents")] = contents
        buffer = BytesIO()
        pdf.write(buffer)
        _, _, text = parse_document(UploadFile(BytesIO(buffer.getvalue()), filename="policy.pdf"))
        self.assertIn("Cancellation fee: 27 EUR.", text)

    def test_extracts_docx_text_without_splitting_formatted_words(self):
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", """
                <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                 <w:body><w:p><w:r><w:t>Can</w:t></w:r><w:r><w:t>cellation fee: 27 EUR.</w:t></w:r></w:p></w:body>
                </w:document>""".strip())
        _, _, text = parse_document(UploadFile(BytesIO(buffer.getvalue()), filename="policy.docx"))
        self.assertEqual(text, "Cancellation fee: 27 EUR.")

    def test_rejects_scans_malformed_and_oversized_inputs(self):
        pdf = PdfWriter()
        pdf.add_blank_page(300, 200)
        buffer = BytesIO()
        pdf.write(buffer)
        for filename, data, status in (
            ("scan.pdf", buffer.getvalue(), 422), ("broken.pdf", b"broken pdf", 422),
            ("not-word.docx", b"not a Word file", 422), ("bad.txt", b"x\x00y", 422),
            ("large.txt", b"x" * (MAX_FILE_BYTES + 1), 413), ("script.html", b"<p>EchoAI</p>", 415),
        ):
            with self.subTest(filename=filename), self.assertRaises(HTTPException) as err:
                parse_document(UploadFile(BytesIO(data), filename=filename))
            self.assertEqual(err.exception.status_code, status)
