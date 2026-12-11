"""Unit-тесты логики бота: изолированные, без сети и Telegram (yt-dlp мокируется)."""

import asyncio
from pathlib import Path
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
    LINK_DISABLED,
    LINK_USAGE,
    PRIVATE_DENIED,
    FileTooLargeError,
    available_heights,
    best_audio_size,
    build_ffmpeg_cmds,
    build_opts,
    choose_start_index,
    command_url,
    content_disposition,
    content_type_for,
    delete_command_message,
    download_video,
    ensure_allowed,
    estimate_height_size,
    evict_oldest,
    extract_url,
    final_path,
    format_candidates,
    find_cached,
    generate_media,
    handle_asset,
    handle_page,
    is_allowed,
    link_message,
    load_manifest,
    make_caption,
    make_token,
    manifest_path_of,
    normalize_url,
    parse_allowed_ids,
    parse_range,
    preview_names,
    requester_mention,
    resolve_base_url,
    save_manifest,
    schedule_redownload,
    store_video,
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


class TestManifest:
    def test_roundtrip_preservesData(self, tmp_path):
        path = manifest_path_of(tmp_path)
        data = {"tok": {"url": "https://x", "title": "Тест «кавычки»",
                        "filename": "tok.mp4", "size": 5, "created": 1.5}}

        save_manifest(path, data)

        assert load_manifest(path) == data

    def test_missingFile_returnsEmpty(self, tmp_path):
        assert load_manifest(manifest_path_of(tmp_path)) == {}

    def test_brokenJson_returnsEmpty(self, tmp_path):
        path = manifest_path_of(tmp_path)
        path.write_text("{не json", encoding="utf-8")

        assert load_manifest(path) == {}

    def test_jsonOfWrongType_returnsEmpty(self, tmp_path):
        path = manifest_path_of(tmp_path)
        path.write_text("[1, 2]", encoding="utf-8")

        assert load_manifest(path) == {}


class TestMakeToken:
    def test_tokensAreUniqueAndMatchPattern(self):
        tokens = {make_token() for _ in range(200)}

        assert len(tokens) == 200
        assert all(bot.TOKEN_RE.fullmatch(t) for t in tokens)


class TestResolveBaseUrl:
    def test_publicUrlWins(self):
        env = {"PUBLIC_BASE_URL": "https://files.example.com/dl/", "BOT_DOMAIN": "dl.example.com"}

        assert bot.resolve_base_url(env) == "https://files.example.com/dl"

    def test_noPublicUrl_derivedFromDomain(self):
        assert bot.resolve_base_url({"BOT_DOMAIN": "dl.example.com"}) == "https://dl.example.com/dl"

    def test_nothingSet_returnsEmpty(self):
        assert bot.resolve_base_url({"BOT_DOMAIN": "  ", "PUBLIC_BASE_URL": ""}) == ""


def stored_file(tmp_path, token, size, created, poster=None, preview=None):
    (tmp_path / f"{token}.mp4").write_bytes(b"x" * size)
    return {"url": "https://x/v", "title": token, "filename": f"{token}.mp4",
            "size": size, "created": created, "poster": poster, "preview": preview}


class TestEvictOldest:
    def test_noLimit_doesNothing(self, tmp_path):
        manifest = {"a": stored_file(tmp_path, "a", 100, 1)}

        assert evict_oldest(tmp_path, manifest, 0) == []
        assert (tmp_path / "a.mp4").is_file()

    def test_underLimit_removesNothing(self, tmp_path):
        manifest = {"a": stored_file(tmp_path, "a", 100, 1), "b": stored_file(tmp_path, "b", 100, 2)}

        assert evict_oldest(tmp_path, manifest, 1000) == []

    def test_overLimit_removesOldestFirst(self, tmp_path):
        manifest = {"b": stored_file(tmp_path, "b", 100, 2),
                    "a": stored_file(tmp_path, "a", 100, 1),
                    "c": stored_file(tmp_path, "c", 100, 3)}

        removed = evict_oldest(tmp_path, manifest, 250)

        assert removed == ["a"]
        assert not (tmp_path / "a.mp4").exists()
        assert (tmp_path / "b.mp4").is_file()
        assert (tmp_path / "c.mp4").is_file()

    def test_evictionKeepsManifestEntries_linksStayAlive(self, tmp_path):
        manifest = {"a": stored_file(tmp_path, "a", 100, 1), "b": stored_file(tmp_path, "b", 100, 2)}

        evict_oldest(tmp_path, manifest, 100)

        assert manifest["a"]["url"] == "https://x/v"

    def test_keepProtectsNewest(self, tmp_path):
        manifest = {"a": stored_file(tmp_path, "a", 100, 1), "b": stored_file(tmp_path, "b", 100, 2),
                    "c": stored_file(tmp_path, "c", 100, 3)}

        removed = evict_oldest(tmp_path, manifest, 50, keep="c")

        assert removed == ["a", "b"]
        assert (tmp_path / "c.mp4").is_file()

    def test_entriesWithoutFile_notCounted(self, tmp_path):
        manifest = {"a": stored_file(tmp_path, "a", 100, 1),
                    "ghost": {"url": "https://x/v", "filename": "ghost.mp4", "created": 0}}

        assert evict_oldest(tmp_path, manifest, 1000) == []

    def test_stopsAsSoonAsFits(self, tmp_path):
        manifest = {"a": stored_file(tmp_path, "a", 100, 1), "b": stored_file(tmp_path, "b", 100, 2),
                    "c": stored_file(tmp_path, "c", 100, 3)}

        removed = evict_oldest(tmp_path, manifest, 200)

        assert removed == ["a"]


def fake_downloader(suffix=".mp4", size=123, title="My video", error=None, workdirs=None):
    """Заглушка download_video: пишет файл в workdir, помня вызовы и каталоги."""
    calls = []

    def download(url, workdir, *args, **kwargs):
        calls.append((url, workdir, args, kwargs))
        if workdirs is not None:
            workdirs.append(Path(workdir))
        if error is not None:
            raise error
        path = Path(workdir) / f"video{suffix}"
        path.write_bytes(b"x" * size)
        return path, title

    return download, calls


class TestStoreVideo:
    @pytest.fixture(autouse=True)
    def _no_ffmpeg(self, monkeypatch):
        monkeypatch.setattr(bot, "generate_media", lambda *args: None)

    def test_happyPath_savesFileAndManifest(self, tmp_path, monkeypatch):
        download, _ = fake_downloader()
        monkeypatch.setattr(bot, "download_video", download)
        storage = tmp_path / "dl"

        token, entry = store_video("https://x/v", storage, 1080, 10**9)

        assert entry["filename"] == token + ".mp4"
        assert entry["url"] == "https://x/v"
        assert entry["title"] == "My video"
        assert entry["size"] == 123
        assert (storage / entry["filename"]).read_bytes() == b"x" * 123
        assert load_manifest(manifest_path_of(storage)) == {token: entry}

    def test_tempWorkdirAlwaysRemoved(self, tmp_path, monkeypatch):
        workdirs = []
        download, _ = fake_downloader(workdirs=workdirs)
        monkeypatch.setattr(bot, "download_video", download)

        store_video("https://x/v", tmp_path / "dl", 1080, 10**9)

        assert workdirs and all(not wd.exists() for wd in workdirs)

    def test_storageLimit_evictsOlderFileKeepsItsEntry(self, tmp_path, monkeypatch):
        download, _ = fake_downloader(size=100)
        monkeypatch.setattr(bot, "download_video", download)
        storage = tmp_path / "dl"
        first, _ = store_video("https://x/v", storage, 1080, 10**9, storage_limit_bytes=150)

        second, _ = store_video("https://x/w", storage, 1080, 10**9, storage_limit_bytes=150)

        assert not (storage / f"{first}.mp4").exists()
        assert (storage / f"{second}.mp4").is_file()
        index = load_manifest(manifest_path_of(storage))
        assert index[first]["url"] == "https://x/v"
        assert index[second]["url"] == "https://x/w"

    def test_existingToken_reusesLinkReplacesFile(self, tmp_path, monkeypatch):
        download, _ = fake_downloader(size=100)
        monkeypatch.setattr(bot, "download_video", download)
        storage = tmp_path / "dl"
        token, _ = store_video("https://x/v", storage, 1080, 10**9, token="tok1")

        same, entry = store_video("https://x/v", storage, 1080, 10**9, token="tok1",
                                 storage_limit_bytes=None)

        assert same == "tok1"
        assert entry["filename"] == "tok1.mp4"
        assert sorted(p.name for p in storage.iterdir()) == ["index.json", "tok1.mp4"]

    def test_newExtensionOldFileRemoved(self, tmp_path, monkeypatch):
        storage = tmp_path / "dl"
        mp4, _ = fake_downloader(suffix=".mp4")
        monkeypatch.setattr(bot, "download_video", mp4)
        store_video("https://x/v", storage, 1080, 10**9, token="tok1")
        mkv, _ = fake_downloader(suffix=".mkv")
        monkeypatch.setattr(bot, "download_video", mkv)

        _, entry = store_video("https://x/v", storage, 1080, 10**9, token="tok1")

        assert entry["filename"] == "tok1.mkv"
        assert not (storage / "tok1.mp4").exists()

    def test_downloadError_propagatesNothingStored(self, tmp_path, monkeypatch):
        boom = yt_dlp.utils.DownloadError("boom")
        download, _ = fake_downloader(error=boom)
        monkeypatch.setattr(bot, "download_video", download)

        with pytest.raises(yt_dlp.utils.DownloadError):
            store_video("https://x/v", tmp_path / "dl", 1080, 10**9)

        assert list((tmp_path / "dl").iterdir()) == []

    def test_cacheKey_derivedAndStored(self, tmp_path, monkeypatch):
        download, _ = fake_downloader()
        monkeypatch.setattr(bot, "download_video", download)

        _, entry = store_video("https://youtu.be/dQw4w9WgXcQ?si=x", tmp_path / "dl", 1080, 10**9)

        assert entry["key"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        assert entry["url"] == "https://youtu.be/dQw4w9WgXcQ?si=x"

    def test_explicitCacheKey_wins(self, tmp_path, monkeypatch):
        download, _ = fake_downloader()
        monkeypatch.setattr(bot, "download_video", download)

        _, entry = store_video("https://x/v", tmp_path / "dl", 1080, 10**9, cache_key="kustom")

        assert entry["key"] == "kustom"

    def test_generatedMedia_recordedInEntry(self, tmp_path, monkeypatch):
        storage = tmp_path / "dl"

        def fake_media(video_path, poster_path, preview_path, *args):
            Path(poster_path).write_bytes(b"jpg")
            Path(preview_path).write_bytes(b"mp4")

        download, _ = fake_downloader()
        monkeypatch.setattr(bot, "download_video", download)
        monkeypatch.setattr(bot, "generate_media", fake_media)

        token, entry = store_video("https://x/v", storage, 1080, 10**9)

        assert entry["poster"] == f"{token}.jpg"
        assert entry["preview"] == f"{token}.preview.mp4"
        assert load_manifest(manifest_path_of(storage)) == {token: entry}

    def test_oversizedPreview_dropped(self, tmp_path, monkeypatch):
        storage = tmp_path / "dl"

        def fake_media(video_path, poster_path, preview_path, *args):
            Path(poster_path).write_bytes(b"jpg")
            Path(preview_path).write_bytes(b"x" * 100)

        download, _ = fake_downloader()
        monkeypatch.setattr(bot, "download_video", download)
        monkeypatch.setattr(bot, "generate_media", fake_media)
        monkeypatch.setattr(bot, "PREVIEW_MAX_BYTES", 10)

        token, entry = store_video("https://x/v", storage, 1080, 10**9)

        assert entry["poster"] == f"{token}.jpg"
        assert entry["preview"] is None
        assert not (storage / f"{token}.preview.mp4").exists()


class TestGenerateMedia:
    def test_previewNames_derivedFromToken(self):
        assert preview_names("abc123") == ("abc123.jpg", "abc123.preview.mp4")

    def test_runsPosterAndPreviewCommands(self):
        calls = []

        def run(cmd, **kwargs):
            calls.append((cmd, kwargs))

        generate_media(Path("v.mp4"), Path("v.jpg"), Path("v.preview.mp4"), run=run)

        assert len(calls) == 2
        poster_cmd, poster_kwargs = calls[0]
        preview_cmd, preview_kwargs = calls[1]
        assert poster_cmd[0] == "ffmpeg" and "-frames:v" in poster_cmd
        assert poster_cmd[-1] == "v.jpg"
        assert preview_cmd[-1] == "v.preview.mp4"
        assert "-movflags" in preview_cmd and "+faststart" in preview_cmd
        assert f"-t" in preview_cmd and str(bot.PREVIEW_SECONDS) in preview_cmd
        assert all(kw["check"] is True and kw["timeout"] == bot.FFMPEG_TIMEOUT
                   for _, kw in calls)

    def test_ffmpegFailure_swallowed(self):
        def boom(cmd, **kwargs):
            raise FileNotFoundError("ffmpeg not installed")

        generate_media(Path("v.mp4"), Path("v.jpg"), Path("v.preview.mp4"), run=boom)

    def test_buildCmds_areTwoInvocations(self):
        cmds = build_ffmpeg_cmds("a.mp4", "a.jpg", "a.preview.mp4")

        assert len(cmds) == 2
        assert all(cmd[:4] == ["ffmpeg", "-hide_banner", "-loglevel", "error"] for cmd in cmds)


class TestParseRange:
    def test_noHeader_returnsNone(self):
        assert parse_range(None, 100) is None
        assert parse_range("", 100) is None

    def test_closedRange(self):
        assert parse_range("bytes=1-10", 100) == (1, 10)

    def test_openEndedRange(self):
        assert parse_range("bytes=40-", 100) == (40, 99)

    def test_suffixRange(self):
        assert parse_range("bytes=-30", 100) == (70, 99)

    def test_endBeyondSize_clamped(self):
        assert parse_range("bytes=0-9999", 100) == (0, 99)

    def test_singleByte(self):
        assert parse_range("bytes=5-5", 100) == (5, 5)

    def test_startBeyondSize_ignored(self):
        assert parse_range("bytes=200-", 100) is False

    def test_invertedRange_ignored(self):
        assert parse_range("bytes=50-10", 100) is False

    def test_multipleRanges_ignored(self):
        assert parse_range("bytes=0-1,4-5", 100) is False

    def test_wrongUnitOrGarbage_ignored(self):
        assert parse_range("items=0-1", 100) is False
        assert parse_range("bytes=abc", 100) is False
        assert parse_range("bytes=", 100) is False
        assert parse_range("bytes", 100) is False

    def test_zeroSizeFile_ignored(self):
        assert parse_range("bytes=0-", 0) is False


class TestFileHeaders:
    def test_knownExtensions(self):
        assert content_type_for("a.mp4") == "video/mp4"
        assert content_type_for("a.mkv") == "video/x-matroska"
        assert content_type_for("a.webm") == "video/webm"

    def test_unknownExtension_octetStream(self):
        assert content_type_for("a.foo") == "application/octet-stream"

    def test_unicodeTitle_encodedInFilenameStar(self):
        disposition = content_disposition("Тест ролика", ".mp4")

        assert disposition.startswith("attachment; filename=")
        assert "filename*=UTF-8''%D0%A2%D0%B5%D1%81%D1%82%20%D1%80%D0%BE%D0%BB%D0%B8%D0%BA%D0%B0.mp4" in disposition

    def test_pathSeparatorInTitle_sanitizedInFallback(self):
        disposition = content_disposition('a/b\\c:d?e"f', ".mp4")

        assert 'filename="a_b_c_d_e_f.mp4"' in disposition

    def test_emptyTitle_fallsBackToVideoName(self):
        assert "filename=\"video.mp4\"" in content_disposition(None, ".mp4")


class FakeStreamResponse:
    """Заглушка web.StreamResponse: пишет тело в buffer вместо сокета."""

    def __init__(self, status=200, headers=None):
        self.status = status
        self.headers = dict(headers or {})
        self.body = b""
        self.prepared = False

    async def prepare(self, request):
        self.prepared = True

    async def write(self, data):
        self.body += data

    async def write_eof(self):
        pass


def link_cfg(tmp_path, **overrides):
    cfg = {
        "download_dir": tmp_path,
        "semaphore": asyncio.Semaphore(2),
        "cookies": None,
        "link_max_height": 1080,
        "link_limit_bytes": 10**9,
        "storage_limit_bytes": 15 * 1024**3,
        "web_port": 8080,
        "base_url": "https://x/dl",
    }
    cfg.update(overrides)
    return cfg


def link_app(tmp_path, **overrides):
    return {"cfg": link_cfg(tmp_path, **overrides), "busy": set()}


def link_request(app, token="tok1234567890", name=None, headers=None, method="GET", query=None):
    request = MagicMock()
    request.method = method
    request.match_info = {"token": token, "name": name}
    request.headers = headers or {}
    request.query = query or {}
    request.app = app
    return request


class TestHandlePage:
    def test_malformedOrUnknownToken_404(self, tmp_path):
        app = link_app(tmp_path)

        assert asyncio.run(handle_page(link_request(app, token="x"))).status == 404
        assert asyncio.run(handle_page(link_request(app))).status == 404

    def test_readyVideo_pageCarriesOgTagsAndPlayer(self, tmp_path):
        save_manifest(manifest_path_of(tmp_path), {
            "tok1234567890": stored_file(tmp_path, "tok1234567890", 10, 1,
                                         poster="tok1234567890.jpg",
                                         preview="tok1234567890.preview.mp4"),
        })
        app = link_app(tmp_path)

        response = asyncio.run(handle_page(link_request(app)))

        assert response.status == 200
        assert response.content_type == "text/html"
        assert '<meta property="og:type" content="video.other">' in response.text
        assert 'content="https://x/dl/tok1234567890/tok1234567890.jpg"' in response.text
        assert 'content="https://x/dl/tok1234567890/tok1234567890.preview.mp4"' in response.text
        assert '<meta property="og:video:type" content="video/mp4">' in response.text
        assert f'<video controls preload="metadata" poster="https://x/dl/tok1234567890/tok1234567890.jpg" src="https://x/dl/tok1234567890/file"></video>' in response.text
        assert 'href="https://x/dl/tok1234567890/file?download=1"' in response.text

    def test_evictedFile_schedulesRedownloadAndAutoRefresh(self, tmp_path, monkeypatch):
        scheduled = []
        monkeypatch.setattr(bot, "schedule_redownload",
                            lambda app, token, url: scheduled.append((token, url)) or True)
        save_manifest(manifest_path_of(tmp_path), {"tok1234567890": {
            "url": "https://x/v", "title": "t", "filename": "tok1234567890.mp4",
            "size": 10, "created": 1,
        }})  # файла нет — вытеснен
        app = link_app(tmp_path)

        response = asyncio.run(handle_page(link_request(app)))

        assert response.status == 200
        assert 'http-equiv="refresh"' in response.text
        assert "og:video" not in response.text
        assert scheduled == [("tok1234567890", "https://x/v")]

    def test_titleInPage_escaped(self, tmp_path):
        save_manifest(manifest_path_of(tmp_path),
                      {"tok1234567890": stored_file(tmp_path, "tok1234567890", 10, 1)})
        app = link_app(tmp_path)
        save_manifest(manifest_path_of(tmp_path), {"tok1234567890": {
            **load_manifest(manifest_path_of(tmp_path))["tok1234567890"], "title": "a<b & c"}})

        response = asyncio.run(handle_page(link_request(app)))

        assert "a&lt;b &amp; c" in response.text


class TestHandleAsset:
    def test_unknownToken_404(self, tmp_path):
        app = link_app(tmp_path)

        response = asyncio.run(handle_asset(link_request(app, name="file")))

        assert response.status == 404

    def test_fileAlias_servesInlineOrDownload_withRanges(self, tmp_path, monkeypatch):
        monkeypatch.setattr(bot.web, "StreamResponse", FakeStreamResponse)
        save_manifest(manifest_path_of(tmp_path),
                      {"tok1234567890": stored_file(tmp_path, "tok1234567890", 10, 1)})
        (tmp_path / "tok1234567890.mp4").write_bytes(b"0123456789")
        app = link_app(tmp_path)

        inline = asyncio.run(handle_asset(link_request(app, name="file")))
        assert inline.status == 200
        assert inline.body == b"0123456789"
        assert inline.headers["Content-Disposition"].startswith("inline;")

        forced = asyncio.run(handle_asset(link_request(app, name="file", query={"download": "1"})))
        assert forced.headers["Content-Disposition"].startswith("attachment;")

        partial = asyncio.run(handle_asset(
            link_request(app, name="file", headers={"Range": "bytes=2-5"})))
        assert partial.status == 206
        assert partial.body == b"2345"
        assert partial.headers["Content-Range"] == "bytes 2-5/10"

    def test_unplayableContainer_pageFallsBackToDownloadLink(self, tmp_path):
        save_manifest(manifest_path_of(tmp_path), {"tok1234567890": {
            "url": "https://x/v", "title": "t", "filename": "tok1234567890.mkv",
            "size": 10, "created": 1,
        }})
        (tmp_path / "tok1234567890.mkv").write_bytes(b"0123456789")
        app = link_app(tmp_path)

        response = asyncio.run(handle_page(link_request(app)))

        assert "<video" not in response.text
        assert "Скачать полностью" in response.text

    def test_evictedFile_schedulesRedownload(self, tmp_path, monkeypatch):
        scheduled = []
        monkeypatch.setattr(bot, "schedule_redownload",
                            lambda app, token, url: scheduled.append((token, url)) or True)
        save_manifest(manifest_path_of(tmp_path),
                      {"tok1234567890": stored_file(tmp_path, "tok1234567890", 10, 1)})
        (tmp_path / "tok1234567890.mp4").unlink()
        app = link_app(tmp_path)

        response = asyncio.run(handle_asset(link_request(app, name="file")))

        assert response.content_type == "text/html"
        assert scheduled == [("tok1234567890", "https://x/v")]

    def test_preview_servedInline(self, tmp_path, monkeypatch):
        monkeypatch.setattr(bot.web, "StreamResponse", FakeStreamResponse)
        preview = "tok1234567890.preview.mp4"
        save_manifest(manifest_path_of(tmp_path),
                      {"tok1234567890": stored_file(tmp_path, "tok1234567890", 10, 1,
                                                    preview=preview)})
        (tmp_path / preview).write_bytes(b"pv")
        app = link_app(tmp_path)

        response = asyncio.run(handle_asset(link_request(app, name=preview)))

        assert response.status == 200
        assert response.body == b"pv"
        assert response.headers["Content-Disposition"].startswith("inline;")

    def test_headRequest_headersOnly(self, tmp_path, monkeypatch):
        monkeypatch.setattr(bot.web, "StreamResponse", FakeStreamResponse)
        save_manifest(manifest_path_of(tmp_path),
                      {"tok1234567890": stored_file(tmp_path, "tok1234567890", 10, 1)})
        (tmp_path / "tok1234567890.mp4").write_bytes(b"0123456789")
        app = link_app(tmp_path)

        response = asyncio.run(handle_asset(link_request(app, name="file", method="HEAD")))

        assert response.status == 200
        assert response.body == b""
        assert response.headers["Content-Length"] == "10"

    def test_forgottenName_404(self, tmp_path):
        save_manifest(manifest_path_of(tmp_path),
                      {"tok1234567890": stored_file(tmp_path, "tok1234567890", 10, 1)})
        app = link_app(tmp_path)

        response = asyncio.run(handle_asset(link_request(app, name="secret.txt")))

        assert response.status == 404


class TestScheduleRedownload:
    def spawn_recorder(self):
        spawned = []

        def spawn(coro):
            coro.close()
            spawned.append(coro)
            return MagicMock()

        return spawned, spawn

    def test_firstRequest_startsTask(self, tmp_path):
        spawned, spawn = self.spawn_recorder()
        app = link_app(tmp_path)

        started = schedule_redownload(app, "tok1", "https://x/v", spawn=spawn)

        assert started is True
        assert app["busy"] == {"tok1"}
        assert len(spawned) == 1

    def test_runningTask_notDuplicated(self, tmp_path):
        _, spawn = self.spawn_recorder()
        app = link_app(tmp_path)
        schedule_redownload(app, "tok1", "https://x/v", spawn=spawn)

        started = schedule_redownload(app, "tok1", "https://x/v", spawn=spawn)

        assert started is False

    def test_missingUrl_nothingToRedownload(self, tmp_path):
        spawned, spawn = self.spawn_recorder()
        app = link_app(tmp_path)

        started = schedule_redownload(app, "tok1", None, spawn=spawn)

        assert started is False
        assert spawned == []

    def test_redownload_storesWithOriginalTokenAndFreesBusy(self, tmp_path, monkeypatch):
        stored = []

        def fake_store(url, download_dir, max_height, limit_bytes, cookies_file=None,
                       token=None, storage_limit_bytes=None, ydl_factory=None):
            stored.append((url, token))
            return token, {}

        monkeypatch.setattr(bot, "store_video", fake_store)
        app = link_app(tmp_path)

        asyncio.run(bot._redownload(app, "tok1", "https://x/v"))

        assert stored == [("https://x/v", "tok1")]
        assert app["busy"] == set()

    def test_redownload_failure_freesBusy(self, tmp_path, monkeypatch):
        def failing_store(*args, **kwargs):
            raise yt_dlp.utils.DownloadError("boom")

        monkeypatch.setattr(bot, "store_video", failing_store)
        app = link_app(tmp_path)

        asyncio.run(bot._redownload(app, "tok1", "https://x/v"))

        assert app["busy"] == set()


class TestLinkMessage:
    def test_containsEscapedLinkTitleAndSize(self):
        entry = {"title": "Видео & <b>", "size": 5 * 1024 * 1024, "filename": "tok1.mp4"}

        text = link_message("https://x/dl/", "tok1", entry)

        assert '<a href="https://x/dl/tok1">Видео &amp; &lt;b&gt;</a>' in text
        assert "5 МБ" in text
        assert "⚡" not in text

    def test_note_appendedOnNewLine(self):
        entry = {"title": "t", "size": 1024, "filename": "tok1.mp4"}

        text = link_message("https://x/dl", "tok1", entry, note="⚡ Из кэша")

        assert text.endswith("\n⚡ Из кэша")

    def test_trailingSlashInBaseUrl_normalized(self):
        entry = {"title": "t", "size": 1024, "filename": "tok1.mp4"}

        assert "https://x/dl/tok1" in link_message("https://x/dl//", "tok1", entry)

    def test_missingTitle_fallsBackToVideoWord(self):
        entry = {"size": 1024, "filename": "tok1.mp4"}

        assert ">видео<" in link_message("https://x/dl", "tok1", entry)


class TestNormalizeUrl:
    YOUTUBE = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

    def test_watchVariants_allCollapseToCanonical(self):
        variants = [
            "https://youtu.be/dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ/?si=xyz",
            "https://m.youtube.com/watch?v=dQw4w9WgXcQ&feature=share",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDabc&t=100",
            "https://www.youtube.com/shorts/dQw4w9WgXcQ",
            "https://youtube.com/embed/dQw4w9WgXcQ?start=10",
            "https://music.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com/live/dQw4w9WgXcQ",
            "https://m.youtube-nocookie.com/embed/dQw4w9WgXcQ",
        ]

        assert [normalize_url(v) for v in variants] == [self.YOUTUBE] * len(variants)

    def test_differentVideoIds_differentKeys(self):
        assert normalize_url("https://youtu.be/aaaaaaaaaaa") != \
            normalize_url("https://youtu.be/bbbbbbbbbbb")

    def test_youtubeNotVideoUrl_genericRules(self):
        assert normalize_url("https://www.youtube.com/@chan/videos?si=x") == \
            "https://www.youtube.com/@chan/videos"

    def test_trackingAndFragment_stripped(self):
        assert normalize_url("https://Site.ru/Video/?utm_source=x&b=2&a=1#frag") == \
            "https://site.ru/Video?a=1&b=2"

    def test_paramOrderInsensitive(self):
        assert normalize_url("https://x/v?a=1&b=2") == normalize_url("https://x/v?b=2&a=1")

    def test_defaultPortsAndSlashes_dropped(self):
        assert normalize_url("https://host:443/v/") == "https://host/v"
        assert normalize_url("http://host:80/v") == "http://host/v"

    def test_customPort_preserved(self):
        assert normalize_url("http://host:8080/v/") == "http://host:8080/v"

    def test_pathCasePreserved(self):
        assert normalize_url("https://x/Video").endswith("/Video")

    def test_malformedInput_returnedAsIs(self):
        assert normalize_url("просто текст") == "просто текст"
        assert normalize_url("") == ""
        assert normalize_url(None) is None
        assert normalize_url("https://host:not-a-port/v") == "https://host:not-a-port/v"


class TestFindCached:
    def test_noManifest_returnsNone(self, tmp_path):
        assert find_cached(tmp_path, "https://x/v") is None

    def test_emptyUrl_returnsNone(self, tmp_path):
        save_manifest(manifest_path_of(tmp_path),
                      {"tok1": {"url": "https://x/v", "filename": "tok1.mp4", "created": 1}})

        assert find_cached(tmp_path, "") is None

    def test_otherUrl_returnsNone(self, tmp_path):
        save_manifest(manifest_path_of(tmp_path),
                      {"tok1": {"url": "https://x/v", "filename": "tok1.mp4", "created": 1}})

        assert find_cached(tmp_path, "https://x/other") is None

    def test_urlPresent_returnsTokenAndReady(self, tmp_path):
        save_manifest(manifest_path_of(tmp_path),
                      {"tok1": {"url": "https://x/v", "title": "t", "size": 10,
                                "filename": "tok1.mp4", "created": 1}})
        (tmp_path / "tok1.mp4").write_bytes(b"x" * 10)

        token, entry, ready = find_cached(tmp_path, "https://x/v")

        assert token == "tok1"
        assert entry["filename"] == "tok1.mp4"
        assert ready is True

    def test_evictedFile_returnsNotReady(self, tmp_path):
        save_manifest(manifest_path_of(tmp_path),
                      {"tok1": {"url": "https://x/v", "filename": "tok1.mp4", "created": 1}})

        _, _, ready = find_cached(tmp_path, "https://x/v")

        assert ready is False

    def test_duplicateUrls_prefersNewest(self, tmp_path):
        save_manifest(manifest_path_of(tmp_path), {
            "old": {"url": "https://x/v", "filename": "old.mp4", "created": 1},
            "new": {"url": "https://x/v", "filename": "new.mp4", "created": 5},
        })

        token, _, _ = find_cached(tmp_path, "https://x/v")

        assert token == "new"

    def test_canonicalKey_matchesLegacyEntryWithoutKeyField(self, tmp_path):
        # старые записи без поля key: сравнение по normalize_url(url)
        save_manifest(manifest_path_of(tmp_path), {"tok1": {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ&feature=share",
            "filename": "tok1.mp4", "created": 1,
        }})

        token, _, _ = find_cached(tmp_path, normalize_url("https://youtu.be/dQw4w9WgXcQ"))

        assert token == "tok1"

    def test_keyFieldWinsOverRawUrlField(self, tmp_path):
        save_manifest(manifest_path_of(tmp_path), {"tok1": {
            "url": "https://youtu.be/dQw4w9WgXcQ?si=x",
            "key": normalize_url("https://youtu.be/dQw4w9WgXcQ?si=x"),
            "filename": "tok1.mp4", "created": 1,
        }})

        token, _, _ = find_cached(tmp_path, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

        assert token == "tok1"


def make_link_env(tmp_path, monkeypatch, chat_type=ChatType.PRIVATE, user=None,
                   base_url="https://x/dl", store_error=None):
    """Изолированное окружение download_and_link: store_video мокируется."""
    entry = {"url": "https://x/v", "title": "My video", "filename": "tok1.mp4",
             "size": 1024, "created": 1.0}
    stored = []

    def fake_store(*args, **kwargs):
        stored.append((args, kwargs))
        if store_error is not None:
            raise store_error
        return "tok1", entry

    monkeypatch.setattr(bot, "store_video", fake_store)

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
    context = MagicMock()
    context.bot_data = {
        "allowed": frozenset(),
        "semaphore": asyncio.Semaphore(2),
        "base_url": base_url,
        "download_dir": tmp_path / "dl",
        "link_max_height": 1080,
        "link_limit_bytes": 10**9,
        "cookies": None,
        "storage_limit_bytes": 15 * 1024**3,
    }
    context.bot.id = 999
    context.bot.get_chat_member = AsyncMock(
        return_value=MagicMock(status=ChatMember.ADMINISTRATOR, can_delete_messages=True)
    )
    return update, context, msg, status, stored


class TestLinkCommand:
    def test_unlistedUser_deniedWithoutDownload(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_link", pipeline)
        update = make_update(user_id=999)
        context = make_context(args=["https://x/v"], allowed=frozenset({123}))

        asyncio.run(bot.link_command(update, context))

        update.effective_message.reply_text.assert_awaited_once_with(PRIVATE_DENIED)
        pipeline.assert_not_awaited()

    def test_noUrl_repliesUsage(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_link", pipeline)
        update = make_update()

        asyncio.run(bot.link_command(update, make_context()))

        update.effective_message.reply_text.assert_awaited_once_with(LINK_USAGE)
        pipeline.assert_not_awaited()

    def test_urlInArgs_startsLinkPipeline(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_link", pipeline)
        update = make_update()
        context = make_context(args=["https://x/v"])

        asyncio.run(bot.link_command(update, context))

        pipeline.assert_awaited_once_with(update, context, "https://x/v")

    def test_replyWithLink_startsLinkPipeline(self, monkeypatch):
        pipeline = AsyncMock()
        monkeypatch.setattr(bot, "download_and_link", pipeline)
        update = make_update(replied=replied_message(caption="глянь https://x/v"))
        context = make_context()

        asyncio.run(bot.link_command(update, context))

        pipeline.assert_awaited_once_with(update, context, "https://x/v")


class TestDownloadAndLink:
    def test_success_repliesLinkAndKeepsNothingSending(self, tmp_path, monkeypatch):
        update, context, msg, status, stored = make_link_env(tmp_path, monkeypatch)

        asyncio.run(bot.download_and_link(update, context, "https://x/v"))

        assert len(stored) == 1
        args, kwargs = stored[0]
        assert args[0] == "https://x/v"
        assert kwargs == {}
        text = status.edit_text.await_args.args[0]
        assert 'href="https://x/dl/tok1"' in text
        assert status.edit_text.await_args.kwargs["parse_mode"] == ParseMode.HTML

    def test_noBaseUrl_disabledBeforeAnyWork(self, tmp_path, monkeypatch):
        update, context, msg, status, stored = make_link_env(
            tmp_path, monkeypatch, base_url="")

        asyncio.run(bot.download_and_link(update, context, "https://x/v"))

        msg.reply_text.assert_awaited_once_with(LINK_DISABLED)
        assert stored == []

    def test_downloadError_reportsFailure(self, tmp_path, monkeypatch):
        update, context, msg, status, _ = make_link_env(
            tmp_path, monkeypatch, store_error=yt_dlp.utils.DownloadError("boom"))

        asyncio.run(bot.download_and_link(update, context, "https://x/v"))

        assert "Не удалось скачать видео" in status.edit_text.await_args.args[0]

    def test_fileTooLarge_passesMessage(self, tmp_path, monkeypatch):
        update, context, msg, status, _ = make_link_env(
            tmp_path, monkeypatch, store_error=FileTooLargeError("не влезет"))

        asyncio.run(bot.download_and_link(update, context, "https://x/v"))

        assert status.edit_text.await_args.args[0] == "не влезет"

    def test_groupWithDeleteRights_removesCommandMessage(self, tmp_path, monkeypatch):
        user = User(id=123, first_name="Ivan", is_bot=False, username="ivan")
        update, context, msg, status, _ = make_link_env(
            tmp_path, monkeypatch, chat_type=ChatType.GROUP, user=user)

        asyncio.run(bot.download_and_link(update, context, "https://x/v"))

        msg.delete.assert_awaited_once()

    def test_privateChat_noCommandDelete(self, tmp_path, monkeypatch):
        update, context, msg, status, _ = make_link_env(tmp_path, monkeypatch)

        asyncio.run(bot.download_and_link(update, context, "https://x/v"))

        context.bot.get_chat_member.assert_not_awaited()
        msg.delete.assert_not_awaited()

    def test_cacheHit_reusesLinkWithoutRedownload(self, tmp_path, monkeypatch):
        update, context, msg, status, stored = make_link_env(tmp_path, monkeypatch)
        storage = tmp_path / "dl"
        storage.mkdir()
        save_manifest(manifest_path_of(storage), {"tok1": {
            "url": "https://x/v", "title": "My video", "filename": "tok1.mp4",
            "size": 1024, "created": 1,
        }})
        (storage / "tok1.mp4").write_bytes(b"x" * 1024)

        asyncio.run(bot.download_and_link(update, context, "https://x/v"))

        assert stored == []
        text = status.edit_text.await_args.args[0]
        assert 'href="https://x/dl/tok1"' in text
        assert "Из кэша" in text

    def test_cacheHitEvicted_mentionsQueuedRedownload(self, tmp_path, monkeypatch):
        update, context, msg, status, stored = make_link_env(tmp_path, monkeypatch)
        storage = tmp_path / "dl"
        storage.mkdir()
        save_manifest(manifest_path_of(storage), {"tok1": {
            "url": "https://x/v", "title": "My video", "filename": "tok1.mp4",
            "size": 1024, "created": 1,
        }})  # файл вытеснен

        asyncio.run(bot.download_and_link(update, context, "https://x/v"))

        assert stored == []
        assert "докачается при открытии" in status.edit_text.await_args.args[0]

    def test_cacheHit_youtubeVariantLink(self, tmp_path, monkeypatch):
        update, context, msg, status, stored = make_link_env(tmp_path, monkeypatch)
        storage = tmp_path / "dl"
        storage.mkdir()
        save_manifest(manifest_path_of(storage), {"tok1": {
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "key": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "title": "My video", "filename": "tok1.mp4", "size": 1024, "created": 1,
        }})
        (storage / "tok1.mp4").write_bytes(b"x" * 1024)

        asyncio.run(bot.download_and_link(update, context, "https://youtu.be/dQw4w9WgXcQ?si=abc"))

        assert stored == []
        text = status.edit_text.await_args.args[0]
        assert "Из кэша" in text
        assert 'href="https://x/dl/tok1"' in text
