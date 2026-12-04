"""Unit-тесты логики бота: изолированные, без сети и Telegram (yt-dlp мокируется)."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
import yt_dlp

import bot
from bot import (
    CAPTION_LIMIT,
    COMMAND_USAGE,
    PRIVATE_DENIED,
    FileTooLargeError,
    build_opts,
    command_url,
    download_video,
    ensure_allowed,
    extract_url,
    final_path,
    format_candidates,
    is_allowed,
    make_caption,
    parse_allowed_ids,
)


class TestExtractUrl:
    def test_plainUrl_returnsIt(self):
        assert extract_url("https://youtu.be/abc") == "https://youtu.be/abc"

    def testurlInsideText_returnsFirstUrl(self):
        text = "смотри https://a.example/v?x=1 и ещё https://b.example/v"

        assert extract_url(text) == "https://a.example/v?x=1"

    def test_noUrl_returnsNone(self):
        assert extract_url("просто текст без ссылки") is None

    def test_noneText_returnsNone(self):
        assert extract_url(None) is None


class TestParseAllowedIds:
    def test_emptyString_returnsEmptySet(self):
        assert parse_allowed_ids("") == frozenset()

    def test_none_returnsEmptySet(self):
        assert parse_allowed_ids(None) == frozenset()

    def test_idsWithSpacesAndTrailingComma_returnsIds(self):
        assert parse_allowed_ids(" 111, 222 ,") == frozenset({111, 222})

    def test_nonNumericToken_raisesValueError(self):
        with pytest.raises(ValueError, match="invalid user id"):
            parse_allowed_ids("111,abc")


class TestIsAllowed:
    def test_emptyAllowlist_allowsEveryone(self):
        assert is_allowed(123, frozenset()) is True

    def test_listedUser_allowed(self):
        assert is_allowed(123, frozenset({123})) is True

    def test_unlistedUser_denied(self):
        assert is_allowed(999, frozenset({123})) is False

    def test_noUserWithAllowlist_denied(self):
        assert is_allowed(None, frozenset({123})) is False


class TestFormatCandidates:
    def test_default720_descendingFrom720(self):
        candidates = format_candidates(720)

        assert candidates == [
            "bv*[height<=720]+ba/b[height<=720]/b",
            "bv*[height<=480]+ba/b[height<=480]/b",
            "bv*[height<=360]+ba/b[height<=360]/b",
            "bv*[height<=240]+ba/b[height<=240]/b",
        ]

    def test_max1080_includes1080First(self):
        assert format_candidates(1080)[0] == "bv*[height<=1080]+ba/b[height<=1080]/b"

    def test_max360_skipsHigherQualities(self):
        assert format_candidates(360) == [
            "bv*[height<=360]+ba/b[height<=360]/b",
            "bv*[height<=240]+ba/b[height<=240]/b",
        ]

    def test_unusualMaxHeight_usesItAsIs(self):
        assert format_candidates(100) == ["bv*[height<=100]+ba/b[height<=100]/b"]


class TestBuildOpts:
    def test_baseOpts_containFormatAndOuttmpl(self, tmp_path):
        opts = build_opts("bv*[height<=720]+ba/b", tmp_path)

        assert opts["format"] == "bv*[height<=720]+ba/b"
        assert opts["outtmpl"] == str(tmp_path / "%(id)s.%(ext)s")
        assert opts["noplaylist"] is True
        assert opts["merge_output_format"] == "mp4"
        assert "cookiefile" not in opts

    def test_cookiesProvided_setsCookiefile(self, tmp_path):
        cookies = tmp_path / "cookies.txt"

        opts = build_opts("b", tmp_path, cookies)

        assert opts["cookiefile"] == str(cookies)


class TestFinalPath:
    def test_requestedDownloadExists_returnsIt(self, tmp_path):
        video = tmp_path / "video.mp4"
        video.write_bytes(b"data")
        info = {"requested_downloads": [{"filepath": str(video)}]}

        assert final_path(info, tmp_path) == video

    def test_filepathMissing_fallsBackToLargestFile(self, tmp_path):
        small = tmp_path / "small.mp4"
        small.write_bytes(b"x")
        large = tmp_path / "large.mp4"
        large.write_bytes(b"xxx")
        info = {"requested_downloads": [{"filepath": str(tmp_path / "gone.mp4")}]}

        assert final_path(info, tmp_path) == large

    def test_partialFiles_ignored(self, tmp_path):
        (tmp_path / "video.part").write_bytes(b"xxxxx")
        video = tmp_path / "video.mp4"
        video.write_bytes(b"x")

        assert final_path({}, tmp_path) == video

    def test_emptyDir_returnsNone(self, tmp_path):
        assert final_path({}, tmp_path) is None


class TestMakeCaption:
    def test_title_usedAsCaption(self):
        assert make_caption("  My video  ", "https://x") == "My video"

    def test_emptyTitle_fallsBackToUrl(self):
        assert make_caption(None, "https://x") == "https://x"

    def test_longTitle_truncatedToTelegramLimit(self):
        caption = make_caption("t" * 5000, "https://x")

        assert len(caption) == CAPTION_LIMIT


def ydl_factory_stub(workdir, sizes):
    """Фабрика-заглушка yt_dlp.YoutubeDL: на каждый вызов пишет файл заданного размера.

    sizes — список размеров в байтах по вызовам; None = файл не создан.
    Возвращает (factory, opts_calls) для проверок взаимодействий.
    """
    opts_calls = []

    def factory(opts):
        opts_calls.append(opts)
        call_no = len(opts_calls)
        size = sizes[call_no - 1]

        def extract_info(url, download):
            if size is None:
                return {}
            path = workdir / f"video{call_no}.mp4"
            path.write_bytes(b"x" * size)
            return {"title": f"Video {call_no}", "requested_downloads": [{"filepath": str(path)}]}

        ydl = MagicMock()
        ydl.extract_info.side_effect = extract_info
        context = MagicMock()
        context.__enter__.return_value = ydl
        context.__exit__.return_value = False
        return context

    return factory, opts_calls


class TestDownloadVideo:
    def test_happyPath_returnsFileAndTitle(self, tmp_path):
        factory, opts_calls = ydl_factory_stub(tmp_path, [100])

        path, title = download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

        assert path == tmp_path / "video1.mp4"
        assert title == "Video 1"
        assert len(opts_calls) == 1
        assert opts_calls[0]["format"] == "bv*[height<=720]+ba/b[height<=720]/b"

    def test_firstTooLarge_retriesAtLowerQuality(self, tmp_path):
        factory, opts_calls = ydl_factory_stub(tmp_path, [2000, 100])

        path, title = download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

        assert path == tmp_path / "video2.mp4"
        assert title == "Video 2"
        assert len(opts_calls) == 2
        assert opts_calls[1]["format"] == "bv*[height<=480]+ba/b[height<=480]/b"
        assert not (tmp_path / "video1.mp4").exists()

    def test_allAttemptsTooLarge_raisesFileTooLargeError(self, tmp_path):
        attempts = len(format_candidates(720))
        factory, opts_calls = ydl_factory_stub(tmp_path, [2000] * attempts)

        with pytest.raises(FileTooLargeError, match="минимальном качестве"):
            download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

        assert len(opts_calls) == attempts
        assert list(tmp_path.iterdir()) == []

    def test_noFileProduced_raisesDownloadError(self, tmp_path):
        factory, _ = ydl_factory_stub(tmp_path, [None])

        with pytest.raises(yt_dlp.utils.DownloadError):
            download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

    def test_cookiesPassedToEveryAttempt(self, tmp_path):
        cookies = tmp_path / "cookies.txt"
        cookies.write_text("# Netscape HTTP Cookie File")
        factory, opts_calls = ydl_factory_stub(tmp_path, [2000, 100])

        download_video("https://x/v", tmp_path, 720, 1000, cookies_file=cookies, ydl_factory=factory)

        assert all(opts["cookiefile"] == str(cookies) for opts in opts_calls)


class TestCommandUrl:
    def test_urlInArgs_returnsIt(self):
        assert command_url(["https://x/v"]) == "https://x/v"

    def test_urlAmongArgs_returnsFirstUrl(self):
        assert command_url(["смотри", "https://x/v", "https://y/v"]) == "https://x/v"

    def test_noArgsWithRepliedUrl_returnsRepliedUrl(self):
        assert command_url([], "вот https://x/v глянь") == "https://x/v"

    def test_argsTakePriorityOverReply(self):
        assert command_url(["https://x/v"], "https://y/v") == "https://x/v"

    def test_noUrlAnywhere_returnsNone(self):
        assert command_url([], "просто текст") is None

    def test_noArgsNoReply_returnsNone(self):
        assert command_url([]) is None


def make_update(user_id=123, text=None, replied=None):
    update = MagicMock()
    update.effective_user.id = user_id
    update.effective_message.text = text
    update.effective_message.reply_to_message = replied
    update.effective_message.reply_text = AsyncMock()
    return update


def make_context(args=(), allowed=frozenset()):
    context = MagicMock()
    context.args = list(args)
    context.bot_data = {"allowed": allowed}
    return context


def replied_message(text=None, caption=None):
    replied = MagicMock()
    replied.text = text
    replied.caption = caption
    return replied


class TestEnsureAllowed:
    def test_emptyAllowlist_allowsAndSaysNothing(self):
        update = make_update()

        allowed = asyncio.run(ensure_allowed(update, make_context()))

        assert allowed is True
        update.effective_message.reply_text.assert_not_awaited()

    def test_listedUser_allowed(self):
        update = make_update(user_id=123)

        allowed = asyncio.run(ensure_allowed(update, make_context(allowed=frozenset({123}))))

        assert allowed is True
        update.effective_message.reply_text.assert_not_awaited()

    def test_unlistedUser_deniedWithMessage(self):
        update = make_update(user_id=999)

        allowed = asyncio.run(ensure_allowed(update, make_context(allowed=frozenset({123}))))

        assert allowed is False
        update.effective_message.reply_text.assert_awaited_once_with(PRIVATE_DENIED)


class TestDownloadCommand:
    def test_unlistedUser_deniedWithoutDownload(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_send", pipeline)
        update = make_update(user_id=999)
        context = make_context(args=["https://x/v"], allowed=frozenset({123}))

        asyncio.run(bot.download_command(update, context))

        update.effective_message.reply_text.assert_awaited_once_with(PRIVATE_DENIED)
        pipeline.assert_not_awaited()

    def test_noUrl_repliesUsage(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_send", pipeline)
        update = make_update()

        asyncio.run(bot.download_command(update, make_context()))

        update.effective_message.reply_text.assert_awaited_once_with(COMMAND_USAGE)
        pipeline.assert_not_awaited()

    def test_urlInArgs_startsDownload(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_send", pipeline)
        update = make_update()
        context = make_context(args=["https://x/v"])

        asyncio.run(bot.download_command(update, context))

        pipeline.assert_awaited_once_with(update, context, "https://x/v")
        update.effective_message.reply_text.assert_not_awaited()

    def test_replyWithLink_startsDownload(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_send", pipeline)
        update = make_update(replied=replied_message(text="глянь https://x/v"))
        context = make_context()

        asyncio.run(bot.download_command(update, context))

        pipeline.assert_awaited_once_with(update, context, "https://x/v")

    def test_replyWithCaptionLink_startsDownload(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_send", pipeline)
        update = make_update(replied=replied_message(caption="https://x/v"))
        context = make_context()

        asyncio.run(bot.download_command(update, context))

        pipeline.assert_awaited_once_with(update, context, "https://x/v")


class TestHandleMessage:
    def test_unlistedUser_deniedWithoutDownload(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_send", pipeline)
        update = make_update(user_id=999, text="https://x/v")
        context = make_context(allowed=frozenset({123}))

        asyncio.run(bot.handle_message(update, context))

        update.effective_message.reply_text.assert_awaited_once_with(PRIVATE_DENIED)
        pipeline.assert_not_awaited()

    def test_noUrl_repliesHint(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_send", pipeline)
        update = make_update(text="привет")

        asyncio.run(bot.handle_message(update, make_context()))

        update.effective_message.reply_text.assert_awaited_once()
        assert "Пришли ссылку" in update.effective_message.reply_text.await_args.args[0]
        pipeline.assert_not_awaited()

    def test_url_startsDownload(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_send", pipeline)
        update = make_update(text="https://x/v")
        context = make_context()

        asyncio.run(bot.handle_message(update, context))

        pipeline.assert_awaited_once_with(update, context, "https://x/v")
        update.effective_message.reply_text.assert_not_awaited()
