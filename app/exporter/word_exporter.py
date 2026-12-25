"""Render shared course and lesson models as Microsoft Word documents."""

from pathlib import Path
from typing import Optional, Union

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.image.exceptions import UnrecognizedImageError
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Mm, Pt, RGBColor

from app.exporter.document_processor import (
    ContentBlock,
    CourseDocument,
    LessonDocument,
)


_BODY_FONT = "Calibri"
_CODE_FONT = "Consolas"
_INK = RGBColor(38, 50, 56)
_ACCENT = "285A75"
_HEADER_FILL = "DCE8EF"
_CODE_FILL = "F1F4F6"


def _set_cell_shading(cell, fill):
    properties = cell._tc.get_or_add_tcPr()
    shading = properties.find(qn("w:shd"))
    if shading is None:
        shading = OxmlElement("w:shd")
        properties.append(shading)
    shading.set(qn("w:fill"), fill)
    shading.set(qn("w:val"), "clear")


def _add_page_number(paragraph):
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = " PAGE "
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    page_number = OxmlElement("w:t")
    page_number.text = "1"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.extend((begin, instruction, separate, page_number, end))


def _configure_document(document, course_title):
    section = document.sections[0]
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.top_margin = Inches(0.75)
    section.bottom_margin = Inches(0.75)
    section.left_margin = Inches(0.8)
    section.right_margin = Inches(0.8)

    normal = document.styles["Normal"]
    normal.font.name = _BODY_FONT
    normal.font.size = Pt(11)
    normal.font.color.rgb = _INK
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.15

    for level in range(1, 10):
        style = document.styles[f"Heading {level}"]
        style.font.name = _BODY_FONT
        style.font.color.rgb = RGBColor.from_string(_ACCENT)
        style.paragraph_format.keep_with_next = True
        style.paragraph_format.space_before = Pt(14 if level == 1 else 10)
        style.paragraph_format.space_after = Pt(5)

    title_style = document.styles["Title"]
    title_style.font.name = _BODY_FONT
    title_style.font.color.rgb = RGBColor.from_string(_ACCENT)
    title_style.font.size = Pt(26)

    quote_style = document.styles["Quote"]
    quote_style.font.name = _BODY_FONT
    quote_style.font.italic = True
    quote_style.font.color.rgb = RGBColor(78, 89, 98)
    quote_style.paragraph_format.left_indent = Inches(0.35)
    quote_style.paragraph_format.right_indent = Inches(0.2)
    quote_style.paragraph_format.space_before = Pt(4)
    quote_style.paragraph_format.space_after = Pt(10)

    caption_style = document.styles["Caption"]
    caption_style.font.name = _BODY_FONT
    caption_style.font.size = Pt(9)
    caption_style.font.italic = True
    caption_style.font.color.rgb = RGBColor(90, 100, 108)

    header = section.header.paragraphs[0]
    header.text = course_title
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    for run in header.runs:
        run.font.name = _BODY_FONT
        run.font.size = Pt(8)
        run.font.color.rgb = RGBColor(100, 110, 118)

    footer = section.footer.paragraphs[0]
    _add_page_number(footer)
    for run in footer.runs:
        run.font.name = _BODY_FONT
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(100, 110, 118)


def _add_lesson_metadata(document, lesson):
    if lesson.url:
        paragraph = document.add_paragraph()
        label = paragraph.add_run("Source: ")
        label.bold = True
        paragraph.add_run(lesson.url)

    if lesson.extracted_at:
        paragraph = document.add_paragraph()
        label = paragraph.add_run("Extracted: ")
        label.bold = True
        paragraph.add_run(lesson.extracted_at)


def _add_course_metadata(document, course):
    metadata = (
        ("Course ID", course.course_id),
        ("Course URL", course.course_url),
        ("Outline discovered", course.discovered_at),
    )
    for label_text, value in metadata:
        if not value:
            continue
        paragraph = document.add_paragraph()
        label = paragraph.add_run(f"{label_text}: ")
        label.bold = True
        paragraph.add_run(value)


def _add_table(document, block):
    if block.caption:
        document.add_paragraph(block.caption, style="Caption")

    if not block.rows:
        return

    column_count = max((len(row) for row in block.rows), default=0)
    if column_count == 0:
        return

    table = document.add_table(
        rows=len(block.rows),
        cols=column_count,
    )
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True

    for row_index, row in enumerate(block.rows):
        for column_index in range(column_count):
            value = row[column_index] if column_index < len(row) else ""
            cell = table.cell(row_index, column_index)
            cell.text = value
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER

            is_header = (
                row_index < len(block.header_cells)
                and column_index < len(block.header_cells[row_index])
                and block.header_cells[row_index][column_index]
            )
            if is_header:
                _set_cell_shading(cell, _HEADER_FILL)
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.bold = True

    if block.header_cells and any(block.header_cells[0]):
        table.rows[0]._tr.get_or_add_trPr().append(
            OxmlElement("w:tblHeader")
        )


def _add_code_block(document, block):
    if block.language:
        language = document.add_paragraph()
        language.paragraph_format.keep_with_next = True
        run = language.add_run(block.language)
        run.italic = True
        run.font.name = _BODY_FONT
        run.font.size = Pt(8)
        run.font.color.rgb = RGBColor(90, 100, 108)

    paragraph = document.add_paragraph()
    paragraph.paragraph_format.left_indent = Inches(0.15)
    paragraph.paragraph_format.right_indent = Inches(0.1)
    paragraph.paragraph_format.space_before = Pt(3)
    paragraph.paragraph_format.space_after = Pt(9)
    paragraph.paragraph_format.line_spacing = 1
    paragraph.paragraph_format.keep_together = True

    properties = paragraph._p.get_or_add_pPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), _CODE_FILL)
    shading.set(qn("w:val"), "clear")
    properties.append(shading)

    run = paragraph.add_run(block.text)
    run.font.name = _CODE_FONT
    run.font.size = Pt(9)
    run._element.rPr.rFonts.set(qn("w:eastAsia"), _CODE_FONT)


def _add_image(document, block):
    image_added = False
    if block.resolved_image_path is not None and block.image_available:
        try:
            picture = document.add_picture(
                str(block.resolved_image_path),
                width=Inches(6.25),
            )
            picture._inline.docPr.set("descr", block.alt_text or "")
            if block.caption:
                picture._inline.docPr.set("title", block.caption)
            image_added = True
        except (OSError, ValueError, UnrecognizedImageError):
            image_added = False

    if not image_added:
        description = block.alt_text or block.text or "Image unavailable"
        paragraph = document.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = paragraph.add_run(f"[Image unavailable: {description}]")
        run.italic = True
        run.font.color.rgb = RGBColor(100, 100, 100)

    if block.caption:
        document.add_paragraph(block.caption, style="Caption")


def _render_block(document, block, heading_offset=0):
    if block.type == "heading":
        level = block.level or 1
        document.add_heading(
            block.text,
            level=min(9, max(1, level + heading_offset)),
        )
    elif block.type == "paragraph":
        document.add_paragraph(block.text)
    elif block.type == "list_item":
        style = "List Number" if block.list_style == "number" else "List Bullet"
        document.add_paragraph(block.text, style=style)
    elif block.type == "blockquote":
        document.add_paragraph(block.text, style="Quote")
    elif block.type == "code":
        _add_code_block(document, block)
    elif block.type == "table":
        _add_table(document, block)
    elif block.type == "image":
        _add_image(document, block)


def _prepare_output_path(output_path):
    path = Path(output_path)
    if path.suffix.lower() != ".docx":
        raise ValueError("Word output path must use the .docx extension.")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def export_lesson_to_word(
    lesson: LessonDocument,
    output_path,
    course_title: Optional[str] = None,
) -> Path:
    """Render one processed lesson model to an editable .docx file."""

    output = _prepare_output_path(output_path)
    course_title = course_title or "Course"
    document = Document()
    _configure_document(document, course_title)

    course_paragraph = document.add_paragraph(style="Subtitle")
    course_paragraph.add_run(course_title)
    document.add_paragraph(lesson.title, style="Title")
    _add_lesson_metadata(document, lesson)

    for block in lesson.blocks:
        _render_block(document, block)

    document.core_properties.title = lesson.title
    document.core_properties.subject = f"Study notes for {course_title}"
    document.save(output)
    return output


def export_course_to_word(course: CourseDocument, output_path) -> Path:
    """Render a course's processed lessons and optional module hierarchy."""

    output = _prepare_output_path(output_path)
    document = Document()
    _configure_document(document, course.title)
    document.add_paragraph(course.title, style="Title")
    document.add_paragraph("Course study notes", style="Subtitle")
    _add_course_metadata(document, course)

    if course.modules:
        if course.lessons:
            document.add_page_break()
        for module_index, module in enumerate(course.modules):
            if module_index:
                document.add_page_break()
            document.add_heading(module.title, level=1)
            for lesson in module.lessons:
                document.add_heading(lesson.title, level=2)
                _add_lesson_metadata(document, lesson)
                for block in lesson.blocks:
                    _render_block(document, block, heading_offset=2)
    else:
        for index, lesson in enumerate(course.lessons):
            if index:
                document.add_page_break()

            document.add_heading(lesson.title, level=1)
            _add_lesson_metadata(document, lesson)
            for block in lesson.blocks:
                _render_block(document, block, heading_offset=1)

    document.core_properties.title = course.title
    document.core_properties.subject = "Course study notes"
    document.save(output)
    return output


def export_to_word(
    document_model: Union[LessonDocument, CourseDocument],
    output_path,
    course_title: Optional[str] = None,
) -> Path:
    """Dispatch a processed lesson or course model to the Word exporter."""

    if isinstance(document_model, LessonDocument):
        return export_lesson_to_word(
            document_model,
            output_path,
            course_title=course_title,
        )
    if isinstance(document_model, CourseDocument):
        return export_course_to_word(document_model, output_path)
    raise TypeError("document_model must be a LessonDocument or CourseDocument.")
