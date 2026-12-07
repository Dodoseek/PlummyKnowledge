# PlummyKnowledge

[English version](README.md) — основной README с диаграммами и подробным описанием.

Open-source **self-hosted** платформа корпоративной базы знаний с AI-ассистентом. PlummyKnowledge подключает
источники документов, индексирует их, даёт сотрудникам безопасный поиск и отвечает на вопросы со **ссылками на
исходные фрагменты, которые проверяет backend**.

- **Данные остаются у вас:** документы, индексы, диалоги и настройки хранятся только в вашей инсталляции.
- **Любые модели:** облачные и локальные LLM (OpenAI, Anthropic, Ollama, OpenAI-compatible), отдельная модель для
  embeddings.
- **Проверенные цитаты:** модель может сослаться только на фрагменты, которые выдал ей backend; цитата открывает
  фрагмент во встроенном просмотрщике.
- **Минимум привилегий:** доступ проверяется до поиска, поэтому недоступный пользователю текст не попадает в модель.
- **17 языков интерфейса и писем:** русский, английский, арабский (справа налево), китайский (упрощённый и
  традиционный), нидерландский, французский, немецкий, индонезийский, итальянский, японский, корейский, польский,
  португальский (Бразилия), испанский, турецкий и украинский ([переводы](docs/guides/translations.md)).

> **Статус: 1.1.0** — вход через корпоративный OpenID Connect provider (SSO) поверх стабильного публичного
> контракта 1.x ([CHANGELOG](CHANGELOG.md)); ломающие изменения — только в major-релизах
> ([ADR-025](docs/adr/0025-semver-and-contract-stability.md)). Настройка SSO — [docs/guides/sso.md](docs/guides/sso.md).

## Демо

Локальное демо без API-ключей: стек со встроенной фейковой моделью и базой знаний из примеров документов.
Команды и ограничения — в [README.md](README.md#try-the-demo).

## Быстрый старт (разработка)

Нужен Docker с Docker Compose v2.

```bash
git clone https://github.com/Dodoseek/PlummyKnowledge.git plummy-knowledge && cd plummy-knowledge
docker compose up --build
docker compose run --rm migrate python -m plummy.cli setup link   # ссылка на мастер установки
```

Откройте напечатанную ссылку: мастер `/setup` спросит название организации, почту (с обязательным тестовым письмом)
и первого администратора, который подтвердит email кодом из письма; после этого открывается чат. Нет почтового
сервера — создайте администратора на сервере: `docker compose run --rm -it migrate python -m plummy.cli admin create
--email admin@example.com --display-name Admin`.
Настройки — в меню аккаунта внизу боковой панели: **Settings → AI providers** (провайдер; OpenAI, Anthropic и Ollama сами получают рекомендуемую чат-модель, а первый
провайдер OpenAI или Ollama сам получает профиль «Стандартный поиск»), **Documents** (базы знаний, загрузка документов и доступ), **Settings → Assistants**,
**Users**, затем **New chat**. Пошагово — в [README.md](README.md#first-steps).

## Production

```bash
sudo sh deploy/prod/init-secrets.sh
cp deploy/prod/prod.env.example deploy/prod/.env
docker compose -f compose.prod.yaml --env-file deploy/prod/.env --profile s3 up -d --build --wait
```

Сразу сохраните `deploy/prod/secrets/keyring.json` в защищённое место. Установка, обновление, backup и restore —
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

### Обновление

Одна команда делает backup, проверяет новую версию на вашей конфигурации, применяет миграции, запускает её и сама
откатывается при ошибке ([руководство](docs/guides/upgrade.md), [DEPLOYMENT.md §9](docs/DEPLOYMENT.md)):

```bash
sudo sh deploy/scripts/upgrade.sh X.Y.Z --backup-dir /srv/plummy-backups   # --check: только проверки и заметки
```

С версии 1.1.0 сначала перейдите на новый релиз (`git fetch --tags && git checkout vX.Y.Z`). Чтобы интерфейс
сообщал о новых релизах, задайте `UPDATE_CHECK_ENABLED=true` (по умолчанию выключено: инсталляция никуда не
обращается).

## Документация

Спецификации и ADR — на русском: [продукт](docs/PRODUCT_SPEC.md), [архитектура](docs/ARCHITECTURE.md),
[схема БД](docs/DATABASE_SCHEMA.md), [API](docs/API_CONTRACTS.md), [безопасность](docs/SECURITY_MODEL.md),
[развёртывание](docs/DEPLOYMENT.md), [roadmap](docs/DEVELOPMENT_ROADMAP.md), [ADR](docs/adr/README.md).

Участие — [CONTRIBUTING.md](CONTRIBUTING.md), уязвимости — [SECURITY.md](SECURITY.md). Лицензия —
[Apache License 2.0](LICENSE), см. [NOTICE](NOTICE).
