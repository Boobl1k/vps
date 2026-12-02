WebSpeak — веб-клиент TeamSpeak в браузере (https://github.com/EchoSixHIYA/WebSpeak-client-for-TeamSpeak, AGPL-3.0).
Подключается к TeamSpeak из teamspeak-docker-compose.yml через общую docker-сеть ts-net.

HTTPS — через ОБЩИЙ nginx (см. ../nginx/readme.txt), а не свой nginx.
Страница, сигналинг и WebSocket-fallback: nginx ходит к webspeak:3040 по proxy-net.
Голос — WebRTC по UDP: публикуется диапазон 40000–40099/udp (маппинг 1:1),
медиа идёт напрямую браузер <-> сервер, минуя nginx и xray.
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
7. Голос — WebRTC (Opus, низкая задержка; WebSocket через nginx остаётся fallback):
   а) обнови образ: docker compose pull && docker compose up -d
      (нужна свежая сборка с настройкой public media address);
   б) открой UDP 40000–40099 в firewall хоста и security group провайдера
      (docker пробрасывает порты сам, но ufw/облачный firewall их не пропустит);
   в) в админке: Servers -> Advanced settings (WebRTC):
      - UDP start/end: 40000 / 40099 (менять диапазон можно только при выключенном WebRTC);
      - public media address: публичный IP сервера (без схемы и порта;
        не домен за Cloudflare) — контейнер за docker NAT, без этого ICE не найдёт медиа;
      - опционально voice STUN: stun:turn.teamspeak.com:3478;
      - включи WebRTC и сохрани — применится к новым голосовым подключениям.
   г) проверка: клиент должен подключиться по WebRTC, а не по fallback;
      если fallback — смотри UDP-доступность диапазона и public media address.
   Для клиентов с заблокированным UDP позже можно добавить TURN (Admin -> Voice).

Музыкальный бот + плагин WebSpeak (TSMusicBot WebUI): см. ../tsmusicbot/readme.txt.

update:
  docker compose pull && docker compose up -d

ВНИМАНИЕ: НЕ выполняй `docker compose down -v` — удалится volume webspeak-data.
Сеть ts-net создана в teamspeak-стеке — не удаляй её, пока webspeak работает.
Сеть proxy-net создана общим nginx — не удаляй её, пока сервисы работают.
