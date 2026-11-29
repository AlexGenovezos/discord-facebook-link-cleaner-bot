import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

if 'discord' not in sys.modules:
    fake_abc = types.ModuleType('discord.abc')
    fake_abc.Messageable = type('Messageable', (), {})
    fake_abc.User = type('User', (), {})
    fake_discord = types.ModuleType('discord')
    fake_discord.abc = fake_abc
    fake_discord.Message = type('Message', (), {})
    fake_discord.Forbidden = Exception
    fake_discord.HTTPException = Exception
    fake_discord.Intents = lambda: types.SimpleNamespace(message_content=False)
    fake_discord.Client = lambda *args, **kwargs: None
    sys.modules['discord'] = fake_discord
    sys.modules['discord.abc'] = fake_abc

from bot import discord_client
from bot.metadata import PageMetadata


class DiscordClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_notify_processing_failure_sends_channel_message(self) -> None:
        channel = AsyncMock()
        author = MagicMock()
        author.mention = "@alex"
        error = ValueError("boom boom")
        logger = MagicMock()

        await discord_client._notify_processing_failure(channel, author, error, logger)

        channel.send.assert_awaited_once()
        sent_text = channel.send.call_args.args[0]
        self.assertIn("⚠️", sent_text)
        self.assertIn("@alex", sent_text)
        logger.warning.assert_not_called()

    async def test_notify_processing_failure_logs_when_send_fails(self) -> None:
        channel = AsyncMock()
        channel.send.side_effect = RuntimeError("send down")
        author = MagicMock()
        author.mention = "@alex"
        error = RuntimeError("boom")
        logger = MagicMock()

        await discord_client._notify_processing_failure(channel, author, error, logger)

        channel.send.assert_awaited_once()
        logger.warning.assert_called_once()


class _FakeClient:
    def __init__(self, *_, **__) -> None:
        self.user = None

    def event(self, coro):
        setattr(self, coro.__name__, coro)
        return coro


class _FakeEmbed:
    def __init__(self) -> None:
        self.image_url = None

    def set_image(self, *, url: str) -> "_FakeEmbed":
        self.image_url = url
        return self


class OnMessageTests(unittest.IsolatedAsyncioTestCase):
    URL = "https://carfromjapan.com/cheap-used-honda-acty-van-2000-for-sale-6afc0d8dc15b58c118a210c2"

    def _message(self) -> MagicMock:
        message = MagicMock()
        message.author.bot = False
        message.author.mention = "@alex"
        message.webhook_id = None
        message.channel.id = 42
        message.channel.send = AsyncMock()
        message.content = f"check this {self.URL}"
        return message

    async def _process(self, metadata: PageMetadata | None, embed_links: bool = True, url=None, previews=()) -> MagicMock:
        config = MagicMock(target_channel_id=42, delete_original=False, request_timeout=5, user_agent="t")
        message = self._message()
        if url:
            message.content = url
        message.embeds = list(previews)
        message.channel.permissions_for = MagicMock(return_value=MagicMock(embed_links=embed_links))
        with patch.object(discord_client.discord, "Client", _FakeClient, create=True), \
             patch.object(discord_client.discord, "Intents", MagicMock(), create=True), \
             patch.object(discord_client.discord, "Embed", _FakeEmbed, create=True), \
             patch.object(discord_client, "fetch_metadata", AsyncMock(return_value=metadata)):
            client = discord_client.create_client(config, MagicMock())
            await client.on_message(message)
        message.channel.send.assert_awaited_once()
        return message.channel.send

    async def test_sends_image_embed_and_wraps_link(self) -> None:
        send = await self._process(PageMetadata(title="2000 Honda Acty Van", image_url="https://img.test/car.jpg"))
        self.assertEqual(
            send.call_args.args[0],
            f"**2000 Honda Acty Van**\n<{self.URL}>\nShared by @alex",
        )
        self.assertEqual(send.call_args.kwargs["embed"].image_url, "https://img.test/car.jpg")
        self.assertNotIn("suppress_embeds", send.call_args.kwargs)

    async def test_without_image_suppresses_embeds_and_uses_fallback_label(self) -> None:
        send = await self._process(None)
        self.assertEqual(
            send.call_args.args[0],
            f"**Honda Acty Van 2000**\n{self.URL}\nShared by @alex",
        )
        self.assertEqual(send.call_args.kwargs, {"suppress_embeds": True})

    async def test_without_embed_links_permission_posts_text_only(self) -> None:
        send = await self._process(
            PageMetadata(title="2000 Honda Acty Van", image_url="https://img.test/car.jpg"),
            embed_links=False,
        )
        self.assertEqual(
            send.call_args.args[0],
            f"**2000 Honda Acty Van**\n{self.URL}\nShared by @alex",
        )
        self.assertEqual(send.call_args.kwargs, {"suppress_embeds": True})

    async def test_price_survives_with_and_without_preview_image(self) -> None:
        for image_url in ("https://img.test/car.jpg", None):
            send = await self._process(PageMetadata(title="Listing", image_url=image_url, price="$5,000"))
            self.assertIn("\nPrice: $5,000\n", send.call_args.args[0])

    async def test_retail_uses_existing_discord_preview_when_fetch_blocked(self) -> None:
        url = "https://www.amazon.com/dp/B0CM95RBLL?tag=tracking"
        preview = types.SimpleNamespace(
            url=url, title="Cordless Soldering Station",
            image=types.SimpleNamespace(url=None),
            thumbnail=types.SimpleNamespace(url="https://images.test/product.jpg"),
        )
        send = await self._process(None, url=url, previews=[preview])
        self.assertEqual(send.call_args.args[0], "**Cordless Soldering Station**\n"
                         "<https://www.amazon.com/dp/B0CM95RBLL>\nShared by @alex")
        self.assertEqual(send.call_args.kwargs["embed"].image_url, "https://images.test/product.jpg")

    async def test_retail_without_metadata_allows_discord_to_generate_preview(self) -> None:
        for url in ("https://www.amazon.com/dp/B0CM95RBLL", "https://www.bestbuy.com/site/tv/123.p"):
            send = await self._process(None, url=url)
            self.assertEqual(send.call_args.kwargs, {"suppress_embeds": False})
            self.assertIn(url, send.call_args.args[0])

    async def test_retail_does_not_reuse_another_products_preview(self) -> None:
        preview = types.SimpleNamespace(url="https://www.amazon.com/dp/B0007M6GGI")
        send = await self._process(None, url="https://www.amazon.com/dp/B0CM95RBLL", previews=[preview])
        self.assertEqual(send.call_args.kwargs, {"suppress_embeds": False})
        self.assertIn("Amazon Product B0CM95RBLL", send.call_args.args[0])
