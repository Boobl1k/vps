Pingvin Share — self-hosted файлообменник (аналог WeTransfer): загрузил файлы,
получил ссылку, поделился. https://github.com/stonith404/pingvin-share

HTTPS — через ОБЩИЙ nginx (см. ../nginx/readme.txt), а не свой nginx.
Pingvin Share наружу не публикует порты: nginx ходит к pingvin-share:3000 по
сети proxy-net. Сертификат отдельный: nginx/certs/pingvin. Выпуск/продление
общие (webroot через nginx, таймер certbot), порт 80 освобождать не нужно.

Режим на сервере (../nginx/.env, MODE):
  direct — если 3x-ui на сервере НЕТ: nginx слушает 80 и 443.
  xui    — если 3x-ui ЕСТЬ: 443 у xray, fallback -> shared_nginx:8443, nginx только 80.
Pingvin Share работает в обоих режимах — общий nginx маршрутизирует по домену.

Загрузка больших файлов:
  В nginx client_max_body_size задаётся через MAX_UPLOAD_SIZE в .env (0 = без
  лимита). Запросы стримятся в бэкенд без буферизации на диск
  (proxy_request_buffering off), таймауты 3600s. Лимит размера шара выставь в
  самом приложении (Settings -> Max share size); MAX_UPLOAD_SIZE должен быть не
  меньше него. TRUST_PROXY=true — приложение доверяет заголовкам X-Forwarded-*.

Перед первым запуском:
  1. cp .env.example .env
  2. впиши PINGVIN_DOMAIN (например share.example.com); при желании MAX_UPLOAD_SIZE
  3. A-запись PINGVIN_DOMAIN -> IP сервера
  4. ./pingvin.sh
     — зарегистрирует snippet в общий nginx, поднимет его, выпустит сертификат и
       запустит Pingvin Share.
  5. открой https://${PINGVIN_DOMAIN}/ — при первом входе создай аккаунт
     администратора (первый зарегистрированный пользователь становится админом).

Данные:
  Всё лежит в ./data (bind mount): ./data — файлы/БД бэкенда,
  ./data/images — картинки фронтенда. Каталог в git не попадает (.gitignore).

update:
  docker compose pull && docker compose up -d

ВНИМАНИЕ: НЕ выполняй `docker compose down -v` и не удаляй ./data — потеряются
загруженные файлы и настройки.
Сеть proxy-net создана общим nginx — не удаляй её, пока сервисы работают.