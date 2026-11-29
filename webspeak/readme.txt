WebSpeak — веб-клиент TeamSpeak в браузере (https://github.com/EchoSixHIYA/WebSpeak-client-for-TeamSpeak, AGPL-3.0).
Подключается к TeamSpeak из teamspeak-docker-compose.yml через общую docker-сеть ts-net.

HTTPS — через ОБЩИЙ nginx (см. ../nginx/readme.txt), а не свой nginx.
WebSpeak наружу не публикует порты: nginx ходит к webspeak:3040 по сети proxy-net.
Сертификат отдельный: nginx/certs/webspeak. Выпуск/продление общие (webroot через
nginx, таймер certbot), порт 80 освобождать не нужно.

Режим на сервере (../nginx/.env, MODE):
  direct — если 3x-ui на сервере НЕТ: nginx слушает 80 и 443.
  xui    — если 3x-ui ЕСТЬ: 443 у xray, fallback -> shared_nginx:8443, nginx только 80.
WebSpeak работает в обоих режимах — общий nginx маршрутизирует по домену.

Перед первым запуском:
  в корне репо один раз: docker compose -f teamspeak-docker-compose.yml up -d
  (создаст сеть ts-net; данные teamspeak в volume не потеряются)

1. cp .env.example .env
2. define SERVER_DOMAIN; WEBSPEAK_DOMAIN по умолчанию = ts.${SERVER_DOMAIN}
3. A-запись WEBSPEAK_DOMAIN -> IP сервера
4. ./webspeak.sh
   — зарегистрирует snippet в общий nginx, поднимет его, выпустит сертификат и
     запустит WebSpeak.
5. open https://${WEBSPEAK_DOMAIN}/admin — login admin/admin, set a new password (12+ chars)
6. в админке добавь TeamSpeak target: teamspeak:9987 (имя контейнера в сети ts-net;
   так же доступны 9987/tcp и 10011 — ServerQuery).
7. Голос: используй WebSocket-режим (wss по 443 через nginx) — наружу больше
   ничего открывать не нужно. WebRTC UDP (40000-40099) НЕ публикуется; если он
   нужен, это отдельные открытые порты — в этой схеме не используется.

Музыкальный бот + плагин WebSpeak (TSMusicBot WebUI): см. ../tsmusicbot/readme.txt.

update:
  docker compose pull && docker compose up -d

ВНИМАНИЕ: НЕ выполняй `docker compose down -v` — удалится volume webspeak-data.
Сеть ts-net создана в teamspeak-стеке — не удаляй её, пока webspeak работает.
Сеть proxy-net создана общим nginx — не удаляй её, пока сервисы работают.
