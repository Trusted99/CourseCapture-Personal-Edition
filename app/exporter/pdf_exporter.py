"""Render shared course and lesson models as PDF study documents."""

import os
from pathlib import Path
from typing import Optional, Union
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont, TTFError
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    Image,
    ListFlowable,
    ListItem,
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.exporter.document_processor import (
    ContentBlock,
    CourseDocument,
    LessonDocument,
)


_INK = colors.HexColor("#263238")
_ACCENT = colors.HexColor("#285A75")
_MUTED = colors.HexColor("#647078")
_HEADER_FILL = colors.HexColor("#DCE8EF")
_CODE_FILL = colors.HexColor("#F1F4F6")
_FONT_REGULAR = "Helvetica"
_FONT_BOLD = "Helvetica-Bold"
_FONT_ITALIC = "Helvetica-Oblique"
_FONT_BOLD_ITALIC = "Helvetica-BoldOblique"
_FONT_MONO = "Courier"
_FONTS_READY = False


def _font_candidates():
    windows_directory = os.environ.get("WINDIR", "C:\\Windows")
    return (
        (
            Path(windows_directory) / "Fonts" / "arial.ttf",
            Path(windows_directory) / "Fonts" / "arialbd.ttf",
            Path(windows_directory) / "Fonts" / "ariali.ttf",
            Path(windows_directory) / "Fonts" / "arialbi.ttf",
        ),
        (
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf"),
        ),
        (
            Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial Italic.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf"),
        ),
    )


def _register_font(name, path):
    try:
        pdfmetrics.registerFont(TTFont(name, str(path)))
    except (OSError, TTFError, ValueError):
        return False
    return True


def _ensure_fonts():
    global _FONTS_READY
    global _FONT_REGULAR, _FONT_BOLD, _FONT_ITALIC, _FONT_BOLD_ITALIC, _FONT_MONO
    if _FONTS_READY:
        return

    for regular, bold, italic, bold_italic in _font_candidates():
        if not regular.is_file():
            continue
        if not _register_font("CourseSans", regular):
            continue

        _FONT_REGULAR = "CourseSans"
        _FONT_BOLD = "Helvetica-Bold"
        _FONT_ITALIC = "Helvetica-Oblique"
        _FONT_BOLD_ITALIC = "Helvetica-BoldOblique"
        if bold.is_file() and _register_font("CourseSans-Bold", bold):
            _FONT_BOLD = "CourseSans-Bold"
        if italic.is_file() and _register_font("CourseSans-Italic", italic):
            _FONT_ITALIC = "CourseSans-Italic"
        if bold_italic.is_file() and _register_font(
            "CourseSans-BoldItalic",
            bold_italic,
        ):
            _FONT_BOLD_ITALIC = "CourseSans-BoldItalic"
        break

    mono_candidates = (
        Path(os.environ.get("WINDIR", "C:\\Windows"))
        / "Fonts"
        / "consola.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
        Path("/System/Library/Fonts/Supplemental/Courier New.ttf"),
    )
    for candidate in mono_candidates:
        if candidate.is_file() and _register_font("CourseMono", candidate):
            _FONT_MONO = "CourseMono"
            break

    pdfmetrics.registerFontFamily(
        _FONT_REGULAR,
        normal=_FONT_REGULAR,
        bold=_FONT_BOLD,
        italic=_FONT_ITALIC,
        boldItalic=_FONT_BOLD_ITALIC,
    )
    _FONTS_READY = True


def _safe_text(text, font_name):
    """Replace glyphs unavailable in the selected local or built-in font."""

    font = pdfmetrics.getFont(font_name)
    character_widths = getattr(getattr(font, "face", None), "charWidths", None)
    if character_widths is None:
        return text.encode("cp1252", "replace").decode("cp1252")

    replacement = "\uFFFD" if 0xFFFD in character_widths else "?"
    return "".join(
        character if ord(character) in character_widths else replacement
        for character in text
    )


def _paragraph(text, style):
    return Paragraph(escape(_safe_text(text, style.fontName)), style)


def _make_styles():
    _ensure_fonts()
    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            "CourseTitle",
            parent=styles["Title"],
            fontName=_FONT_BOLD,
            fontSize=24,
            leading=29,
            textColor=_ACCENT,
            alignment=TA_LEFT,
            spaceAfter=8,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            "LessonTitle",
            parent=styles["Title"],
            fontName=_FONT_BOLD,
            fontSize=21,
            leading=26,
            textColor=_ACCENT,
            alignment=TA_LEFT,
            spaceAfter=12,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            "Subtitle",
            parent=styles["Normal"],
            fontName=_FONT_REGULAR,
            fontSize=12,
            leading=16,
            textColor=_MUTED,
            spaceAfter=8,
        )
    )
    styles.add(
        ParagraphStyle(
            "StudyBody",
            parent=styles["BodyText"],
            fontName=_FONT_REGULAR,
            fontSize=10.5,
            leading=15,
            textColor=_INK,
            spaceAfter=7,
            splitLongWords=True,
        )
    )
    for level in range(1, 7):
        styles.add(
            ParagraphStyle(
                f"StudyHeading{level}",
                parent=styles["Heading1" if level == 1 else "Heading2"],
                fontName=_FONT_BOLD,
                fontSize=max(12, 19 - 1.5 * (level - 1)),
                leading=max(15, 23 - 1.5 * (level - 1)),
                textColor=_ACCENT,
                spaceBefore=13 if level == 1 else 9,
                spaceAfter=5,
                keepWithNext=True,
                splitLongWords=True,
            )
        )
    styles.add(
        ParagraphStyle(
            "StudyMetadata",
            parent=styles["Normal"],
            fontName=_FONT_REGULAR,
            fontSize=8.5,
            leading=11,
            textColor=_MUTED,
            spaceAfter=4,
            splitLongWords=True,
        )
    )
    styles.add(
        ParagraphStyle(
            "StudyCaption",
            parent=styles["Normal"],
            fontName=_FONT_ITALIC,
            fontSize=8.5,
            leading=11,
            textColor=_MUTED,
            alignment=TA_CENTER,
            spaceBefore=3,
            spaceAfter=8,
            splitLongWords=True,
        )
    )
    styles.add(
        ParagraphStyle(
            "StudyQuote",
            parent=styles["StudyBody"],
            leftIndent=9 * mm,
            rightIndent=4 * mm,
            textColor=_MUTED,
            fontName=_FONT_ITALIC,
            borderColor=_ACCENT,
            borderWidth=1,
            borderPadding=6,
            backColor=colors.HexColor("#F5F8FA"),
            spaceBefore=4,
            spaceAfter=10,
        )
    )
    styles.add(
        ParagraphStyle(
            "StudyCode",
            parent=styles["Code"],
            fontName=_FONT_MONO,
            fontSize=8,
            leading=10,
            textColor=_INK,
            backColor=_CODE_FILL,
            borderColor=colors.HexColor("#D8E0E5"),
            borderWidth=0.5,
            borderPadding=6,
            spaceBefore=3,
            spaceAfter=8,
        )
    )
    styles.add(
        ParagraphStyle(
            "StudyCodeLanguage",
            parent=styles["StudyMetadata"],
            fontName=_FONT_ITALIC,
            spaceAfter=3,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            "StudyTableCell",
            parent=styles["StudyBody"],
            fontSize=8.5,
            leading=11,
            spaceAfter=0,
            splitLongWords=True,
        )
    )
    styles.add(
        ParagraphStyle(
            "StudyTableHeader",
            parent=styles["StudyTableCell"],
            fontName=_FONT_BOLD,
            textColor=_INK,
        )
    )
    styles.add(
        ParagraphStyle(
            "StudyList",
            parent=styles["StudyBody"],
            spaceAfter=1,
        )
    )
    return styles


def _safe_title(title):
    _ensure_fonts()
    return _safe_text(title, _FONT_REGULAR)


def _safe_code_text(text):
    return "\n".join(
        _safe_text(line.replace("\t", "    "), _FONT_MONO)
        for line in text.split("\n")
    )


def _draw_page(canvas, document, course_title):
    canvas.saveState()
    canvas.setStrokeColor(colors.HexColor("#D8E0E5"))
    canvas.setLineWidth(0.5)
    left = document.leftMargin
    right = A4[0] - document.rightMargin
    canvas.line(left, A4[1] - 15 * mm, right, A4[1] - 15 * mm)
    canvas.setFillColor(_MUTED)
    canvas.setFont(_FONT_REGULAR, 8)
    title = _safe_title(course_title)
    max_width = right - left
    while title and pdfmetrics.stringWidth(title, _FONT_REGULAR, 8) > max_width:
        title = title[:-1]
    canvas.drawString(left, A4[1] - 12 * mm, title)
    canvas.line(left, 14 * mm, right, 14 * mm)
    canvas.setFont(_FONT_REGULAR, 8)
    canvas.drawRightString(
        right,
        9 * mm,
        f"Page {document.page}",
    )
    canvas.restoreState()


def _metadata_flowables(lesson, styles):
    result = []
    if lesson.url:
        result.append(
            _paragraph(f"Source: {lesson.url}", styles["StudyMetadata"])
        )
    if lesson.extracted_at:
        result.append(
            _paragraph(
                f"Extracted: {lesson.extracted_at}",
                styles["StudyMetadata"],
            )
        )
    if result:
        result.append(Spacer(1, 5))
    return result


def _course_metadata_flowables(course, styles):
    result = []
    for label, value in (
        ("Course ID", course.course_id),
        ("Course URL", course.course_url),
        ("Outline discovered", course.discovered_at),
    ):
        if value:
            result.append(
                _paragraph(f"{label}: {value}", styles["StudyMetadata"])
            )
    if result:
        result.append(Spacer(1, 5))
    return result


def _list_flowable(blocks, styles):
    items = [
        ListItem(
            _paragraph(block.text, styles["StudyList"]),
            leftIndent=0,
        )
        for block in blocks
    ]
    ordered = blocks[0].list_style == "number"
    return ListFlowable(
        items,
        bulletType="1" if ordered else "bullet",
        bulletFormat="%s." if ordered else None,
        start="1",
        leftIndent=18,
        bulletFontName=_FONT_REGULAR,
        bulletFontSize=9,
        bulletColor=_ACCENT,
        spaceBefore=1,
        spaceAfter=6,
    )


def _table_header_rows(block):
    count = 0
    for row_index, row in enumerate(block.rows):
        flags = (
            block.header_cells[row_index]
            if row_index < len(block.header_cells)
            else ()
        )
        if not any(flags):
            break
        count += 1
    return count


def _table_flowables(block, styles, available_width):
    result = []
    if block.caption:
        result.append(_paragraph(block.caption, styles["StudyCaption"]))

    if not block.rows:
        return result

    column_count = max((len(row) for row in block.rows), default=0)
    if not column_count:
        return result

    data = []
    for row_index, row in enumerate(block.rows):
        cells = []
        for column_index in range(column_count):
            value = row[column_index] if column_index < len(row) else ""
            is_header = (
                row_index < len(block.header_cells)
                and column_index < len(block.header_cells[row_index])
                and block.header_cells[row_index][column_index]
            )
            cell_style = (
                styles["StudyTableHeader"]
                if is_header
                else styles["StudyTableCell"]
            )
            cells.append(_paragraph(value, cell_style))
        data.append(cells)

    table = Table(
        data,
        colWidths=[available_width / column_count] * column_count,
        repeatRows=_table_header_rows(block),
        splitByRow=1,
        splitInRow=1,
        hAlign="LEFT",
    )
    commands = [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#B8C5CC")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    for row_index, row in enumerate(block.rows):
        for column_index in range(column_count):
            if (
                row_index < len(block.header_cells)
                and column_index < len(block.header_cells[row_index])
                and block.header_cells[row_index][column_index]
            ):
                commands.append(
                    (
                        "BACKGROUND",
                        (column_index, row_index),
                        (column_index, row_index),
                        _HEADER_FILL,
                    )
                )
    table.setStyle(TableStyle(commands))
    result.extend((table, Spacer(1, 8)))
    return result


def _add_image(block, styles, available_width, available_height):
    result = []
    image = None
    if block.resolved_image_path is not None and block.image_available:
        try:
            reader = ImageReader(str(block.resolved_image_path))
            image_width, image_height = reader.getSize()
            if image_width > 0 and image_height > 0:
                scale = min(
                    available_width / image_width,
                    (available_height * 0.65) / image_height,
                    1,
                )
                image = Image(
                    str(block.resolved_image_path),
                    width=image_width * scale,
                    height=image_height * scale,
                    hAlign="CENTER",
                )
        except (OSError, ValueError, TypeError):
            image = None

    if image is None:
        description = block.alt_text or block.text or "Image unavailable"
        result.append(
            _paragraph(
                f"[Image unavailable: {description}]",
                styles["StudyCaption"],
            )
        )
    else:
        result.append(image)
        if block.alt_text:
            result.append(
                _paragraph(
                    f"Description: {block.alt_text}",
                    styles["StudyCaption"],
                )
            )
    if block.caption:
        result.append(_paragraph(block.caption, styles["StudyCaption"]))
    result.append(Spacer(1, 5))
    return result


def _code_flowables(block, styles, available_width):
    result = []
    if block.language:
        result.append(
            _paragraph(
                f"Language: {block.language}",
                styles["StudyCodeLanguage"],
            )
        )

    code = _safe_code_text(block.text)
    code_style = styles["StudyCode"]
    character_width = pdfmetrics.stringWidth(
        "M",
        _FONT_MONO,
        code_style.fontSize,
    )
    content_width = max(
        character_width,
        available_width - 2 * code_style.borderPadding,
    )
    max_line_length = max(1, int(content_width / character_width))
    result.append(
        Preformatted(
            code,
            code_style,
            maxLineLength=max_line_length,
        )
    )
    result.append(Spacer(1, 3))
    return result


def _render_blocks(blocks, styles, available_width, available_height, heading_offset=0):
    result = []
    index = 0
    while index < len(blocks):
        block = blocks[index]
        if block.type == "list_item":
            group = [block]
            index += 1
            while (
                index < len(blocks)
                and blocks[index].type == "list_item"
                and blocks[index].list_style == block.list_style
            ):
                group.append(blocks[index])
                index += 1
            result.append(_list_flowable(group, styles))
            continue

        if block.type == "heading":
            level = min(6, max(1, (block.level or 1) + heading_offset))
            result.append(
                _paragraph(block.text, styles[f"StudyHeading{level}"])
            )
        elif block.type == "paragraph":
            result.append(_paragraph(block.text, styles["StudyBody"]))
        elif block.type == "blockquote":
            result.append(_paragraph(block.text, styles["StudyQuote"]))
        elif block.type == "code":
            result.extend(_code_flowables(block, styles, available_width))
        elif block.type == "table":
            result.extend(_table_flowables(block, styles, available_width))
        elif block.type == "image":
            result.extend(
                _add_image(
                    block,
                    styles,
                    available_width,
                    available_height,
                )
            )
        index += 1
    return result


def _prepare_output_path(output_path):
    path = Path(output_path)
    if path.suffix.lower() != ".pdf":
        raise ValueError("PDF output path must use the .pdf extension.")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _build_document(output_path, title, course_title, story):
    document = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        rightMargin=20 * mm,
        leftMargin=20 * mm,
        topMargin=23 * mm,
        bottomMargin=20 * mm,
        title=_safe_title(title),
        author="Course Extractor",
    )
    on_page = lambda canvas, doc: _draw_page(canvas, doc, course_title)
    document.build(
        story,
        onFirstPage=on_page,
        onLaterPages=on_page,
    )
    return output_path


def export_lesson_to_pdf(
    lesson: LessonDocument,
    output_path,
    course_title: Optional[str] = None,
) -> Path:
    """Render one processed lesson model to a PDF file."""

    output = _prepare_output_path(output_path)
    course_title = course_title or "Course"
    styles = _make_styles()
    story = [
        _paragraph(course_title, styles["Subtitle"]),
        _paragraph(lesson.title, styles["LessonTitle"]),
    ]
    story.extend(_metadata_flowables(lesson, styles))
    story.extend(
        _render_blocks(
            lesson.blocks,
            styles,
            A4[0] - 40 * mm,
            A4[1] - 43 * mm,
        )
    )
    return _build_document(
        output,
        lesson.title,
        course_title,
        story,
    )


def export_course_to_pdf(course: CourseDocument, output_path) -> Path:
    """Render a course's processed lessons and optional module hierarchy."""

    output = _prepare_output_path(output_path)
    styles = _make_styles()
    story = [
        _paragraph(course.title, styles["CourseTitle"]),
        _paragraph("Course study notes", styles["Subtitle"]),
    ]
    story.extend(_course_metadata_flowables(course, styles))

    if course.modules:
        if course.lessons:
            story.append(PageBreak())
        for module_index, module in enumerate(course.modules):
            if module_index:
                story.append(PageBreak())
            story.append(
                _paragraph(module.title, styles["StudyHeading1"])
            )
            for lesson in module.lessons:
                story.append(
                    _paragraph(lesson.title, styles["StudyHeading2"])
                )
                story.extend(_metadata_flowables(lesson, styles))
                story.extend(
                    _render_blocks(
                        lesson.blocks,
                        styles,
                        A4[0] - 40 * mm,
                        A4[1] - 43 * mm,
                        heading_offset=2,
                    )
                )
    else:
        for index, lesson in enumerate(course.lessons):
            if index:
                story.append(PageBreak())
            story.append(_paragraph(lesson.title, styles["StudyHeading1"]))
            story.extend(_metadata_flowables(lesson, styles))
            story.extend(
                _render_blocks(
                    lesson.blocks,
                    styles,
                    A4[0] - 40 * mm,
                    A4[1] - 43 * mm,
                    heading_offset=1,
                )
            )
    return _build_document(
        output,
        course.title,
        course.title,
        story,
    )


def export_to_pdf(
    document_model: Union[LessonDocument, CourseDocument],
    output_path,
    course_title: Optional[str] = None,
) -> Path:
    """Dispatch a processed lesson or course model to the PDF exporter."""

    if isinstance(document_model, LessonDocument):
        return export_lesson_to_pdf(
            document_model,
            output_path,
            course_title=course_title,
        )
    if isinstance(document_model, CourseDocument):
        return export_course_to_pdf(document_model, output_path)
    raise TypeError("document_model must be a LessonDocument or CourseDocument.")
