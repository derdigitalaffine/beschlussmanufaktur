"""Viewer metadata for locally generated documents, not PDF/UA tagging."""

from reportlab.pdfgen.canvas import Canvas

DOCUMENT_LANGUAGE = "de-DE"


def document_canvas(filename, *, lang=None, **options):
    page = Canvas(filename, lang=lang or DOCUMENT_LANGUAGE, pdfVersion=(1, 4), **options)
    # ReportLab expects the PDF lexical boolean, not a Python bool.
    page.setViewerPreference("DisplayDocTitle", "true")
    return page
