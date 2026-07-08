# QuizMaster

Простое веб-приложение для учета баллов в формате «Своя игра».

## Запуск

```bash
docker compose up --build
```

После запуска:

- табло: http://localhost:8000
- админка: http://localhost:8000/admin
- пароль по умолчанию: `admin`

## Настройки

Пароль и секрет сессии можно задать перед запуском:

```bash
ADMIN_PASSWORD='new-password' SESSION_SECRET='long-random-secret' docker compose up --build
```

SQLite хранится в Docker volume `quizmaster_data`, поэтому команды и баллы сохраняются после перезапуска контейнера.
