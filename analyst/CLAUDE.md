# CLAUDE.md — Analyst (Analytics & Dashboard)

Инструкции для AI-агента, работающего за аналитика. Корневые `CLAUDE.md` и `TASKS.md` принадлежат PM (CONTRACTS.md §17); этот файл действует только для зоны аналитика.

## Порядок чтения перед работой

1. `CONTRACTS.md` (v1.1.0) — единственный источник схем, колонок, путей.
2. `AGENTS.md` — §9.4, §17, §18, §26, §27.1.
3. `analyst/TASKS.md` — текущие задачи аналитика.
4. `docs/ml1.md` — как устроены данные ML1.

## Роль

Analyst — Analytics & Dashboard. Владелец дашборда подтверждён командой (Айдар).
Работа с ИИ и данными кейса разрешена командой (AGENTS.md §26 — разрешение получено).

## Зона кода (можно менять)

```
notebooks/
analyst/
dashboard/
artifacts/analytics/
```

Нельзя менять: `src/*` (ML1, ML2, BE), `configs/`, `hackathon_cashback/` (официальные данные и валидатор), корневые `AGENTS.md`, `CONTRACTS.md`, `CLAUDE.md`, `TASKS.md`. Нужны изменения — описать проблему и предложить владельцу.

## Источники данных

| Что | Откуда | Владелец |
|---|---|---|
| Сырые данные | `hackathon_cashback/` | организаторы, только чтение |
| Панель, признаки, бюджетная база | `data/processed/*.parquet` (`python -m src.preprocessing --data hackathon_cashback`) | ML1 |
| Сегменты и профили | `artifacts/segments.parquet`, `segment_profiles.parquet`, `segment_category_profiles.parquet` | ML1 |
| Прогнозы | `artifacts/predictions.parquet`, `monthly_predictions.parquet`, `model_metrics.json` | ML2 |
| Снимок решений BE (один run_id) | реальный: `artifacts/manifest.json` → `snapshot_path`; демо: `artifacts/mock/decision/` (`python -m src.pipeline --mock`) | BE |
| `artifacts/analytics/legacy_v1/` (бывший data_v1), `scripts/build_features_v1.py` | устарело, только для сверки | Analyst |

Дашборд не читает `transactions.csv` при каждом запуске (CONTRACTS §13.1), только Parquet/JSON.

## Правила

- Колонки, типы и пути — строго по CONTRACTS.md. Не выдумывать отсутствующие колонки.
- Независимая проверка: считать своим кодом от сырых данных, не копировать расчёты BE/ML.
- История (2024–2025-09) и прогноз (2025-10…12) всегда явно разделены в тексте и на графиках.
- Корреляцию не выдавать за причинный эффект; эффект кешбэка — только сравнение treatment/control в том же месяце и категории.
- Ставки и оценки с малой поддержкой маркировать.
- Не выдумывать метрики; нет данных — писать «не оценено».
- Mock-данные маркировать `DEMO DATA — демонстрационные данные`; в финале mock запрещён.
- `random_state = 42`.
- Python у аналитика — 3.15 (CatBoost не ставится); дашборд: Streamlit 1.67 + Plotly, `width="stretch"` вместо `use_container_width`.
- Линтер: `ruff check .` и `ruff format --check .` (ruff 0.11.13, line-length 100, правила E4/E7/E9/F/I) — как в CI.
- Дашборд: `streamlit run dashboard/app.py`; другой снимок — переменная `DASHBOARD_SNAPSHOT`.

## Git

- Ветка аналитика: `feat/analyst-data` (рекомендованная в AGENTS — `feature/analytics`).
- Все коммиты — Conventional Commits: `type(scope): description`, scope `analytics`, `dashboard`, `data`, `docs`.
- Не коммитить большие CSV/Parquet без согласования (CONTRACTS §16).
- Синхронизация: `git fetch origin` → `git merge origin/main -m "chore: merge main into <branch>"`.

## Отчёт после задачи (AGENTS §0)

```
Owner: Analyst
Task:
Status: DONE / IN_PROGRESS / BLOCKED
Changed files:
Artifacts:
Tests:
Actual metrics:
Known limitations:
Next step:
```
