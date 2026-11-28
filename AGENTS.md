# AGENT.md — Т-Банк × ВШЭ: персональный кешбэк

> Общая спецификация для пяти участников и их AI-агентов. Язык обсуждения и документации — русский, имена модулей, функций, полей и коммитов — английский. Цель: сдаваемый CSV, сильная экономически обоснованная стратегия, интерактивный дашборд и максимум по рубрике 22/22. Документ является планом реализации, а не утверждением о выполненных экспериментах.

## 0. Инструкции для каждого агента

1. Перед изменениями прочитай этот файл, `docs/decisions.md`, `docs/contracts.md`, текущие задачи в `docs/status.md` и существующий код. Не начинай проект заново, если репозиторий уже существует.
2. Работай только в зоне своего владельца (раздел 5). Не изменяй чужие контракты без согласования с backend и капитаном. Если зависимость не готова, реализуй тестовую фикстуру с тем же контрактом, явно отметив `synthetic_fixture`.
3. Приоритет P0: правила и валидный submission → воспроизводимый baseline → end-to-end → модель и оптимизация → дашборд/защита. P1 — повышение качества и сравнение методов; P2 — необязательные улучшения. Не оставляй интеграцию на последние минуты.
4. Каждый этап заканчивай проверяемым результатом: код, тест, команда запуска, путь к артефакту, реальная метрика или явно описанный блокер. Не придумывай метрики, результаты, размеры сегментов, официальные правила или содержимое данных.
5. Не меняй исходные CSV, не используй данные после 2025-09-30 для финального обучения. На backtest признаки и сегменты строятся только из прошлого относительно проверяемого месяца. Не подгоняй решение под leaderboard через угадывание клиентов или скрытых данных.
6. Не коммить исходные данные, токены, `.env`, большие модели и временные артефакты. Секреты только локально; отправку на сервис выполняет капитан/назначенный человек. Не загружай данные во внешние LLM/API без разрешения. Используй идентификаторы только для join и вывода.
7. Отдавай предпочтение простому работающему коду: типизация публичных интерфейсов, функции с одной ответственностью, логирование, детерминированные seed=42, минимум зависимостей. Запускай тесты своей зоны и сообщай о непроверенных частях.
8. После задачи обнови статус: `owner | task | DONE/BLOCKED/IN_PROGRESS | artifact | test | next`. При конфликте правил останови финальный экспорт, а не всю разработку.

## 1. Источники и подтверждение правил (P0, первые 15 минут)

Источники: `Презентация кейса.pptx`, слайды 2–6; `Презентация кейса pdf(2).pdf`, страницы 7–13, 15–25; `Технический бриф хакатона.pptx`, слайды 2–12; `Кейс хакатон.docx`, разделы 1–3. Машиночитаемые `offer_rules.json` и `submission_template.csv` упомянуты в DOCX, но не были предоставлены при написании этого плана. CSV датасета также не были предоставлены. Фактические поля/разделители, размеры, единицы и правила необходимо проверить после получения данных.

| Параметр | PPTX/PDF — рабочий профиль `monthly` | DOCX — альтернативный `segment_quarter` |
|---|---|---|
| Бюджет | 0.4% квартальной базы | 0.25% квартальной базы |
| Период | Октябрь, ноябрь, декабрь 2025; ставки могут меняться | Один набор на весь квартал |
| Гранулярность | Клиент × месяц; сегментация необязательна по PPTX, но оценивается | Одинаковые ставки и категории для клиентов сегмента |
| Формат CSV | `user_id;month;category_id;rate_pct` | `user_id;category_id;rate_pct` |
| Минимум | 300 строк | Не указан |
| Число клиентов / операций / назначений | 1535 / 2 970 349 / 13 903 | 1535 / около 2.96 млн / 13 658 |
| Score | маржа × прирост оборота − 0.7 × кешбэк | Обсуждается полная экономическая стоимость; коэффициент 0.7 не указан |

**Решение по умолчанию, не подтвержденное организаторами:** `monthly`, так как PPTX содержит правила сервиса оценки. Капитан сверяет с актуальным `offer_rules.json`, шаблоном и судьей. При расхождениях фиксирует авторитетный источник и ответ в `docs/decisions.md`, backend обновляет `config/rules.yaml` и контракт, все участники получают уведомление. До этого допустим локальный прогон, но не официальная загрузка. Не пытайся объединить противоречивые правила в один CSV.

Предлагаемый конфиг (внутренняя схема, не копия официального JSON):

```yaml
profile: monthly
confirmed: false
history_end_exclusive: '2025-10-01'
base_year: 2024
months: ['2025-10', '2025-11', '2025-12']
allowed_rates_pct: [1, 2, 3, 5, 7, 10]
max_categories: 3
budget_fraction: 0.004
min_submission_rows: 300
submission_columns: [user_id, month, category_id, rate_pct]
submission_separator: ';'
policy_scope: user_month # segment_month или segment_quarter
score_cashback_weight: 0.7
seed: 42
```

Для `segment_quarter`: budget_fraction=0.0025, policy_scope=segment_quarter, min_submission_rows=null до подтверждения, колонки без month. Внутренние данные всегда содержат month; экспорт сжимает одинаковые условия квартала только после проверки. Коэффициент score для альтернативного профиля не считать официальным, пока он не подтвержден. Общая экономическая модель с полным кешбэком доступна при обоих профилях. Разделитель, кодировку, правила ошибок/возвратов, округление стоимости, идентификаторы и валидность пустого назначения проверить по официальным материалам/сервису. Не выдумывать JSON-ключи организаторов.

## 2. Бизнес-цель и математика

Покупка, которую клиент совершил бы и без акции, не является дополнительным доходом. Модель должна предсказывать реакцию на назначение, а не только популярность категории.

Обозначения: u — клиент, t — месяц, c — категория, r — ставка в процентах (например 5), p=r/100, m_c — доход банка на рубль оборота (например 0.02), x(u,t,c,r) ∈ {0,1} — назначение.

**Расчетный бюджет (hard constraint):**

- B_uc = сумма положительных покупок клиента u в категории c за все 12 месяцев 2024 / 12. Месяцы без покупок дают ноль. Не делить на число активных месяцев. Политику учета ошибок/дубликатов сверить с evaluator; сохранять отдельный расчетный ledger, не использовать очищенные от выбросов модельные суммы для бюджета.
- B_total = 3 × Σ_(u,c: eligible=1) B_uc.
- Limit = budget_fraction × B_total.
- Cost(u,t,c,r) = B_uc × p. Сумма Cost по всем выбранным строкам за квартал ≤ Limit. Для фиксированного предложения на квартал стоимость 3 × B_uc × p.
- Каждому клиенту в месяц 0–3 разных категорий; не больше одной ставки на (u,t,c); только eligible=1; r ∈ allowed_rates и r ≤ r_max_pct. Доля бюджета глобальная, не отдельная на месяц или сегмент.
- Для сегментной стратегии Cost(g,t,c,r) = Σ_(u∈g) B_uc × p. При квартальном профиле решение единое для всех трех месяцев и всех клиентов группы; нельзя исключать отдельных клиентов ради бюджета.

**Прогноз и целевая функция:**

- μ0 = E[Y(u,t,c) | do(rate=0), X до месяца t]; μr = E[Y | do(rate=r), X]. Y — оборот в согласованной с ML метрике; базовая версия — положительные успешные покупки. Проверить, насколько evaluator учитывает возвраты; для экономического анализа дополнительно показать net оборот.
- Δ = μr − μ0 (отрицательные значения сохранять). Начисленный ожидаемый кешбэк C_hat ≈ p × μr для положительных покупок, при наличии фактического механизма начисления откалибровать на `cashback_rub`. Не подменять C_hat расчетной Cost.
- V_score = m_c × Δ − 0.7 × C_hat — приближение официального score PPTX; V_profit = m_c × Δ − C_hat — оценка полного дополнительного финансового результата банка. Не называть V_profit фактической прибылью.
- Для мульти-категорий предполагаем аддитивность эффектов в MVP; возможное перетекание расходов и взаимодействие акций — ограничения модели. Проверяем общий оборот клиента в исторических экспериментах как диагностическую метрику при наличии времени.
- Стратегия: максимизировать Σ V_score × x (или робастную оценку) при hard constraints. Для `segment_month` агрегировать V_score по членам группы; `segment_quarter` дополнительно суммировать по месяцам. Бюджет не обязан исчерпываться. 300 строк — ограничение сдачи, а не показатель качества.

Пример (иллюстрация, не метрика датасета): B_uc=1000 ₽/мес, μ0=1000, μr=1800, r=1%, m_c=0.03. Δ=800, C_hat=18, Cost=10, V_score=11.4 ₽, V_profit=6 ₽. Эти три денежные величины различаются. При отсутствии uplift кешбэк может дать отрицательный результат даже в популярной категории.

## 3. Архитектурное решение

**Batch-first modular monolith + read-only API/dashboard.** Обучение и подбор выполняются пакетно, не по HTTP-запросу. Дашборд читает один и тот же неизменяемый snapshot, из которого экспортируется submission. PostgreSQL, брокер, микросервисы, Kubernetes и нейронные сети не нужны для MVP. Возможность масштабирования показываем через отделение вычислений и хранения, а не количество сервисов.

```mermaid
flowchart TD
  RAW[Raw CSV + official rules] --> PRE[Backend: schema + cleaning + monthly panel]
  PRE --> BASE[2024 budget ledger]
  PRE --> SEG[ML1: features + segmentation]
  PRE --> ML[ML2: baseline + causal response]
  SEG --> ML
  ML --> CAND[Candidate predictions for Oct-Dec]
  SEG --> OPT[Backend: constrained optimizer]
  BASE --> OPT
  CAND --> OPT
  OPT --> VAL[Independent validator]
  VAL --> RUN[Immutable run snapshot]
  RUN --> CSV[submission.csv]
  RUN --> API[FastAPI read-only]
  RUN --> ANA[Analytics: DuckDB views]
  ANA --> DASH[Streamlit + Plotly dashboard]
  API -. optional dashboard transport .-> DASH
  RUN --> CAP[Captain: metrics + defense + submission]
```

Стек (предложение команды, не требование): Python 3.11/3.12 (единая проверенная версия), DuckDB для CSV→агрегатов→Parquet/SQL, NumPy/Pandas для ML-таблиц, scikit-learn, CatBoost при наличии, SciPy MILP/HiGHS (плюс независимый greedy fallback), FastAPI + Uvicorn, Streamlit + Plotly, pytest, Git. Не добавлять Polars параллельно DuckDB без реальной причины. Без GPU. Docker необязателен: сначала проверенный локальный запуск. Зафиксировать реальные версии зависимостей в requirements/lock после первого smoke test.

```text
cashback-hackathon/
├── agent.md                  # общие инструкции (этот файл)
├── README.md                 # команды, результаты, ограничения
├── pyproject.toml
├── requirements.txt
├── .gitignore
├── .env.example
├── config/
│   ├── rules.yaml             # backend + captain
│   └── experiment.yaml        # seed, cutoffs, model options
├── data/
│   ├── raw/                   # immutable, gitignored
│   └── processed/             # parquet, gitignored
├── src/cashback/
│   ├── cli.py                 # backend: prepare/train/predict/optimize/validate/run
│   ├── config.py
│   ├── data/                  # backend: ingest, clean, panel, budget ledger
│   ├── contracts.py           # backend: schemas + types
│   ├── segmentation/         # ML1: features, fit, assign, profile
│   ├── ml/                   # ML2: features, response, backtest, predict
│   ├── optimization/         # backend: candidates, solver, fallback, validator, export
│   ├── api/                  # backend: read-only routes, schemas, repository
│   └── analytics/            # analytics: queries, metrics, views
├── dashboard/app.py          # analytics: Streamlit UI
├── tests/
│   ├── fixtures/
│   ├── test_data.py
│   ├── test_segmentation.py
│   ├── test_ml.py
│   ├── test_optimizer.py
│   ├── test_validator.py
│   └── test_api.py
├── artifacts/runs/<run_id>/   # immutable outputs, gitignored
├── docs/                      # contracts, status, decisions, EDA, experiments, pitch
└── scripts/                   # optional reproducible commands
```

## 4. Контракты данных (заморозить к 11:30)

Идентификаторы `user_id`, `category_id`, `segment_id` — строки без неявного преобразования ведущих нулей; `month` — строка YYYY-MM, timestamps — datetime, `rate_pct` — целое число процентов (0 только внутри модели), `*_rub` — float64 в аналитике; бюджетный ledger — DECIMAL/Decimal без промежуточного округления, точная конвенция после сверки с evaluator. Схемы валидируются на границах. Nullable поля явно описывать. Все ключи уникальны, join с проверкой кардинальности.

| Артефакт | Владелец | Ключ | Обязательные поля помимо ключа |
|---|---|---|---|
| `data/processed/users.parquet` | BE | user_id | поля users, bank_segment (переименовать исходный segment), разрешенные признаки |
| `data/processed/categories.parquet` | BE | category_id | name, slug, eligible, m_c, r_max_pct |
| `data/processed/monthly_panel.parquet` | BE | user_id, month, category_id | spend_pos_rub, refund_rub (неотрицательная величина), spend_net_rub, txn_count, cashback_rub, assigned_rate_pct, has_offer |
| `data/processed/budget_base.parquet` | BE | user_id, category_id | base_2024_month_rub, eligible |
| `data/processed/data_quality.json` | BE | — | row_counts, nulls, error_labels, duplicates, excluded, cleaning_policy, raw_fingerprint |
| `segments.parquet` | ML1 | user_id | segment_id, segment_name, feature_cutoff |
| `segment_profiles.parquet` | ML1 | segment_id | n_users, spend_mean_rub, txn_mean, top_categories (JSON/list), описание, method |
| `candidates.parquet` | ML2 | user_id, month, category_id, rate_pct | segment_id, mu0_rub, mur_rub, uplift_rub, expected_cashback_rub, support_n_treated, support_n_control, confidence_flag, model_id; optional uplift_se_rub |
| `selected_offers.parquet` | BE | user_id, month, category_id | segment_id, rate_pct, base_2024_month_rub, budget_cost_rub, mu0_rub, mur_rub, uplift_rub, expected_cashback_rub, score_hat_rub, profit_hat_rub, decision_reason, model_id |
| `backtest_metrics.json` | ML2 + ML1 | — | cutoffs, folds, methods, spend_mae, supported_policy_value, matched_count, diagnostics, limitations |
| `submission.csv` | BE | profile-dependent | точный формат раздела 1 |
| `validation.json` | BE | — | valid, violations, budget_limit_rub, budget_used_rub, rows, users_with_offers, profile, confirmed |
| `metrics.json` | BE + analytics | — | score_hat_rub, profit_hat_rub, uplift_hat_rub, expected_cashback_rub, budget_*_rub, coverage, solver_status, model_id, run_id |
| `manifest.json` | BE | run_id | schema_version, created_at, git_commit, raw_hash, config_hash, model_id, seed, cutoffs, artifact_hashes, is_fixture |

Все файлы без `data/processed/` находятся в `artifacts/runs/<run_id>/`. Таблицы `selected_offers` и `segments` — единственный источник истины для результата. `metrics.json` проверяется повторной агрегацией selected_offers. При отсутствии предложения клиент остается в segments, но не в selected_offers. В `candidates` нет rate=0, baseline хранится в mu0; rate=0 допустим только в обучении/предсказании контрольного сценария. Для каждого финального user/category/month одна и та же mu0 при всех r. `support_n_*` — фактические наблюдения соответствующей группы, если модель глобальная определить область поддержки в docs; не выдумывать доверительные оценки. Данные прогонов пишутся сначала во временную директорию, публикуются после проверки атомарно; `latest` — указатель на валидный нефейковый run. Дашборд принимает конкретный run_id, не смешивает результаты разных прогонов.

## 5. Разделение команды и агентов

### BE — Backend / интеграция / оптимизатор (пользователь)

Владеет `src/cashback/{data,optimization,api,config.py,contracts.py,cli.py}`, конфигом, общими тестами, сборкой, экспортом. Не обязан обучать ML или рисовать dashboard. Оптимизатор — задача BE с математической консультацией ML2. P0 задачи по порядку:

- BE-01: scaffold, venv, gitignore, config, schemas, небольшой deterministic fixture, README команд. Попросить остальных согласовать контракт, сразу выдать fixture dashboard/ML.
- BE-02: проверить raw schemas, загрузить через DuckDB с явными типами, quality report, агрегаты и независимый ledger. Передать ML панель к 12:00. Не ждать ML для следующих шагов.
- BE-03: реализовать `optimize(candidates, budget_base, categories, rules, segments)`, сначала greedy + feasibility repair/проверка минимума строк, затем MILP; функции экономического расчета и бюджетных ограничений централизованы.
- BE-04: `validate_submission(path, raw_or_ledger, categories, users, rules, segments)` — независимая перепроверка CSV, не доверять cost из оптимизатора; `export_submission` — deterministic sort, без индекса, точный header.
- BE-05: CLI и run snapshots; локальный end-to-end на фикстуре и baseline; передать реальный валидный run капитану и аналитику.
- BE-06: read-only FastAPI, /docs, health, агрегаты/фильтры и скачивание; если время ограничено — Streamlit читает Parquet напрямую, CLI и validator важнее API.
- BE-07: интеграционные тесты, чистый запуск и заморозка версии. Показать архитектуру, время прогона и масштабирование капитану.

### ML1 — сегментация и поведенческие признаки

Владеет `segmentation/`, тестами сегментации и профилями сегментов. P0: построить сегментацию на 2024 (стабильная, до кампаний) и правило назначения для новых/неактивных. Сравнить хотя бы `bank_segment`, rule-based RFM/категорийные доли и KMeans (k=3..8) по интерпретируемости, размерам групп, silhouette при корректной стандартизации, устойчивости seed/периодов и историческому policy value, если доступно. Не выдавать silhouette за бизнес-метрику. Выбрать одну схему, назвать группы по наблюдаемым данным, не заранее. Передать mapping/profile к 12:30, результаты сравнения к 14:00. Помочь ML2 с признаками и support по сегментам. P1: обновляемая сегментация только при корректном temporal backtest и четкой версии.

### ML2 — оценка реакции на кешбэк и прогноз

Владеет `ml/`, кандидаты и backtest. P0: проверка рандомизации/поддержки, простой прогноз без акции и shrinkage uplift по (segment,category,rate) или (category,rate) с fallback. К 13:15 выдать кандидатов с контрактом; к 14:00 — первую валидацию и сравнение. P1: CatBoost S-learner или T-learner при достаточном support, временная проверка, uncertainty, rate calibration, передача выбранной модели. Не использовать `cashback_rub` текущего месяца как признак, не обучаться только на пользователях, совершивших покупку.

### AN — аналитика, EDA, дашборд

Владеет `analytics/`, `dashboard/`, EDA и графиками. Сразу использует fixture для UI; не ждет backend/API, читает snapshot напрямую по согласованному контракту. Проверяет data quality, характер сезонности, распределения, сегменты, реакцию на ставку/маржу, интерпретации. К 14:00 UI с фильтрами и минимум 3 содержательными графиками; к 15:30 переключение на реальный snapshot; к 16:30 отчет с фактическими числами и 3–5 выводами. Передает капитану экспорт графиков и сценарий демонстрации. Проверяет, что фильтры реально меняют все относящиеся показатели.

### CAP — капитан, продукт, защита, официальный рейтинг

Владеет `docs/decisions.md`, `docs/status.md`, журналом отправок, презентацией, координацией. В начале подтверждает правила и токен/сервис, согласует scope; в течение дня собирает факты, не ждет 17:15 для начала слайдов. Проводит синхронизации, помогает устранять блокеры, ведет журнал попыток и выбирает модель по правилам сервиса. Готовит 5 минут объяснений + 2 минуты демо, резервные скриншоты, ответы жюри. Финальные публикации — только валидный нефейковый run.

### Координация

Ветки: `backend/core`, `ml/segments`, `ml/response`, `analytics/dashboard`, `docs/pitch`; отдельный worktree/clone для каждого агента, чтобы не пересекаться. Короткие commits, merge небольшими порциями, PR/проверка владельцем контракта; не перезаписывать рабочие файлы другого участника. `main` поддерживается запускаемым. Капитан фиксирует cutoffs/решения; каждый передает артефакты с run_id и командой воспроизведения. Контракт меняется через согласованный diff, version bump и обновление фикстур/тестов. Не хранить гигантские parquet в Git; передавать через согласованное локальное/командное хранилище.

## 6. Данные: алгоритм предобработки и признаки

Файлы из технического брифа: users.csv (анкета), transactions.csv (tx_id,user_id,card_index,ts,amount_rub,cashback_rub,error,channel,merchant_id,mcc,category_id,merchant_city,region), offers_log.csv (user_id,month,category_id,rate_pct), categories.csv (category_id,slug,name,eligible,m_c,r_max_pct), cards.csv (user_id,card_index,card_type,has_chip,credit_limit_rub,open_ym), mcc_catalog.csv (mcc,mcc_description,category_id). Дополнительные поля users см. бриф. Реальная схема и фактические counts — после ingest.

Порядок:

1. Прочитать schema, delimiter/encoding, head, nulls, cardinality, date bounds, типы ID, ошибки и уникальность tx_id. Считать сырой fingerprint. Проверить ссылки users/categories; отдельно отчет об unknown IDs. Не исправлять незаметно. Дубликат с конфликтующими данными — ошибка или карантин, не произвольный first.
2. Нормализовать строковые значения и пропуски; `error` сначала исследовать (не предполагать, что пустая строка и NaN единственные успешные значения), определить successful. MCC использовать для сверки/документированного восстановления, если подтверждено; не размножать строки join. Отрицательные суммы — возвраты, а не выбросы. Для модельного gross исключать их, для net учитывать отдельно; фактический cashback хранить без произвольного знака/округления. Аномалии исследовать, winsorize только модельные признаки/таргеты и только по train; проверить, не исказили ли экономическую оценку. Бюджет — отдельный ledger с точными официальными правилами.
3. Сформировать агрегаты на (user_id,month,category_id) через DuckDB, включая месяцы без операций; полный panel eligible категорий для обучения (и другие категории для поведенческих признаков при необходимости). Левый join offers по трем ключам, отсутствующее назначение = rate=0. Проверить отсутствие конфликтов повторного назначения, отличать назначение от факта покупки и выплаты. Назначение без покупки: Y=0, rate>0. Неназначенная категория без покупки: Y=0, rate=0. Учитывать момент доступности клиента, если известен; не объявлять несуществовавший аккаунт контрольным наблюдением без проверки.
4. 2024 — no-treatment baseline, сезонность и сегментация; 2025-01..09 — randomized offers + контрольные наблюдения. При обучении по 2025 контроль — те, кому не назначено предложение в данной категории и месяце, а не те, кто не получил выплаты. Проверить, может ли клиент иметь акции в других категориях; это потенциальный spillover.
5. Features только as-of начала месяца: лаги 1/3/6 месяцев, средние/суммы/частоты, recency, доля категории, активные месяцы, средний чек, дисперсия/тренд, month-of-year, baseline в том же месяце 2024, доля online/NFC, previous offer rate (при необходимости, только прошлый месяц), маржа и category_id. Для Q4 предсказаний все признаки зафиксированы на 2025-09-30: октябрьские фактические покупки не известны для ноябрьского прогноза. Использовать фиксированный срез и календарный месяц, либо явно моделировать рекурсивно (P2, не нужно).
6. Сегментация: log1p объемов, RFM, доли категорий, активность, сезонность; scaler и imputer fit на допустимой истории. `users.segment` — bank_segment, не подменять своей сегментацией. `age_at_window_end` — возраст на конец 2025, не использовать напрямую; при необходимости вычислить возраст as-of. Не использовать финансово/демографические snapshot-поля с неизвестной датой состояния в temporal validation; предпочтение транзакционным признакам. Пол, долговая нагрузка, кредитный рейтинг не нужны для MVP; анализ групп — без дискриминационных решений, минимизация данных.
7. Доказательства: сохранить реальные counts до/после очистки, примеры ошибок/пропусков, долю no-spend, сверку сумм с raw, список feature names и cutoff. Валидация: нет неизвестных FK в финальном наборе, нет будущих транзакций, panel unique, spend_pos/refund ≥0, spend_net=spend_pos-refund, baseline cost denominator=12.

## 7. ML: реалистичный план на хакатон

### M0 — обязательный baseline

Прогноз без акции: средний/сезонный оборот за 2024 с поправкой на тренд по прошлым месяцам контроля 2025 (или простое сглаживание, если мало наблюдений). Сравнить naive 1% top-category как бизнес-baseline (оптимизировать под те же ограничения и покрытие; не подавать незаконный CSV). Еще один baseline — no offer, score=0 по определению сравнения, но он не подходит для загрузки при минимуме 300. Для реального первого submission использовать M1, либо простую M0 эвристику с честным описанием предположения о реакции, если M1 блокирован. Не выдавать популярность за uplift.

### M1 — основной надежный метод: сегментный uplift с частичным пуллингом

Проверить рандомизацию по данным: распределение ставок/категорий/месяцев, баланс предтритмент-признаков, support control и treatment, неравномерность propensity по контексту. Для исторического месяца построить baseline b из прошлых данных; Z=Y−b (variance reduction). Сравнить mean(Z | rate=r) − mean(Z | rate=0) внутри category, segment и по сопоставимым месяцам/контекстам. При неравных вероятностях учитывать страты/propensity (см. M2 validation). Сгладить шум: tau_shrink = w*tau_group + (1−w)*tau_parent, w=n_eff/(n_eff+α), n_eff гармонического типа 1/(1/n_t+1/n_c), α выбрать по temporal validation. Parent — category/rate, далее более общая оценка; не экстраполировать неизвестный treatment без флага. Учитывать абсолютные и относительные различия, отрицательный uplift не обнулять в отчете; прогноз оборота неотрицателен. Для каждой разрешенной ставки прогноз μr=max(0, μ0+tau_shrink). Калибровать на held-out месяцах. Сохранить support, уровень fallback и интервал/оценку ошибки, если посчитаны корректно. Для низкой поддержки использовать консервативную стратегию.

### M2 — улучшение: CatBoost S-learner / alternative T-learner

Один pooled regressor на наблюдениях 2025 (Y или residual Y−baseline), признаки до месяца, category, segment, assigned_rate, календарные признаки. Rate как числовой treatment или категориальный с явным 0. Train на фактической назначенной ставке; для одного X предсказать сценарии rate=0 и все допустимые r, разность дает оценку условного эффекта. CatBoostRegressor с ограниченными depth/iterations и early stopping на временной валидации. Не использовать `user_id` как категориальный признак. Если редкие ставки, предпочесть pooled S-learner, а не независимые модели для каждого r. T-learner — сравнение при support и времени. Альтернатива: two-part model вероятность покупки × ожидаемый чек/сумма, если нулей очень много. Не обещать точный causal effect без предпосылок: randomized treatment при проверенной поддержке/балансе, корректный учет контекста и отсутствие сильного interference.

### Temporal backtest и оценка качества (P0)

- Пример folds: train 2025-01..06 → validate July, train 01..07 → validate August, final holdout September после выбора метода; для финала fit 01..09. Если мало времени: train 01..07, validation Aug, holdout Sep. 2024 доступен во всех folds; лаги строго до тестового месяца. Если holdout уже использован для выбора, назвать его validation, не независимым test. Fit preprocessing внутри fold; кластеризация на 2024 может быть общей.
- MAE/RMSE по фактическому spend на observed treatment — качество factual prediction, но не доказательство uplift. Показать сравнительную таблицу M0/M1/M2 (или M0/M1, если M2 не успели), время, calibration по ставкам, средний uplift с support. Не использовать AUC, если цель непрерывный оборот. Для каждой стратегии одинаковые cutoffs, rules и budget convention.
- Для оценки политики использовать randomized logged data. Если известны/надежно оценены propensity p(a|X), есть overlap и единица решения корректна, применить IPS или doubly robust на held-out. Для одной user-month-category: reward_obs = m_c*Y − k*cashback_actual; no-offer policy reward baseline вычесть на той же популяции. DR(π)=mean[q(X,π(X)) + I(A=π(X))/p(A|X)*(R−q(X,A))]; value uplift = DR(π)−DR(0), где q — модель reward, обученная без validation rows. Зафиксировать способ оценки propensity (не предполагать равномерную выдачу), долю matches, min p, ESS=(Σw)^2/Σw², clipping и sensitivity. При отсутствии support не выдавать off-policy value как надежный; показать supported strata comparison + ограничения. Для множественных одновременных акций это приближение по категории, не доказательство joint policy effect. Cluster bootstrap по клиенту, если время и support; не ресемплировать строки как независимые.
- Для backtest политики формировать кандидатов и оптимизировать до раскрытия фактического outcome месяца; распределить бюджет на проверяемый горизонт с явно описанным правилом (например 1/3 для одномесячного теста). Не сравнивать несопоставимые горизонты. Сохранить отрицательные результаты и неопределенность. Оценивать отдельно predicted score, off-policy estimate, public leaderboard и полный proxy-profit.

### Финальный прогноз и инновация

Сгенерировать декартово произведение users × 3 месяца × eligible categories × допустимые rates, батчами; для всех моделей одинаковый контракт. Для no-history клиента fallback к общему/category-сегментному среднему с флагом. Не считать нулевой baseline основанием для бесконечного ROI. Инновационный подход для защиты: объединяем сегментацию, причинную оценку реакции и оптимизацию глобального бюджета; P1 — robust score `V_score − λ * uncertainty_rub` или shrinkage с явным sensitivity. Не заявлять, что это уже проверено, пока нет эксперимента.

## 8. Backend: оптимизация, валидация и API

### 8.1. Решатель (P0)

Отдельный модуль решателя принимает candidates и ledger, не знает о CatBoost или Streamlit. Сначала проверяет coverage кандидатов, соединяет категории/сегменты, пересчитывает cost и value, исключает запрещенные ставки. Не исключать все отрицательные кандидаты без проверки min_rows. Удалять только заведомо доминируемые варианты внутри одной группы назначения при одинаковом количестве экспортируемых строк (cost не меньше и value не больше другого). При робастном objective хранить отдельно raw score и optimized value.

Для `user_month` переменная x для каждого (u,t,c,r); для `segment_month` — (g,t,c,r); для `segment_quarter` — (g,c,r) с агрегатами трех месяцев. Вес `rows_i` для user_month=1, segment_month=size(g), segment_quarter=size(g) в официальном CSV без month. Внутренние selected_offers квартальной стратегии разворачиваются по трем месяцам, но проверка min_rows выполняется по экспортируемому CSV. Для `segment_month` во всех месяцах одни и те же членства (MVP). Все члены включаются при выборе, даже если у кого-то нулевой baseline.

```text
maximize Σ value_i * x_i
subject to
    Σ cost_i * x_i <= budget_limit
    Σ_r x_[entity,period,category,r] <= 1
    Σ_(category,r) x_[entity,period,category,r] <= 3
    Σ rows_i * x_i >= min_submission_rows    # только если задано
    x_i ∈ {0,1}
```

1. Greedy fallback: сначала положительные значения, сортировка по value/cost, затем value, затем ключ для tie-break; cost=0, value>0 — приоритет, но subject to cap/category/rows. Хранить счетчики, использовать единый can_add. Для сравнения также greedy по абсолютному value. Не обещать оптимальность.
2. Если минимум строк не достигнут, не записывать произвольные строки: попытаться добавить допустимые варианты с минимальным cost и наименьшим падением objective; при необходимости построить отдельное дешевое feasible решение, заменить/удалить дорогие варианты, или выполнить feasibility MILP. При 300 строках user_month использовать сначала самых дешевых кандидатов с учетом лимита и предпочтением большего value. Для сегментных блоков проверять фактический размер. Если greedy не смог, это не доказательство infeasibility.
3. P1/при наличии времени: `scipy.optimize.milp` (HiGHS) с sparse constraints, `integrality=1`, bounds 0..1, minimize −value, time_limit 30–120s, контролируемый mip_rel_gap. На user-level использовать ограничение времени и sparse matrix, не строить плотную матрицу. Сегментная оптимизация намного меньше. Сохранять статус solver, objective, gap при наличии, elapsed; при timeout принимать только проверенный feasible incumbent. При отсутствии incumbent — fallback. Сравнить greedy vs MILP на одинаковых входах, не объявлять global optimum при timeout. При rounding 0/1 перепроверить все hard constraints независимым валидатором; при превышении бюджета — repair или fallback, не игнорировать.
4. Большая база: лагранжева релаксация `value−λ*cost`, для каждой entity/period выбрать лучшую ставку по каждой категории и top-3 положительных; искать λ по бюджету, обработать разрывы и выполнить глобальный repair. Сегментная версия оптимизируется на агрегатах, затем разворачивается, поэтому масштабирование не требует огромного MILP. Min rows учитывать отдельным constraint/feasibility step; двоичный поиск λ сам по себе не гарантирует оптимум или минимальное покрытие.
5. Сравнить результаты при user_month и segment_month по одной экономике/бюджету. Если подтвержден segment_quarter, user_month не допускается как финальный вариант, только как исследовательский ориентир. Не жертвовать валидностью для улучшения публичного score.

### 8.2. Независимый валидатор и экспорт

Validator читает фактический CSV как строки и источники справочников/ledger, а не память оптимизатора. Проверяет:

- Кодировку и точный header/порядок/разделитель, отсутствие index, пустых ключей, extra columns, NaN/inf, нецелых ставок и malformed CSV.
- user/category FK, eligible, allowed_rates_pct и категорийный cap; months только из config; уникальность ключа (user,month,category) или (user,category) в зависимости от profile; не более 3 категорий на клиента в соответствующем периоде.
- При сегментном профиле сопоставить множества (category,rate) всех пользователей каждого сегмента, включая пустые; fixed-quarter профиль проверяет идентичность выбранных условий во всех трех внутренних месяцах до collapse.
- Количество строк после экспорта, бюджет пересчитать по ledger с rate/100 (для fixed-quarter ×3). Ограничение ≤ без допуска, способ точного сравнения по правилам evaluator. Для надежности использовать небольшой документированный запас (например 0.1% лимита) в optimizer, а не ослаблять валидатор.
- Полный результат `valid`, список нарушений с примерами, budget_used, budget_limit, remaining, rows, coverage; non-zero exit при ошибке. Проверка официального JSON/template и `confirmed=true` — отдельный release gate. Невалидный run не публикуется как latest. Если бюджет невозможно соблюсти при min_rows, вывести диагностическое объяснение; проверить официальный формат, кандидатов и feasibility solver, обратиться к капитану, не снимать constraint самостоятельно.
- Экспорт: стабильная сортировка по user_id, month (если есть), category_id, integer rate, UTF-8/точная конвенция из шаблона, atomic write; сопоставить exported rows с selected_offers после раскрытия/сжатия, сверить суммы. Dashboard никогда не экспортирует отфильтрованный набор под именем official submission.

### 8.3. API (P1, после работающего CSV и pipeline)

FastAPI read-only; локальный demo не требует auth, не публиковать наружу необработанную анкету. API читает precomputed snapshot, не запускает тренировку. `run_id` безопасно разрешать по реестру, не принимать произвольные пути. При доступе через браузер CORS только для нужного origin; при Streamlit server-to-server обычно не нужен. SQL параметризовать; пагинация и верхний предел limit. Ошибки 400/422 для некорректного запроса, 404 для run, 503 при отсутствии валидного snapshot. OpenAPI автоматически, ручной smoke test и pytest TestClient.

| Method & path | Назначение | Ответ |
|---|---|---|
| `GET /health` | Проверка процесса и готовности snapshot | status, ready, latest_run_id |
| `GET /api/v1/runs` | Валидные прогоны | run_id, model_id, profile, created_at |
| `GET /api/v1/runs/{run_id}/summary` | KPI с фильтрами | filtered + global budget, counts, value estimates |
| `GET /api/v1/runs/{run_id}/segments` | Список и профили | segment_id, name, n_users, KPIs |
| `GET /api/v1/runs/{run_id}/categories` | Справочник | category_id, name, eligible, m_c, r_max_pct |
| `GET /api/v1/runs/{run_id}/offers` | Пагинированные назначения | total, limit, offset, items |
| `GET /api/v1/runs/{run_id}/breakdown` | Агрегация | group_by=segment/category/month/rate, rows |
| `GET /api/v1/runs/{run_id}/submission` | Полный валидный CSV | attachment, text/csv |

Общие query filters: segment_id, category_id, month; необязательные, поддержка multiple values при необходимости. При пустом результате 200, zero counts, undefined ratio=null, не падать. Для KPI отдельно `budget_limit_global_rub` (не меняется от фильтров), `budget_used_filtered_rub`, `budget_used_global_rub`, `selected_users`, `population_users_in_segment`, `offers_count`, `uplift_hat_rub`, `cashback_hat_rub`, `score_hat_rub`, `profit_hat_rub`, `coverage_pct` с явно определенным знаменателем. При фильтре категории/месяца coverage = unique selected users / full population выбранных сегментов; подпись объясняет смысл. Не считать filtered selection из суммы distinct по нескольким месяцам. Аналитик реализует общую SQL-логику в `analytics/queries.py`, API использует ее при согласовании, без дублирования формул. Для MVP Streamlit читает parquet напрямую, но API должен выдавать те же агрегаты, если реализован.

### 8.4. CLI и воспроизводимость (P0)

Команды — предлагаемый публичный интерфейс; backend обязан реализовать и проверить их или обновить README с фактическим синтаксисом. Не обещать, что они уже существуют.

```bash
python -m venv .venv
# activate .venv according to OS
python -m pip install -e .
python -m cashback.cli prepare --raw data/raw --config config/rules.yaml
python -m cashback.cli train --config config/rules.yaml --model m1 --run-id baseline
python -m cashback.cli predict --config config/rules.yaml --run-id baseline
python -m cashback.cli optimize --config config/rules.yaml --run-id baseline
python -m cashback.cli validate --config config/rules.yaml --run-id baseline
python -m cashback.cli run --config config/rules.yaml --model m1 --run-id final-m1
python -m pytest -q
python -m uvicorn cashback.api.main:app --host 127.0.0.1 --port 8000
python -m streamlit run dashboard/app.py
```

`prepare` кэширует агрегаты по raw/config hash; train/predict не обязаны быть внутри API. `run` оркестрирует шаги и прекращается при первой ошибке. Воспроизвести на другой машине из clean clone, зависимостей, исходных файлов, config и seed; проверить hash CSV и ключевые KPI (если backend ML недетерминирован, документировать tolerances и источники). Логировать время каждого шага и размер артефактов. При CLI split-шаге публиковать snapshot только после validate. Фикстура отдельной командой/директорией; никаких fake scores на защите.

## 9. Дашборд и аналитика (3 балла за визуализацию + 3 за EDA)

Одна аккуратная Streamlit-страница или 3 вкладки, без отдельной SPA. Указать run_id, метод, профиль правил, дату среза, статус валидации. Не смешивать фактическую историю и прогноз Q4: подписи «Исторические данные» / «Прогноз модели». Числа рублей и процентов с единицами, denominator, округление только на UI. Бюджетный лимит неизменен под фильтрами, используемый бюджет и выбранные назначения изменяются.

**Вкладка «Стратегия» (обязательная):**

- Фильтры сегмента, категории, месяца (при quarter все месяцы показывают одинаковую политику, денежные прогнозы могут отличаться). Сброс фильтров; понятное состояние отсутствия данных. KPI: бюджет использован/лимит, прогноз дополнительного оборота, ожидаемые выплаты, predicted score, proxy-profit, число клиентов и назначений. Не показывать глобальный score как фильтрованный.
- Stacked/grouped bar: budget_cost по сегментам или категориям; глобальный остаток отдельно. Heatmap: segment × category с rate/coverage, для user-level не усреднять ставки без маркировки (показать доминирующую ставку и распределение, либо средневзвешенную с определением веса). Таблица selected_offers с rate, expected uplift, cost, value, reason; загрузка полного official CSV отдельно.
- Сравнение baseline vs выбранная стратегия по метрикам на одинаковом горизонте. При отсутствии фактического backtest показать «не оценено», а не нули.

**Вкладка «Клиенты и сегменты»:** размер, spend/activity, доли категорий, seasonality по месяцам 2024, визуальный профиль сегмента, сопоставление с bank_segment. Сравнить поведенческие различия и объяснить зачем алгоритм использует группы. При фильтре сегмента/cat корректно обновлять профиль и графики; если график не применим к фильтру (например размер сегмента), явно обозначить это и не изображать фильтрованность. Названия групп — только по реальным результатам.

**Вкладка «Эффект кешбэка»:** число наблюдений на каждую ставку, uplift по категории/ставке с support/CI если рассчитан, историческое сравнение treatment/control, scatter margin vs expected value с размером точки по budget, waterfall `m_c*Δ − cashback*weight`. Для EDA показать хотя бы 3 интерпретированные закономерности: сезонность/категории, различия сегментов, реакция/маржа и стоимость. Каждая: числовое наблюдение, график, объяснение, действие алгоритма. Не выбирать выводы только по визуальной корреляции или малой выборке. Отдельно data quality и model comparison для защиты.

Acceptance: один и тот же run_id во всех вкладках; минимум 3 содержательных графика; реальные фильтры по всем трем измерениям; ручные проверки «все», конкретный сегмент, конкретная категория, пустое пересечение; filtered sums совпадают с SQL/Pandas независимой агрегацией, CSV download hash совпадает с validated export. Фикстура не может быть финальным источником.

## 10. План дня и точки интеграции

Источник расписания: PDF, стр. 7–8: бриф 10:30–11:00, разработка 11:00–14:00 и 14:30–17:15, перерыв 14:00–14:30, stop code 17:15, подготовка 17:15–17:45, загрузка презентации до 17:45, защита 18:00–19:40. 7 минут на команду, из них 2 — демонстрация. Все сроки ниже — внутренние ориентиры; соблюдать официальные окна кодирования.

| Время | Backend | ML1 | ML2 | Аналитик | Капитан / контрольная точка |
|---|---|---|---|---|---|
| 10:30–11:00 | обсудить интерфейсы | идея сегментов | экономика/score | макет дашборда | подтвердить правила, сервис, роли; без кодирования |
| 11:00–11:30 | scaffold + fixture + config | изучить данные/контракт | метод baseline | запустить UI на fixture | зафиксировать contracts, rules, status |
| 11:30–12:00 | ingest, panel, ledger | агрегаты/feature design | проверить randomization, propensity | EDA raw/quality | проверить data delivery |
| 12:00–12:45 | greedy + validator | кластеры, mapping к 12:30 | M0/M1 support + прогноз | сегменты/графики | собрать сюжет презентации |
| 12:45–13:15 | CLI, smoke test | profile/интерпретация | M1 candidates | фильтры, KPI | проверить обязательные артефакты |
| 13:15–14:00 | реальный end-to-end + CSV | сравнить сегменты | temporal backtest | UI на реальном run при готовности | baseline demo, первая сдача при confirmed rules |
| 14:00–14:30 | перерыв | перерыв | перерыв | перерыв | перерыв; без разработки |
| 14:30–15:30 | MILP, API при готовности P0 | устойчивость/сегментный вариант | CatBoost M2, comparison | polished dashboard + EDA | записать фактические метрики; 2–3 осмысленные сдачи при готовности |
| 15:30–16:15 | интеграция лучшего метода, regression tests | оценка стратегии | финальный fit и кандидаты | финальный run, сравнение графиков | принять выбранную архитектуру/метод |
| 16:15–16:45 | clean run, повторная валидация | итоговые профили | проверить metrics | сверка KPI/CSV | контроль рубрики, демо, выбор/отправка финальной версии |
| 16:45–17:15 | freeze features, исправлять только критические баги | проверка артефактов | проверка воспроизводимости | резервные скриншоты | release tag, убедиться в загрузке CSV по правилам |
| 17:15–17:45 | STOP CODE, без изменений проекта | — | — | — | подготовка защиты и загрузка презентации |
| 18:00–19:40 | готов ответить на техвопросы | сегментация | эффект/метрики | демо/выводы | защита в назначенный слот |

Gates: 11:30 — все знают schema; 12:00 — real panel или эскалация; 13:15 — ML candidates либо fallback; 14:00 — валидный baseline run/дашборд, если данные и правила доступны; 15:30 — решение сравнения методов; 16:45 — frozen validated candidate; 17:15 — никаких изменений кода. Каждые 30–45 мин короткий sync: готово, блокеры, ожидаемый артефакт. При отставании отключить P2, затем API/Docker/сложную ML-модель, не отключать validator, dashboard, baseline и evidence.

## 11. Сервис оценки и стратегия сдач

Из PPTX слайда 6: Score=Σ(m_c×прирост оборота)−0.7×выплаченный кешбэк, среднее 32 прогонов против сценария без новых акций. До 10 сдач, интервал между принятыми ≥5 минут. На 30% клиентов выбирается первая сдача с максимальным публичным score, округленным до рубля; на остальных 70% определяется место. Не предполагать, что последняя загруженная версия автоматически итоговая. Неизвестны URL, точный submission deadline, механика ошибки, rounding budget; капитан уточняет.

- Планировать 3–5 осмысленных вариантов вместо исчерпания лимита: M1 robust baseline; M1 с оптимизацией; M2 при подтвержденном улучшении; один сегментный вариант или изменение uncertainty; финальный только при наличии оснований. Все при confirmed rules и validated CSV. Количество — предложение, не обязательство. Не тратить отправки на отладку формата, насколько возможно проверять локально.
- Журнал `docs/submissions.csv`: attempt, accepted_at, run_id, csv_hash, model_id, solver, profile, local_backtest, estimated_score, budget, row_count, public_score_reported, notes. Токен не записывать. Хранить точную копию каждого accepted CSV и согласованный snapshot. Следить за интервалом и стопкодом, не обещать загрузку после официального срока.
- Публичный score — шумный сигнал на 30%, не основание для перебора десятков гиперпараметров и не доказательство выигрыша на скрытой части. Отбирать по локальной проверке, устойчивости, валидности; публичный рейтинг учитывать с оговоркой. Финальный dashboard должен показывать выбранный для защиты run; если сервис по собственному правилу выбрал другой, объяснить различие и иметь snapshot лучшего принятого варианта.

## 12. Проверки качества, тесты и Definition of Done

Обязательные unit/integration tests на маленьких искусственных данных с заранее вычисленными ожидаемыми значениями:

| Test | Проверка |
|---|---|
| data budget | 1200 ₽ положительных покупок за 2024 → 100 ₽/мес; при 5% cost 5 ₽/месяц; отсутствие активных месяцев не меняет denominator 12; не eligible исключается из budget base |
| returns/error/duplicates | возврат не увеличивает gross; ошибки учитываются по подтвержденной policy; конфликтующий tx_id и дубли offers не размножают join |
| panel | no spend with offer, no spend without offer, missing category/month, uniqueness и type stability |
| temporal | ни одна feature не использует target month, Q4 history frozen, no future records |
| segments | каждый user ровно в одном сегменте, устойчивый mapping, no-history fallback |
| prediction | μ0 consistent across rates, uplift=μr−μ0, неотрицательные μ, ставки только allowed+cap, support flag |
| optimizer | небольшой brute-force oracle; budget equality/overflow; 4 категории, две ставки в одной категории, нулевая cost, отрицательная value, deterministic ties, min_rows, infeasibility, timeout fallback |
| export monthly | 4 колонки, min 300 (в маленьком тесте override threshold), корректная уникальность и month, CSV roundtrip |
| export quarter | 3 колонки, одинаковые назначения по сегменту и кварталу, cost×3, отказ при различии условий |
| API/analytics | global budget неизменен, filtered sum корректна, zero rows, pagination, wrong filters/run ID, CSV hash |
| e2e | fixture→processed→predictions→optimizer→validator→dashboard artifact; реальный clean run перед релизом |

Релиз считается готовым только если: подтвержденный profile; независимый validator valid; фактический CSV соответствует template; snapshot не fixture; README реально запускается; тесты P0 проходят или неустраненные проблемы явно задокументированы (критические ошибки исключают релиз); dashboard берет тот же run и фильтры проверены; есть сравнение минимум двух подходов, временная проверка, интерпретация сегментов и EDA; капитан знает все ограничения и не использует неподтвержденные цифры. Сохранить `git tag hackathon-final` только после проверки. Отдельный список «реализовано / не успели / production roadmap».

## 13. Масштабирование на десятки миллионов клиентов

MVP измеряет фактическое время и память на текущих ~3 млн транзакций (точное число после чтения); не заявлять измеренный production throughput. Production proposal: хранить партиционированные по месяцу/хэшу пользователя Parquet в object storage/warehouse, инкрементально агрегировать месячный оборот, версионировать feature cutoffs и модель. Batch inference шардируется по пользователям, прогнозы/допустимые ставки рассчитываются векторно и батчами; модель не обучается на HTTP-запросе. Сегменты — компактные профили и mapping user→group, кандидаты агрегируются до (segment,month,category,rate). Оптимизация по сегментам или распределенная per-user Lagrangian evaluation с глобальным budget reconciliation; экспорт стримится, без загрузки десятков миллионов строк в RAM. Аналитический слой preaggregated по сегменту/категории/месяцу, API читает готовые агрегаты, dashboard не скачивает raw transactions. Production: оркестратор, мониторинг drift/quality/budget, модельные версии, контроль доступа, audit и A/B test. Никаких обещаний о скорости или масштабе без нагрузочного теста.

## 14. Матрица оценивания — 22/22 (ориентир, не гарантированная оценка)

Источник: технический бриф, слайд 12; PDF, стр. 25; DOCX, раздел 3. Каждая строка — конкретное доказательство для жюри.

| Подкритерий | Баллы | Владелец | Доказательство / приемка |
|---|---:|---|---|
| Предобработка и признаки | 1 | BE+ML1+ML2 | quality report, нулевые месяцы, корректные ошибки/возвраты, cutoff, feature list |
| Анализ и интерпретация | 3 | AN+ML1+ML2 | реальные графики сезонности/категорий, различий сегментов и реакции, 3–5 выводов с влиянием на алгоритм |
| Сравнение и обоснование методов | 2 | ML2+ML1 | минимум 2 метода, временное сравнение, выбор по метрикам и ограничениям, support |
| Графики и фильтры dashboard | 3 | AN+BE | работающий интерактивный dashboard на real snapshot; сегмент, категория, месяц; корректные KPI |
| Работоспособность и воспроизводимость | 2 | BE+все | clean run, valid CSV, CLI, README, seed, manifest, pytest |
| Модульность и масштабирование | 2 | BE | схема архитектуры, contracts, независимые модули, batch/segment production plan |
| Читаемость кода | 1 | BE+все | структура repo, понятные функции, типизация, отсутствие лишних зависимостей и мусора |
| Обоснование и использование сегментов | 2 | ML1+ML2+BE | сравнение сегментаций, профили, эффект/политика с реальным использованием группы |
| Оригинальность подхода | 1 | ML2+BE | uplift+экономика+глобальная оптимизация, optional uncertainty; показать чем лучше naive |
| Структура, наглядность, объяснения | 3 | CAP+AN | 5 минут рассказ + 2 минуты демо, понятные графики, числа, выводы |
| Ответы жюри и аргументация | 2 | CAP+все | репетиция вопросов, честные ограничения, обоснование каждого решения |
| **Итого** | **22** | | |

## 15. Защита: сценарий 7 минут

Предлагаемая структура: 6–7 слайдов, крупные цифры и графики, не скриншоты кода. 0:00–0:35 — проблема (не платить за органический оборот), 0:35–1:15 — данные и подготовка, 1:15–2:00 — сегменты и наблюдаемое поведение, 2:00–3:10 — uplift, сравнение методов, временная валидация, 3:10–4:10 — экономика и глобальная оптимизация, 4:10–5:00 — фактические результаты, воспроизводимость, масштабирование и ограничения. 5:00–7:00 — live dashboard: общие KPI и лимит, выбрать сегмент, категорию и месяц, показать изменение условий и объяснение одной ставки, показать валидный submission. Если сервис/интернет не работает — локальный run и заранее сохраненные скриншоты (обозначить резерв). Если есть вопросы в рамках семи минут, капитан согласует тайминг с организаторами.

Вопросы для репетиции:

- Почему не просто назначить кешбэк на любимые категории? Потому что цель — дополнительный оборот и экономический результат, а не органический spend.
- Почему 0.7? Это коэффициент official score PPTX, не реальная доля расходов банка; дополнительно показываем полный proxy-profit.
- Как отделили реакцию от сезонности? История 2024, сравнение с randomized assigned control и временные cutoffs; объяснить фактическую методику и ограничения.
- Почему такие сегменты? Покажите sizes, category shares, stability, сравнение альтернатив, роль в прогнозе/решении.
- Как выполнен бюджет? 2024 positive base/12, 3 месяца, единый лимит, независимый validator CSV; покажите реальные used/limit.
- Почему именно этот метод? Таблица сравнения, support, время, предсказательный и policy metrics (не смешивать).
- Что с новыми клиентами/нулевой базой? Fallback, support, отсутствие бесплатного бесконечного эффекта, фильтры и проверка.
- Что если перенести на 30 млн клиентов? Batch processing, сегментные агрегаты, глобальная оптимизация, precomputed dashboard; отдельно измеренные и предполагаемые показатели.
- Можно ли гарантировать будущий прирост? Нет: прогноз и offline оценка, проверить A/B и drift, учесть каннибализацию и условия выплаты.

## 16. Стартовые поручения агентам (копировать в отдельные сессии)

**Backend:** «Прочитай agent.md. Ты BE, реализуй BE-01..07 по порядку. Сначала осмотри repo и raw files, проверь правила, создай контракты и fixture для параллельной работы. Не жди ML: optimizer и validator тестируй на fixture. Приоритет — валидный CSV/CLI. Не меняй зоны других участников. Отчитайся об изменениях, тестах и блокерах.»

**ML1:** «Прочитай agent.md. Ты ML1. Реализуй признаки as-of 2024, сравни rule-based/bank_segment/KMeans, выбери и обоснуй сегментацию, создай mapping и profiles по контракту. Не используй future leakage. Передай ML2 и аналитику результаты, фактические метрики и limitations.»

**ML2:** «Прочитай agent.md. Ты ML2. Проверь рандомизированные назначения, построение нулевых наблюдений и support. Реализуй M0/M1, candidates, temporal backtest, затем M2 при времени. Используй одну mu0 для всех ставок, отделяй ожидаемые выплаты от расчетного бюджета. Не редактируй backend optimizer. Передай кандидатов и доказательства по контракту.»

**Аналитик:** «Прочитай agent.md. Ты AN. Начни с fixture и EDA, реализуй Streamlit/Plotly и фильтры на snapshot. Собери 3–5 интерпретируемых выводов, проверь суммы и реальный CSV, передай капитану графики и 2-минутный demo. Не придумывай цифры.»

**Капитан:** «Прочитай agent.md. Ты CAP. Сначала разреши конфликт условий и подтверди правила/формат/score, затем веди gates, матрицу 22 балла, журнал сдач и подготовку защиты. Фиксируй только реальные результаты и ограничения. Согласуй freeze до 17:15 и презентацию до 17:45.»

---

Первое действие команды: подтвердить правила → зафиксировать contracts → создать fixture → запуск параллельной реализации. Не начинать с украшения интерфейса или настройки сложной инфраструктуры.
