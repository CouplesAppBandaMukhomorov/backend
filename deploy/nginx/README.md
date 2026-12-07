# nginx для API

Этот конфиг обслуживает только `api.coupled.ru` на ВМ бэкенда. Сайт `coupled.ru`
и редирект `www.coupled.ru` остаются на ВМ фронтенда. API проксируется на
`127.0.0.1:8000`; `/docs`, `/redoc` и `/openapi.json` защищены паролем.

## Установка

Команды выполняются на ВМ бэкенда из клона репозитория (`DEPLOY_PATH`).

1. Убедитесь, что A-запись `api.coupled.ru` указывает на эту ВМ, а порты 80 и
   443 открыты. Для выпуска сертификата через HTTP-01 это обязательно.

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

4. Выпустите сертификат только для API:

   ```bash
   sudo certbot certonly --webroot -w /var/www/certbot \
     -d api.coupled.ru --email <email> --agree-tos --no-eff-email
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
curl -m 5 http://<IP>:8000/health
```

Ожидаются редирект на HTTPS, ответ `{"status":"ok"}`, код 401 без пароля на
документацию и таймаут при прямом обращении к порту 8000.
