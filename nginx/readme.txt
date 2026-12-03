Общий nginx для всех сервисов на сервере (3x-ui, WebSpeak, Pingvin Share, ...).

Зачем: у сервисов разные домены, но один IP и один порт 443. Вместо отдельного
nginx у каждого сервиса — один общий nginx, который маршрутизирует по домену
(SNI) и терминирует TLS. Сертификаты — в общем хранилище, логика выпуска общая.

Два режима (задаётся в .env, MODE):
  direct — на сервере НЕТ 3x-ui. nginx публикует 80 и 443.
  xui    — на сервере ЕСТЬ 3x-ui. 443 занимает xray (Reality/VLESS), он делает
           fallback на shared_nginx:8443 (только docker-сеть, наружу не торчит).
           nginx публикует только 80.

Сети/порты:
  Общая docker-сеть proxy-net. Бэкенды (панель 3x-ui 2053/2096, WebSpeak 3040,
  Pingvin Share 3000) наружу НЕ публикуются — nginx ходит к ним по proxy-net.
  Наружу открыты 80 (всегда) и 443 (direct: у nginx; xui: у 3x-ui).
  WebSpeak дополнительно публикует UDP 40000–40099 (WebRTC-медиа, мимо nginx) —
  см. ../webspeak/readme.txt.
  8443 (fallback) наружу не публикуется никогда.

Сертификаты:
  Общее хранилище nginx/certs/<имя_системы>/{cert.crt,key.key}.
  Отдельный сертификат на каждую систему (xui, webspeak, ...).
  Выпуск и продление — через nginx: certbot --webroot (HTTP-01 на порту 80),
  поэтому порт 80 освобождать не нужно и продление работает при живом nginx.
  Таймер certbot продлевает автоматически; deploy-hook копирует сертификат в
  certs/ и делает nginx -s reload без разрыва соединений.

Как это собирается:
  Каждый сервис при запуске своего .sh:
    - рендерит свой nginx.conf.template в nginx/conf.d/<имя>.conf;
    - пишет запрос на сертификат в nginx/certs.d/<имя>.env (CERT_NAME + DOMAINS);
    - вызывает nginx.sh (поднять общий nginx) и cert.sh (выпустить сертификаты).
  nginx.conf подключает conf.d/*.conf. Добавил сервис — просто запусти его .sh.

Файлы:
  nginx.conf                 базовый конфиг (80 ACME/redirect, 443/8443 default, include conf.d)
  docker-compose.yml         nginx, публикует 80
  docker-compose.direct.yml  оверлей: добавить публикацию 443 (режим direct)
  nginx.sh / nginx-down.sh   поднять/опустить общий nginx (учитывает MODE)
  cert.sh                    общий выпуск сертификатов по certs.d/*.env
  copy_certs.sh              deploy-hook certbot (копирует + reload)
  conf.d/    certs.d/  certs/  webroot/  html/   — генерируются, в git не попадают

Первый запуск на сервере:
  1. cp .env.example .env ; выставь MODE (direct или xui)
  2. запусти .sh нужных сервисов (3x-ui-domain/3x-ui.sh, webspeak/webspeak.sh,
     pingvin-share/pingvin.sh)
     — они сами поднимут общий nginx и выпустят сертификаты.
  Либо вручную: ./nginx.sh && ./cert.sh

Важно для режима xui: в inbound VLESS/Reality (порт 443) в панели 3x-ui укажи
  fallback dest = shared_nginx:8443, xver = 1 (PROXY protocol).
  Имя shared_nginx резолвится через общую сеть proxy-net.

