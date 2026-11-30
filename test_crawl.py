
import unittest

from crawl import (
    normalize_url,
    get_heading_from_html,
    get_first_paragraph_from_html,
    get_urls_from_html,
    get_images_from_html,
)


class TestCrawlBasics(unittest.TestCase):

    # URL normalization tests

    def test_normalize_url(self):
        self.assertEqual(
            normalize_url("https://www.boot.dev/blog/path"),
            "www.boot.dev/blog/path"
        )

    def test_remove_trailing_slash(self):
        self.assertEqual(
            normalize_url("https://www.boot.dev/blog/path/"),
            "www.boot.dev/blog/path"
        )

    def test_http_and_https(self):
        self.assertEqual(
            normalize_url("http://www.boot.dev/blog/path"),
            "www.boot.dev/blog/path"
        )

    # Heading extraction tests

    def test_get_heading_from_html_basic(self):
        html = "<h1>Test Title</h1>"
        self.assertEqual(get_heading_from_html(html), "Test Title")

    def test_get_heading_from_html_h2_fallback(self):
        html = "<h2>Fallback Title</h2>"
        self.assertEqual(get_heading_from_html(html), "Fallback Title")

    def test_get_heading_from_html_no_heading(self):
        html = "<p>No heading</p>"
        self.assertEqual(get_heading_from_html(html), "")

    # Paragraph extraction tests

    def test_get_first_paragraph_from_html_basic(self):
        html = "<p>First paragraph.</p><p>Second paragraph.</p>"
        self.assertEqual(
            get_first_paragraph_from_html(html),
            "First paragraph."
        )

    def test_get_first_paragraph_from_html_main_priority(self):
        html = """
        <body>
            <p>Outside paragraph.</p>
            <main><p>Main paragraph.</p></main>
        </body>
        """
        self.assertEqual(
            get_first_paragraph_from_html(html),
            "Main paragraph."
        )

    def test_get_first_paragraph_from_html_no_paragraph(self):
        html = "<h1>No paragraph</h1>"
        self.assertEqual(get_first_paragraph_from_html(html), "")

    # Link extraction tests

    def test_get_urls_from_html_absolute(self):
        base_url = "https://crawler-test.com"
        html = '<a href="https://crawler-test.com">Boot.dev</a>'

        actual = get_urls_from_html(html, base_url)
        expected = ["https://crawler-test.com"]

        self.assertEqual(actual, expected)

    def test_get_urls_from_html_relative(self):
        base_url = "https://crawler-test.com"
        html = '<a href="/about">About</a>'

        actual = get_urls_from_html(html, base_url)
        expected = ["https://crawler-test.com/about"]

        self.assertEqual(actual, expected)

    def test_get_urls_from_html_multiple(self):
        base_url = "https://crawler-test.com"
        html = """
        <a href="/about">About</a>
        <a href="/contact">Contact</a>
        <a href="https://google.com">Google</a>
        """

        actual = get_urls_from_html(html, base_url)
        expected = [
            "https://crawler-test.com/about",
            "https://crawler-test.com/contact",
            "https://google.com"
        ]

        self.assertEqual(actual, expected)

    def test_get_urls_from_html_missing_href(self):
        base_url = "https://crawler-test.com"
        html = """
        <a>Missing URL</a>
        <a href="/about">About</a>
        """

        actual = get_urls_from_html(html, base_url)
 
import unittest

from crawl import (
    normalize_url,
    get_heading_from_html,
    get_first_paragraph_from_html,
    get_urls_from_html,
    get_images_from_html,
    extract_page_data,
)


class TestCrawl(unittest.TestCase):

    # URL normalization tests

    def test_normalize_url(self):
        self.assertEqual(
            normalize_url("https://www.boot.dev/blog/path"),
            "www.boot.dev/blog/path"
        )

    def test_remove_trailing_slash(self):
        self.assertEqual(
            normalize_url("https://www.boot.dev/blog/path/"),
            "www.boot.dev/blog/path"
        )

    def test_http_and_https(self):
        self.assertEqual(
            normalize_url("http://www.boot.dev/blog/path"),
            "www.boot.dev/blog/path"
        )

    # Heading extraction tests

    def test_get_heading_from_html_basic(self):
        html = "<h1>Test Title</h1>"
        self.assertEqual(
            get_heading_from_html(html),
            "Test Title"
        )

    def test_get_heading_from_html_h2_fallback(self):
        html = "<h2>Fallback Title</h2>"
        self.assertEqual(
            get_heading_from_html(html),
            "Fallback Title"
        )

    def test_get_heading_from_html_no_heading(self):
        html = "<p>No heading</p>"
        self.assertEqual(
            get_heading_from_html(html),
            ""
        )

    # First paragraph extraction tests

    def test_get_first_paragraph_from_html_basic(self):
        html = "<p>First paragraph.</p><p>Second paragraph.</p>"
        self.assertEqual(
            get_first_paragraph_from_html(html),
            "First paragraph."
        )

    def test_get_first_paragraph_from_html_main_priority(self):
        html = """
        <body>
            <p>Outside paragraph.</p>
            <main>
                <p>Main paragraph.</p>
            </main>
        </body>
        """
        self.assertEqual(
            get_first_paragraph_from_html(html),
            "Main paragraph."
        )

    def test_get_first_paragraph_from_html_no_paragraph(self):
        html = "<h1>No paragraph</h1>"
        self.assertEqual(
            get_first_paragraph_from_html(html),
            ""
        )

    # Link extraction tests

    def test_get_urls_from_html_absolute(self):
        base_url = "https://crawler-test.com"
        html = '<a href="https://crawler-test.com">Boot.dev</a>'

        actual = get_urls_from_html(html, base_url)
        expected = ["https://crawler-test.com"]

        self.assertEqual(actual, expected)

    def test_get_urls_from_html_relative(self):
        base_url = "https://crawler-test.com"
        html = '<a href="/about">About</a>'

        actual = get_urls_from_html(html, base_url)
        expected = ["https://crawler-test.com/about"]

        self.assertEqual(actual, expected)

    def test_get_urls_from_html_multiple(self):
        base_url = "https://crawler-test.com"
        html = """
        <a href="/about">About</a>
        <a href="/contact">Contact</a>
        <a href="https://google.com">Google</a>
        """

        actual = get_urls_from_html(html, base_url)
        expected = [
            "https://crawler-test.com/about",
            "https://crawler-test.com/contact",
            "https://google.com",
        ]

        self.assertEqual(actual, expected)

    def test_get_urls_from_html_missing_href(self):
        base_url = "https://crawler-test.com"
        html = """
        <a>Missing URL</a>
        <a href="/about">About</a>
        """

        actual = get_urls_from_html(html, base_url)
        expected = ["https://crawler-test.com/about"]

        self.assertEqual(actual, expected)

    def test_get_urls_from_html_no_links(self):
        html = "<html><body><p>No links</p></body></html>"

        actual = get_urls_from_html(
            html,
            "https://crawler-test.com"
        )

        self.assertEqual(actual, [])

    # Image extraction tests

    def test_get_images_from_html_absolute(self):
        base_url = "https://crawler-test.com"
        html = '<img src="https://crawler-test.com/logo.png" alt="Logo">'

        actual = get_images_from_html(html, base_url)
        expected = ["https://crawler-test.com/logo.png"]

        self.assertEqual(actual, expected)

    def test_get_images_from_html_relative(self):
        base_url = "https://crawler-test.com"
        html = '<img src="/logo.png" alt="Logo">'

        actual = get_images_from_html(html, base_url)
        expected = ["https://crawler-test.com/logo.png"]

        self.assertEqual(actual, expected)

    def test_get_images_from_html_multiple(self):
        base_url = "https://crawler-test.com"
        html = """
        <img src="/logo.png">
        <img src="/banner.jpg">
        <img src="https://example.com/photo.png">
        """

        actual = get_images_from_html(html, base_url)
        expected = [
            "https://crawler-test.com/logo.png",
            "https://crawler-test.com/banner.jpg",
            "https://example.com/photo.png",
        ]

        self.assertEqual(actual, expected)

    def test_get_images_from_html_missing_src(self):
        base_url = "https://crawler-test.com"
        html = """
        <img alt="Missing source">
        <img src="/logo.png">
        """

        actual = get_images_from_html(html, base_url)
        expected = ["https://crawler-test.com/logo.png"]

        self.assertEqual(actual, expected)

    def test_get_images_from_html_no_images(self):
        html = "<html><body><p>No images</p></body></html>"

        actual = get_images_from_html(
            html,
            "https://crawler-test.com"
        )

        self.assertEqual(actual, [])

    # Page data extraction tests

    def test_extract_page_data_basic(self):
        input_url = "https://crawler-test.com"
        input_body = """
        <html><body>
            <h1>Test Title</h1>
            <p>This is the first paragraph.</p>
            <a href="/link1">Link 1</a>
            <img src="/image1.jpg" alt="Image 1">
        </body></html>
        """

        actual = extract_page_data(input_body, input_url)

        expected = {
            "url": "https://crawler-test.com",
            "heading": "Test Title",
            "first_paragraph": "This is the first paragraph.",
            "outgoing_links": [
                "https://crawler-test.com/link1"
            ],
            "image_urls": [
                "https://crawler-test.com/image1.jpg"
            ],
        }

        self.assertEqual(actual, expected)

    def test_extract_page_data_multiple_links_and_images(self):
        input_url = "https://crawler-test.com"
        input_body = """
        <html><body>
            <h1>Multiple Resources</h1>
            <p>Testing multiple resources.</p>
            <a href="/about">About</a>
            <a href="https://google.com">Google</a>
            <img src="/logo.png">
            <img src="/banner.jpg">
        </body></html>
        """

        actual = extract_page_data(input_body, input_url)

        expected = {
            "url": "https://crawler-test.com",
            "heading": "Multiple Resources",
            "first_paragraph": "Testing multiple resources.",
            "outgoing_links": [
                "https://crawler-test.com/about",
                "https://google.com",
            ],
            "image_urls": [
                "https://crawler-test.com/logo.png",
                "https://crawler-test.com/banner.jpg",
            ],
        }

        self.assertEqual(actual, expected)

    def test_extract_page_data_missing_content(self):
        input_url = "https://crawler-test.com"
        input_body = "<html><body></body></html>"

        actual = extract_page_data(input_body, input_url)

        expected = {
            "url": "https://crawler-test.com",
            "heading": "",
            "first_paragraph": "",
            "outgoing_links": [],
            "image_urls": [],
        }

        self.assertEqual(actual, expected)

    def test_extract_page_data_h2_fallback(self):
        input_url = "https://crawler-test.com"
        input_body = """
        <html><body>
            <h2>Fallback Heading</h2>
            <main><p>Main paragraph.</p></main>
        </body></html>
        """

        actual = extract_page_data(input_body, input_url)

        self.assertEqual(
            actual["heading"],
            "Fallback Heading"
        )

        self.assertEqual(
            actual["first_paragraph"],
            "Main paragraph."
        )


if __name__ == "__main__":
    unittest.main()

