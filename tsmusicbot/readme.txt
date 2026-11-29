TSMusicBot — музыкальный бот для TeamSpeak (https://github.com/ZHANGTIANYAO1/teamspeak-music-bot, MIT)
+ плагин WebSpeak с его WebUI (https://github.com/Funvvell/webspeak-plugin-tsmb, MIT).
Бот: NetEase/QQ音乐/酷狗/B站/YouTube, Jellyfin/Spotify опционально; управление из браузера
и чат-команды в TeamSpeak (!play, !queue, !vol, ...). Плагин требует WebSpeak >= 0.3.1 (API v2).

Схема (порты наружу НЕ публикуются):
  — бот ходит в TeamSpeak по сети ts-net: teamspeak:9987/udp (TS3/TS6 автоопределение);
  — WebUI бота доступен через ОБЩИЙ nginx (см. ../nginx/readme.txt) по сети proxy-net:
    nginx -> tsmusicbot:3000, отдельный сертификат nginx/certs/tsmb;
  — Node-бэкенд плагина внутри контейнера webspeak ходит к API бота по ts-net:
    http://tsmusicbot:3000 (поэтому baseUrl в настройках плагина — имя сервиса, не домен).

Перед первым запуском должны работать:
  — teamspeak-стек (../teamspeak-docker-compose.yml) — создаёт сеть ts-net;
  — общий nginx (../nginx) — создаёт сеть proxy-net;
  — webspeak (../webspeak) — в него ставится плагин.

1. cp .env.example .env
2. TSMB_DOMAIN — например music.${SERVER_DOMAIN} (или tsmb.${SERVER_DOMAIN})
3. A-запись TSMB_DOMAIN -> IP сервера
4. ./tsmusicbot.sh
   — зарегистрирует snippet в общий nginx, поднимет его, выпустит сертификат и
     запустит бота.
5. ОБЯЗАТЕЛЬНО за nginx: включи trustProxy (иначе cookie без Secure и общий
   лимит входа на всех). После первого старта (config.json создаётся автоматически):
     docker exec tsmusicbot node -e "const fs=require('fs');const f='/app/data/config.json';const c=JSON.parse(fs.readFileSync(f,'utf8'));c.trustProxy=true;fs.writeFileSync(f,JSON.stringify(c,null,2))"
     docker compose restart
6. Открой https://${TSMB_DOMAIN}/ — first-run: создай админ-аккаунт (пароль 8+ символов).
7. Настройки -> управление ботами -> создать инстанс:
     адрес: teamspeak   (имя контейнера в сети ts-net)
     порт:  9987
     никнейм, серверный пароль (если есть), канал по умолчанию.
   Протокол TS6 определится автоматически.
8. (Опционально) Настройки -> музыкальные аккаунты: QR-вход NetEase/QQ/Kugou/Bilibili
   (VIP-треки, рекомендации, свои плейлисты).
9. Для плагина: в WebUI бота создай аккаунт member (Настройки -> пользователи) и
   сгенерируй для него API Key. Смена пароля аккаунта отзывает все его ключи.

Установка плагина в WebSpeak:
10. https://${WEBSPEAK_DOMAIN}/admin/plugins -> установка из GitHub:
      https://github.com/Funvvell/webspeak-plugin-tsmb
    Просмотри код, отметь доверие и включи (каждая установка/обновление сбрасывает
    доверие — это ручной аудит, не формальность).
11. Настройки плагина (поля на странице ОБРАТНЫ activate(), см. plugin-config.example.json):
      serverConfig (приватные): baseUrl = http://tsmusicbot:3000
                                apiKey  = ключ из шага 9
      config (публичные):       значения по умолчанию (controlPolicy: everyone и т.д.)
12. Открой приложение «TSMusicBot WebUI» из библиотеки приложений голосовой
    рабочей области WebSpeak (тулбар или сайдбар скина).

ВНИМАНИЕ: плагин блокирует админ-эндпоинты бота (ключи, пользователи, аудит,
auth/spotify, запись сессий, загрузку файлов, управление ботами и настройками) —
всё это делается только в оригинальном WebUI бота https://${TSMB_DOMAIN}/.

update:
  docker compose pull && docker compose up -d
  (данные в volume tsmusicbot-data не потеряются; плагин обновляется в /admin/plugins)

ВНИМАНИЕ: НЕ выполняй `docker compose down -v` — удалится volume tsmusicbot-data.
Сеть ts-net создана в teamspeak-стеке, proxy-net — общим nginx; не удаляй их,
пока сервисы работают.