3x-ui за общим nginx (см. ../nginx/readme.txt).

На этом сервере 443 занимает xray (Reality/VLESS). Обычный HTTPS (панель,
подписка, а также WebSpeak и др. на этом же IP) xray отдаёт fallback'ом на
shared_nginx:8443 по сети proxy-net. Общий nginx терминирует TLS и маршрутизирует
по домену. Свой nginx у 3x-ui больше нет.

Перед запуском:
  - в ../nginx/.env выставь MODE=xui (443 у 3x-ui, nginx публикует только 80).
  - A-записи ADMIN_DOMAIN и SUBSCRIPTION_DOMAIN -> IP сервера.

1. cp .env.example .env
2. define SERVER_DOMAIN (ADMIN_DOMAIN/SUBSCRIPTION_DOMAIN по умолчанию от него)
3. update TG_BOT_ENABLE and define TG_BOT_TOKEN if you need telegram bot
4. ./3x-ui.sh
   — сам зарегистрирует snippets в общий nginx, поднимет его, выпустит сертификат
     (webroot через nginx) и запустит 3x-ui.
5. open https://admin.<server_domain> — default creds admin/admin
6. update admin password!!!
7. create inbound and clients:
   Inbound VLESS, port 443, security Reality, generate keys, enable Sockopt.
   ОБЯЗАТЕЛЬНО fallback: dest = shared_nginx:8443, xver = 1 (PROXY protocol).
   Без fallback панель/подписка по 443 не откроются.

Subscription domain behavior:
1. https://<subscription_domain>/ (no path) -> static borscht.html
2. https://<subscription_domain>/<path>, e.g. /sub/<id> -> 3x-ui sub (port 2096)

Сертификат: общий nginx/certs/xui (один на систему: server/admin/subscription).
Выпуск/продление — ../nginx/cert.sh (webroot, автоматически таймером certbot).
Он же смонтирован в контейнер 3xui как /app/cert (cert.crt / key.key) — для
inbound-протоколов, терминирующих TLS прямо в xray (Trojan / VLESS-TLS и т.п.):
  certificate file path: /app/cert/cert.crt
  key file path:         /app/cert/key.key
При продлении deploy-hook перезапускает 3xui, чтобы xray подхватил новый сертификат.
