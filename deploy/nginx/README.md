# nginx для фронтенда и API

Один nginx на ВМ обслуживает `coupled.ru`, `www.coupled.ru` и `api.coupled.ru`.
Фронтенд читается из `/var/www/coupled/current`, `www` перенаправляется на
`coupled.ru`, а API проксируется на `127.0.0.1:8000`. `/docs`, `/redoc` и
`/openapi.json` защищены паролем.

## Установка

Команды выполняются на общей ВМ из клона репозитория бэкенда (`DEPLOY_PATH`).

1. Убедитесь, что записи `coupled.ru`, `www.coupled.ru` и `api.coupled.ru`
   указывают на эту ВМ, а порты 80 и 443 открыты. Для выпуска сертификата через
   HTTP-01 это обязательно.

2. Установите nginx и certbot, подготовьте webroot:

   ```bash
   sudo apt update
   sudo apt install -y nginx certbot apache2-utils
   sudo install -d -m 755 /var/www/certbot
   sudo rm -f /etc/nginx/sites-enabled/default
   sudo cp deploy/nginx/snippets/*.conf /etc/nginx/snippets/
   ```

3. До выпуска сертификата включите только HTTP-блок конфига:

   ```bash
   awk '1; /^}/{exit}' deploy/nginx/sites-available/coupled.conf \
     | sudo tee /etc/nginx/sites-available/coupled.conf
   sudo ln -sf /etc/nginx/sites-available/coupled.conf /etc/nginx/sites-enabled/coupled.conf
   sudo nginx -t && sudo systemctl reload nginx
   ```

4. Выпустите один сертификат для всех трёх доменов:

   ```bash
   sudo certbot certonly --webroot -w /var/www/certbot \
     -d coupled.ru -d www.coupled.ru -d api.coupled.ru \
     --email <email> --agree-tos --no-eff-email
   ```

5. Создайте пароль документации и включите HTTPS-конфиг:

   ```bash
   sudo htpasswd -cB /etc/nginx/.htpasswd-docs team
   sudo cp deploy/nginx/sites-available/coupled.conf /etc/nginx/sites-available/
   sudo nginx -t && sudo systemctl reload nginx
   ```

6. Настройте перезагрузку nginx после продления сертификата:

   ```bash
   printf '#!/bin/sh\nsystemctl reload nginx\n' \
     | sudo tee /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh
   sudo chmod +x /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh
   sudo certbot renew --dry-run
   ```

Если nginx отвечает 500 и в логе ошибка `crypt`, пересоздайте файл пароля без
опции `-B`.

Первый деплой фронтенда создаст ссылку `/var/www/coupled/current`. Пока её нет,
`coupled.ru` отвечает 404. Каталог и права для деплоя описаны в README
репозитория фронтенда. Фронтенд и API используют разные GitHub-репозитории, но
один IP-адрес ВМ.

## Обновление

```bash
sudo cp deploy/nginx/snippets/*.conf /etc/nginx/snippets/
sudo cp deploy/nginx/sites-available/coupled.conf /etc/nginx/sites-available/
sudo nginx -t && sudo systemctl reload nginx
```

## Проверка

```bash
curl -I http://api.coupled.ru/health
curl https://api.coupled.ru/health
curl -I https://api.coupled.ru/docs
curl -I https://coupled.ru/
curl -I https://www.coupled.ru/
curl -m 5 http://<IP>:8000/health
```

Ожидаются редирект на HTTPS, ответ API `{"status":"ok"}`, код 401 без пароля
на документацию, ответ сайта на `coupled.ru`, редирект `www` на основной домен
и таймаут при прямом обращении к порту 8000.
