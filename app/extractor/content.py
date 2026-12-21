
import re
import hashlib
from datetime import datetime, timezone


def extract_lesson(page):
    """
    Extract accessible learning content from the
    currently active browser page.
    """

    raw_content = page.evaluate("""
    () => {

        const root =
            document.querySelector('main') ||
            document.querySelector('article') ||
            document.querySelector('[role="main"]') ||
            document.body;

        const selectors = [
            'h1', 'h2', 'h3', 'h4',
            'p', 'li', 'blockquote',
            'pre', 'table'
        ];

        const elements = root.querySelectorAll(
            selectors.join(',')
        );

        const blocks = [];
        const seen = new Set();

        function isVisible(element) {
            const style = window.getComputedStyle(element);

            return (
                style.display !== 'none' &&
                style.visibility !== 'hidden' &&
                element.getClientRects().length > 0
            );
        }

        function cleanText(text) {
            return text
                .replace(/\\s+/g, ' ')
                .trim();
        }

        for (const element of elements) {

            if (!isVisible(element)) continue;

            const tag = element.tagName.toLowerCase();

            let block = {
                type: tag,
                text: '',
                data: null
            };

            if (tag === 'table') {

                const rows = Array.from(element.rows).map(
                    row => Array.from(row.cells).map(
                        cell => cleanText(cell.innerText)
                    )
                );

                if (!rows.length) continue;

                block.data = rows;
                block.text = rows
                    .map(row => row.join(' | '))
                    .join('\\n');

            } else {

                block.text = cleanText(element.innerText);

                if (tag === 'li') {
                    block.type = 'list_item';
                }

                if (tag === 'pre') {
                    block.text = element.innerText.trim();
                }
            }

            if (!block.text) continue;

            const key = block.type + ':' + block.text;

            if (seen.has(key)) continue;

            seen.add(key);
            blocks.push(block);
        }

        return {
            title: document.title,
            url: window.location.href,
            blocks: blocks
        };
    }
    """)

    if not raw_content:
        raise ValueError("No content could be extracted.")

    blocks = raw_content.get("blocks", [])

    if not blocks:
        raise ValueError(
            "No readable lesson content was found."
        )

    normalized_text = "\\n".join(
        block["text"] for block in blocks
    )

    content_hash = hashlib.sha256(
        normalized_text.encode("utf-8")
    ).hexdigest()

    return {
        "title": raw_content.get("title", "Untitled Lesson"),
        "url": raw_content.get("url", page.url),
        "extracted_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "content_hash": content_hash,
        "word_count": len(normalized_text.split()),
        "blocks": blocks
    }
