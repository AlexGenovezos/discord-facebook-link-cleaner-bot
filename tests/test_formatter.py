import unittest

from bot.formatter import format_clean_post


class FormatterTests(unittest.TestCase):
    def test_format_with_title(self) -> None:
        result = format_clean_post(
            "Parish Fish Fry Photos",
            "https://www.facebook.com/share/p/abc123/",
            "@alex",
        )
        self.assertEqual(
            result,
            "**Parish Fish Fry Photos**\nhttps://www.facebook.com/share/p/abc123/\nShared by @alex",
        )

    def test_format_fallback_title(self) -> None:
        result = format_clean_post("", "https://www.facebook.com/share/p/abc123/")
        self.assertEqual(result, "**Link**\nhttps://www.facebook.com/share/p/abc123/")

    def test_format_suppresses_link_preview(self) -> None:
        result = format_clean_post(
            "Honda Acty",
            "https://carfromjapan.com/x",
            "@alex",
            suppress_link_preview=True,
        )
        self.assertEqual(result, "**Honda Acty**\n<https://carfromjapan.com/x>\nShared by @alex")

    def test_format_marketplace_price(self) -> None:
        result = format_clean_post(
            "2001 Mazda MX-5", "https://www.facebook.com/marketplace/item/123/", "@alex",
            suppress_link_preview=True, price="$5,000 (seller description)",
        )
        self.assertEqual(result, "**2001 Mazda MX-5**\nPrice: $5,000 (seller description)\n"
                         "<https://www.facebook.com/marketplace/item/123/>\nShared by @alex")


if __name__ == "__main__":
    unittest.main()
