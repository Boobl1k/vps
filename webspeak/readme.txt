WebSpeak — веб-клиент TeamSpeak в браузере (https://github.com/EchoSixHIYA/WebSpeak-client-for-TeamSpeak, AGPL-3.0).
Подключается к TeamSpeak из teamspeak-docker-compose.yml через общую docker-сеть `ts-net`.
HTTPS — по той же схеме, что в 3x-ui-domain: certbot --standalone + deploy-hook копирует
сертификат в ./cert, nginx раздаёт его по домену. Продление автоматическое (таймер certbot).

Перед первым запуском:
  в корне репо один раз выполнить: docker compose -f teamspeak-docker-compose.yml up -d
  (команда пересоздаст контейнер teamspeak с новой сетью ts-net, данные в volume не потеряются)

1. cp .env.example .env
2. define SERVER_DOMAIN; WEBSPEAK_DOMAIN по умолчанию = ts.${SERVER_DOMAIN} (можно переопределить)
   У каждого сервиса на этом IP — свой поддомен, у WebSpeak — свой сертификат.
3. A-запись WEBSPEAK_DOMAIN -> IP сервера
4. ./cert.sh   (порт 80 должен быть свободен в момент выпуска — certbot standalone)
5. ./webspeak.sh
6. open https://${WEBSPEAK_DOMAIN}/admin — login admin / admin, set a new password (12+ chars)
7. в админке добавь TeamSpeak target: teamspeak:9987
   (имя контейнера в общей сети; так же доступны 9987/tcp и 10011 — ServerQuery для админ-функций)
8. WebRTC (если включён) идёт мимо nginx — открой UDP 40000-40099.
   Если за NAT docker-bridge голос через WebRTC не свяжется, используй WebSocket-режим:
   он идёт через wss по 443 (в nginx настроены upgrade-заголовки и длинные таймауты).

Если на этом же сервере развёрнут 3x-ui-domain (он занимает 443), выставь HTTPS_PORT
в .env на другой порт (например 8443) и открывай https://<domain>:8443.

update:
  docker compose pull && docker compose up -d

ВНИМАНИЕ: НЕ выполняй `docker compose down -v` — удалятся все данные WebSpeak (volume webspeak-data).
Данные лежат в docker volume `webspeak-data`, при апгрейде он сохраняется.
Сеть ts-net создана в teamspeak-стеке — не удаляй её, пока webspeak работает.
Сертификаты лежат в ./cert (создаётся cert.sh), в git не попадают (см. .gitignore).
