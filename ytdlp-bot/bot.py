"""Простой Telegram-бот: скачивает видео через yt-dlp и присылает его в чат.

Команда /dlf дополнительно умеет отдачу по вечным ссылкам: файл лежит в
bounded-хранилище (по умолчанию 15 ГБ, самые старые вытесняются), а ссылка
живёт вечно — если файл уже вытеснен, при её открытии он докачивается заново.
Раздаёт файлы встроенный aiohttp-сервер, наружу — через общий nginx.
"""

import asyncio
import html
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

import yt_dlp
from aiohttp import web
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

# --- Хранилище ссылок (/dlf) ---
DEFAULT_STORAGE_LIMIT_GB = 15
# Индивидуальный лимит файла для ссылок: защита от многочасовых 4K-записей.
DEFAULT_LINK_MAX_FILESIZE_MB = 8192
# LINK_MAX_HEIGHT=0 означает «без ограничения разрешения» — selector-потолок.
NO_HEIGHT_LIMIT = 10_000
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
CHUNK_SIZE = 1 << 20
# Клик для telegram-превью ссылки: короткий, маленький, H.264+AAC+faststart —
# только такой Telegram играет прямо в карточке сообщения.
PREVIEW_SECONDS = 25
PREVIEW_MAX_BYTES = 8 * 1024 * 1024
FFMPEG_TIMEOUT = 300
# Контейнеры, которые браузеры играют в <video> без перекодирования.
PLAYABLE_SUFFIXES = {".mp4", ".m4v", ".mov", ".webm"}
CONTENT_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
    ".flv": "video/x-flv",
}
# Общие состояние/замок: store_video вызывается из то-тредов (команды и ретраев).
STORAGE_LOCK = threading.Lock()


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
                   ydl_factory=yt_dlp.YoutubeDL, too_large_reason=None):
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
        + (too_large_reason or "Telegram не примет такой файл.")
    )


def resolve_base_url(env):
    """Префикс вечных ссылок: PUBLIC_BASE_URL, иначе https://BOT_DOMAIN/dl, иначе пусто."""
    public = (env.get("PUBLIC_BASE_URL") or "").strip()
    if public:
        return public.rstrip("/")
    domain = (env.get("BOT_DOMAIN") or "").strip()
    return f"https://{domain}/dl" if domain else ""


def make_token():
    return secrets.token_urlsafe(16)


def manifest_path_of(download_dir):
    return Path(download_dir) / "index.json"


def load_manifest(path):
    """Манифест токенов; пустой dict, если файла нет или он повреждён."""
    try:
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_manifest(path, manifest):
    tmp = Path(str(path) + ".tmp")
    with open(tmp, "w", encoding="utf-8") as file:
        json.dump(manifest, file, ensure_ascii=False)
    os.replace(tmp, path)


def entry_paths(download_dir, entry):
    """Файлы записи на диске: видео + постер + превью-клип."""
    names = [entry["filename"], entry.get("poster"), entry.get("preview")]
    return [Path(download_dir) / n for n in names if n]


def evict_oldest(download_dir, manifest, limit_bytes, keep=None):
    """Удаляет файлы самых старых записей, пока хранилище не влезет в limit_bytes.

    Записи манифеста НЕ удаляются: ссылки живут вечно, отсутствующий файл
    докачивается при открытии. Возвращает список удалённых токенов.
    """
    if not limit_bytes:
        return []
    files = {}
    for token, entry in manifest.items():
        paths = [(p, p.stat().st_size) for p in entry_paths(download_dir, entry) if p.is_file()]
        if paths:
            files[token] = paths
    total = sum(size for paths in files.values() for _, size in paths)
    removed = []
    for token in sorted(files, key=lambda t: manifest[t].get("created", 0)):
        if total <= limit_bytes:
            break
        if token == keep:
            continue
        for path, size in files[token]:
            path.unlink(missing_ok=True)
            total -= size
        removed.append(token)
    return removed


def preview_names(token):
    return f"{token}.jpg", f"{token}.preview.mp4"


def build_ffmpeg_cmds(video_path, poster_path, preview_path):
    """Постер (один кадр ≤1280px) + клип ≤25 c 480p H.264/AAC с faststart."""
    scale_preview = ("scale='min(854,iw)':'min(480,ih)'"
                     ":force_original_aspect_ratio=decrease:force_divisible_by=2")
    common = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    return [
        common + ["-ss", "2", "-i", str(video_path), "-frames:v", "1",
                  "-vf", "scale='min(1280,iw)':-2", "-q:v", "4", str(poster_path)],
        common + ["-t", str(PREVIEW_SECONDS), "-i", str(video_path), "-vf", scale_preview,
                  "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
                  "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(preview_path)],
    ]


def generate_media(video_path, poster_path, preview_path, run=subprocess.run):
    """Best effort: без превью карточка ссылки просто станет текстовой."""
    for cmd in build_ffmpeg_cmds(video_path, poster_path, preview_path):
        try:
            run(cmd, capture_output=True, timeout=FFMPEG_TIMEOUT, check=True)
        except Exception as exc:
            log.warning("preview generation failed (%s): %s", Path(cmd[-1]).name, exc)


YOUTUBE_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")
# Базовые трекинговые параметры, не влияющие на контент ролика.
TRACKING_KEYS = {"si", "feature", "pp", "ref", "gclid", "fbclid", "mc_cid", "mc_eid", "ab_param"}


def _bare_host(host):
    return host.lower().rstrip(".").removeprefix("www.")


def _is_youtube(host):
    bare = _bare_host(host)
    return bare.endswith("youtube.com") or bare.endswith("youtube-nocookie.com") or bare.endswith("youtu.be")


def _youtube_id(host, path, query):
    """ID ролика с любого youtube-URL: watch, youtu.be, shorts, embed, live, /v/."""
    if not _is_youtube(host):
        return None
    if _bare_host(host).endswith("youtu.be"):
        candidate = path.strip("/").split("/")[0]
    else:
        candidate = urllib.parse.parse_qs(query).get("v", [""])[0]
        if not candidate:
            match = re.match(r"^/(shorts|embed|live|v)/([A-Za-z0-9_-]+)", path)
            candidate = match.group(2) if match else ""
    return candidate if YOUTUBE_ID_RE.fullmatch(candidate) else None


def normalize_url(url):
    """Ключ кэша: без фрагмента и трекинга, хост/порт/слэши каноничны,
    все ссылки на один ролик YouTube сводятся к watch?v=ID. Пустой/битый input
    возвращается как есть — сравнение тогда будет точным."""
    try:
        parsed = urllib.parse.urlsplit((url or "").strip())
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return url
    if not parsed.scheme or not host:
        return url
    video_id = _youtube_id(host, parsed.path, parsed.query)
    if video_id:
        return f"https://www.youtube.com/watch?v={video_id}"
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    path = parsed.path.rstrip("/") or "/"
    pairs = [
        (k, v) for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in TRACKING_KEYS and not k.lower().startswith("utm_")
    ]
    return urllib.parse.urlunsplit(
        (parsed.scheme.lower(), netloc, path, urllib.parse.urlencode(sorted(pairs)), "")
    )


def find_cached(download_dir, key):
    """Есть ли в хранилище запись с этим нормализованным URL.

    Возвращает (token, entry, ready) или None. Повторный /dlf той же ссылки
    отдаёт уже созданную вечную ссылку вместо повторной загрузки; ready=False
    — файл вытеснен, но ссылка рабочая: докачает её при открытии.
    """
    if not key:
        return None
    with STORAGE_LOCK:
        index = load_manifest(manifest_path_of(download_dir))
    best = None
    for token, entry in index.items():
        entry_key = entry.get("key") or normalize_url(entry.get("url", ""))
        if entry_key == key and (
            best is None or entry.get("created", 0) > best[1].get("created", 0)
        ):
            best = (token, entry)
    if best is None:
        return None
    ready = (Path(download_dir) / best[1]["filename"]).is_file()
    return best[0], best[1], ready


def store_video(url, download_dir, max_height, limit_bytes, cookies_file=None,
                token=None, storage_limit_bytes=None, ydl_factory=yt_dlp.YoutubeDL,
                cache_key=None):
    """Скачивает видео в хранилище ссылок; возвращает (token, entry).

    token=null — создаётся новый; для перескачки по существующей ссылке
    передаётся старый токен, чтобы ссылка не менялась. cache_key — ключ
    кэша (normalize_url), по нему повторные /dlf находят эту запись.
    После записи — генерация постера/клипа для превью и вытеснение старых файлов.
    """
    download_dir = Path(download_dir)
    download_dir.mkdir(parents=True, exist_ok=True)
    token = token or make_token()
    workdir = tempfile.mkdtemp(prefix="ytdlp-")
    try:
        path, title = download_video(
            url, workdir, max_height, limit_bytes, cookies_file, ydl_factory,
            too_large_reason="это больше лимита LINK_MAX_FILESIZE_MB для ссылок.",
        )
        poster, preview = preview_names(token)
        entry = {
            "url": url,
            "key": cache_key or normalize_url(url),
            "title": title,
            "filename": token + path.suffix.lower(),
            "size": path.stat().st_size,
            "created": time.time(),
            "poster": None,
            "preview": None,
        }
        target = download_dir / entry["filename"]
        with STORAGE_LOCK:
            index = load_manifest(manifest_path_of(download_dir))
            stale = index.get(token, {}).get("filename")
            shutil.move(str(path), target)
            if stale and stale != entry["filename"]:
                (download_dir / stale).unlink(missing_ok=True)
        # ffmpeg вне замка: не блокирует параллельные сохранения на минуты.
        generate_media(target, download_dir / poster, download_dir / preview)
        if (download_dir / poster).is_file():
            entry["poster"] = poster
        if (download_dir / preview).is_file():
            if (download_dir / preview).stat().st_size > PREVIEW_MAX_BYTES:
                (download_dir / preview).unlink()
            else:
                entry["preview"] = preview
        with STORAGE_LOCK:
            index = load_manifest(manifest_path_of(download_dir))
            index[token] = entry
            evict_oldest(download_dir, index, storage_limit_bytes, keep=token)
            save_manifest(manifest_path_of(download_dir), index)
        return token, entry
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def parse_range(header, size):
    """Range: bytes=start-end → (start, end); None — отдаём файл целиком;
    False — невалидный/unsatisfiable/несколько диапазонов (игнорируем)."""
    if not header:
        return None
    unit, sep, rest = header.partition("=")
    if not sep or unit.strip().lower() != "bytes" or "," in rest:
        return False
    start, _, end = rest.strip().partition("-")
    try:
        if start == "":
            if not end or int(end) <= 0:
                return False
            begin = max(size - int(end), 0)
        else:
            begin = int(start)
            last = int(end) if end else size - 1
    except ValueError:
        return False
    if start == "":
        last = size - 1
    if begin > last or begin >= size or size == 0:
        return False
    return begin, min(last, size - 1)


def content_type_for(path):
    return CONTENT_TYPES.get(Path(path).suffix.lower(), "application/octet-stream")


def slugify_filename(title, suffix):
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", (title or "").strip())
    base = base[:100].rstrip(" .") or "video"
    return base + suffix


def content_disposition(title, suffix, attachment=True):
    """attachment — браузер сразу начинает скачивание; inline — играет в странице."""
    kind = "attachment" if attachment else "inline"
    name = slugify_filename(title, suffix)
    fallback = re.sub(r"[^A-Za-z0-9._-]+", "_", name) or f"video{suffix}"
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{urllib.parse.quote(name)}"


async def serve_file(request, path, title, attachment=True):
    """Отдаёт файл с поддержкой Range (resumable-скачивание) без чтения всего в RAM."""
    path = Path(path)
    size = path.stat().st_size
    rng = parse_range(request.headers.get("Range"), size)
    return await _serve(request, path, title, size, rng if rng else None, attachment)


async def _serve(request, path, title, size, rng, attachment=True):
    start, end = rng if rng else (0, size - 1)
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start + 1),
        "Content-Type": content_type_for(path),
        "Content-Disposition": content_disposition(title, path.suffix, attachment),
    }
    if rng:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    response = web.StreamResponse(status=206 if rng else 200, headers=headers)
    await response.prepare(request)
    if request.method != "HEAD":
        with path.open("rb") as file:
            file.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = await asyncio.to_thread(file.read, min(CHUNK_SIZE, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                await response.write(chunk)
    await response.write_eof()
    return response


PREPARING_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><meta http-equiv="refresh" content="15">
<title>Готовлю файл…</title></head>
<body style="font-family: sans-serif">
<p>Файл был удалён с сервера, чтобы освободить место под новые загрузки.</p>
<p>Качаю его заново по исходной ссылке — страница обновится автоматически,
как только файл будет готов. Можно закрыть вкладку и открыть ссылку позже.</p>
</body></html>
"""


def load_entry(download_dir, token):
    if not TOKEN_RE.fullmatch(token):
        return None
    with STORAGE_LOCK:
        return load_manifest(manifest_path_of(download_dir)).get(token)


def page_html(base_url, token, entry, ready):
    """HTML страницы /dl/<токен>: краулер Telegram читает og:* теги, люди — плеер."""
    base = base_url.rstrip("/")
    title = html.escape((entry.get("title") or "видео").strip() or "видео")
    size_mb = max(1, round(entry.get("size", 0) / (1024 * 1024)))
    page = f"{base}/{token}"
    file_url = f"{page}/file"
    head = [
        '<meta property="og:type" content="video.other">',
        f'<meta property="og:title" content="{title}">',
        f'<meta property="og:description" content="{size_mb} МБ · ссылка вечная, '
        'файл можно докачать в любой момент">',
        f'<meta property="og:url" content="{html.escape(page)}">',
        '<meta property="og:site_name" content="ytdlp-bot">',
        '<meta name="robots" content="noindex">',
    ]
    poster, preview = entry.get("poster"), entry.get("preview")
    if poster:
        head.append(f'<meta property="og:image" content="{html.escape(f"{page}/{poster}")}">')
    if ready and preview:
        head.append(f'<meta property="og:video" content="{html.escape(f"{page}/{preview}")}">')
        head.append('<meta property="og:video:type" content="video/mp4">')
    if ready:
        suffix = Path(entry["filename"]).suffix.lower()
        poster_attr = f' poster="{html.escape(f"{page}/{poster}")}"' if poster else ""
        download_attr = html.escape(f"{file_url}?download=1")
        if suffix in PLAYABLE_SUFFIXES:
            # Полное видео прямо на странице; клип-превью остаётся только в og:video.
            body = (f'<video controls preload="metadata"{poster_attr} src="{html.escape(file_url)}"></video>'
                    f'<p><a href="{download_attr}">Скачать полностью ({size_mb} МБ)</a></p>')
        else:
            body = (f'<p>Контейнер {suffix} браузер не воспроизводит — скачай файл.</p>'
                    f'<p><a href="{download_attr}">Скачать полностью ({size_mb} МБ)</a></p>')
        refresh = ""
    else:
        body = ("<p>Файл был вытеснен более новыми загрузками — уже качаю заново. "
                "Страница обновится автоматически, можно закрыть и открыть позже.</p>")
        refresh = '<meta http-equiv="refresh" content="30">'
    return ("<!doctype html><html lang=ru><head><meta charset=utf-8>" + refresh
            + f"<title>{title}</title>" + "".join(head) +
            "</head><body style='font-family:sans-serif;max-width:800px;margin:2rem auto'>"
            + f"<h1>{title}</h1>" + body + "</body></html>")


async def handle_page(request):
    """GET /dl/<токен> — страница со ссылкой (для превью Telegram и браузера)."""
    cfg = request.app["cfg"]
    token = request.match_info["token"]
    entry = load_entry(cfg["download_dir"], token)
    if not entry:
        return web.Response(status=404, text="Ссылка не найдена. Запроси заново: /dlf <ссылка>")
    ready = (Path(cfg["download_dir"]) / entry["filename"]).is_file()
    if not ready:
        schedule_redownload(request.app, token, entry.get("url"))
    return web.Response(status=200, content_type="text/html",
                        text=page_html(cfg["base_url"], token, entry, ready))


async def handle_asset(request):
    """GET /dl/<токен>/<имя> — file (скачивание) или постер/превью-клип (inline)."""
    cfg = request.app["cfg"]
    token = request.match_info["token"]
    name = request.match_info["name"]
    entry = load_entry(cfg["download_dir"], token)
    if not entry:
        return web.Response(status=404, text="Ссылка не найдена.")
    download_dir = Path(cfg["download_dir"])
    if name == "file":
        path = download_dir / entry["filename"]
        if not path.is_file():
            schedule_redownload(request.app, token, entry.get("url"))
            return web.Response(status=200, content_type="text/html", text=PREPARING_HTML)
        # По умолчанию inline — играет в <video> на странице; ?download=1 — качает.
        return await serve_file(request, path, entry.get("title"),
                                attachment="download" in request.query)
    if name and name in {entry.get("poster"), entry.get("preview")}:
        path = download_dir / name
        if path.is_file():
            return await serve_file(request, path, None, attachment=False)
    return web.Response(status=404, text="Файл не найден.")


def schedule_redownload(app, token, url, spawn=asyncio.create_task):
    """Фоном докачивает вытесненный файл; повторные открытия не дублируют работу."""
    if not url or token in app["busy"]:
        return False
    app["busy"].add(token)
    spawn(_redownload(app, token, url))
    return True


async def _redownload(app, token, url):
    cfg = app["cfg"]
    try:
        async with cfg["semaphore"]:
            await asyncio.to_thread(
                store_video, url, cfg["download_dir"], cfg["link_max_height"],
                cfg["link_limit_bytes"], cfg["cookies"], token, cfg["storage_limit_bytes"],
            )
            log.info("re-downloaded %s for link %s", url, token)
    except Exception:
        log.exception("re-download failed for %s", url)
    finally:
        app["busy"].discard(token)


def build_web_app(cfg):
    app = web.Application()
    app["cfg"] = cfg
    app["busy"] = set()
    for method in ("add_get", "add_head"):
        getattr(app.router, method)("/dl/{token}", handle_page)
        getattr(app.router, method)("/dl/{token}/{name}", handle_asset)
    return app


async def start_web_server(cfg):
    runner = web.AppRunner(build_web_app(cfg))
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=cfg["web_port"])
    await site.start()
    log.info("file server listening on :%d", cfg["web_port"])


async def post_init(application):
    await start_web_server(application.bot_data)


HELP = (
    "Пришли ссылку на видео (YouTube и другие сайты, которые поддерживает yt-dlp) — "
    "я скачаю его и пришлю в чат.\n\n"
    "В группе: /dl <ссылка> (или ответь /dl на сообщение со ссылкой).\n\n"
    "/dlf <ссылка> — скачать в максимальном качестве и дать постоянную ссылку "
    "на файл: без лимита Telegram в 50 МБ, скачивай чем угодно.\n\n"
    "Telegram принимает файлы до 50 МБ, поэтому качество может быть снижено автоматически."
)
PRIVATE_DENIED = "Этот бот приватный: доступ только для разрешённых пользователей."
COMMAND_USAGE = "Использование: /dl <ссылка на видео> (или ответь /dl на сообщение со ссылкой)."
LINK_USAGE = "Использование: /dlf <ссылка на видео> (или ответь /dlf на сообщение со ссылкой)."
LINK_DISABLED = (
    "Отдача по ссылкам не настроена: на сервере в .env не задан BOT_DOMAIN "
    "(и/или nginx не подключён — см. readme)."
)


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


def link_message(base_url, token, entry, note=None):
    """HTML-текст ответа: ссылка на страницу с превью + размер + про вечность."""
    title = html.escape((entry.get("title") or "видео").strip() or "видео")
    size_mb = max(1, round(entry["size"] / (1024 * 1024)))
    href = html.escape(f"{base_url.rstrip('/')}/{token}")
    return (
        f'🔗 <a href="{href}">{title}</a>\n'
        f"{size_mb} МБ · ссылка вечная: если файл вытеснят более новые загрузки, "
        "при открытии он скачается заново."
        + (f"\n{note}" if note else "")
    )


async def link_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await ensure_allowed(update, context):
        return
    msg = update.effective_message
    replied = msg.reply_to_message
    url = command_url(context.args, (replied.text or replied.caption) if replied else None)
    if not url:
        await msg.reply_text(LINK_USAGE)
        return
    await download_and_link(update, context, url)


async def download_and_link(update: Update, context: ContextTypes.DEFAULT_TYPE, url: str):
    msg = update.effective_message
    cfg = context.bot_data
    if not cfg.get("base_url"):
        await msg.reply_text(LINK_DISABLED)
        return
    status = await msg.reply_text("⏳ Проверяю кэш…")
    async with cfg["semaphore"]:
        try:
            cache_key = normalize_url(url)
            cached = await asyncio.to_thread(find_cached, cfg["download_dir"], cache_key)
            if cached:
                token, entry, ready = cached
                note = ("⚡ Из кэша — этот ролик уже скачивался, ссылка та же."
                        if ready else
                        "⚡ Ссылка уже создавалась, но файл вытеснен новыми загрузками — "
                        "докачается при открытии.")
                text = link_message(cfg["base_url"], token, entry, note)
            else:
                await status.edit_text("⏳ Скачиваю видео в максимальном качестве…")
                token, entry = await asyncio.to_thread(
                    store_video, url, cfg["download_dir"], cfg["link_max_height"],
                    cfg["link_limit_bytes"], cfg["cookies"], None, cfg["storage_limit_bytes"],
                    yt_dlp.YoutubeDL, cache_key,
                )
                text = link_message(cfg["base_url"], token, entry)
        except yt_dlp.utils.DownloadError as exc:
            log.warning("link download failed for %s: %s", url, exc)
            await status.edit_text(f"Не удалось скачать видео: {str(exc)[:300]}")
        except FileTooLargeError as exc:
            await status.edit_text(str(exc))
        except Exception:
            log.exception("unexpected error for %s", url)
            await status.edit_text("Что-то пошло не так при скачивании. Попробуй другую ссылку или позже.")
        else:
            await status.edit_text(text, parse_mode=ParseMode.HTML)
            await delete_command_message(context.bot, msg)


def main():
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN is not set (see .env.example)")
    try:
        allowed = parse_allowed_ids(os.environ.get("ALLOWED_USER_IDS", ""))
        max_height = int(os.environ.get("MAX_HEIGHT", "720"))
        limit_mb = int(os.environ.get("MAX_FILESIZE_MB", str(DEFAULT_LIMIT_MB)))
        link_max_height = int(os.environ.get("LINK_MAX_HEIGHT", "0")) or NO_HEIGHT_LIMIT
        link_max_mb = int(os.environ.get("LINK_MAX_FILESIZE_MB", str(DEFAULT_LINK_MAX_FILESIZE_MB)))
        storage_gb = int(os.environ.get("STORAGE_LIMIT_GB", str(DEFAULT_STORAGE_LIMIT_GB)))
        web_port = int(os.environ.get("WEB_PORT", "8080"))
    except ValueError as exc:
        raise SystemExit(f"bad configuration: {exc}")
    cookies = Path(os.environ.get("COOKIES_FILE", "/data/cookies.txt"))
    cookies_file = cookies if cookies.is_file() else None
    base_url = resolve_base_url(os.environ)
    download_dir = Path(os.environ.get("DOWNLOAD_DIR", "/data/downloads"))
    if base_url:
        download_dir.mkdir(parents=True, exist_ok=True)

    app = (
        Application.builder()
        .token(token)
        .connect_timeout(30)
        .read_timeout(120)
        .write_timeout(300)
        .post_init(post_init)
        .build()
    )
    app.bot_data.update(
        allowed=allowed,
        max_height=max_height,
        limit_bytes=limit_mb * 1024 * 1024,
        cookies=cookies_file,
        semaphore=asyncio.Semaphore(MAX_PARALLEL_JOBS),
        base_url=base_url,
        download_dir=download_dir,
        link_max_height=link_max_height,
        link_limit_bytes=link_max_mb * 1024 * 1024,
        storage_limit_bytes=storage_gb * 1024**3,
        web_port=web_port,
    )
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(CommandHandler(["dl", "download"], download_command))
    app.add_handler(CommandHandler(["dlf", "link"], link_command))
    # В группах скачивание только по команде (privacy mode бота включён по умолчанию),
    # обычные ссылки принимаются лишь в личном чате.
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, handle_message))

    log.info(
        "bot started (allowed=%s, max_height=%dp, limit=%dMB, cookies=%s, links=%s, "
        "link_max_height=%s, link_limit=%dMB, storage=%dGB)",
        sorted(allowed) or "everyone", max_height, limit_mb, cookies_file or "no",
        base_url or "off",
        "unlimited" if link_max_height == NO_HEIGHT_LIMIT else f"{link_max_height}p",
        link_max_mb, storage_gb,
    )
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
