import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from app.extractor.content import extract_lesson
from app.extractor.lesson_schema import calculate_content_hash
from app.extractor.url_extractor import extract_from_url


LESSON_URL = "https://example.test/course/lesson"
COURSERA_READING_HTML = """
<html>
  <body>
    <aside id="course-outline">
      <h3>Module 1</h3>
      <a aria-label="Reading, Previous lesson">Previous lesson</a>
    </aside>
    <div role="progressbar" aria-label="Today's goal">0 of 3 items</div>
    <div role="menu"><button>Course menu</button></div>
    <div id="main-container">
      <section class="rc-ReadingItem">
        <h1>Getting Basic Information Reference</h1>
        <h2>whoami</h2>
        <p>The command displays the current username.</p>
        <ol><li>First ordered step.</li></ol>
        <ul><li>Unordered point.</li></ul>
        <blockquote>A quoted note.</blockquote>
        <table>
          <caption>Command options</caption>
          <thead><tr><th>Option</th><th>Description</th></tr></thead>
          <tbody><tr><td>-a</td><td>Show all entries.</td></tr></tbody>
        </table>
        <figure>
          <img src="https://example.test/diagram.png" alt="System diagram">
          <figcaption>System overview</figcaption>
        </figure>
        <pre><code class="language-python">if ready:
    print("go")
</code></pre>
        <button>Like</button>
        <div role="toolbar">Feedback controls</div>
      </section>
      <div role="status">Completed</div>
    </div>
  </body>
</html>
"""


class FakePage:
    def __init__(self, blocks=None, title="Lesson", evaluation_result=None):
        self.blocks = blocks
        self.title = title
        self.evaluation_result = evaluation_result
        self.url = LESSON_URL

    def evaluate(self, script):
        self.script = script
        if self.evaluation_result is not None:
            return self.evaluation_result
        title = next(
            (
                block["text"]
                for block in self.blocks
                if block["type"] == "h1"
            ),
            self.title,
        )
        return {
            "title": title,
            "url": self.url,
            "blocks": self.blocks,
        }


class ContentSelectionTests(unittest.TestCase):
    def extract_url_html(self, html):
        with patch(
            "app.extractor.url_extractor.fetch_webpage",
            return_value=(html.encode("utf-8"), LESSON_URL),
        ):
            return extract_from_url(LESSON_URL)

    def test_article_is_preferred_over_main(self):
        lesson = self.extract_url_html(
            """
            <html><head><title>Lesson</title></head><body>
                <main><p>Unrelated main text</p>
                    <article class="unfamiliar-layout">
                        <h1>Article lesson</h1>
                        <p>Keep this educational text.</p>
                    </article>
                </main>
            </body></html>
            """
        )

        self.assertEqual(
            [block["text"] for block in lesson["blocks"]],
            ["Article lesson", "Keep this educational text."],
        )
        self.assertEqual(lesson["source_type"], "direct_url")

    def test_verified_coursera_root_excludes_outline_progress_and_controls(self):
        soup = BeautifulSoup(COURSERA_READING_HTML, "html.parser")
        root = soup.select_one("#main-container .rc-ReadingItem")

        self.assertIsNotNone(root)
        self.assertEqual(
            root.find("h1").get_text(strip=True),
            "Getting Basic Information Reference",
        )
        root_text = root.get_text(" ", strip=True)
        for unrelated in (
            "Module 1",
            "Previous lesson",
            "Today's goal",
            "Course menu",
            "Completed",
        ):
            self.assertNotIn(unrelated, root_text)

        code = 'if ready:\n    print("go")\n'
        blocks = [
            {"type": "h1", "text": "Getting Basic Information Reference"},
            {"type": "h2", "text": "whoami"},
            {"type": "p", "text": "The command displays the current username."},
            {
                "type": "li",
                "text": "First ordered step.",
                "data": {"ordered": True},
            },
            {
                "type": "li",
                "text": "Unordered point.",
                "data": {"ordered": False},
            },
            {"type": "blockquote", "text": "A quoted note."},
            {
                "type": "table",
                "text": "Option | Description\n-a | Show all entries.",
                "data": [["Option", "Description"], ["-a", "Show all entries."]],
                "header_cells": [[True, True], [False, False]],
                "caption": "Command options",
            },
            {
                "type": "image",
                "text": "System overview",
                "data": {"src": "https://example.test/diagram.png"},
                "source_url": "https://example.test/diagram.png",
                "alt_text": "System diagram",
                "caption": "System overview",
            },
            {
                "type": "pre",
                "text": code,
                "data": None,
                "language": "python",
            },
        ]
        page = FakePage(
            blocks,
            title="Getting Basic Information Reference | Coursera",
        )
        lesson = extract_lesson(page)

        self.assertEqual(lesson["title"], "Getting Basic Information Reference")
        self.assertEqual(lesson["url"], LESSON_URL)
        self.assertEqual(lesson["source_type"], "edge_browser")
        self.assertTrue(lesson["extracted_at"])
        self.assertEqual(
            [
                (block["type"], block.get("level"))
                for block in lesson["blocks"][:2]
            ],
            [("heading", 1), ("heading", 2)],
        )
        self.assertEqual(
            lesson["blocks"][2]["text"],
            "The command displays the current username.",
        )
        self.assertEqual(lesson["blocks"][3]["data"], {"ordered": True})
        self.assertEqual(lesson["blocks"][4]["data"], {"ordered": False})
        self.assertEqual(lesson["blocks"][5]["type"], "blockquote")
        table = next(
            block for block in lesson["blocks"]
            if block["type"] == "table"
        )
        self.assertEqual(table["header_cells"], [[True, True], [False, False]])
        self.assertEqual(table["caption"], "Command options")
        image = next(
            block for block in lesson["blocks"]
            if block["type"] == "image"
        )
        self.assertEqual(image["alt_text"], "System diagram")
        self.assertEqual(image["caption"], "System overview")
        code_block = next(
            block for block in lesson["blocks"]
            if block["type"] == "code"
        )
        self.assertEqual(code_block["text"], code)
        self.assertEqual(code_block["language"], "python")
        self.assertIn("#main-container .rc-ReadingItem", page.script)
        self.assertLess(
            page.script.index("#main-container .rc-ReadingItem"),
            page.script.index("'article'"),
        )
        self.assertNotIn("document.body || document.documentElement", page.script)
        self.assertIn("'progressbar'", page.script)
        self.assertIn("'menu'", page.script)
        self.assertIn("feedback", page.script)
        self.assertIn("const lessonHeadings = courseMainContainer", page.script)
        self.assertIn("?.innerText.trim() || document.title", page.script)

    def test_browser_extraction_errors_when_no_reliable_root_exists(self):
        page = FakePage(
            evaluation_result={
                "error": (
                    "No reliable lesson content container was found. "
                    "Open a lesson with a visible article, main, or verified "
                    "Coursera Reading container and retry."
                )
            }
        )

        with self.assertRaisesRegex(
            ValueError,
            "No reliable lesson content container",
        ):
            extract_lesson(page)

        self.assertIn("No reliable lesson content container", page.script)
        self.assertNotIn("fallbackRoot", page.script)

    def test_browser_extraction_preserves_links_and_excludes_reading_controls(self):
        html = """
            <html><body>
              <nav aria-label="Course navigation">Course outline</nav>
              <div id="main-container">
                <section class="rc-ReadingItem">
                  <h1>README</h1>
                  <h2>Loading audio...</h2>
                  <p>Visit <a href="https://example.test/help">help</a>.</p>
                  <h3 aria-label="Reading completed">Completed</h3>
                  <button>Go to next item</button>
                </section>
              </div>
            </body></html>
        """

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_content(html)
                lesson = extract_lesson(page)
            finally:
                browser.close()

        self.assertEqual(lesson["title"], "README")
        self.assertEqual(
            [block["text"] for block in lesson["blocks"]],
            ["README", "Visit help."],
        )
        paragraph = lesson["blocks"][1]
        self.assertEqual(
            paragraph["data"]["links"],
            [{"text": "help", "url": "https://example.test/help"}],
        )

    def test_main_is_used_when_no_article_exists(self):
        lesson = self.extract_url_html(
            """
            <html><body>
                <nav><p>Navigation text</p></nav>
                <div class="lesson-content">
                    <p>Lower-priority lesson container.</p>
                </div>
                <main>
                    <h1>Lesson title</h1>
                    <div class="unrecognized-course-layout">
                        <p>Legitimate lesson content.</p>
                    </div>
                </main>
            </body></html>
            """
        )

        self.assertEqual(
            [block["text"] for block in lesson["blocks"]],
            ["Lesson title", "Legitimate lesson content."],
        )

    def test_role_main_is_used_before_educational_class_container(self):
        lesson = self.extract_url_html(
            """
            <html><body>
                <div class="lesson-content">
                    <p>Lower-priority educational container.</p>
                </div>
                <section role="main">
                    <h1>Role main lesson</h1>
                    <p>Role main content.</p>
                </section>
            </body></html>
            """
        )

        self.assertEqual(
            [block["text"] for block in lesson["blocks"]],
            ["Role main lesson", "Role main content."],
        )

    def test_recognized_educational_container_precedes_body_fallback(self):
        lesson = self.extract_url_html(
            """
            <html><body>
                <div class="unrelated-panel">
                    <p>Unrelated text.</p>
                </div>
                <div data-testid="lesson-content">
                    <h2>Recognized lesson</h2>
                    <p>Lesson body.</p>
                </div>
            </body></html>
            """
        )

        self.assertEqual(
            [block["text"] for block in lesson["blocks"]],
            ["Recognized lesson", "Lesson body."],
        )

    def test_body_fallback_filters_noise_but_keeps_unknown_classes(self):
        lesson = self.extract_url_html(
            """
            <html><body>
                <header><p>Site header</p></header>
                <nav><p>Navigation menu</p></nav>
                <aside class="sidebar"><p>Sidebar content</p></aside>
                <div id="ad-banner"><p>Advertisement</p></div>
                <div class="cookie-consent"><p>Cookie settings</p></div>
                <section class="recommendation-list">
                    <p>Recommended courses</p>
                </section>
                <div class="lesson-panel-x9">
                    <h2>Course section</h2>
                    <p>Keep this lesson content.</p>
                </div>
                <footer><p>Site footer</p></footer>
            </body></html>
            """
        )

        text = "\n".join(block["text"] for block in lesson["blocks"])
        self.assertIn("Keep this lesson content.", text)
        self.assertIn("Course section", text)
        for unrelated in (
            "Site header",
            "Navigation menu",
            "Sidebar content",
            "Advertisement",
            "Cookie settings",
            "Recommended courses",
            "Site footer",
        ):
            self.assertNotIn(unrelated, text)

    def test_nested_blocks_do_not_repeat_parent_text(self):
        lesson = self.extract_url_html(
            """
            <article>
                <h2>Section heading</h2>
                <p>Lesson paragraph.</p>
                <ul>
                    <li><p>Outer item.</p>
                        <ul><li>Nested item.</li></ul>
                    </li>
                </ul>
                <blockquote><p>Quoted lesson text.</p></blockquote>
                <pre><code>  print("lesson")\n</code></pre>
                <table><tr><th>Topic</th><th>Value</th></tr></table>
            </article>
            """
        )

        self.assertEqual(
            [block["type"] for block in lesson["blocks"]],
            ["heading", "paragraph", "list_item", "list_item",
             "blockquote", "code", "table"],
        )
        self.assertEqual(
            [block["text"] for block in lesson["blocks"][:5]],
            [
                "Section heading",
                "Lesson paragraph.",
                "Outer item.",
                "Nested item.",
                "Quoted lesson text.",
            ],
        )
        self.assertEqual(lesson["blocks"][0]["level"], 2)
        self.assertEqual(lesson["blocks"][5]["text"], '  print("lesson")\n')
        self.assertEqual(
            lesson["blocks"][6]["data"],
            [["Topic", "Value"]],
        )

    def test_tables_keep_headers_empty_cells_caption_and_deduplicate(self):
        lesson = self.extract_url_html(
            """
            <article>
                <table>
                    <caption>Quarterly results</caption>
                    <thead>
                        <tr><td>Metric</td><td>Value</td><td>Notes</td></tr>
                    </thead>
                    <tbody>
                        <tr><td>Completion</td><td>90%</td><td></td></tr>
                        <tr><th scope="row">Average</th><td></td><td>stable</td></tr>
                    </tbody>
                </table>
                <table>
                    <caption>Quarterly results</caption>
                    <thead>
                        <tr><th>Metric</th><th>Value</th><th>Notes</th></tr>
                    </thead>
                    <tbody>
                        <tr><td>Completion</td><td>90%</td><td></td></tr>
                        <tr><th scope="row">Average</th><td></td><td>stable</td></tr>
                    </tbody>
                </table>
            </article>
            """
        )

        table_blocks = [
            block for block in lesson["blocks"]
            if block["type"] == "table"
        ]
        self.assertEqual(len(table_blocks), 1)
        table = table_blocks[0]
        self.assertEqual(
            table["data"],
            [
                ["Metric", "Value", "Notes"],
                ["Completion", "90%", ""],
                ["Average", "", "stable"],
            ],
        )
        self.assertEqual(
            table["header_cells"],
            [
                [True, True, True],
                [False, False, False],
                [True, False, False],
            ],
        )
        self.assertEqual(table["caption"], "Quarterly results")
        self.assertEqual(lesson["word_count"], 9)

    def test_code_blocks_preserve_whitespace_language_and_inline_code_stays_text(self):
        lesson = self.extract_url_html(
            """
            <article>
                <pre><code class="language-python">    # comment

    print({"value": 2})
</code></pre>
                <pre lang="JavaScript">const answer = 42;</pre>
                <p>Use <code>value = 1</code> inline in a paragraph.</p>
            </article>
            """
        )

        code_blocks = [
            block for block in lesson["blocks"]
            if block["type"] == "code"
        ]
        self.assertEqual(len(code_blocks), 2)
        self.assertEqual(code_blocks[0]["language"], "python")
        self.assertEqual(
            code_blocks[0]["text"],
            '    # comment\n\n    print({"value": 2})\n',
        )
        self.assertEqual(code_blocks[1]["language"], "javascript")
        self.assertEqual(code_blocks[1]["text"], "const answer = 42;")
        self.assertEqual(lesson["blocks"][2]["type"], "paragraph")
        self.assertEqual(
            lesson["blocks"][2]["text"],
            "Use value = 1 inline in a paragraph.",
        )

    def test_image_metadata_is_preserved_without_downloading(self):
        lesson = self.extract_url_html(
            """
            <article>
                <figure>
                    <img src="../images/diagram.png" alt="System diagram">
                    <figcaption>System overview</figcaption>
                </figure>
            </article>
            """
        )

        self.assertEqual(
            lesson["blocks"],
            [
                {
                    "type": "image",
                    "text": "System overview",
                    "data": {"src": "https://example.test/images/diagram.png"},
                    "source_url": "https://example.test/images/diagram.png",
                    "alt_text": "System diagram",
                    "alt": "System diagram",
                    "caption": "System overview",
                    "local_path": None,
                    "dimensions": {"width": None, "height": None},
                }
            ],
        )

    def test_lazy_image_metadata_resolves_and_decorative_images_are_ignored(self):
        lesson = self.extract_url_html(
            """
            <article>
                <img src="/assets/placeholder.gif"
                     data-src="../images/lesson-diagram.png"
                     alt="Lesson diagram" width="640" height="480">
                <img src="/assets/asset-2.png" alt="Course logo">
                <img src="/assets/pixel.gif" alt="" width="1" height="1">
                <img src="/assets/decoration.png" alt="">
            </article>
            """
        )

        self.assertEqual(len(lesson["blocks"]), 1)
        image = lesson["blocks"][0]
        self.assertEqual(
            image["source_url"],
            "https://example.test/images/lesson-diagram.png",
        )
        self.assertEqual(image["alt_text"], "Lesson diagram")
        self.assertEqual(image["dimensions"], {"width": 640, "height": 480})

    def test_browser_and_direct_extractors_share_image_block_structure(self):
        source_url = "https://example.test/images/diagram.png"
        page = FakePage(
            [
                {
                    "type": "image",
                    "text": "System overview",
                    "data": {"src": source_url},
                    "source_url": source_url,
                    "alt_text": "System diagram",
                    "alt": "System diagram",
                    "caption": "System overview",
                    "local_path": None,
                    "dimensions": {"width": 640, "height": 480},
                }
            ]
        )
        browser_lesson = extract_lesson(page)
        url_lesson = self.extract_url_html(
            """
            <article>
                <figure>
                    <img src="/images/diagram.png"
                         alt="System diagram" width="640" height="480">
                    <figcaption>System overview</figcaption>
                </figure>
            </article>
            """
        )

        self.assertEqual(browser_lesson["blocks"], url_lesson["blocks"])
        self.assertIn("source_url: sourceUrl", page.script)
        self.assertIn(
            "dimensions: {width: width, height: height}",
            page.script,
        )

    def test_captioned_image_is_preserved_even_if_alt_is_generic(self):
        lesson = self.extract_url_html(
            """
            <article>
                <figure>
                    <img src="/assets/asset-4.png" alt="Course logo">
                    <figcaption>
                        Example used to explain visual identity design.
                    </figcaption>
                </figure>
            </article>
            """
        )

        self.assertEqual(len(lesson["blocks"]), 1)
        self.assertEqual(
            lesson["blocks"][0]["caption"],
            "Example used to explain visual identity design.",
        )

    def test_extractors_reject_content_that_cleans_to_empty(self):
        with self.assertRaises(ValueError):
            self.extract_url_html(
                """
                <main>
                    <p> \t\n </p>
                    <table><tr><td> \t\n </td></tr></table>
                </main>
                """
            )

        with self.assertRaises(ValueError):
            extract_lesson(
                FakePage(
                    [{"type": "p", "text": " \t\n ", "data": None}]
                )
            )

    def test_browser_and_url_paths_return_the_shared_lesson_structure(self):
        raw_blocks = [
            {"type": "h2", "text": "Section", "data": None},
            {"type": "p", "text": "Lesson paragraph.", "data": None},
            {"type": "li", "text": "Lesson item.", "data": None},
        ]
        page = FakePage(raw_blocks)
        browser_lesson = extract_lesson(page)
        url_lesson = self.extract_url_html(
            """
            <article>
                <h2>Section</h2>
                <p>Lesson paragraph.</p>
                <ul><li>Lesson item.</li></ul>
            </article>
            """
        )

        expected_fields = {
            "title",
            "url",
            "extracted_at",
            "content_hash",
            "word_count",
            "blocks",
            "source_type",
        }
        self.assertEqual(set(browser_lesson), expected_fields)
        self.assertEqual(set(url_lesson), expected_fields)
        self.assertEqual(browser_lesson["source_type"], "edge_browser")
        self.assertEqual(url_lesson["source_type"], "direct_url")
        self.assertLess(page.script.index("'article'"), page.script.index("'main'"))
        self.assertIn("function hasOverlappingParent", page.script)
        self.assertEqual(browser_lesson["blocks"], url_lesson["blocks"])
        self.assertEqual(
            browser_lesson["content_hash"],
            url_lesson["content_hash"],
        )
        self.assertEqual(
            browser_lesson["word_count"],
            url_lesson["word_count"],
        )
        self.assertEqual(
            browser_lesson["content_hash"],
            calculate_content_hash(browser_lesson["blocks"]),
        )

    def test_browser_and_direct_paths_share_table_and_code_metadata(self):
        table_rows = [["Topic", "Value"], ["Blank cell", ""]]
        code_text = "    # keep spacing\n\n    print('ok')\n"
        page = FakePage(
            [
            {
                "type": "table",
                "text": "Topic | Value\nBlank cell |",
                "data": table_rows,
                "header_cells": [[True, True], [False, False]],
                "caption": "Lesson metrics",
            },
            {
                "type": "pre",
                "text": code_text,
                "data": None,
                "language": "python",
            },
            ]
        )
        browser_lesson = extract_lesson(page)
        url_lesson = self.extract_url_html(
            """
            <article>
            <table>
                <caption>Lesson metrics</caption>
                <thead><tr><th>Topic</th><th>Value</th></tr></thead>
                <tbody><tr><td>Blank cell</td><td></td></tr></tbody>
            </table>
            <pre><code class="language-python">    # keep spacing

    print('ok')
</code></pre>
            </article>
            """
        )

        self.assertEqual(browser_lesson["blocks"], url_lesson["blocks"])
        self.assertEqual(browser_lesson["word_count"], url_lesson["word_count"])
        self.assertEqual(
            browser_lesson["content_hash"],
            url_lesson["content_hash"],
        )
        self.assertIn("function codeLanguage(element)", page.script)
        self.assertIn("block.header_cells = headerCells", page.script)
        self.assertIn("return clone.textContent", page.script)


if __name__ == "__main__":
    unittest.main()
