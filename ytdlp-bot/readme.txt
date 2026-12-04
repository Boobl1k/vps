ytdlp-bot — простой Telegram-бот для скачивания видео через yt-dlp
(https://github.com/yt-dlp/yt-dlp, Unlicense). Пришли боту ссылку (YouTube и
сотни других сайтов) — он скачает видео и пришлёт его файлом в чат.
Код бота: bot.py (python-telegram-bot + yt-dlp), собирается локально из Dockerfile.

Схема (порты наружу НЕ публикуются, общий nginx и домен НЕ нужны):
  — бот сам ходит в Telegram Bot API (long polling) и на видеосайты;
  — временные файлы живут внутри контейнера и удаляются после отправки;
  — ./data:/data — только опциональный cookies.txt для YouTube.

Ограничения:
  — Telegram Bot API принимает файлы до 50 МБ, поэтому бот целится в 48 МБ
    (MAX_FILESIZE_MB) и при превышении автоматически снижает качество:
    MAX_HEIGHT (по умолчанию 720p) -> 480p -> 360p -> 240p;
  — длинные видео (примерно от 10-15 минут в 720p) могут не влезть даже в 240p —
    тогда бот сообщит, что файл слишком большой;
  — одновременно обрабатываются не более 2 ссылок, остальные ждут в очереди.

1. cp .env.example .env
2. BOT_TOKEN — токен от @BotFather (https://t.me/BotFather, /newbot).
3. (Опционально) ALLOWED_USER_IDS — Telegram user id через запятую
   (узнать свой id: @userinfobot). Пусто = бот доступен всем, кто его найдёт.
4. ./ytdlp-bot.sh — соберёт образ и запустит контейнер.
5. Открой бота в Telegram: /start, затем пришли ссылку на видео.

YouTube может требовать cookies («подтвердите, что вы не робот», возрастные
ограничения): экспортируй cookies в формате Netscape расширением браузера
(например «Get cookies.txt LOCALLY»), положи в ./data/cookies.txt и перезапусти:
  docker compose restart

update (yt-dlp обновляется часто — экстракторы YouTube регулярно ломаются,
при ошибках скачивания сначала обновись):
  docker compose build --no-cache && docker compose up -d

Логи:      docker compose logs -f
Остановка: ./ytdlp-bot-down.sh

Тесты (локально, Python 3.12+):
  pip install -r requirements-dev.txt
  pytest
