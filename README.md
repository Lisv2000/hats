# HATS — пакет задания для OpenCode
Это комплект спецификаций, не готовый торговый робот. Распакуйте архив в отдельную папку или аккуратно объедините с существующим проектом без перезаписи пользовательских файлов. Откройте папку в OpenCode и отправьте команду:

> Прочитай MASTER_PROMPT.md, AGENTS.md и все связанные спецификации. Проанализируй существующий проект, выполни этап 0 ROADMAP.md, затем приступай к этапу 1. Не включай LIVE и не отправляй реальные заявки. Обнови PROJECT_STATUS.md.

Файлы UTF-8. Для Telegram отправляйте ZIP как документ. Конфигурация в config/default.yaml; .env.example содержит только пустые поля. Не пересылайте заполненный .env через Telegram. Для уже существующего проекта сначала проверьте конфликты имён.

## Быстрый старт (этапы 0–1)
```bash
python -m venv .venv && .venv/Scripts/python.exe -m pip install -e ".[dev]"
PYTHONPATH=src .venv/Scripts/python.exe -m hats.main --config config/default.yaml --store data/state.sqlite --log logs/hats.log
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m ruff check src tests
.venv/Scripts/python.exe -m mypy src tests
```
Проверка API (read-only): `.venv/Scripts/python.exe scripts/api_probe.py` (токен из env `T_INVEST_TOKEN` или локального файла).
LIVE по умолчанию заблокирован: нужны `trading.live_enabled: true`, `TRADING_MODE=LIVE` и `HATS_LIVE_CONFIRM=I_UNDERSTAND_LIVE_TRADING`.
