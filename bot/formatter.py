def format_clean_post(
    title: str,
    clean_url: str,
    author_mention: str | None = None,
    suppress_link_preview: bool = False,
) -> str:
    """Build the cleaned repost message that the bot sends to the channel.

    Format:
        **Page Title**
        https://example.com/...
        Shared by @username

    With suppress_link_preview, the URL is wrapped in <...> so Discord doesn't
    unfurl it. Used when the bot attaches its own image embed instead.
    """
    attribution = f"\nShared by {author_mention}" if author_mention else ""
    link = f"<{clean_url}>" if suppress_link_preview else clean_url
    heading = title.strip() if title and title.strip() else "Link"
    return f"**{heading}**\n{link}{attribution}"
