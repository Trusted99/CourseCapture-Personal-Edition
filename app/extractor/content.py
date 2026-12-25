
import re

from app.extractor.lesson_schema import build_lesson


def extract_lesson(page):
    """
    Extract accessible learning content from the
    currently active browser page.
    """

    raw_content = page.evaluate("""
    () => {

        const courseraReadingRootSelector =
            '#main-container .rc-ReadingItem';
        const contentRootSelectors = [
            'article',
            'main',
            '[role="main"]',
            '[itemprop="articleBody"]',
            '[data-testid*="lesson-content" i]',
            '[data-testid*="course-content" i]',
            '[class*="lesson-content" i]',
            '[id*="lesson-content" i]',
            '[class*="course-content" i]',
            '[id*="course-content" i]',
            '[class*="learning-content" i]',
            '[id*="learning-content" i]',
            '[class*="lecture-content" i]',
            '[id*="lecture-content" i]'
        ];

        const excludedTags = new Set([
            'script', 'style', 'noscript', 'nav', 'footer',
            'aside', 'form', 'button', 'iframe',
            'input', 'select', 'textarea'
        ]);
        const excludedRoles = new Set([
            'navigation', 'banner', 'contentinfo', 'complementary',
            'menu', 'menubar', 'menuitem', 'toolbar', 'tablist',
            'progressbar', 'status'
        ]);
        const noiseMarker = /advert|cookie|consent|recommend|related|sidebar|promo|onetrust|sponsored|progress|complet(?:e|ed|ion)|feedback|(?:^|[-_])(?:menu|toolbar|control|course[-_]outline|lesson[-_]navigation)(?:[-_]|$)|(?:^|[-_])ads?(?:[-_]|$)/i;

        function isVisible(element) {
            const style = window.getComputedStyle(element);

            return (
                style.display !== 'none' &&
                style.visibility !== 'hidden' &&
                element.getClientRects().length > 0
            );
        }

        function hasNoiseMarker(element) {
            const values = [
                element.id,
                element.getAttribute('aria-label') || '',
                element.getAttribute('title') || '',
                element.getAttribute('data-testid') || '',
                ...Array.from(element.classList)
            ];

            return values.some(value => noiseMarker.test(value));
        }

        function isExcluded(element, root) {
            let current = element;

            while (current) {
                const tag = current.tagName.toLowerCase();
                const role = (current.getAttribute('role') || '').toLowerCase();

                if (
                    excludedTags.has(tag) ||
                    excludedRoles.has(role) ||
                    hasNoiseMarker(current)
                ) {
                    return true;
                }

                if (current === root) break;
                current = current.parentElement;
            }

            return false;
        }

        function hasVisibleContent(candidate) {
            const content = candidate.querySelectorAll(
                'p, li, blockquote, pre, table, img'
            );

            return Array.from(content).some(
                element => isVisible(element) &&
                    !isExcluded(element, candidate)
            );
        }

        function hasVisibleLessonContent(candidate) {
            const headings = candidate.querySelectorAll(
                'h1, h2, h3, h4, h5, h6'
            );

            return (
                Array.from(headings).some(
                    element => isVisible(element) &&
                        !isExcluded(element, candidate)
                ) &&
                hasVisibleContent(candidate)
            );
        }

        let root = null;
        const verifiedCourseraRoot = document.querySelector(
            courseraReadingRootSelector
        );
        if (
            verifiedCourseraRoot &&
            isVisible(verifiedCourseraRoot) &&
            !isExcluded(verifiedCourseraRoot, document.body) &&
            hasVisibleLessonContent(verifiedCourseraRoot) &&
            Array.from(
                verifiedCourseraRoot.querySelectorAll('h1')
            ).some(
                heading => isVisible(heading) &&
                    !isExcluded(heading, verifiedCourseraRoot)
            )
        ) {
            root = verifiedCourseraRoot;
        }

        if (!root) {
            const courseMainContainer = document.querySelector(
                '#main-container'
            );
            const lessonHeadings = courseMainContainer
                ? Array.from(courseMainContainer.querySelectorAll('h1'))
                    .filter(
                        heading => isVisible(heading) &&
                            !isExcluded(heading, courseMainContainer)
                    )
                : [];

            if (lessonHeadings.length === 1) {
                let candidate = lessonHeadings[0].parentElement;
                while (
                    candidate &&
                    candidate !== courseMainContainer
                ) {
                    if (
                        isVisible(candidate) &&
                        !isExcluded(candidate, document.body) &&
                        hasVisibleContent(candidate)
                    ) {
                        root = candidate;
                        break;
                    }
                    candidate = candidate.parentElement;
                }
            }
        }

        if (!root) {
            for (const selector of contentRootSelectors) {
                for (const candidate of document.querySelectorAll(selector)) {
                    if (
                        !isVisible(candidate) ||
                        isExcluded(candidate, document.body) ||
                        !hasVisibleContent(candidate)
                    ) {
                        continue;
                    }

                    root = candidate;
                    break;
                }

                if (root) break;
            }
        }

        if (!root) {
            return {
                error: (
                    'No reliable lesson content container was found. ' +
                    'Open a lesson with a visible article, main, or ' +
                    'verified Coursera Reading container and retry.'
                )
            };
        }

        const selectors = [
            'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
            'p', 'li', 'blockquote',
            'pre', 'table', 'img'
        ];

        const elements = root.querySelectorAll(selectors.join(','));

        const blocks = [];

        function cleanText(text) {
            return text
                .replace(/\\s+/g, ' ')
                .trim();
        }

        function hasOverlappingParent(element, tag) {
            let current = element.parentElement;

            while (current && root.contains(current)) {
                const parentTag = current.tagName.toLowerCase();

                if (parentTag === 'table' || parentTag === 'pre') {
                    return true;
                }

                if (
                    parentTag === 'li' &&
                    !['li', 'table', 'pre', 'blockquote', 'img'].includes(tag)
                ) {
                    return true;
                }

                if (
                    parentTag === 'blockquote' &&
                    !['blockquote', 'table', 'pre', 'li', 'img'].includes(tag)
                ) {
                    return true;
                }

                if (current === root) break;
                current = current.parentElement;
            }

            return false;
        }

        function textWithoutNestedBlocks(element) {
            const clone = element.cloneNode(true);

            clone.querySelectorAll(
                'ul, ol, pre, table, blockquote, button, input, select, ' +
                'textarea, [role="button"], [role="menu"], ' +
                '[role="menuitem"], [role="toolbar"], ' +
                '[role="progressbar"], [role="status"]'
            ).forEach(nested => nested.remove());

            return cleanText(clone.innerText);
        }

        function linksIn(element) {
            const seen = new Set();
            return Array.from(element.querySelectorAll('a[href]'))
                .filter(
                    anchor => isVisible(anchor) &&
                        !isExcluded(anchor, root)
                )
                .map(anchor => {
                    const text = cleanText(
                        anchor.innerText ||
                        anchor.getAttribute('aria-label') ||
                        ''
                    );
                    let url = null;
                    try {
                        url = new URL(
                            anchor.getAttribute('href'),
                            document.baseURI
                        ).href;
                    } catch (error) {
                        return null;
                    }
                    if (
                        !text ||
                        !url ||
                        !/^(https?:|mailto:)/i.test(url) ||
                        seen.has(url)
                    ) {
                        return null;
                    }
                    seen.add(url);
                    return {text: text, url: url};
                })
                .filter(Boolean);
        }

        function tableCaption(table) {
            const caption = Array.from(table.children).find(
                child => child.tagName.toLowerCase() === 'caption'
            );
            if (caption) return cleanText(caption.innerText);

            const figure = table.closest('figure');
            const figureCaption = figure
                ? figure.querySelector('figcaption')
                : null;
            return figureCaption ? cleanText(figureCaption.innerText) : '';
        }

        function codeLanguage(element) {
            const code = element.querySelector('code');
            const candidates = code ? [code, element] : [element];
            const attributes = [
                'data-code-language',
                'data-language',
                'data-lang',
                'language',
                'lang'
            ];
            const languageValue = /^[a-z0-9_+#.-]+$/i;
            const languageClass = /^(?:language|lang|highlight-source)-([a-z0-9_+#.-]+)$/i;

            for (const candidate of candidates) {
                for (const attribute of attributes) {
                    const value = candidate.getAttribute(attribute);
                    if (value) {
                        const trimmedValue = value.trim();
                        const classMatch = trimmedValue.match(languageClass);
                        if (classMatch) return classMatch[1].toLowerCase();
                        if (languageValue.test(trimmedValue)) {
                            return trimmedValue.toLowerCase();
                        }
                    }
                }

                for (const className of candidate.classList) {
                    const match = className.match(languageClass);
                    if (match) return match[1].toLowerCase();
                }
            }

            return null;
        }

        function codeText(element) {
            const clone = element.cloneNode(true);
            clone.querySelectorAll('br').forEach(lineBreak => {
                lineBreak.replaceWith(document.createTextNode('\\n'));
            });
            return clone.textContent;
        }

        function parseDimension(value) {
            const dimension = Number.parseInt(value || '', 10);
            return Number.isFinite(dimension) && dimension > 0
                ? dimension
                : null;
        }

        function isRelevantImage(element, alt, caption, figure, width, height, source) {
            const decorativeMarker = /\\b(?:logo|branding?|favicon|tracking|pixel|spacer|sprite)\\b/i;
            const genericAlt = /^(?:(?:site|company|brand|course|organization|university|application)\\s+)?(?:logo|icon|avatar|tracking pixel|spacer)$/i;
            const markers = [
                source || '',
                element.id,
                element.getAttribute('title') || '',
                ...Array.from(element.classList)
            ];

            if (markers.some(value => decorativeMarker.test(value))) {
                return false;
            }

            if (genericAlt.test(alt) && !caption) return false;
            if (width === 1 || height === 1) return false;

            const hasUsefulText = Boolean(alt || caption);
            if (
                width !== null &&
                height !== null &&
                width <= 24 &&
                height <= 24 &&
                !hasUsefulText
            ) {
                return false;
            }

            const decorativeRole = (
                element.getAttribute('role') === 'presentation' ||
                element.getAttribute('aria-hidden') === 'true'
            );
            if (decorativeRole && !caption) return false;

            return Boolean(alt || caption || figure);
        }

        for (const element of elements) {

            if (
                !isVisible(element) ||
                isExcluded(element, root)
            ) {
                continue;
            }

            const tag = element.tagName.toLowerCase();
            if (
                /^loading audio\\b/i.test(cleanText(element.innerText)) ||
                /^audio progress$/i.test(
                    element.getAttribute('aria-label') || ''
                )
            ) {
                continue;
            }

            if (hasOverlappingParent(element, tag)) continue;

            let block = {
                type: tag,
                text: '',
                data: null
            };

            if (tag === 'img') {
                const figure = element.closest('figure');
                const alt = cleanText(
                    element.getAttribute('alt') ||
                    element.getAttribute('aria-label') ||
                    ''
                );
                const captionElement = figure
                    ? figure.querySelector('figcaption')
                    : null;
                const caption = captionElement
                    ? cleanText(captionElement.innerText)
                    : '';
                const source = (
                    element.getAttribute('data-src') ||
                    element.getAttribute('data-original') ||
                    element.getAttribute('src') ||
                    element.currentSrc
                );
                let sourceUrl = source || null;
                if (source) {
                    try {
                        sourceUrl = new URL(source, document.baseURI).href;
                    } catch (error) {
                        sourceUrl = null;
                    }
                }
                const width = element.naturalWidth ||
                    parseDimension(element.getAttribute('width'));
                const height = element.naturalHeight ||
                    parseDimension(element.getAttribute('height'));

                if (!isRelevantImage(
                    element,
                    alt,
                    caption,
                    figure,
                    width,
                    height,
                    sourceUrl
                )) {
                    continue;
                }

                block = {
                    type: 'image',
                    text: caption || alt,
                    data: {src: sourceUrl},
                    source_url: sourceUrl,
                    alt_text: alt,
                    alt: alt,
                    caption: caption || null,
                    local_path: null,
                    dimensions: {width: width, height: height}
                };

            } else if (tag === 'table') {

                const rows = [];
                const headerCells = [];

                for (const row of element.querySelectorAll('tr')) {
                    if (row.closest('table') !== element) continue;

                    const cells = Array.from(row.cells);
                    const isHeaderRow = Boolean(row.closest('thead'));
                    rows.push(
                        cells.map(cell => cleanText(cell.innerText))
                    );
                    headerCells.push(
                        cells.map(
                            cell => (
                                isHeaderRow ||
                                cell.tagName.toLowerCase() === 'th' ||
                                Boolean(cell.getAttribute('scope'))
                            )
                        )
                    );
                }

                const caption = tableCaption(element);
                if (!rows.length && !caption) continue;

                block.data = rows;
                block.header_cells = headerCells;
                block.caption = caption || null;
                block.text = rows
                    .map(row => row.join(' | '))
                    .join('\\n');

            } else {

                if (tag === 'pre') {
                    block.text = codeText(element);
                    const language = codeLanguage(element);
                    if (language) block.language = language;
                } else {
                    block.text = (
                        tag === 'li' || tag === 'blockquote'
                            ? textWithoutNestedBlocks(element)
                            : cleanText(element.innerText)
                    );
                }

                if (tag === 'li') {
                    block.type = 'list_item';
                    const list = element.closest('ol, ul');
                    if (list && root.contains(list)) {
                        block.data = {
                            ordered: list.tagName.toLowerCase() === 'ol'
                        };
                    }
                }
            }

            if (!['pre', 'table', 'img'].includes(tag)) {
                const links = linksIn(element);
                if (links.length) {
                    if (
                        !block.data ||
                        typeof block.data !== 'object' ||
                        Array.isArray(block.data)
                    ) {
                        block.data = {};
                    }
                    block.data.links = links;
                }
            }

            if (!block.text.trim() && tag !== 'img') continue;

            blocks.push(block);
        }

        return {
            title: (
                Array.from(root.querySelectorAll('h1')).find(
                    heading => isVisible(heading) &&
                        !isExcluded(heading, root)
                )?.innerText.trim() || document.title
            ),
            url: window.location.href,
            blocks: blocks
        };
    }
    """)

    if not raw_content:
        raise ValueError("No content could be extracted.")

    if raw_content.get("error"):
        raise ValueError(raw_content["error"])

    blocks = raw_content.get("blocks", [])

    lesson = build_lesson(
        title=raw_content.get("title") or "Untitled Lesson",
        url=raw_content.get("url", page.url),
        blocks=blocks,
        source_type="edge_browser",
    )

    if not lesson["blocks"]:
        raise ValueError(
            "No readable lesson content was found."
        )

    return lesson
