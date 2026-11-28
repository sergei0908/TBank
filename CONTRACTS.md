# CONTRACTS.md — Cashback Intelligence

Version: 1.1.0

## 1. Назначение

Данный документ является единственным источником истины для технических интерфейсов проекта Cashback Intelligence.

Он определяет:

- Форматы данных.
- Названия файлов и колонок.
- Типы данных.
- Уникальные ключи.
- Единицы измерения.
- Интерфейсы Python-модулей.
- Ответственность участников.
- Правила интеграции.
- Критерии приёмки.

Все участники команды и AI-агенты обязаны соблюдать данный документ.

### 1.1. Приоритет источников

1. Официальный Кейс хакатон.docx.
2. Официальные offer_rules.json, categories.csv, submission_template.csv и check_submission.py.
3. CONTRACTS.md.
4. AGENTS.md.
5. CLAUDE.md и другие инструкции AI-агентов.

Официальные материалы определяют бизнес-требования.

CONTRACTS.md определяет технические интерфейсы.

AGENTS.md определяет архитектуру, алгоритмы и порядок разработки.

При противоречиях между техническими документами используется CONTRACTS.md.

При противоречиях между официальными материалами необходимо получить разъяснение организаторов.

### 1.2. Управление изменениями

Изменения контрактов согласовываются владельцами производителей и потребителей соответствующих артефактов.

Запрещается самостоятельно:

- Переименовывать обязательные колонки.
- Изменять типы идентификаторов.
- Изменять гранулярность существующих таблиц.
- Изменять пути обязательных артефактов.
- Изменять семантику денежных показателей.
- Вводить альтернативные схемы в AGENTS.md.

Несовместимые изменения требуют новой версии контракта и согласованной миграции.

---

## 2. Обязательные бизнес-правила

Активный профиль: `segment_quarter`.

| Параметр | Значение |
|---|---|
| История без кампаний | 2024-01 — 2024-12 |
| История назначений | 2025-01 — 2025-09 |
| Горизонт прогноза | 2025-10 — 2025-12 |
| Единица решения | Сегмент клиентов |
| Максимальное число категорий | 3 |
| Минимальное число категорий | 0 |
| Допустимые ставки | 1, 2, 3, 5, 7, 10 |
| Доступность категории | eligible = 1 |
| Максимальная ставка | r_max_pct категории |
| Доля бюджета | 0.0025 |
| Горизонт назначения | 3 месяца |
| Политика назначения | Фиксированная на весь квартал |
| Разделитель submission | ; |
| Колонки submission | user_id, category_id, rate_pct |

Все клиенты одного сегмента получают одинаковый набор категорий и ставок.

Каждый клиент принадлежит ровно одному сегменту.

Ставка 0 используется только для моделирования контрольного сценария и не экспортируется в submission.csv.

Минимальное количество строк submission не устанавливается самостоятельно.

Полностью пустая политика допускается по тексту кейса; техническую возможность её сдачи необходимо проверить официальным валидатором.

---

## 3. Архитектура взаимодействия

```mermaid
flowchart TD
    RAW[Official CSV and Rules] --> PREP[ML1: Preprocessing]
    PREP --> PANEL[Historical Panel]
    PREP --> LEDGER[Organic Spend Ledger]
    PANEL --> SEG[ML1: Features and Segmentation]
    PANEL --> ML[ML2: Forecasting and Uplift]
    SEG --> ML
    ML --> USER[User Predictions]
    USER --> MONTH[Monthly Segment Predictions]
    MONTH --> QUARTER[Quarterly Segment Predictions]
    QUARTER --> ECON[BE: Economics]
    LEDGER --> ECON
    SEG --> ECON
    ECON --> OPT[BE: Global Optimization]
    OPT --> REC[Segment Recommendations]
    REC --> SELECTED[Client Assignments]
    USER --> SELECTED
    LEDGER --> SELECTED
    SELECTED --> VAL[Validation and Reconciliation]
    VAL --> EXPORT[Submission]
    VAL --> DASH[Dashboard]
```

ML1 отвечает за подготовку данных и сегментацию.

ML2 отвечает за прогнозы расходов, оценку причинного эффекта, сравнение моделей и агрегацию прогнозов.

BE отвечает за экономику, оптимизацию, интеграцию, валидацию и экспорт.

Аналитик отвечает за EDA, независимую проверку экономики и согласованный с командой дашборд.

PM отвечает за требования, координацию, продукт и презентацию.

---

## 4. Общие правила данных

### 4.1. Форматы

| Назначение | Формат |
|---|---|
| Исходные данные | CSV |
| Промежуточные таблицы | Parquet |
| Конфигурация | YAML |
| Метрики | JSON |
| Документация | Markdown |
| Финальное назначение | CSV |

Кодировка текстовых файлов — UTF-8.

Исходные CSV читаются с разделителем `;`.

### 4.2. Типы данных

| Тип | Назначение |
|---|---|
| Int64 | Идентификаторы транзакций, большие счётчики |
| Int32 | Идентификаторы клиентов, категорий, сегментов |
| Int16 | Ставки кешбэка |
| Float64 | Денежные показатели, доли, проценты |
| Boolean | Логические признаки |
| String | Названия, текст, месяцы |
| Datetime | Временные отметки |

Идентификаторы сохраняют исходные значения.

Запрещено перенумеровывать user_id и category_id.

В версии 1.1.0 сохраняются целочисленные идентификаторы, совместимые с текущей реализацией ML1.

При обнаружении значимых ведущих нулей или нечисловых идентификаторов необходимо согласовать отдельную миграцию контракта.

Идентификаторы используются для соединения таблиц и экспорта. Не использовать user_id как числовой предиктор модели.

### 4.3. Именование

Все колонки именуются в snake_case.

- `_rub` — денежная величина в рублях.
- `_pct` — процент.
- `_share` — доля от 0 до 1.
- `n_` — количество объектов.
- `is_`, `has_` — логические признаки.

Пример:

```python
rate_pct = 5
rate = rate_pct / 100

m_c = 0.02
category_share = 0.25
budget_utilization_pct = 85.5
```

Не смешивать проценты и доли.

### 4.4. Время

Месяцы хранятся в формате YYYY-MM.

Даты отсечения хранятся в формате YYYY-MM-DD.

`as_of` обозначает исключительную верхнюю границу доступной истории.

Для финального прогноза:

```text
as_of = 2025-10-01
```

Данные за эту дату и позднее недоступны модели.

### 4.5. Пропущенные значения

Отсутствие покупки в полной исторической панели означает нулевой оборот.

Отсутствие назначения означает rate_pct = 0 только при условии полноты журнала назначений.

Отсутствие информации о клиентском признаке означает NULL.

Неизвестный uplift или недостаточная поддержка не означают нулевой эффект.

Неизвестная стандартная ошибка означает NULL.

Неопределённый ROI означает NULL.

NaN и Infinity в итоговых JSON запрещены.

### 4.6. Воспроизводимость

```python
RANDOM_STATE = 42
```

Все стохастические алгоритмы используют фиксированный seed.

Денежные значения не округляются при промежуточных расчётах.

Округление допускается при отображении в пользовательском интерфейсе.

Для финальной проверки бюджета необходимо учитывать точность официального валидатора.

### 4.7. Согласованность таблиц

Для всех обязательных ключей:

- NULL запрещены.
- Дубликаты запрещены.
- Идентификаторы должны существовать в справочниках.
- Join выполняется с проверкой ожидаемой кардинальности.
- Обязательные поля должны иметь согласованные типы.

Дополнительные колонки допускаются, если они не изменяют семантику существующих.

---

## 5. Структура репозитория и хранения

```text
TBank/
├── README.md
├── AGENTS.md
├── CONTRACTS.md
├── CLAUDE.md
├── TASKS.md
├── requirements.txt
├── pyproject.toml
├── Dockerfile
├── configs/
│   └── config.yaml
├── docs/
├── hackathon_cashback/
├── data/
│   ├── raw/
│   └── processed/
│       ├── transactions_clean.parquet
│       ├── panel.parquet
│       ├── user_features.parquet
│       └── organic_spend.parquet
├── src/
│   ├── __init__.py
│   ├── config.py
│   ├── schemas.py
│   ├── preprocessing.py
│   ├── features.py
│   ├── segmentation.py
│   ├── baseline.py
│   ├── uplift.py
│   ├── forecast.py
│   ├── evaluation.py
│   ├── economics.py
│   ├── optimizer.py
│   ├── validation.py
│   └── pipeline.py
├── dashboard/
├── notebooks/
├── scripts/
├── tests/
├── artifacts/
│   ├── manifest.json
│   ├── data_quality.json
│   ├── segments.parquet
│   ├── segment_profiles.parquet
│   ├── segment_category_profiles.parquet
│   ├── segmentation_metrics.json
│   ├── user_predictions.parquet
│   ├── monthly_predictions.parquet
│   ├── predictions.parquet
│   ├── model_metrics.json
│   ├── backtest_results.parquet
│   ├── candidates.parquet
│   ├── recommendations.parquet
│   ├── selected_offers.parquet
│   ├── budget_summary.json
│   ├── validation_report.json
│   ├── models/
│   ├── analytics/
│   └── mock/
├── presentation/
└── submission.csv
```

Структура является целевой. Не требуется заранее создавать пустые модули.

### 5.1. Источник raw-данных

Текущий путь исходных данных:

```text
hackathon_cashback/
```

Альтернативный путь:

```text
data/raw/
```

Фактический путь определяется конфигурацией или аргументом CLI.

Нельзя использовать одновременно несколько несовместимых версий исходного датасета.

Архивные данные аналитика хранятся в artifacts/analytics/legacy_v1/; скрипты аналитика — в scripts/. Не использовать архивные CSV вместо контрактных Parquet.

### 5.2. Запрет изменения исходных данных

Исходные CSV, JSON, официальный шаблон и валидатор являются неизменяемыми.

Очистка данных выполняется только в производных таблицах.

---

## 6. Исходные данные

### 6.1. transactions.csv

Ожидаемые колонки:

```text
tx_id
user_id
card_index
ts
amount_rub
cashback_rub
channel
merchant_id
mcc
category_id
merchant_city
region
error
```

Семантика:

- amount_rub > 0 — положительная операция.
- amount_rub < 0 — возврат.
- error — информация об ошибке.
- cashback_rub — историческое фактическое начисление.
- ts — время операции.

Очищенные модельные расходы не являются официальной бюджетной базой.

### 6.2. offers_log.csv

```text
user_id
month
category_id
rate_pct
```

Ключ:

```text
(user_id, month, category_id)
```

Историческая ставка назначения определяется по offers_log.csv, а не по фактически начисленному кешбэку.

Нельзя восстанавливать treatment через cashback_rub.

При конфликтующих назначениях необходимо остановить построение панели и сообщить об ошибке.

### 6.3. categories.csv

```text
category_id
slug
name
eligible
m_c
r_max_pct
```

Ключ:

```text
category_id
```

m_c — доход банка на один рубль оборота до выплаты кешбэка.

### 6.4. users.csv

Ключ:

```text
user_id
```

Исходный банковский сегмент хранится в колонке segment.

В производных артефактах:

```text
bank_segment — исходный банковский сегмент
segment_id — сегмент нашей модели
segment_name — интерпретируемое название сегмента
```

Использование дополнительных анкетных признаков допускается только после проверки их доступности на дату прогноза.

### 6.5. Дополнительные данные

```text
cards.csv
mcc_catalog.csv
```

Использование необязательно.

### 6.6. Официальные правила

```text
offer_rules.json
submission_template.csv
check_submission.py
```

Официальные ограничения загружаются непосредственно из предоставленных файлов.

Не создавать альтернативную независимую реализацию официальных правил без проверки их соответствия.

---

## 7. Контракты ML1 — Data Processing & Segmentation

Владелец: ML1.

Существующая реализация ML1 сохраняется.

### 7.1. transactions_clean.parquet

Путь:

```text
data/processed/transactions_clean.parquet
```

Ключ: tx_id.

| Колонка | Тип |
|---|---|
| tx_id | Int64 |
| user_id | Int32 |
| card_index | Int32 |
| ts | Datetime |
| month | String |
| category_id | Int32 |
| amount_rub | Float64 |
| cashback_rub | Float64 |
| channel | String |
| is_refund | Boolean |

Дополнительные колонки, включая is_online, разрешены.

Гарантии:

- Ошибочные операции исключены из модельных расходов.
- Возвраты сохраняются со знаком.
- Обработка дубликатов документирована.
- История ограничена допустимым периодом.
- Официальный бюджет не рассчитывается из очищенной таблицы.

### 7.2. panel.parquet

Путь:

```text
data/processed/panel.parquet
```

Гранулярность:

```text
Одна строка = клиент × месяц × категория
```

Ключ:

```text
(user_id, month, category_id)
```

Обязательные колонки:

| Колонка | Тип | Описание |
|---|---|---|
| user_id | Int32 | Клиент |
| month | String | Исторический месяц |
| category_id | Int32 | Категория |
| spend_rub | Float64 | Успешные положительные покупки |
| refund_rub | Float64 | Абсолютная величина возвратов |
| net_spend_rub | Float64 | Покупки минус возвраты |
| n_transactions | Int32 | Число успешных покупок |
| n_refunds | Int32 | Число возвратов |
| avg_transaction_rub | Float64 | Средний чек |
| cashback_rub | Float64 | Фактические выплаты |
| rate_pct | Int16 | Историческая ставка |
| is_treated | Boolean | Наличие назначения |
| m_c | Float64 | Доходность категории |
| eligible | Boolean | Доступность категории |
| r_max_pct | Int16 | Максимальная ставка |

Дополнительные признаки текущей реализации ML1:

| Колонка | Тип |
|---|---|
| is_training_eligible | Boolean |
| n_online_transactions | Int32 |
| last_purchase_ts | Datetime, nullable |
| spend_lag_1_rub | Float64, nullable |
| spend_lag_3_rub | Float64, nullable |
| spend_lag_12_rub | Float64, nullable |
| spend_rolling_3_rub | Float64, nullable |
| spend_rolling_6_rub | Float64, nullable |
| n_transactions_lag_1 | Int32, nullable |
| previous_rate_pct | Int16, nullable |
| n_previous_offers | Int32 |
| organic_monthly_spend_rub | Float64, nullable |
| category_share | Float64, nullable |

Формулы:

```python
net_spend_rub = spend_rub - refund_rub

is_treated = rate_pct > 0
```

Правила:

- Полная сетка клиентов, месяцев и категорий.
- Нулевые покупки сохраняются.
- Наблюдения с назначением и нулевыми покупками сохраняются.
- Историческая ставка 0 допустима.
- Лаги не включают целевой месяц.
- Rolling-признаки не включают целевой месяц.
- Признак organic_monthly_spend_rub доступен после окончания 2024 года.
- is_training_eligible учитывает подтверждённую доступность клиента до целевого месяца.
- Исключение клиентов из обучения по is_training_eligible документируется.
- Все клиенты сохраняются для финального прогнозирования.

Текущий ожидаемый объём полной панели при 1535 клиентах, 21 месяце и 24 категориях — 773640 строк.

Точный размер определяется фактическими справочниками.

Колонки текущего месяца, описывающие совершённые операции, запрещено использовать как признаки для прогнозирования этого же месяца.

### 7.3. organic_spend.parquet

Путь:

```text
data/processed/organic_spend.parquet
```

Ключ:

```text
(user_id, category_id)
```

| Колонка | Тип |
|---|---|
| user_id | Int32 |
| category_id | Int32 |
| organic_monthly_spend_model_rub | Float64 |
| organic_monthly_spend_validator_rub | Float64 |
| eligible | Boolean |

Модельная база:

```python
organic_monthly_spend_model_rub = (
    cleaned_positive_spend_2024_rub / 12
)
```

Официальная бюджетная база:

```python
organic_monthly_spend_validator_rub = (
    raw_positive_spend_2024_rub / 12
)
```

Официальная бюджетная база формируется строго по логике check_submission.py.

Текущий официальный валидатор:

- Использует положительные исходные операции.
- Не исключает положительные операции по полю error.
- Не выполняет модельную дедупликацию.
- Учитывает только eligible-категории.
- Делит на 12.

Для недоступных категорий валидаторная база равна нулю.

Глобальный бюджет:

```python
total_budget_rub = (
    budget_share_of_organic_spend
    * evaluation_horizon_months
    * organic_spend[
        organic_spend["eligible"]
    ]["organic_monthly_spend_validator_rub"].sum()
)
```

organic_spend.parquet является основным источником номинальной стоимости для оптимизатора.

### 7.4. user_features.parquet

Путь:

```text
data/processed/user_features.parquet
```

Ключ: user_id.

| Колонка | Тип |
|---|---|
| user_id | Int32 |
| bank_segment | String, nullable |
| has_transaction_history | Boolean |
| total_spend_rub | Float64 |
| avg_monthly_spend_rub | Float64 |
| avg_transaction_rub | Float64 |
| n_transactions | Int32 |
| n_active_months | Int32 |
| n_active_categories | Int32 |
| spend_std_rub | Float64 |
| online_share | Float64, nullable |
| refund_share | Float64, nullable |
| category_entropy | Float64 |
| recency_days | Int32, nullable |

Доли категорий:

```text
category_<category_id>_share
```

Для основной сегментации используются транзакционные признаки 2024 года.

Статические признаки с неизвестной датой формирования не должны создавать утечку.

### 7.5. segments.parquet

Путь:

```text
artifacts/segments.parquet
```

Ключ: user_id.

| Колонка | Тип |
|---|---|
| user_id | Int32 |
| segment_id | Int32 |
| segment_name | String |
| bank_segment | String, nullable |
| is_cold_start | Boolean |

Гарантии:

- Покрытие всех клиентов.
- Ровно один сегмент на клиента.
- NULL в segment_id запрещён.
- Один и тот же segment_id используется во всех артефактах текущего запуска.
- Клиенты без достаточной истории не исключаются.

### 7.6. segment_profiles.parquet

Путь:

```text
artifacts/segment_profiles.parquet
```

Ключ: segment_id.

| Колонка | Тип |
|---|---|
| segment_id | Int32 |
| segment_name | String |
| n_clients | Int32 |
| avg_monthly_spend_rub | Float64 |
| avg_transaction_rub | Float64 |
| avg_monthly_transactions | Float64 |
| avg_active_categories | Float64 |
| avg_online_share | Float64 |
| n_cold_start_clients | Int32 |
| segment_description | String |

### 7.7. segment_category_profiles.parquet

Путь:

```text
artifacts/segment_category_profiles.parquet
```

Ключ:

```text
(segment_id, category_id)
```

| Колонка | Тип |
|---|---|
| segment_id | Int32 |
| category_id | Int32 |
| category_name | String |
| n_clients | Int32 |
| n_active_clients | Int32 |
| total_spend_2024_rub | Float64 |
| avg_monthly_spend_per_client_rub | Float64 |
| category_share | Float64 |
| n_transactions | Int64 |

category_share — доля категории в общих расходах сегмента.

### 7.8. segmentation_metrics.json

```json
{
  "selected_method": null,
  "n_segments": null,
  "random_state": 42,
  "feature_period_start": "2024-01",
  "feature_period_end": "2024-12",
  "silhouette_score": null,
  "davies_bouldin_score": null,
  "calinski_harabasz_score": null,
  "alternatives": [],
  "limitations": []
}
```

Дополнительные метрики устойчивости разрешены.

Геометрические метрики кластеризации не считаются доказательством экономической эффективности.

### 7.9. data_quality.json

```json
{
  "n_users": null,
  "n_transactions_raw": null,
  "n_transactions_clean": null,
  "n_error_transactions": null,
  "n_refunds": null,
  "n_duplicates": null,
  "n_users_without_history": null,
  "n_offers": null,
  "n_categories": null,
  "n_eligible_categories": null,
  "total_budget_rub": null,
  "preprocessing_decisions": [],
  "warnings": []
}
```

---

## 8. Контракты ML2 — Causal ML & Forecasting

Владелец: ML2.

### 8.1. Входные данные

```text
data/processed/panel.parquet
data/processed/user_features.parquet
data/processed/organic_spend.parquet
artifacts/segments.parquet
<raw_data>/categories.csv
<raw_data>/offer_rules.json
```

ML2 не отвечает за распределение бюджета и окончательный выбор ставок.

ML2 рассчитывает контрфактические сценарии расходов.

### 8.2. user_predictions.parquet

Путь:

```text
artifacts/user_predictions.parquet
```

Гранулярность:

```text
Одна строка = клиент × месяц × категория × положительная ставка
```

Ключ:

```text
(user_id, month, category_id, rate_pct)
```

| Колонка | Тип | Описание |
|---|---|---|
| user_id | Int32 | Клиент |
| month | String | Прогнозируемый месяц |
| category_id | Int32 | Категория |
| rate_pct | Int16 | Допустимая положительная ставка |
| baseline_spend_rub | Float64 | Прогноз расходов без кешбэка |
| predicted_spend_rub | Float64 | Прогноз расходов при ставке |
| uplift_rub | Float64 | Дополнительный оборот |
| n_treated_observations | Int32 | Историческая поддержка оценки |
| n_control_observations | Int32 | Размер контрольной выборки |
| is_supported | Boolean | Достаточная поддержка оценки |
| fallback_level | String | Уровень fallback |
| model_name | String | Название модели |
| as_of | String | Дата отсечения истории |

Соответствие математическим обозначениям:

```python
mu0 = baseline_spend_rub
mur = predicted_spend_rub

uplift_rub = mur - mu0
```

Допустимые fallback_level:

```text
direct
segment_category_rate
category_rate
category
global
unsupported
```

Дополнительные значения допускаются после документирования.

Обязательные месяцы:

```text
2025-10
2025-11
2025-12
```

Обязательные положительные ставки определяются официальными правилами и ограничением r_max_pct.

Для каждой доступной комбинации клиента, месяца, категории и ставки должна существовать строка.

Правила:

- baseline_spend_rub >= 0.
- predicted_spend_rub >= 0.
- Uplift может быть отрицательным.
- Baseline одинаков для всех ставок одной комбинации user_id, month, category_id.
- Все известные клиенты включаются.
- Для Cold Start используется документированный fallback.
- Прогнозы рассчитываются на одну и ту же дату отсечения.
- Фактические данные прогнозируемого периода не используются.
- Rate_pct = 0 в этой таблице не экспортируется.
- Отсутствие надёжной оценки отмечается is_supported = false.
- Нельзя молча удалять клиентов с недостаточной историей.
- Не допускаются нечисловые или бесконечные прогнозы.

is_supported = true означает, что прямой или fallback-эффект прошёл заранее определённое правило поддержки.

Область расчёта support counts и пороги поддержки описываются в model_metrics.json или документации модели.

### 8.3. monthly_predictions.parquet

Путь:

```text
artifacts/monthly_predictions.parquet
```

Гранулярность:

```text
Сегмент × месяц × категория × ставка
```

Ключ:

```text
(segment_id, month, category_id, rate_pct)
```

| Колонка | Тип |
|---|---|
| segment_id | Int32 |
| month | String |
| category_id | Int32 |
| rate_pct | Int16 |
| n_clients | Int32 |
| baseline_spend_rub | Float64 |
| predicted_spend_rub | Float64 |
| uplift_rub | Float64 |
| uplift_pct | Float64, nullable |
| n_treated_observations | Int32 |
| n_control_observations | Int32 |
| is_supported | Boolean |
| model_name | String |

Формируется из user_predictions.parquet посредством join с segments.parquet и агрегации.

```python
baseline_spend_rub = sum(user_baseline_spend_rub)

predicted_spend_rub = sum(user_predicted_spend_rub)

uplift_rub = predicted_spend_rub - baseline_spend_rub
```

```python
uplift_pct = (
    uplift_rub / baseline_spend_rub * 100
    if baseline_spend_rub > 0
    else None
)
```

Дополнительно создаётся контрольная строка rate_pct = 0 для каждой прогнозируемой комбинации сегмента, месяца и категории.

Для контрольного сценария:

```python
predicted_spend_rub = baseline_spend_rub
uplift_rub = 0
```

Контрольный baseline берётся один раз для каждого клиента, а не суммируется по разным ставкам.

n_clients — полное количество клиентов сегмента.

Нельзя суммировать n_treated_observations и n_control_observations по строкам клиентских прогнозов. Эти показатели вычисляются по уникальным наблюдениям соответствующей исторической выборки.

Сегментный кандидат допускается, только если все входящие в него клиентские прогнозы имеют приемлемую поддержку либо документированный допустимый fallback.

Не допускается рассчитывать эффект по части клиентов сегмента, а назначение делать всему сегменту.

### 8.4. predictions.parquet

Путь:

```text
artifacts/predictions.parquet
```

Основной входной артефакт оптимизатора.

Гранулярность:

```text
Сегмент × категория × ставка за квартал
```

Ключ:

```text
(segment_id, category_id, rate_pct)
```

| Колонка | Тип |
|---|---|
| segment_id | Int32 |
| category_id | Int32 |
| rate_pct | Int16 |
| n_clients | Int32 |
| baseline_spend_rub | Float64 |
| predicted_spend_rub | Float64 |
| uplift_rub | Float64 |
| uplift_pct | Float64, nullable |
| uplift_std_error_rub | Float64, nullable |
| uplift_ci_lower_rub | Float64, nullable |
| uplift_ci_upper_rub | Float64, nullable |
| n_treated_observations | Int32 |
| n_control_observations | Int32 |
| is_supported | Boolean |
| model_name | String |

Квартальная агрегация:

```python
baseline_spend_rub = sum(monthly_baseline_spend_rub)

predicted_spend_rub = sum(monthly_predicted_spend_rub)

uplift_rub = predicted_spend_rub - baseline_spend_rub
```

Правила:

- Все три месяца обязательны.
- n_clients не суммируется по месяцам.
- uplift_pct пересчитывается после агрегации.
- Поддержка эффекта не суммируется по прогнозируемым месяцам.
- Квартальная неопределённость рассчитывается отдельно.
- При отсутствии оценки неопределённости соответствующие поля равны NULL.
- Ставка 0 сохраняется как контрольный сценарий.
- Все денежные значения являются квартальными суммами по сегменту.

### 8.5. model_metrics.json

```json
{
  "selected_model": null,
  "selection_reason": null,
  "train_start": "2025-01",
  "train_end": "2025-06",
  "validation_start": "2025-07",
  "validation_end": "2025-07",
  "test_start": "2025-08",
  "test_end": "2025-09",
  "final_fit_end": "2025-09",
  "random_state": 42,
  "models": [
    {
      "model_name": "seasonal_naive",
      "mae_rub": null,
      "rmse_rub": null,
      "wape_pct": null,
      "uplift_calibration_error_rub": null,
      "policy_value_estimate_rub": null,
      "policy_evaluation_method": null
    },
    {
      "model_name": "statistical_uplift",
      "mae_rub": null,
      "rmse_rub": null,
      "wape_pct": null,
      "uplift_calibration_error_rub": null,
      "policy_value_estimate_rub": null,
      "policy_evaluation_method": null
    },
    {
      "model_name": "catboost_s_learner",
      "mae_rub": null,
      "rmse_rub": null,
      "wape_pct": null,
      "uplift_calibration_error_rub": null,
      "policy_value_estimate_rub": null,
      "policy_evaluation_method": null
    }
  ],
  "support_definition": null,
  "fallback_policy": null,
  "limitations": []
}
```

В итоговом JSON указываются только реально обученные модели и полученные метрики.

Метрики, которые невозможно корректно оценить, остаются NULL.

### 8.6. backtest_results.parquet

Путь:

```text
artifacts/backtest_results.parquet
```

Ключ:

```text
(model_name, user_id, month, category_id)
```

| Колонка | Тип |
|---|---|
| model_name | String |
| user_id | Int32 |
| month | String |
| segment_id | Int32 |
| category_id | Int32 |
| actual_rate_pct | Int16 |
| actual_spend_rub | Float64 |
| predicted_spend_rub | Float64 |
| predicted_baseline_spend_rub | Float64 |
| predicted_uplift_rub | Float64 |
| propensity | Float64, nullable |
| is_supported | Boolean |

predicted_spend_rub относится к фактически назначенной ставке.

Все наблюдения являются отложенными относительно обучения соответствующей модели.

Временные границы и протокол backtest документируются.

IPS, SNIPS и DR policy evaluation сохраняются отдельно, если они реализованы.

Нельзя выдавать модельный прогноз прибыли за независимую оценку качества политики.

---

## 9. Контракты BE — Economics & Optimization

Владелец: BE.

### 9.1. Входные данные

```text
artifacts/segments.parquet
artifacts/user_predictions.parquet
artifacts/monthly_predictions.parquet
artifacts/predictions.parquet
data/processed/organic_spend.parquet
<raw_data>/categories.csv
<raw_data>/offer_rules.json
```

BE не переобучает ML при изменении параметров оптимизации.

### 9.2. candidates.parquet

Путь:

```text
artifacts/candidates.parquet
```

Ключ:

```text
(segment_id, category_id, rate_pct)
```

Содержит все колонки predictions.parquet для допустимых положительных ставок и дополнительные поля:

| Колонка | Тип |
|---|---|
| category_name | String |
| m_c | Float64 |
| eligible | Boolean |
| r_max_pct | Int16 |
| nominal_cost_rub | Float64 |
| expected_cashback_cost_rub | Float64 |
| incremental_revenue_rub | Float64 |
| incremental_profit_rub | Float64 |
| roi_pct | Float64, nullable |
| client_value_rub | Float64 |
| risk_penalty_rub | Float64 |
| score_rub | Float64 |
| is_candidate | Boolean |
| exclusion_reason | String, nullable |

Все показатели относятся ко всему сегменту за квартал.

### 9.3. Экономические формулы

```python
rate = rate_pct / 100

incremental_revenue_rub = m_c * uplift_rub

expected_cashback_cost_rub = rate * predicted_spend_rub

incremental_profit_rub = (
    incremental_revenue_rub
    - expected_cashback_cost_rub
)
```

ROI:

```python
roi_pct = (
    incremental_profit_rub
    / expected_cashback_cost_rub * 100
    if expected_cashback_cost_rub > 0
    else None
)
```

Номинальная стоимость:

```python
nominal_cost_rub = (
    segment_organic_monthly_spend_validator_rub
    * rate
    * evaluation_horizon_months
)
```

segment_organic_monthly_spend_validator_rub — сумма валидаторных среднемесячных расходов клиентов сегмента.

Номинальная стоимость используется для официального бюджетного ограничения.

Ожидаемая стоимость выплат используется для модельной экономики.

Эти показатели нельзя смешивать.

### 9.4. Целевая функция

Базовый режим:

```python
score_rub = incremental_profit_rub
```

Экспериментальный режим:

```python
client_value_rub = expected_cashback_cost_rub

score_rub = (
    incremental_profit_rub
    + lambda_client_value * client_value_rub
    - risk_penalty_rub
)
```

В offer_rules.json присутствует lambda_client_value_weight = 0.3.

Полная официальная функция рейтинга не раскрыта.

Экспериментальная функция является проектным предположением и не должна представляться официальной формулой организаторов.

В базовом режиме:

```python
lambda_client_value = 0.0
risk_penalty_rub = 0.0
```

Нулевой risk_penalty в базовом режиме означает, что штраф за риск отключён, а не отсутствие неопределённости.

При включении risk-aware режима необходимо использовать корректную оценку риска либо исключать неподдержанные кандидаты.

### 9.5. Ограничения оптимизатора

Для каждой комбинации сегмента, категории и ставки вводится бинарная переменная выбора.

Цель:

```text
maximize sum(score_rub × selected)
```

Ограничения:

```text
Максимум одна ставка на категорию внутри сегмента.

Максимум три категории на сегмент.

Суммарная nominal_cost_rub не превышает общий бюджет.

Только eligible = true.

Только допустимые ставки <= r_max_pct.

Только is_candidate = true.
```

Нулевая политика допускается.

Не требуется полностью расходовать бюджет.

### 9.6. recommendations.parquet

Путь:

```text
artifacts/recommendations.parquet
```

Схема соответствует candidates.parquet.

Дополнительные колонки:

| Колонка | Тип |
|---|---|
| is_selected | Boolean |
| selection_reason | String |

Ключ:

```text
(segment_id, category_id, rate_pct)
```

Дополнительно уникальна пара:

```text
(segment_id, category_id)
```

Содержит только выбранные предложения.

Отсутствие строк для сегмента означает отсутствие предложений.

Пустая таблица должна иметь корректную схему.

### 9.7. selected_offers.parquet

Путь:

```text
artifacts/selected_offers.parquet
```

Гранулярность:

```text
Одна строка = клиент × выбранная категория за квартал
```

Ключ:

```text
(user_id, category_id)
```

| Колонка | Тип |
|---|---|
| user_id | Int32 |
| segment_id | Int32 |
| category_id | Int32 |
| rate_pct | Int16 |
| baseline_spend_rub | Float64 |
| predicted_spend_rub | Float64 |
| uplift_rub | Float64 |
| nominal_cost_rub | Float64 |
| expected_cashback_cost_rub | Float64 |
| incremental_revenue_rub | Float64 |
| incremental_profit_rub | Float64 |

Формируется из:

```text
recommendations.parquet
segments.parquet
user_predictions.parquet
organic_spend.parquet
categories.csv
```

Алгоритм:

1. Развернуть предложения сегмента на всех его клиентов.
2. Получить клиентские прогнозы для выбранной ставки.
3. Проверить наличие всех трёх месяцев.
4. Агрегировать расходы до квартального уровня.
5. Рассчитать клиентскую экономику.
6. Проверить совпадение сумм с recommendations.parquet.

Нельзя распределять сегментную прибыль равномерно между клиентами, если доступны индивидуальные прогнозы.

Нельзя исключать отдельных клиентов из выбранного сегмента ради экономии бюджета.

### 9.8. budget_summary.json

```json
{
  "total_budget_rub": null,
  "nominal_cost_rub": null,
  "remaining_budget_rub": null,
  "budget_utilization_pct": null,
  "expected_cashback_cost_rub": null,
  "baseline_spend_rub": null,
  "predicted_spend_rub": null,
  "incremental_spend_rub": null,
  "incremental_revenue_rub": null,
  "incremental_profit_rub": null,
  "roi_pct": null,
  "total_score_rub": null,
  "n_clients_total": null,
  "n_clients_covered": null,
  "coverage_pct": null,
  "n_segments_total": null,
  "n_segments_covered": null,
  "n_selected_offers": null,
  "n_submission_rows": null,
  "optimizer": null,
  "solver_status": null,
  "is_optimal": null,
  "objective_mode": "profit",
  "lambda_client_value": 0.0,
  "risk_beta": 0.0,
  "is_budget_valid": null
}
```

Расчёты:

```python
remaining_budget_rub = (
    total_budget_rub - nominal_cost_rub
)

budget_utilization_pct = (
    nominal_cost_rub / total_budget_rub * 100
    if total_budget_rub > 0
    else None
)

coverage_pct = (
    n_clients_covered / n_clients_total * 100
    if n_clients_total > 0
    else None
)
```

n_clients_covered — число уникальных клиентов с назначениями.

n_selected_offers — число выбранных комбинаций сегмент–категория.

n_submission_rows — число клиентских назначений.

ROI пересчитывается из агрегированных денежных значений.

Денежные прогнозы относятся к выбранным категориям и сегментам, а не ко всему обороту банка.

### 9.9. submission.csv

Путь:

```text
submission.csv
```

Единственные допустимые колонки:

```csv
user_id;category_id;rate_pct
0;3;1
0;7;2
2;8;1
```

Пример условный.

Ключ:

```text
(user_id, category_id)
```

Правила:

- Только три колонки в указанном порядке.
- Разделитель `;`.
- Целочисленные идентификаторы.
- Положительная допустимая ставка.
- Не более трёх категорий на клиента.
- Не более одной ставки на категорию.
- Одинаковые предложения внутри сегмента.
- Общий номинальный бюджет не превышен.

Файл формируется программно из selected_offers.parquet.

Ручное редактирование запрещено.

### 9.10. validation_report.json

```json
{
  "is_valid": null,
  "official_validator_passed": null,
  "official_validator_exit_code": null,
  "valid_user_ids": null,
  "valid_category_ids": null,
  "valid_rates": null,
  "valid_category_rate_limits": null,
  "no_duplicate_pairs": null,
  "max_three_categories": null,
  "segment_consistency": null,
  "budget_valid": null,
  "prediction_aggregation_consistency": null,
  "selected_offers_consistency": null,
  "dashboard_consistency": null,
  "n_submission_rows": null,
  "errors": [],
  "warnings": []
}
```

Официальная команда проверки:

```bash
python hackathon_cashback/check_submission.py submission.csv --data hackathon_cashback
```

Если используется другой путь raw-данных, команда адаптируется.

Официальный валидатор не проверяет принадлежность к сегментам, поэтому обязательна дополнительная независимая проверка.

Финальная валидность не должна объявляться до успешной проверки всех обязательных ограничений.

---

## 10. Интерфейсы Python

На межмодульных границах используется pandas.DataFrame для совместимости с существующим ML1.

Polars, DuckDB и NumPy могут использоваться внутри отдельных модулей.

Преобразования типов должны быть явными.

### 10.1. preprocessing.py

```python
def preprocess(data_dir, output_dir):
    """
    Read raw files.
    Build clean transactions, panel and organic spend.
    Return data quality report.
    """
```

### 10.2. features.py

```python
def build_features(
    panel,
    users,
    cutoff_month,
    *,
    start_month="2024-01",
):
    """
    Build historical features strictly before cutoff.
    Return user features.
    """
```

### 10.3. segmentation.py

```python
def fit_segments(
    user_features,
    config,
    *,
    period_features=None,
):
    """
    Fit and compare segmentation methods.
    Return segments and metrics.
    """
```

```python
def build_profiles(
    panel,
    features,
    segments,
    categories,
):
    """
    Return segment and segment-category profiles.
    """
```

### 10.4. uplift.py

```python
def train_uplift_model(panel, segments, config):
    """
    Train spend and treatment response model.
    Return model and metrics.
    """
```

### 10.5. forecast.py

```python
def predict_user_spend(
    model,
    features,
    segments,
    categories,
    config,
):
    """
    Return user_predictions DataFrame.
    """
```

```python
def aggregate_predictions(
    user_predictions,
    segments,
    support_metadata,
):
    """
    Return monthly_predictions and predictions.
    """
```

Совместимый публичный интерфейс:

```python
def predict_spend(
    model,
    features,
    segments,
    categories,
    config,
):
    """
    Return monthly and quarterly segment predictions.
    """
```

Существующие потребители predict_spend не должны ломаться из-за добавления клиентского экспорта.

### 10.6. economics.py

```python
def build_candidates(
    predictions,
    organic_spend,
    segments,
    categories,
    config,
):
    """
    Calculate candidate economics.
    Return candidates DataFrame.
    """
```

### 10.7. optimizer.py

```python
def optimize_cashback(
    candidates,
    budget_rub,
    max_categories=3,
    objective_column="score_rub",
):
    """
    Solve global constrained optimization.
    Return recommendations and solver_info.
    """
```

Функция не изменяет входную таблицу.

Дашборд может вызывать её независимо от ML-pipeline.

### 10.8. validation.py

```python
def build_selected_offers(
    recommendations,
    segments,
    user_predictions,
    organic_spend,
    categories,
):
    """
    Expand segment offers and calculate client economics.
    Return selected_offers DataFrame.
    """
```

```python
def build_submission(recommendations, segments):
    """
    Expand segment recommendations to client assignments.
    Return the official three-column DataFrame.
    """
```

Существующий build_submission сохраняется для совместимости.

Финальный pipeline должен сравнивать его результат с тремя экспортными колонками selected_offers.parquet.

```python
def validate_submission(
    submission,
    segments,
    categories,
    organic_spend,
    rules,
):
    """
    Validate business rules and budget.
    Return validation report.
    """
```

### 10.9. pipeline.py

```python
def run_pipeline(config):
    """
    Run preprocessing, segmentation, training,
    forecasting, economics, optimization,
    validation and export.
    """
```

Pipeline предоставляет возможность запуска отдельных этапов без повторного выполнения предыдущих стадий при наличии валидных входных артефактов.

---

## 11. Единая конфигурация

Путь:

```text
configs/config.yaml
```

```yaml
project:
  name: cashback-intelligence
  contract_version: "1.1.0"
  random_state: 42

paths:
  raw_data: hackathon_cashback
  processed_data: data/processed
  artifacts: artifacts
  models: artifacts/models
  submission: submission.csv

periods:
  organic_start: "2024-01"
  organic_end: "2024-12"

  train_start: "2025-01"
  train_end: "2025-06"

  validation_start: "2025-07"
  validation_end: "2025-07"

  test_start: "2025-08"
  test_end: "2025-09"

  history_end_exclusive: "2025-10-01"

  forecast_start: "2025-10"
  forecast_end: "2025-12"

policy:
  scope: segment_quarter

segmentation:
  method: auto
  n_clusters: null
  candidate_clusters: [3, 4, 5, 6, 7, 8, 9, 10]
  min_group_size: 50

ml:
  selected_model: auto
  models:
    - seasonal_naive
    - statistical_uplift
    - catboost_s_learner

optimization:
  method: milp
  fallback: greedy
  objective_mode: profit
  lambda_client_value: 0.0
  risk_beta: 0.0
  exclude_unsupported_candidates: true

dashboard:
  enable_simulator: true
  use_mock_data: false
```

Официальные ставки, лимиты категорий и бюджет загружаются из offer_rules.json.

Необходимо проверять согласованность периодов конфигурации с официальными правилами.

Параметры модели и сегментации являются проектными настройками.

---

## 12. Контракт аналитика

Владелец: Analyst.

```text
artifacts/analytics/
├── data_quality_report.md
├── campaign_analysis.md
├── business_insights.md
├── economics_validation.json
└── charts/
```

### 12.1. economics_validation.json

```json
{
  "independent_budget_rub": null,
  "pipeline_budget_rub": null,
  "budget_difference_rub": null,
  "budget_matches": null,
  "nominal_cost_verified": null,
  "expected_cashback_verified": null,
  "incremental_profit_verified": null,
  "segment_consistency_verified": null,
  "baseline_comparison_verified": null,
  "warnings": []
}
```

Аналитик выполняет независимую проверку бюджета и основных экономических показателей.

### 12.2. Аналитические выводы

Каждый значимый вывод должен содержать:

```text
Гипотеза:
Использованные данные:
Метод:
Результат:
Бизнес-интерпретация:
Ограничения:
```

Исторические факты и модельные прогнозы должны быть явно разделены.

---

## 13. Контракт дашборда

Предлагаемый владелец: Analyst.

BE отвечает за корректность входных артефактов и интерфейс оптимизации.

PM отвечает за UX, структуру демонстрации и продуктовые требования.

Передача реализации дашборда аналитику требует подтверждения команды.

### 13.1. Источники данных

| Компонент | Источник |
|---|---|
| Executive KPI | budget_summary.json |
| Сегменты | segments.parquet |
| Профили | segment_profiles.parquet |
| Структура расходов | segment_category_profiles.parquet |
| Выбранные ставки | recommendations.parquet |
| Клиентские назначения | selected_offers.parquet |
| Rate-response | predictions.parquet |
| Сезонность | monthly_predictions.parquet |
| Сценарии | candidates.parquet |
| Качество ML | model_metrics.json |
| Backtest | backtest_results.parquet |
| Валидация | validation_report.json |
| Экспорт | submission.csv |

Дашборд не читает полный исходный transactions.csv при каждом запуске.

### 13.2. Фильтры

Обязательные:

```text
segment_id
category_id
```

Дополнительные:

```text
rate_pct
month
```

Фильтры обновляют соответствующие таблицы, графики и KPI.

Фильтр месяца применяется к помесячным прогнозам, но не превращает квартальные назначения в помесячную политику.

Глобальный официальный бюджет не изменяется при фильтрации.

Охват считается по уникальным клиентам.

### 13.3. What-if Simulator

Дополнительная функциональность.

Вход:

```python
{
    "budget_rub": 100000.0,
    "max_categories": 3,
    "lambda_client_value": 0.0,
    "risk_beta": 0.0,
    "allowed_category_ids": None
}
```

Числа являются демонстрационными параметрами.

Симулятор:

1. Загружает candidates.parquet.
2. Применяет ограничения сценария.
3. Пересчитывает score.
4. Вызывает optimizer.py.
5. Отображает результат.

Не переобучает ML.

Не перезаписывает официальный submission.csv.

Экспериментальный бюджет, превышающий официальный, явно маркируется как неофициальный сценарий.

### 13.4. Пустые результаты

Пустая политика или пустая выборка не должны приводить к ошибке интерфейса.

### 13.5. Согласованность

Дашборд использует один согласованный набор артефактов.

Нельзя смешивать результаты разных запусков.

Нельзя отображать прогнозную прибыль как уже полученный финансовый результат.

---

## 14. Версионирование и manifest

Путь:

```text
artifacts/manifest.json
```

```json
{
  "contract_version": "1.1.0",
  "run_id": null,
  "created_at": null,
  "git_commit": null,
  "raw_data_hash": null,
  "config_hash": null,
  "model_id": null,
  "segmentation_id": null,
  "selected_model": null,
  "random_state": 42,
  "history_end": "2025-09-30",
  "forecast_start": "2025-10",
  "forecast_end": "2025-12",
  "is_mock": false,
  "files": {}
}
```

files содержит сведения об артефактах:

```json
{
  "predictions.parquet": {
    "rows": null,
    "sha256": null
  }
}
```

Назначение:

- Проверка совместимости.
- Воспроизводимость.
- Идентификация модели.
- Идентификация сегментации.
- Защита от смешивания запусков.
- Проверка целостности артефактов.

Финальный manifest создаётся после сборки и проверки согласованного набора результатов.

В MVP допускается хранение текущего набора в artifacts/.

Переход к artifacts/runs/<run_id>/ возможен после согласования с потребителями. Пути определяются конфигурацией.

---

## 15. Mock Data

Путь:

```text
artifacts/mock/
```

Скрипт:

```text
scripts/generate_mock_data.py
```

Mock-данные соответствуют контрактам.

В манифесте:

```json
{
  "is_mock": true
}
```

Mock-набор включает:

- Несколько сегментов.
- Несколько клиентов на сегмент.
- Допустимые ставки.
- Положительный и отрицательный uplift.
- Прибыльные и убыточные кандидаты.
- Нулевую номинальную стоимость.
- Сегмент без предложений.
- Недостаточную поддержку эффекта.

Невалидные данные для тестирования ограничений хранятся отдельно от корректных mock-артефактов.

На дашборде демонстрационные данные явно маркируются.

Финальный submission не может формироваться из mock-данных.

---

## 16. Передача артефактов

Большие CSV, Parquet и модели не добавляются в обычный Git без отдельного согласования.

Обмен выполняется через согласованное хранилище либо воспроизводимый локальный запуск.

Передача включает:

```text
artifact
contract_version
run_id
row_count
sha256
validation_status
known_limitations
```

Потребитель проверяет:

- Схему.
- Типы данных.
- Уникальность ключей.
- Полноту покрытия.
- Версию контракта.
- Согласованность с текущим run_id.

---

## 17. Владение файлами

| Файл или директория | Ответственный |
|---|---|
| src/preprocessing.py | ML1 |
| src/features.py | ML1 |
| src/segmentation.py | ML1 |
| data/processed/ | ML1 |
| src/baseline.py | ML2 |
| src/uplift.py | ML2 |
| src/forecast.py | ML2 |
| src/evaluation.py | ML2 |
| scripts/run_training.py | ML2 |
| src/config.py | BE |
| src/schemas.py | BE |
| src/economics.py | BE |
| src/optimizer.py | BE |
| src/validation.py | BE |
| src/pipeline.py | BE |
| configs/config.yaml | BE |
| scripts/generate_mock_data.py | BE |
| dashboard/ | Analyst после согласования |
| notebooks/ | Analyst |
| artifacts/analytics/ | Analyst |
| AGENTS.md | PM совместно с командой |
| CONTRACTS.md | PM совместно с владельцами интерфейсов |
| CLAUDE.md | PM |
| TASKS.md | PM |
| presentation/ | PM |
| tests/ | Владелец соответствующего модуля |

Запрещено одновременно изменять один файл несколькими участниками без согласования.

---

## 18. Интеграционные тесты

Обязательные проверки:

### ML1

- [ ] Полнота исторической панели.
- [ ] Уникальность ключей.
- [ ] Сохранение нулевых покупок.
- [ ] Корректность treatment.
- [ ] Корректность лагов.
- [ ] Отсутствие временных утечек.
- [ ] Покрытие всех клиентов сегментацией.
- [ ] Воспроизводимость сегментации.
- [ ] Совпадение бюджетного реестра с официальным валидатором.

### ML2

- [ ] Полнота user_predictions.
- [ ] Уникальность ключей.
- [ ] Только допустимые категории и ставки.
- [ ] Одинаковый baseline для всех ставок.
- [ ] Неотрицательные прогнозы расходов.
- [ ] Корректный signed uplift.
- [ ] Покрытие Cold Start.
- [ ] Отсутствие будущих признаков.
- [ ] Корректная агрегация клиентов в сегменты.
- [ ] Корректная агрегация месяцев в квартал.
- [ ] Нулевая ставка даёт нулевой uplift.
- [ ] Историческая поддержка не дублируется при агрегации.

### BE

- [ ] Корректные экономические формулы.
- [ ] Номинальная стоимость соответствует валидаторной базе.
- [ ] Recommendations являются подмножеством candidates.
- [ ] Максимум три категории на сегмент.
- [ ] Одна ставка на категорию.
- [ ] Одинаковые назначения внутри сегмента.
- [ ] Бюджет не превышен.
- [ ] Selected_offers соответствует recommendations.
- [ ] Суммы клиентской экономики совпадают с сегментной.
- [ ] Submission соответствует selected_offers.
- [ ] Официальный валидатор проходит.

### Dashboard

- [ ] KPI соответствуют реальным артефактам.
- [ ] Фильтры работают.
- [ ] Уникальный охват рассчитывается корректно.
- [ ] Пустые результаты обрабатываются.
- [ ] Mock-данные маркируются.
- [ ] Финальный результат не использует mock.

---

## 19. Definition of Done

### ML1

- Подготовлены все обязательные исторические артефакты.
- Сегментация покрывает всех клиентов.
- Подтверждена корректность бюджетной базы.
- Документированы очистка и признаки.
- Тесты выполнены.

### ML2

- Реализован работающий baseline.
- Реализована оценка treatment effect.
- Получены индивидуальные прогнозы.
- Получены месячные и квартальные сегментные прогнозы.
- Проведена временная валидация.
- Сравнены альтернативные модели.
- Экспортированы обязательные артефакты.
- Ограничения и поддержка оценок задокументированы.

### BE

- Экономика рассчитана.
- Оптимизатор соблюдает ограничения.
- Сформированы сегментные и клиентские назначения.
- Сформирован submission.
- Официальный валидатор проходит.
- Pipeline воспроизводим.

### Analyst

- Проведён EDA.
- Бюджет проверен независимо.
- Бизнес-выводы подтверждены данными.
- Подготовлены необходимые графики.
- Дашборд готов при закреплении этой ответственности.

### PM

- Согласованы требования.
- Контракты не противоречат друг другу.
- Закрыты обязательные критерии.
- Подготовлены презентация и демонстрация.
- Финальная версия проверена.

---

## 20. Правила AI-агентов

Перед реализацией прочитать:

```text
AGENTS.md
CONTRACTS.md
CLAUDE.md
```

Если CLAUDE.md отсутствует, используются AGENTS.md и CONTRACTS.md.

AI-агент обязан:

1. Соблюдать утверждённые интерфейсы.
2. Не изменять чужие модули.
3. Не создавать альтернативные контракты.
4. Не выдумывать отсутствующие данные.
5. Не выдумывать метрики.
6. Не использовать будущие признаки.
7. Не изменять официальный валидатор.
8. Не смешивать номинальный бюджет и фактические выплаты.
9. Не выдавать прогноз за факт.
10. Проверять входные и выходные схемы.
11. Выполнять тесты.
12. Документировать ограничения.
13. Использовать Conventional Commits.
14. Сохранять рабочий baseline.

Главный принцип: сначала совместимость, воспроизводимость и валидное end-to-end решение, затем усложнение алгоритмов.
