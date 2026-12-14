# DILILVI STARS — бот + миниапп на Railway

## Запуск
1. Создайте бота в @BotFather, возьмите токен.
2. Залейте папку на GitHub → Railway → New Project → Deploy from GitHub.
3. Variables:
   - `BOT_TOKEN` — токен бота
   - `ADMIN_ID` — ID менеджера (несколько: `111,222`). Узнать ID: @userinfobot
   - `MANAGER_USERNAME` — `dililvi` (необязательно)
4. Settings → Networking → **Generate Domain** (без домена миниапп не откроется).
   Ссылка подставится сама из `RAILWAY_PUBLIC_DOMAIN`, либо задайте `WEBAPP_URL`.
5. Менеджер должен один раз нажать /start у бота — иначе бот не сможет ему писать.

Проверка: откройте `https://ВАШ-ДОМЕН/health` → `ok`, затем в боте /start.
