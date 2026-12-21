
from app.extractor.url_extractor import (
    extract_from_url,
    validate_url
)


def main():
    url = input("Enter a public webpage URL: ").strip()

    if not validate_url(url):
        print("Invalid URL.")
        return

    try:
        lesson = extract_from_url(url)

        print("\nEXTRACTION SUCCESSFUL")
        print("---------------------")
        print("Title:", lesson["title"])
        print("URL:", lesson["url"])
        print("Words:", lesson["word_count"])
        print("Blocks:", len(lesson["blocks"]))

        print("\nFirst five extracted blocks:")

        for block in lesson["blocks"][:5]:
            print(f"\n[{block['type']}]")
            print(block["text"][:500])

    except Exception as error:
        print("\nEXTRACTION FAILED")
        print(error)


if __name__ == "__main__":
    main()
