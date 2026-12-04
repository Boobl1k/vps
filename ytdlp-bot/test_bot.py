"""Unit-тесты логики бота: изолированные, без сети и Telegram (yt-dlp мокируется)."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
import yt_dlp
from telegram import ChatMember, User
from telegram.constants import ChatType, ParseMode
from telegram.error import TelegramError

import bot
from bot import (
    CAPTION_LIMIT,
    COMMAND_USAGE,
    PRIVATE_DENIED,
    FileTooLargeError,
    available_heights,
    best_audio_size,
    build_opts,
    choose_start_index,
    command_url,
    delete_command_message,
    download_video,
    ensure_allowed,
    estimate_height_size,
    extract_url,
    final_path,
    format_candidates,
    is_allowed,
    make_caption,
    parse_allowed_ids,
    requester_mention,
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
    def test_descendingHeights_buildsSelectorPerHeight(self):
        candidates = format_candidates([720, 480, 360, 240])

        assert candidates == [
            "bv*[height<=720]+ba/b[height<=720]/b",
            "bv*[height<=480]+ba/b[height<=480]/b",
            "bv*[height<=360]+ba/b[height<=360]/b",
            "bv*[height<=240]+ba/b[height<=240]/b",
        ]

    def test_singleHeight_oneSelector(self):
        assert format_candidates([1080]) == ["bv*[height<=1080]+ba/b[height<=1080]/b"]

    def test_unusualHeight_usesItAsIs(self):
        assert format_candidates([144]) == ["bv*[height<=144]+ba/b[height<=144]/b"]

    def test_emptyHeights_returnsEmptyList(self):
        assert format_candidates([]) == []


def video_fmt(height, size=None, approx=None, acodec="none"):
    fmt = {"height": height, "vcodec": "avc1", "acodec": acodec}
    if size is not None:
        fmt["filesize"] = size
    if approx is not None:
        fmt["filesize_approx"] = approx
    return fmt


def audio_fmt(size=None, approx=None):
    fmt = {"height": None, "vcodec": "none", "acodec": "mp4a"}
    if size is not None:
        fmt["filesize"] = size
    if approx is not None:
        fmt["filesize_approx"] = approx
    return fmt


class TestAvailableHeights:
    def test_mixedFormats_returnsVideoHeightsDescending(self):
        info = {"formats": [
            video_fmt(480), audio_fmt(100), video_fmt(1080), video_fmt(720),
        ]}

        assert available_heights(info, 1080) == [1080, 720, 480]

    def test_maxHeight_capsHigherResolutions(self):
        info = {"formats": [video_fmt(1440), video_fmt(1080), video_fmt(720), video_fmt(360)]}

        assert available_heights(info, 720) == [720, 360]

    def test_duplicateHeights_deduplicated(self):
        info = {"formats": [video_fmt(720, 100), video_fmt(720, 200), video_fmt(480)]}

        assert available_heights(info, 720) == [720, 480]

    def test_audioOnlyAndStoryboards_excluded(self):
        info = {"formats": [
            audio_fmt(100),
            {"height": 1080, "vcodec": "none", "acodec": "none"},
            video_fmt(720),
        ]}

        assert available_heights(info, 1080) == [720]

    def test_formatsWithoutHeight_ignored(self):
        info = {"formats": [{"vcodec": "avc1", "acodec": "none"}, video_fmt(480)]}

        assert available_heights(info, 720) == [480]

    def test_noFormats_returnsEmpty(self):
        assert available_heights({}, 720) == []
        assert available_heights({"formats": []}, 720) == []

    def test_allHeightsAboveMax_returnsEmpty(self):
        info = {"formats": [video_fmt(1080), video_fmt(1440)]}

        assert available_heights(info, 720) == []


class TestBestAudioSize:
    def test_audioOnlyFormats_returnsLargest(self):
        info = {"formats": [audio_fmt(100), audio_fmt(300), video_fmt(720, 5000)]}

        assert best_audio_size(info) == 300

    def test_approxUsedWhenFilesizeMissing(self):
        info = {"formats": [audio_fmt(approx=250)]}

        assert best_audio_size(info) == 250

    def test_noAudioOnlyFormat_returnsZero(self):
        info = {"formats": [video_fmt(720, 5000, acodec="mp4a")]}

        assert best_audio_size(info) == 0

    def test_audioWithoutSize_returnsZero(self):
        info = {"formats": [audio_fmt()]}

        assert best_audio_size(info) == 0

    def test_noFormats_returnsZero(self):
        assert best_audio_size({}) == 0


class TestEstimateHeightSize:
    def test_videoOnlyPlusAudio_sumsSizes(self):
        info = {"formats": [video_fmt(720, 800), audio_fmt(200)]}

        assert estimate_height_size(info, 720, 200) == 1000

    def test_multipleVideoFormatsAtHeight_takesLargest(self):
        info = {"formats": [video_fmt(720, 800), video_fmt(720, 1200), audio_fmt(200)]}

        assert estimate_height_size(info, 720, 200) == 1400

    def test_combinedFormat_audioAlreadyIncluded(self):
        info = {"formats": [video_fmt(720, 1000, acodec="mp4a"), audio_fmt(200)]}

        assert estimate_height_size(info, 720, 200) == 1000

    def test_approxUsedWhenFilesizeMissing(self):
        info = {"formats": [video_fmt(720, approx=900), audio_fmt(approx=100)]}

        assert estimate_height_size(info, 720, 100) == 1000

    def test_videoSizeUnknown_returnsNone(self):
        info = {"formats": [video_fmt(720), audio_fmt(200)]}

        assert estimate_height_size(info, 720, 200) is None

    def test_noFormatAtHeight_returnsNone(self):
        info = {"formats": [video_fmt(480, 800)]}

        assert estimate_height_size(info, 720, 200) is None


class TestChooseStartIndex:
    def test_allFit_startsAtTop(self):
        info = {"formats": [video_fmt(720, 800), video_fmt(480, 400), audio_fmt(100)]}

        assert choose_start_index([720, 480], info, 1000) == 0

    def test_topTooBig_startsAtFirstFitting(self):
        info = {"formats": [video_fmt(720, 5000), video_fmt(480, 400), audio_fmt(100)]}

        assert choose_start_index([720, 480], info, 1000) == 1

    def test_unknownSize_notSkipped(self):
        info = {"formats": [video_fmt(720), video_fmt(480, 400), audio_fmt(100)]}

        assert choose_start_index([720, 480], info, 1000) == 0

    def test_allTooBig_startsAtLowest(self):
        info = {"formats": [video_fmt(720, 5000), video_fmt(480, 4000), audio_fmt(100)]}

        assert choose_start_index([720, 480], info, 1000) == 1

    def test_singleHeightTooBig_returnsZero(self):
        info = {"formats": [video_fmt(720, 5000), audio_fmt(100)]}

        assert choose_start_index([720], info, 1000) == 0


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

    def test_htmlSpecialCharsInTitle_escaped(self):
        assert make_caption("A < B & C", "https://x") == "A &lt; B &amp; C"

    def test_requester_appendedAfterBlankLine(self):
        assert make_caption("My video", "https://x", "@ivan") == "My video\n\n@ivan"

    def test_requesterHtmlLink_preservedAsIs(self):
        mention = '<a href="tg://user?id=123">Ivan</a>'

        assert make_caption("My video", "https://x", mention) == f"My video\n\n{mention}"

    def test_longTitleWithRequester_truncatedToFitLimit(self):
        caption = make_caption("t" * 5000, "https://x", "@ivan")

        assert len(caption) <= CAPTION_LIMIT
        assert caption.endswith("\n\n@ivan")


def ydl_factory_stub(workdir, sizes, formats=None):
    """Фабрика-заглушка yt_dlp.YoutubeDL.

    Вызов с download=False возвращает метаданные форматов (без файла).
    На каждый вызов с download=True пишет файл заданного размера.
    sizes — список размеров в байтах по вызовам download=True; None = файл не создан.
    Возвращает (factory, opts_calls) для проверок взаимодействий.
    """
    opts_calls = []
    download_no = 0

    def factory(opts):
        opts_calls.append(opts)

        def extract_info(url, download):
            nonlocal download_no
            if not download:
                return {"title": "Meta", "formats": formats or []}
            download_no += 1
            size = sizes[download_no - 1]
            if size is None:
                return {}
            path = workdir / f"video{download_no}.mp4"
            path.write_bytes(b"x" * size)
            return {"title": f"Video {download_no}", "requested_downloads": [{"filepath": str(path)}]}

        ydl = MagicMock()
        ydl.extract_info.side_effect = extract_info
        context = MagicMock()
        context.__enter__.return_value = ydl
        context.__exit__.return_value = False
        return context

    return factory, opts_calls


class TestDownloadVideo:
    def test_happyPath_returnsFileAndTitle(self, tmp_path):
        formats = [video_fmt(720, 800), video_fmt(480, 400), audio_fmt(100)]
        factory, opts_calls = ydl_factory_stub(tmp_path, [100], formats)

        path, title = download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

        assert path == tmp_path / "video1.mp4"
        assert title == "Video 1"
        assert len(opts_calls) == 2
        assert opts_calls[1]["format"] == "bv*[height<=720]+ba/b[height<=720]/b"

    def test_preselectSkipsTooBig_downloadsOnlyFittingQuality(self, tmp_path):
        formats = [video_fmt(720, 5000), video_fmt(480, 400), audio_fmt(100)]
        factory, opts_calls = ydl_factory_stub(tmp_path, [100], formats)

        path, title = download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

        assert path == tmp_path / "video1.mp4"
        assert len(opts_calls) == 2
        assert opts_calls[1]["format"] == "bv*[height<=480]+ba/b[height<=480]/b"

    def test_estimateWrong_stepsDownToActualFit(self, tmp_path):
        formats = [video_fmt(720, 800), video_fmt(480, 400), audio_fmt(100)]
        factory, opts_calls = ydl_factory_stub(tmp_path, [2000, 100], formats)

        path, title = download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

        assert path == tmp_path / "video2.mp4"
        assert title == "Video 2"
        assert len(opts_calls) == 3
        assert opts_calls[1]["format"] == "bv*[height<=720]+ba/b[height<=720]/b"
        assert opts_calls[2]["format"] == "bv*[height<=480]+ba/b[height<=480]/b"
        assert not (tmp_path / "video1.mp4").exists()

    def test_noEstimates_triesAllHeightsThenRaises(self, tmp_path):
        formats = [video_fmt(720), video_fmt(480), video_fmt(360), video_fmt(240)]
        factory, opts_calls = ydl_factory_stub(tmp_path, [2000] * 4, formats)

        with pytest.raises(FileTooLargeError, match="минимальном качестве"):
            download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

        assert len(opts_calls) == 5
        assert list(tmp_path.iterdir()) == []

    def test_allEstimatesTooBig_triesLowestThenRaises(self, tmp_path):
        formats = [video_fmt(720, 5000), video_fmt(480, 4000), audio_fmt(100)]
        factory, opts_calls = ydl_factory_stub(tmp_path, [2000], formats)

        with pytest.raises(FileTooLargeError, match="минимальном качестве"):
            download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

        assert len(opts_calls) == 2
        assert opts_calls[1]["format"] == "bv*[height<=480]+ba/b[height<=480]/b"
        assert list(tmp_path.iterdir()) == []

    def test_noFileProduced_raisesDownloadError(self, tmp_path):
        formats = [video_fmt(720, 800), audio_fmt(100)]
        factory, _ = ydl_factory_stub(tmp_path, [None], formats)

        with pytest.raises(yt_dlp.utils.DownloadError):
            download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

    def test_cookiesPassedToEveryAttempt(self, tmp_path):
        cookies = tmp_path / "cookies.txt"
        cookies.write_text("# Netscape HTTP Cookie File")
        formats = [video_fmt(720, 5000), video_fmt(480, 400), audio_fmt(100)]
        factory, opts_calls = ydl_factory_stub(tmp_path, [100], formats)

        download_video("https://x/v", tmp_path, 720, 1000, cookies_file=cookies, ydl_factory=factory)

        assert len(opts_calls) == 2
        assert all(opts["cookiefile"] == str(cookies) for opts in opts_calls)

    def test_noFormatsMetadata_fallsBackToMaxHeight(self, tmp_path):
        factory, opts_calls = ydl_factory_stub(tmp_path, [100], formats=[])

        path, _ = download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

        assert path == tmp_path / "video1.mp4"
        assert opts_calls[1]["format"] == "bv*[height<=720]+ba/b[height<=720]/b"

    def test_nonStandardResolution_usedFromActualFormats(self, tmp_path):
        formats = [video_fmt(720, 5000), video_fmt(144, 200), audio_fmt(50)]
        factory, opts_calls = ydl_factory_stub(tmp_path, [100], formats)

        download_video("https://x/v", tmp_path, 720, 1000, ydl_factory=factory)

        assert opts_calls[1]["format"] == "bv*[height<=144]+ba/b[height<=144]/b"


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


class TestRequesterMention:
    def test_userWithUsername_returnsAtTag(self):
        user = User(id=123, first_name="Ivan", is_bot=False, username="ivan")

        assert requester_mention(user) == "@ivan"

    def test_userWithoutUsername_returnsHtmlMention(self):
        user = User(id=123, first_name="Ivan", last_name="Petrov", is_bot=False)

        assert requester_mention(user) == '<a href="tg://user?id=123">Ivan Petrov</a>'

    def test_nameWithHtmlChars_escapedInMention(self):
        user = User(id=123, first_name="A<B", is_bot=False)

        assert requester_mention(user) == '<a href="tg://user?id=123">A&lt;B</a>'

    def test_noneUser_returnsNone(self):
        assert requester_mention(None) is None


class TestDeleteCommandMessage:
    def make_msg(self, chat_type=ChatType.GROUP):
        msg = MagicMock()
        msg.chat.type = chat_type
        msg.chat_id = -100
        msg.delete = AsyncMock()
        return msg

    def make_bot(self, member):
        telegram_bot = MagicMock()
        telegram_bot.id = 999
        telegram_bot.get_chat_member = AsyncMock(return_value=member)
        return telegram_bot

    def test_privateChat_doesNothing(self):
        msg = self.make_msg(ChatType.PRIVATE)
        telegram_bot = self.make_bot(MagicMock())

        asyncio.run(delete_command_message(telegram_bot, msg))

        telegram_bot.get_chat_member.assert_not_awaited()
        msg.delete.assert_not_awaited()

    def test_adminWithDeleteRight_deletesMessage(self):
        msg = self.make_msg()
        member = MagicMock(status=ChatMember.ADMINISTRATOR, can_delete_messages=True)
        telegram_bot = self.make_bot(member)

        asyncio.run(delete_command_message(telegram_bot, msg))

        telegram_bot.get_chat_member.assert_awaited_once_with(-100, 999)
        msg.delete.assert_awaited_once()

    def test_adminWithoutDeleteRight_keepsMessage(self):
        msg = self.make_msg()
        member = MagicMock(status=ChatMember.ADMINISTRATOR, can_delete_messages=False)
        telegram_bot = self.make_bot(member)

        asyncio.run(delete_command_message(telegram_bot, msg))

        msg.delete.assert_not_awaited()

    def test_owner_deletesMessage(self):
        msg = self.make_msg()
        telegram_bot = self.make_bot(MagicMock(status=ChatMember.OWNER))

        asyncio.run(delete_command_message(telegram_bot, msg))

        msg.delete.assert_awaited_once()

    def test_regularMember_keepsMessage(self):
        msg = self.make_msg()
        telegram_bot = self.make_bot(MagicMock(status=ChatMember.MEMBER))

        asyncio.run(delete_command_message(telegram_bot, msg))

        msg.delete.assert_not_awaited()

    def test_getChatMemberFails_swallowsError(self):
        msg = self.make_msg()
        telegram_bot = self.make_bot(MagicMock())
        telegram_bot.get_chat_member = AsyncMock(side_effect=TelegramError("boom"))

        asyncio.run(delete_command_message(telegram_bot, msg))

        msg.delete.assert_not_awaited()

    def test_deleteFails_swallowsError(self):
        msg = self.make_msg()
        msg.delete = AsyncMock(side_effect=TelegramError("can't delete"))
        telegram_bot = self.make_bot(MagicMock(status=ChatMember.OWNER))

        asyncio.run(delete_command_message(telegram_bot, msg))

        msg.delete.assert_awaited_once()


def make_pipeline_env(tmp_path, monkeypatch, chat_type=ChatType.PRIVATE, user=None,
                      suffix=".mp4", download_error=None):
    """Изолированное окружение download_and_send: yt-dlp мокируется, удаление — реальное."""
    video = tmp_path / f"video{suffix}"
    video.write_bytes(b"data")

    def fake_download(*args, **kwargs):
        if download_error is not None:
            raise download_error
        return video, "My video"

    monkeypatch.setattr(bot, "download_video", fake_download)

    update = MagicMock()
    update.effective_user = user
    msg = update.effective_message
    msg.chat.type = chat_type
    msg.chat_id = -100
    msg.delete = AsyncMock()
    status = MagicMock()
    status.edit_text = AsyncMock()
    status.delete = AsyncMock()
    msg.reply_text = AsyncMock(return_value=status)
    msg.reply_video = AsyncMock()
    msg.reply_document = AsyncMock()
    context = MagicMock()
    context.bot_data = {
        "allowed": frozenset(),
        "max_height": 720,
        "limit_bytes": 1000,
        "cookies": None,
        "semaphore": asyncio.Semaphore(2),
    }
    context.bot.id = 999
    context.bot.get_chat_member = AsyncMock(
        return_value=MagicMock(status=ChatMember.ADMINISTRATOR, can_delete_messages=True)
    )
    return update, context, msg, status


class TestDownloadAndSend:
    def test_groupWithUsername_addsTagAndDeletesCommand(self, tmp_path, monkeypatch):
        user = User(id=123, first_name="Ivan", is_bot=False, username="ivan")
        update, context, msg, status = make_pipeline_env(
            tmp_path, monkeypatch, chat_type=ChatType.GROUP, user=user)

        asyncio.run(bot.download_and_send(update, context, "https://x/v"))

        msg.reply_video.assert_awaited_once()
        kwargs = msg.reply_video.await_args.kwargs
        assert kwargs["caption"] == "My video\n\n@ivan"
        assert kwargs["parse_mode"] == ParseMode.HTML
        status.delete.assert_awaited_once()
        context.bot.get_chat_member.assert_awaited_once_with(-100, 999)
        msg.delete.assert_awaited_once()

    def test_groupWithoutUsername_addsMentionLink(self, tmp_path, monkeypatch):
        user = User(id=123, first_name="Ivan", is_bot=False)
        update, context, msg, status = make_pipeline_env(
            tmp_path, monkeypatch, chat_type=ChatType.SUPERGROUP, user=user)

        asyncio.run(bot.download_and_send(update, context, "https://x/v"))

        caption = msg.reply_video.await_args.kwargs["caption"]
        assert caption == 'My video\n\n<a href="tg://user?id=123">Ivan</a>'
        msg.delete.assert_awaited_once()

    def test_privateChat_noTagAndNoDelete(self, tmp_path, monkeypatch):
        user = User(id=123, first_name="Ivan", is_bot=False, username="ivan")
        update, context, msg, status = make_pipeline_env(
            tmp_path, monkeypatch, chat_type=ChatType.PRIVATE, user=user)

        asyncio.run(bot.download_and_send(update, context, "https://x/v"))

        assert msg.reply_video.await_args.kwargs["caption"] == "My video"
        context.bot.get_chat_member.assert_not_awaited()
        msg.delete.assert_not_awaited()

    def test_nonMp4_sentAsDocumentWithHtmlCaption(self, tmp_path, monkeypatch):
        user = User(id=123, first_name="Ivan", is_bot=False, username="ivan")
        update, context, msg, status = make_pipeline_env(
            tmp_path, monkeypatch, chat_type=ChatType.GROUP, user=user, suffix=".mkv")

        asyncio.run(bot.download_and_send(update, context, "https://x/v"))

        msg.reply_video.assert_not_awaited()
        msg.reply_document.assert_awaited_once()
        kwargs = msg.reply_document.await_args.kwargs
        assert kwargs["caption"] == "My video\n\n@ivan"
        assert kwargs["parse_mode"] == ParseMode.HTML
        msg.delete.assert_awaited_once()

    def test_downloadError_keepsCommandAndReportsError(self, tmp_path, monkeypatch):
        update, context, msg, status = make_pipeline_env(
            tmp_path, monkeypatch, chat_type=ChatType.GROUP,
            download_error=yt_dlp.utils.DownloadError("boom"))

        asyncio.run(bot.download_and_send(update, context, "https://x/v"))

        msg.reply_video.assert_not_awaited()
        msg.delete.assert_not_awaited()
        status.edit_text.assert_awaited_once()
        assert "Не удалось скачать видео" in status.edit_text.await_args.args[0]

    def test_fileTooLarge_keepsCommand(self, tmp_path, monkeypatch):
        update, context, msg, status = make_pipeline_env(
            tmp_path, monkeypatch, chat_type=ChatType.GROUP,
            download_error=FileTooLargeError("слишком большое"))

        asyncio.run(bot.download_and_send(update, context, "https://x/v"))

        msg.delete.assert_not_awaited()
        status.edit_text.assert_awaited_once_with("слишком большое")
