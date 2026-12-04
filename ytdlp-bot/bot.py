"""Простой Telegram-бот: скачивает видео через yt-dlp и присылает его в чат."""

import asyncio
import html
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path

import yt_dlp
from telegram import ChatMember, Update
from telegram.constants import ChatType, ParseMode
from telegram.error import TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("ytdlp-bot")

URL_RE = re.compile(r"https?://\S+")
CAPTION_LIMIT = 1024
# Telegram Bot API принимает файлы до 50 МБ — берём с запасом.
DEFAULT_LIMIT_MB = 48
MAX_PARALLEL_JOBS = 2


class FileTooLargeError(Exception):
    """Видео не влезает в лимит даже на минимальном качестве."""


def extract_url(text):
    match = URL_RE.search(text or "")
    return match.group(0) if match else None


def parse_allowed_ids(raw):
    ids = set()
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit():
            raise ValueError(f"invalid user id: {part!r}")
        ids.add(int(part))
    return frozenset(ids)


def is_allowed(user_id, allowed):
    return not allowed or user_id in allowed


def format_candidates(heights):
    """Селекторы yt-dlp от лучшего качества к худшему по списку фактических высот."""
    return [f"bv*[height<={h}]+ba/b[height<={h}]/b" for h in heights]


def available_heights(info, max_height):
    """Фактические разрешения видео (по убыванию), не выше max_height."""
    heights = {
        f["height"] for f in info.get("formats") or []
        if f.get("height") and f.get("vcodec") != "none"
    }
    return sorted((h for h in heights if h <= max_height), reverse=True)


def _fmt_size(fmt):
    """Размер формата: точный filesize, иначе оценка filesize_approx, иначе None."""
    return fmt.get("filesize") or fmt.get("filesize_approx")


def best_audio_size(info):
    """Размер лучшего отдельного аудио-формата; 0, если аудио только внутри видео."""
    sizes = [
        _fmt_size(f) for f in info.get("formats") or []
        if f.get("acodec") != "none" and f.get("vcodec") == "none"
    ]
    sizes = [s for s in sizes if s]
    return max(sizes) if sizes else 0


def estimate_height_size(info, height, audio_size):
    """Оценка размера видео+аудио для порога height; None, если размер видео неизвестен."""
    formats = info.get("formats") or []
    video_only = [
        _fmt_size(f) for f in formats
        if f.get("height") == height and f.get("vcodec") != "none" and f.get("acodec") == "none"
    ]
    video_only = [s for s in video_only if s]
    if video_only:
        return max(video_only) + audio_size
    combined = [
        _fmt_size(f) for f in formats
        if f.get("height") == height and f.get("vcodec") != "none" and f.get("acodec") != "none"
    ]
    combined = [s for s in combined if s]
    return max(combined) if combined else None


def choose_start_index(heights, info, limit_bytes):
    """Индекс самого высокого качества, которое по оценке влезает в лимит.

    Неизвестный размер (None) не отсекается — такое качество пробуем. Если все
    оценки больше лимита, начинаем с самого низкого (оценка может быть неточной).
    """
    audio_size = best_audio_size(info)
    for i, height in enumerate(heights):
        estimate = estimate_height_size(info, height, audio_size)
        if estimate is None or estimate <= limit_bytes:
            return i
    return len(heights) - 1


def build_opts(fmt, workdir, cookies_file=None):
    opts = {
        "format": fmt,
        "outtmpl": str(Path(workdir) / "%(id)s.%(ext)s"),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "retries": 3,
    }
    if cookies_file:
        opts["cookiefile"] = str(cookies_file)
    return opts


def final_path(info, workdir):
    for download in info.get("requested_downloads") or []:
        path = download.get("filepath")
        if path and Path(path).exists():
            return Path(path)
    files = [
        p for p in Path(workdir).iterdir()
        if p.is_file() and p.suffix not in {".part", ".ytdl", ".temp"}
    ]
    return max(files, key=lambda p: p.stat().st_size) if files else None


def make_caption(title, url, requester=None):
    text = (title or "").strip() or url
    if requester:
        text = text[: max(0, CAPTION_LIMIT - len(requester) - 2)]
        return f"{html.escape(text)}\n\n{requester}"
    return html.escape(text)[:CAPTION_LIMIT]


def requester_mention(user):
    """@username, а если его нет — кликабельное имя через tg://user?id=…."""
    if user is None:
        return None
    if user.username:
        return f"@{user.username}"
    return user.mention_html()


def download_video(url, workdir, max_height, limit_bytes, cookies_file=None,
                   ydl_factory=yt_dlp.YoutubeDL):
    """Скачивает видео, снижая качество, пока файл не влезет в limit_bytes.

    Сначала читает метаданные (без скачивания): берёт фактические разрешения и
    оценивает размер, чтобы начать с самого высокого качества, которое влезает.
    Если оценка неточна или отсутствует — спускается по лесенке, измеряя файл.
    """
    workdir = Path(workdir)
    with ydl_factory(build_opts("bv*+ba/b", workdir, cookies_file)) as ydl:
        meta = ydl.extract_info(url, download=False) or {}
    heights = available_heights(meta, max_height) or [max_height]
    candidates = format_candidates(heights)
    start = choose_start_index(heights, meta, limit_bytes)
    for fmt in candidates[start:]:
        with ydl_factory(build_opts(fmt, workdir, cookies_file)) as ydl:
            info = ydl.extract_info(url, download=True) or {}
        path = final_path(info, workdir)
        if path is None:
            raise yt_dlp.utils.DownloadError("yt-dlp did not produce a file")
        size = path.stat().st_size
        if size <= limit_bytes:
            return path, info.get("title") or meta.get("title")
        log.info("%s is %d bytes (> %d), retrying at lower quality", path.name, size, limit_bytes)
        for leftover in workdir.iterdir():
            leftover.unlink(missing_ok=True)
    raise FileTooLargeError(
        f"Видео больше {limit_bytes // (1024 * 1024)} МБ даже на минимальном качестве — "
        "Telegram не примет такой файл."
    )


HELP = (
    "Пришли ссылку на видео (YouTube и другие сайты, которые поддерживает yt-dlp) — "
    "я скачаю его и пришлю в чат.\n\n"
    "В группе: /dl <ссылка> (или ответь /dl на сообщение со ссылкой).\n\n"
    "Telegram принимает файлы до 50 МБ, поэтому качество может быть снижено автоматически."
)
PRIVATE_DENIED = "Этот бот приватный: доступ только для разрешённых пользователей."
COMMAND_USAGE = "Использование: /dl <ссылка на видео> (или ответь /dl на сообщение со ссылкой)."


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(HELP)


async def ensure_allowed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    user = update.effective_user
    if is_allowed(user.id if user else None, context.bot_data["allowed"]):
        return True
    await update.effective_message.reply_text(PRIVATE_DENIED)
    return False


def command_url(args, replied_text=None):
    """Ссылка из аргументов команды, иначе — из сообщения, на которое ответили."""
    return extract_url(" ".join(args)) or extract_url(replied_text)


async def download_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await ensure_allowed(update, context):
        return
    msg = update.effective_message
    replied = msg.reply_to_message
    url = command_url(context.args, (replied.text or replied.caption) if replied else None)
    if not url:
        await msg.reply_text(COMMAND_USAGE)
        return
    await download_and_send(update, context, url)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await ensure_allowed(update, context):
        return
    msg = update.effective_message
    url = extract_url(msg.text)
    if not url:
        await msg.reply_text("Пришли ссылку на видео, например https://www.youtube.com/watch?v=...")
        return
    await download_and_send(update, context, url)


async def delete_command_message(bot, msg):
    """Удаляет команду пользователя в группе, если бот — админ с правом удаления."""
    if msg.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    try:
        member = await bot.get_chat_member(msg.chat_id, bot.id)
        can_delete = member.status == ChatMember.OWNER or (
            member.status == ChatMember.ADMINISTRATOR and member.can_delete_messages
        )
        if can_delete:
            await msg.delete()
    except TelegramError as exc:
        log.warning("could not delete command message in chat %s: %s", msg.chat_id, exc)


async def download_and_send(update: Update, context: ContextTypes.DEFAULT_TYPE, url: str):
    msg = update.effective_message
    cfg = context.bot_data
    is_group = msg.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)
    requester = requester_mention(update.effective_user) if is_group else None
    status = await msg.reply_text("⏳ Скачиваю видео…")
    async with cfg["semaphore"]:
        workdir = tempfile.mkdtemp(prefix="ytdlp-")
        try:
            path, title = await asyncio.to_thread(
                download_video, url, workdir, cfg["max_height"], cfg["limit_bytes"], cfg["cookies"]
            )
            await status.edit_text("⬆️ Отправляю в чат…")
            caption = make_caption(title, url, requester)
            with open(path, "rb") as file:
                if path.suffix.lower() == ".mp4":
                    await msg.reply_video(
                        file, caption=caption, parse_mode=ParseMode.HTML, supports_streaming=True,
                        read_timeout=120, write_timeout=300,
                    )
                else:
                    await msg.reply_document(
                        file, caption=caption, parse_mode=ParseMode.HTML,
                        read_timeout=120, write_timeout=300,
                    )
            await status.delete()
        except yt_dlp.utils.DownloadError as exc:
            log.warning("download failed for %s: %s", url, exc)
            await status.edit_text(f"Не удалось скачать видео: {str(exc)[:300]}")
        except FileTooLargeError as exc:
            await status.edit_text(str(exc))
        except Exception:
            log.exception("unexpected error for %s", url)
            await status.edit_text("Что-то пошло не так при скачивании. Попробуй другую ссылку или позже.")
        else:
            await delete_command_message(context.bot, msg)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


def main():
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN is not set (see .env.example)")
    try:
        allowed = parse_allowed_ids(os.environ.get("ALLOWED_USER_IDS", ""))
        max_height = int(os.environ.get("MAX_HEIGHT", "720"))
        limit_mb = int(os.environ.get("MAX_FILESIZE_MB", str(DEFAULT_LIMIT_MB)))
    except ValueError as exc:
        raise SystemExit(f"bad configuration: {exc}")
    cookies = Path(os.environ.get("COOKIES_FILE", "/data/cookies.txt"))
    cookies_file = cookies if cookies.is_file() else None

    app = (
        Application.builder()
        .token(token)
        .connect_timeout(30)
        .read_timeout(120)
        .write_timeout(300)
        .build()
    )
    app.bot_data.update(
        allowed=allowed,
        max_height=max_height,
        limit_bytes=limit_mb * 1024 * 1024,
        cookies=cookies_file,
        semaphore=asyncio.Semaphore(MAX_PARALLEL_JOBS),
    )
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(CommandHandler(["dl", "download"], download_command))
    # В группах скачивание только по команде (privacy mode бота включён по умолчанию),
    # обычные ссылки принимаются лишь в личном чате.
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, handle_message))

    log.info(
        "bot started (allowed=%s, max_height=%dp, limit=%dMB, cookies=%s)",
        sorted(allowed) or "everyone", max_height, limit_mb, cookies_file or "no",
    )
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
