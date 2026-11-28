WebSpeak — веб-клиент TeamSpeak в браузере (https://github.com/EchoSixHIYA/WebSpeak-client-for-TeamSpeak, AGPL-3.0).
Подключается к TeamSpeak из teamspeak-docker-compose.yml через общую docker-сеть `ts-net`.

Перед первым запуском:
  в корне репо один раз выполнить: docker compose -f teamspeak-docker-compose.yml up -d
  (команда пересоздаст контейнер teamspeak с новой сетью ts-net, данные в volume не потеряются)

1. ./webspeak.sh
2. open http://<server_ip>:3040/admin — login admin / admin, set a new password (12+ chars)
3. в админке добавь TeamSpeak target: teamspeak:9987
   (имя контейнера в общей сети; так же доступны 9987/tcp и 10011 — ServerQuery для админ-функций)
4. если включаешь WebRTC — открой в фаерволе UDP 40000-40099.
   Важно: за NAT docker-bridge ICE-кандидаты могут быть с внутренним IP контейнера —
   если голос через WebRTC не свяжется, используй обычный WebSocket-режим (работает через 3040)
   или настрой TURN в админке (Server -> Voice).
5. для публичного доступа поставь HTTPS перед портом 3040 (nginx / cert.sh из 3x-ui-domain)

update:
  docker compose pull && docker compose up -d

ВНИМАНИЕ: НЕ выполняй `docker compose down -v` — удалятся все данные WebSpeak (volume webspeak-data).
Данные лежат в docker volume `webspeak-data`, при апгрейде он сохраняется.
Сеть ts-net создана в teamspeak-стекe — НЕ делай `docker compose down` в корне вместе с удалением сетей,
если webspeak работает (иначе сначала останови webspeak).
