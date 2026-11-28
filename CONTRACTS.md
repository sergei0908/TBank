## 1. Назначение документа

Документ определяет единые контракты взаимодействия между компонентами проекта Cashback Intelligence.

Все участники команды и AI-агенты обязаны соблюдать указанные форматы данных, названия колонок, типы, единицы измерения и правила взаимодействия.

Источники требований:

- Кейс хакатон.docx — основной источник требований.
    
- offer_rules.json — машинно-читаемые ограничения.
    
- categories.csv — ограничения и доходность категорий.
    
- check_submission.py — официальный валидатор.
    

Нельзя самостоятельно изменять контракты без согласования с другими участниками.

Версия контракта: 1.0.0.

---

## 2. Схема взаимодействия компонентов

```
RAW DATA
    |
    v
ML 1: Data Processing & Segmentation
    |
    |-- panel.parquet
    |-- user_features.parquet
    |-- organic_spend.parquet
    |-- segments.parquet
    |-- segment_profiles.parquet
    |-- segment_category_profiles.parquet
    |
    v
ML 2: Forecasting & Uplift
    |
    |-- predictions.parquet
    |-- monthly_predictions.parquet
    |-- model_metrics.json
    |-- backtest_results.parquet
    |
    v
Developer: Economics & Optimization
    |
    |-- candidates.parquet
    |-- recommendations.parquet
    |-- budget_summary.json
    |-- submission.csv
    |-- validation_report.json
    |
    v
Developer: Dashboard
    |
    v
Product Manager: Presentation & Demo
```

Аналитик независимо проверяет данные, статистические оценки, экономику и итоговые рекомендации на каждом этапе.

---

## 3. Общие правила

### 3.1. Форматы файлов

- Исходные данные: CSV.
    
- Разделитель исходных CSV: `;`.
    
- Кодировка: UTF-8.
    
- Промежуточные таблицы: Parquet.
    
- Метрики и конфигурации: JSON.
    
- Финальный submission: CSV.
    
- Документация: Markdown.
    

### 3.2. Типы данных

|Тип|Назначение|
|---|---|
|Int32|Идентификаторы и счётчики|
|Int16|Ставки и небольшие целые числа|
|Float64|Денежные значения и расчёты|
|Boolean|Логические признаки|
|String|Названия, даты формата YYYY-MM и текст|
|Datetime|Временные отметки|

Идентификаторы клиентов и категорий должны сохранять исходные значения.

Нельзя перенумеровывать user_id или category_id.

### 3.3. Именование

- Все колонки в snake_case.
    
- Денежные показатели имеют суффикс `_rub`.
    
- Проценты имеют суффикс `_pct`.
    
- Доли имеют суффикс `_share`.
    
- Количество объектов имеет префикс `n_`.
    
- Логические признаки имеют префикс `is_` или `has_`.
    

### 3.4. Единицы измерения

Все денежные значения хранятся в рублях.

Ставка кешбэка:

```
rate_pct = 5
rate = rate_pct / 100
```

Коэффициент доходности:

```
m_c = 0.02  # 2%
```

Нельзя смешивать проценты и доли.

Пример:

```
rate_pct = 5
m_c = 0.02
budget_utilization_pct = 85.5
category_share = 0.25
```

### 3.5. Временные периоды

```
2024-01 — 2024-12: естественное поведение
2025-01 — 2025-09: исторические кампании
2025-10 — 2025-12: прогнозируемый период
```

Месяцы хранятся в формате `YYYY-MM`.

Все квартальные прогнозы относятся к октябрю — декабрю 2025 года, если явно не указан другой период.

### 3.6. Пропущенные значения

- Отсутствие покупки в полном panel dataset означает 0 рублей.
    
- Отсутствие исторического назначения означает ставку 0%, при условии полноты журнала предложений.
    
- Отсутствие информации о клиентском признаке означает NULL.
    
- Неизвестная оценка неопределённости означает NULL, а не 0.
    
- Неопределённый ROI при нулевых затратах означает NULL.
    
- NaN и Infinity не допускаются в итоговых JSON.
    

Нельзя заменять все пропуски нулями без анализа их смысла.

### 3.7. Воспроизводимость

```
RANDOM_STATE = 42
```

Все ML-компоненты используют фиксированный random seed.

Округление денежных значений выполняется только при отображении в интерфейсе, но не при расчётах бюджета и оптимизации.

---

## 4. Структура хранения данных

```
data/
├── raw/
│   ├── users.csv
│   ├── transactions.csv
│   ├── offers_log.csv
│   ├── categories.csv
│   ├── cards.csv
│   ├── mcc_catalog.csv
│   ├── offer_rules.json
│   ├── submission_template.csv
│   └── check_submission.py
│
└── processed/
    ├── transactions_clean.parquet
    ├── panel.parquet
    ├── user_features.parquet
    └── organic_spend.parquet

artifacts/
├── manifest.json
├── data_quality.json
├── segments.parquet
├── segment_profiles.parquet
├── segment_category_profiles.parquet
├── segmentation_metrics.json
├── predictions.parquet
├── monthly_predictions.parquet
├── model_metrics.json
├── backtest_results.parquet
├── candidates.parquet
├── recommendations.parquet
├── budget_summary.json
├── validation_report.json
└── models/

submission.csv
```

Исходные данные запрещено изменять.

Все промежуточные файлы должны быть воспроизводимыми.

---

## 5. Контракт исходных данных

Все компоненты должны ориентироваться на фактические схемы файлов.

### 5.1. transactions.csv

Фактические колонки:

```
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

Особенности:

- amount_rub > 0 — положительная операция.
    
- amount_rub < 0 — возврат.
    
- error — информация об ошибке операции.
    
- cashback_rub — фактическое начисленное вознаграждение.
    
- ts — время операции.
    

### 5.2. offers_log.csv

```
user_id
month
category_id
rate_pct
```

Ключ:

```
(user_id, month, category_id)
```

Перед объединением необходимо проверить уникальность ключа.

При наличии конфликтующих ставок нельзя произвольно выбирать одну из них.

### 5.3. categories.csv

```
category_id
slug
name
eligible
m_c
r_max_pct
```

Ключ:

```
category_id
```

Не предполагать наличие partner_share, поскольку в фактическом CSV этой колонки нет.

### 5.4. users.csv

```
user_id
gender
birth_year
birth_month
age_at_window_end
home_city
region
income_rub_year
income_kind
total_debt_rub
num_cards
employment_type
education_level
marital_status
children_under18
real_estate_count
housing_type
has_dacha
has_car
has_pet
client_since_year
is_salary_client
salary_day
has_deposit
segment
uses_app
push_opt_in
credit_score
```

Исходная колонка segment обозначает существующий банковский сегмент.

В наших артефактах:

```
bank_segment — исходный банковский сегмент
segment_id — сегмент нашего алгоритма
segment_name — название нашего сегмента
```

Не смешивать эти понятия.

При использовании статических банковских характеристик в историческом backtest необходимо учитывать возможное отсутствие информации о дате их формирования.

---

## 6. Контракты ML-разработчика №1

Ответственный: ML Engineer / Data & Segmentation.

### 6.1. transactions_clean.parquet

Путь:

```
data/processed/transactions_clean.parquet
```

Назначение: очищенные транзакции для моделирования и аналитики.

|Колонка|Тип|Описание|
|---|---|---|
|tx_id|Int64|Идентификатор операции|
|user_id|Int32|Клиент|
|card_index|Int32|Индекс карты|
|ts|Datetime|Время операции|
|month|String|YYYY-MM|
|category_id|Int32|Категория|
|amount_rub|Float64|Сумма операции со знаком|
|cashback_rub|Float64|Фактический кешбэк|
|channel|String|Канал оплаты|
|is_refund|Boolean|Признак возврата|

Можно сохранять дополнительные исходные колонки.

Гарантии:

- Подтверждённые дубликаты обработаны.
    
- Ошибочные операции отделены от успешных.
    
- Возвраты не смешаны с покупками.
    
- Все решения по очистке описаны в data_quality.json.
    

Данный файл используется для ML, но не является источником официального расчёта бюджета.

---

### 6.2. panel.parquet

Путь:

```
data/processed/panel.parquet
```

Главный входной файл для второго ML-разработчика.

Гранулярность:

```
Одна строка = один клиент × один месяц × одна категория
```

Уникальный ключ:

```
(user_id, month, category_id)
```

Обязательные колонки:

|Колонка|Тип|Описание|
|---|---|---|
|user_id|Int32|Клиент|
|month|String|YYYY-MM|
|category_id|Int32|Категория|
|spend_rub|Float64|Сумма успешных положительных покупок|
|refund_rub|Float64|Абсолютная сумма возвратов|
|net_spend_rub|Float64|Покупки минус возвраты|
|n_transactions|Int32|Количество успешных положительных покупок|
|n_refunds|Int32|Количество возвратов|
|avg_transaction_rub|Float64|Средний чек|
|cashback_rub|Float64|Фактический кешбэк|
|rate_pct|Int16|Назначенная историческая ставка|
|is_treated|Boolean|Было назначено предложение|
|m_c|Float64|Доходность категории|
|eligible|Boolean|Доступность категории|
|r_max_pct|Int16|Максимальная ставка|

Дополнительные рекомендованные признаки:

```
spend_lag_1_rub
spend_lag_3_rub
spend_lag_12_rub
spend_rolling_3_rub
spend_rolling_6_rub
n_transactions_lag_1
n_previous_offers
previous_rate_pct
organic_monthly_spend_rub
category_share
```

Правила:

- Включать клиентов без транзакций.
    
- Включать месяцы без покупок.
    
- Включать категории без покупок.
    
- Не удалять нулевые наблюдения.
    
- Не использовать будущие операции при расчёте признаков.
    
- Исторический rate_pct может принимать значение 0.
    
- is_treated = rate_pct > 0.
    
- Средний чек при отсутствии покупок равен 0 по принятому соглашению.
    
- net_spend_rub = spend_rub - refund_rub.
    

Пример:

|user_id|month|category_id|spend_rub|refund_rub|rate_pct|is_treated|
|---|---|---|---|---|---|---|
|0|2025-04|11|12500|500|5|true|
|0|2025-04|12|0|0|0|false|

Примеры являются условными.

При полном декартовом произведении 1 535 клиентов, 21 месяца и 24 категорий ожидается 773 640 строк.

Наблюдения клиентов до начала обслуживания должны иметь явный признак доступности для обучения либо исключаться из экспериментальной выборки по документированному правилу.

---

### 6.3. organic_spend.parquet

Путь:

```
data/processed/organic_spend.parquet
```

Гранулярность:

```
Одна строка = один клиент × одна категория
```

Ключ:

```
(user_id, category_id)
```

|Колонка|Тип|Описание|
|---|---|---|
|user_id|Int32|Клиент|
|category_id|Int32|Категория|
|organic_monthly_spend_model_rub|Float64|Очищенный среднемесячный оборот за 2024 год|
|organic_monthly_spend_validator_rub|Float64|Среднемесячный оборот строго по валидатору|
|eligible|Boolean|Доступность категории|

Расчёт validator spend:

```
organic_monthly_spend_validator_rub = (
    sum_positive_raw_transactions_2024 / 12
)
```

Использовать ту же логику фильтрации, что и check_submission.py.

В частности, официальный валидатор не исключает операции по полю error.

Делитель всегда равен 12, а не количеству активных месяцев.

Клиенты и категории без соответствующих операций получают 0.

Для недоступных категорий validator spend устанавливается в 0, поскольку официальный расчёт учитывает только eligible = 1.

Общий бюджет:

```
total_budget_rub = (
    0.0025
    * 3
    * organic_spend.filter(eligible)
        ["organic_monthly_spend_validator_rub"].sum()
)
```

Этот файл является единственным источником номинальной стоимости для оптимизатора.

---

### 6.4. user_features.parquet

Путь:

```
data/processed/user_features.parquet
```

Гранулярность:

```
Одна строка = один клиент
```

Ключ:

```
user_id
```

Обязательные колонки:

|Колонка|Тип|
|---|---|
|user_id|Int32|
|bank_segment|String|
|has_transaction_history|Boolean|
|total_spend_rub|Float64|
|avg_monthly_spend_rub|Float64|
|avg_transaction_rub|Float64|
|n_transactions|Int32|
|n_active_months|Int32|
|n_active_categories|Int32|
|spend_std_rub|Float64|
|online_share|Float64|
|refund_share|Float64|
|category_entropy|Float64|
|recency_days|Int32|

Доли расходов по категориям:

```
category_1_share
category_2_share
...
```

Создавать такие колонки для всех фактических category_id из справочника.

Дополнительные признаки разрешены.

Главное требование: признаки сегментации рассчитываются на основании естественного поведения 2024 года, а дополнительные признаки не должны создавать утечку будущего периода.

---

### 6.5. segments.parquet

Путь:

```
artifacts/segments.parquet
```

Гранулярность:

```
Одна строка = один клиент
```

Ключ:

```
user_id
```

|Колонка|Тип|Описание|
|---|---|---|
|user_id|Int32|Клиент|
|segment_id|Int32|Идентификатор нашего сегмента|
|segment_name|String|Название сегмента|
|bank_segment|String|Исходный банковский сегмент|
|is_cold_start|Boolean|Недостаточно истории|

Гарантии:

- Все клиенты из users.csv присутствуют.
    
- Каждый клиент относится ровно к одному сегменту.
    
- NULL в segment_id запрещён.
    
- segment_id одинаков во всех последующих артефактах текущего запуска.
    
- Названия сегментов соответствуют их реальным характеристикам.
    

Ожидаемое количество строк: 1 535.

---

### 6.6. segment_profiles.parquet

Путь:

```
artifacts/segment_profiles.parquet
```

Ключ:

```
segment_id
```

|Колонка|Тип|
|---|---|
|segment_id|Int32|
|segment_name|String|
|n_clients|Int32|
|avg_monthly_spend_rub|Float64|
|avg_transaction_rub|Float64|
|avg_monthly_transactions|Float64|
|avg_active_categories|Float64|
|avg_online_share|Float64|
|n_cold_start_clients|Int32|
|segment_description|String|

Назначение:

- Дашборд.
    
- Интерпретация сегментов.
    
- Презентация.
    
- Аналитика.
    

Средние показатели считаются по всем клиентам сегмента с документированным правилом обработки отсутствующей истории.

---

### 6.7. segment_category_profiles.parquet

Путь:

```
artifacts/segment_category_profiles.parquet
```

Ключ:

```
(segment_id, category_id)
```

|Колонка|Тип|
|---|---|
|segment_id|Int32|
|category_id|Int32|
|category_name|String|
|n_clients|Int32|
|n_active_clients|Int32|
|total_spend_2024_rub|Float64|
|avg_monthly_spend_per_client_rub|Float64|
|category_share|Float64|
|n_transactions|Int64|

Используется для heatmap структуры покупок и сравнения категорий между сегментами.

category_share — доля категории в суммарных расходах сегмента за 2024 год.

---

### 6.8. segmentation_metrics.json

```
{
  "selected_method": null,
  "n_segments": null,
  "random_state": 42,
  "feature_period_start": "2024-01",
  "feature_period_end": "2024-12",
  "silhouette_score": null,
  "davies_bouldin_score": null,
  "calinski_harabasz_score": null,
  "alternatives": []
}
```

В финальном файле указываются реальные результаты.

---

### 6.9. data_quality.json

```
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

## 7. Контракты ML-разработчика №2

Ответственный: ML Engineer / Causal ML & Forecasting.

### Входные файлы

```
data/processed/panel.parquet
data/processed/user_features.parquet
data/processed/organic_spend.parquet
artifacts/segments.parquet
data/raw/categories.csv
data/raw/offer_rules.json
```

ML-разработчик отвечает за прогнозы расходов и оценку реакции на кешбэк.

Он не отвечает за окончательный выбор ставок и глобальное распределение бюджета.

---

### 7.1. monthly_predictions.parquet

Путь:

```
artifacts/monthly_predictions.parquet
```

Гранулярность:

```
Одна строка = сегмент × месяц × категория × ставка
```

Ключ:

```
(segment_id, month, category_id, rate_pct)
```

|Колонка|Тип|Описание|
|---|---|---|
|segment_id|Int32|Сегмент|
|month|String|Прогнозируемый месяц|
|category_id|Int32|Категория|
|rate_pct|Int16|Рассматриваемая ставка|
|n_clients|Int32|Количество клиентов сегмента|
|baseline_spend_rub|Float64|Оборот без кешбэка|
|predicted_spend_rub|Float64|Оборот при ставке|
|uplift_rub|Float64|Дополнительный оборот|
|uplift_pct|Float64, nullable|Относительный uplift|
|n_treated_observations|Int32|Историческая поддержка ставки|
|n_control_observations|Int32|Размер контрольной группы|
|is_supported|Boolean|Допустимость оценки по данным|
|model_name|String|Используемая модель|

Обязательные месяцы:

```
2025-10
2025-11
2025-12
```

Обязательные ставки:

```
0, 1, 2, 3, 5, 7, 10
```

Для каждой категории включаются только допустимые положительные ставки.

Ставка 0 включается как контрольный сценарий.

Денежные прогнозы являются суммой по всем клиентам сегмента, а не средним на клиента.

Формулы:

```
uplift_rub = predicted_spend_rub - baseline_spend_rub

uplift_pct = (
    uplift_rub / baseline_spend_rub * 100
    if baseline_spend_rub > 0
    else None
)
```

Гарантии:

- Прогнозируемый оборот неотрицательный.
    
- Uplift может быть отрицательным.
    
- При rate_pct = 0 прогнозируемый оборот равен baseline_spend_rub.
    
- При rate_pct = 0 uplift_rub = 0.
    
- Baseline одинаков для всех ставок одной комбинации сегмента, месяца и категории.
    
- Никакие фактические данные будущих месяцев не используются.
    
- Ставки без достаточной исторической поддержки помечаются is_supported = false.
    

---

### 7.2. predictions.parquet

Путь:

```
artifacts/predictions.parquet
```

Основной интерфейс между ML и оптимизатором.

Гранулярность:

```
Одна строка = сегмент × категория × ставка
```

Ключ:

```
(segment_id, category_id, rate_pct)
```

|Колонка|Тип|Описание|
|---|---|---|
|segment_id|Int32|Сегмент|
|category_id|Int32|Категория|
|rate_pct|Int16|Ставка кешбэка|
|n_clients|Int32|Количество клиентов сегмента|
|baseline_spend_rub|Float64|Оборот без кешбэка за квартал|
|predicted_spend_rub|Float64|Оборот с кешбэком за квартал|
|uplift_rub|Float64|Дополнительный квартальный оборот|
|uplift_pct|Float64, nullable|Относительный uplift|
|uplift_std_error_rub|Float64, nullable|Стандартная ошибка uplift|
|uplift_ci_lower_rub|Float64, nullable|Нижняя граница интервала|
|uplift_ci_upper_rub|Float64, nullable|Верхняя граница интервала|
|n_treated_observations|Int32|Число исторических наблюдений со ставкой|
|n_control_observations|Int32|Число контрольных наблюдений|
|is_supported|Boolean|Достаточная поддержка в данных|
|model_name|String|Название модели|

Правила агрегации:

```
baseline_spend_rub = sum(monthly_baseline_spend_rub)

predicted_spend_rub = sum(monthly_predicted_spend_rub)

uplift_rub = predicted_spend_rub - baseline_spend_rub
```

uplift_pct пересчитывается после агрегации.

n_clients не суммируется по месяцам.

Количество исторических наблюдений не суммируется по прогнозируемым месяцам, если использована одна и та же историческая выборка.

Доверительные интервалы квартального эффекта оцениваются отдельно, например bootstrap по клиентам.

Нельзя просто суммировать стандартные ошибки.

Если неопределённость не рассчитана, соответствующие значения равны NULL.

---

### 7.3. model_metrics.json

```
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
  "limitations": []
}
```

Все модели сравниваются на одинаковых периодах и сопоставимых выборках.

Отсутствующие метрики остаются NULL.

После выбора модели финальное обучение выполняется на всей допустимой истории.

---

### 7.4. backtest_results.parquet

Путь:

```
artifacts/backtest_results.parquet
```

Гранулярность:

```
Одна строка = модель × клиент × месяц × категория
```

Ключ:

```
(model_name, user_id, month, category_id)
```

|Колонка|Тип|
|---|---|
|model_name|String|
|user_id|Int32|
|month|String|
|segment_id|Int32|
|category_id|Int32|
|actual_rate_pct|Int16|
|actual_spend_rub|Float64|
|predicted_spend_rub|Float64|
|predicted_baseline_spend_rub|Float64|
|predicted_uplift_rub|Float64|
|propensity|Float64, nullable|
|is_supported|Boolean|

predicted_spend_rub — прогноз при фактически назначенной ставке.

Данный файл содержит только отложенные наблюдения.

Он используется аналитиком для независимой проверки качества.

Если оценивается стоимость всей политики методом IPS или DR, сохранить отдельные результаты оценки и описать её предпосылки.

---

## 8. Контракты разработчика

Ответственный: Software Engineer / Optimization & Product.

### Входные файлы

```
artifacts/segments.parquet
artifacts/predictions.parquet
artifacts/monthly_predictions.parquet
data/processed/organic_spend.parquet
data/raw/categories.csv
data/raw/offer_rules.json
```

### 8.1. candidates.parquet

Путь:

```
artifacts/candidates.parquet
```

Гранулярность:

```
Одна строка = сегмент × категория × допустимая положительная ставка
```

Ключ:

```
(segment_id, category_id, rate_pct)
```

Содержит все колонки из predictions.parquet для положительных ставок и дополнительные экономические колонки:

|Колонка|Тип|
|---|---|
|category_name|String|
|m_c|Float64|
|eligible|Boolean|
|r_max_pct|Int16|
|nominal_cost_rub|Float64|
|expected_cashback_cost_rub|Float64|
|incremental_revenue_rub|Float64|
|incremental_profit_rub|Float64|
|roi_pct|Float64, nullable|
|client_value_rub|Float64|
|risk_penalty_rub|Float64|
|score_rub|Float64|
|is_candidate|Boolean|
|exclusion_reason|String, nullable|

### Экономические формулы

```
rate = rate_pct / 100

incremental_revenue_rub = m_c * uplift_rub

expected_cashback_cost_rub = rate * predicted_spend_rub

incremental_profit_rub = (
    incremental_revenue_rub
    - expected_cashback_cost_rub
)

roi_pct = (
    incremental_profit_rub / expected_cashback_cost_rub * 100
    if expected_cashback_cost_rub > 0
    else None
)
```

Формулы описывают модельную экономику положительных покупок. Аналитик отдельно проверяет влияние возвратов и соответствие историческим фактическим выплатам cashback_rub.

Номинальная стоимость:

```
nominal_cost_rub = (
    segment_organic_monthly_spend_validator_rub
    * rate
    * 3
)
```

Где segment_organic_monthly_spend_validator_rub — сумма среднемесячных базовых расходов всех клиентов соответствующего сегмента в выбранной категории.

Базовая целевая функция:

```
score_rub = incremental_profit_rub
```

Дополнительная экспериментальная целевая функция:

```
client_value_rub = expected_cashback_cost_rub

score_rub = (
    incremental_profit_rub
    + lambda_client_value * client_value_rub
    - risk_penalty_rub
)
```

В offer_rules.json указан lambda_client_value_weight = 0.3, но полная официальная функция оценки не раскрыта.

Поэтому дополнительная формула является нашей гипотезой, а не официальной метрикой организаторов.

Параметры целевой функции фиксируются в конфигурации.

При отсутствии оценки неопределённости нельзя считать риск нулевым только потому, что стандартная ошибка отсутствует. Использовать консервативное правило допуска кандидата либо явно отключать risk-aware режим.

---

### 8.2. recommendations.parquet

Путь:

```
artifacts/recommendations.parquet
```

Схема полностью совпадает с candidates.parquet.

Содержит только выбранные оптимизатором строки.

Дополнительные колонки:

|Колонка|Тип|
|---|---|
|is_selected|Boolean|
|selection_reason|String|

Ключ:

```
(segment_id, category_id, rate_pct)
```

Ограничения:

- Максимум три категории на сегмент.
    
- Максимум одна ставка на категорию.
    
- Только допустимые ставки.
    
- Только eligible = 1.
    
- Только is_candidate = true.
    
- Суммарная номинальная стоимость не превышает бюджет.
    

Отсутствие строк для сегмента означает, что сегмент не получает кешбэк.

Возможен полностью пустой результат, если нет выгодных назначений.

Пустая таблица всё равно должна содержать корректную схему.

selection_reason формируется из реальных данных и ограничений оптимизации.

---

### 8.3. budget_summary.json

```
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
  "lambda_client_value": 0,
  "risk_beta": 0,
  "is_budget_valid": null
}
```

Правила:

```
remaining_budget_rub = total_budget_rub - nominal_cost_rub

budget_utilization_pct = (
    nominal_cost_rub / total_budget_rub * 100
    if total_budget_rub > 0
    else None
)

coverage_pct = n_clients_covered / n_clients_total * 100
```

n_clients_covered считается по уникальным клиентам, получившим хотя бы одно предложение.

Нельзя суммировать n_clients по всем выбранным категориям для расчёта охвата.

n_selected_offers — количество выбранных комбинаций сегмент–категория.

n_submission_rows — количество строк после разворачивания предложений до клиентов.

baseline_spend_rub и predicted_spend_rub в этом файле относятся к выбранным категориям и сегментам, а не ко всему обороту банка.

---

### 8.4. submission.csv

Путь:

```
submission.csv
```

Единственные допустимые колонки:

```
user_id;category_id;rate_pct
0;3;1
0;7;2
2;8;1
```

Ключ:

```
(user_id, category_id)
```

Типы:

```
user_id: integer
category_id: integer
rate_pct: integer
```

Алгоритм формирования:

1. Загрузить segments.parquet.
    
2. Загрузить recommendations.parquet.
    
3. Объединить по segment_id.
    
4. Развернуть каждое сегментное предложение на всех клиентов сегмента.
    
5. Оставить только три обязательные колонки.
    
6. Отсортировать по user_id и category_id.
    
7. Проверить отсутствие дубликатов.
    
8. Сохранить CSV с разделителем `;`.
    
9. Запустить официальный валидатор.
    

Нельзя вручную редактировать итоговый submission.

Любые изменения должны происходить через pipeline или оптимизатор.

---

### 8.5. validation_report.json

```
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
  "dashboard_consistency": null,
  "n_submission_rows": null,
  "errors": [],
  "warnings": []
}
```

Команда официальной проверки:

```
python data/raw/check_submission.py submission.csv --data data/raw
```

Сегментные ограничения необходимо проверять дополнительно, поскольку официальный валидатор не получает таблицу принадлежности клиентов к сегментам.

Проверка одинаковых предложений внутри сегмента включает также клиентов, отсутствующих в submission.

---

## 9. Контракт функций Python

Все ML и engineering-компоненты должны предоставлять функции, которые можно вызвать из общего pipeline.

Рекомендуемый внутренний формат таблиц — Polars DataFrame.

Переход к Pandas допускается внутри отдельных ML-модулей.

### 9.1. preprocessing.py

```
def preprocess(data_dir, output_dir):
    """
    Читает исходные CSV.
    Очищает транзакции.
    Создаёт panel.parquet и organic_spend.parquet.
    Возвращает отчёт о качестве данных.
    """
```

### 9.2. features.py

```
def build_features(panel, users, cutoff_month):
    """
    Создаёт исторические признаки.
    Использует только допустимую историю.
    Возвращает таблицу признаков.
    """
```

cutoff_month обозначает первый месяц, данные которого запрещено использовать при построении исторических признаков.

### 9.3. segmentation.py

```
def fit_segments(user_features, config):
    """
    Обучает сегментацию.
    Возвращает segments и segmentation_metrics.
    """
```

### 9.4. uplift.py

```
def train_uplift_model(panel, segments, config):
    """
    Обучает модель реакции на кешбэк.
    Возвращает обученную модель и метрики.
    """
```

### 9.5. forecast.py

```
def predict_spend(model, features, segments, categories, config):
    """
    Возвращает месячные и квартальные прогнозы
    для всех допустимых ставок.
    """
```

### 9.6. economics.py

```
def build_candidates(
    predictions,
    organic_spend,
    segments,
    categories,
    config
):
    """
    Рассчитывает экономические показатели.
    Возвращает таблицу кандидатов.
    """
```

### 9.7. optimizer.py

```
def optimize_cashback(
    candidates,
    budget_rub,
    max_categories=3,
    objective_column="score_rub"
):
    """
    Решает глобальную задачу оптимизации.

    Возвращает:
    recommendations
    solver_info
    """
```

Функция не должна изменять входную таблицу.

Дашборд должен иметь возможность вызывать её независимо от ML-pipeline.

### 9.8. validation.py

```
def build_submission(recommendations, segments):
    """
    Разворачивает сегментные предложения
    до уровня клиента.
    """
```

```
def validate_submission(
    submission,
    segments,
    categories,
    organic_spend,
    rules
):
    """
    Проверяет все ограничения кейса.
    Возвращает validation_report.
    """
```

### 9.9. pipeline.py

```
def run_pipeline(config):
    """
    Запускает полный процесс:
    preprocessing
    features
    segmentation
    uplift
    forecasting
    economics
    optimization
    validation
    export
    """
```

Все реализации должны иметь возможность запуска без ручного изменения исходного кода.

---

## 10. Единая конфигурация

Путь:

```
configs/config.yaml
```

```
project:
  name: cashback-intelligence
  random_state: 42
  contract_version: "1.0.0"

paths:
  raw_data: data/raw
  processed_data: data/processed
  artifacts: artifacts
  models: artifacts/models
  submission: submission.csv
  offer_rules: data/raw/offer_rules.json

periods:
  organic_start: "2024-01"
  organic_end: "2024-12"

  train_start: "2025-01"
  train_end: "2025-06"

  validation_start: "2025-07"
  validation_end: "2025-07"

  test_start: "2025-08"
  test_end: "2025-09"

  final_fit_end: "2025-09"

  forecast_start: "2025-10"
  forecast_end: "2025-12"

segmentation:
  method: kmeans
  n_clusters: null
  candidate_clusters: [4, 5, 6, 7, 8, 9, 10]

ml:
  selected_model: auto
  models:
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

Официальные ограничения загружаются непосредственно из offer_rules.json.

Не создавать несколько независимых источников официального бюджета и допустимых ставок.

n_clusters определяется по результатам сегментации.

Параметры обучения и оптимизации могут дополняться участниками после согласования.

---

## 11. Контракт дашборда

Дашборд не должен читать исходный transactions.csv при каждом запуске.

Он работает с подготовленными Parquet и JSON.

### Источники данных

|Компонент|Источник|
|---|---|
|Executive KPI|budget_summary.json|
|Сегментация|segments.parquet|
|Профили сегментов|segment_profiles.parquet|
|Структура расходов|segment_category_profiles.parquet|
|Выбранные ставки|recommendations.parquet|
|Rate-response curves|predictions.parquet|
|Помесячные прогнозы|monthly_predictions.parquet|
|Экономика всех ставок|candidates.parquet|
|Качество моделей|model_metrics.json|
|Backtest|backtest_results.parquet|
|Проверка ограничений|validation_report.json|
|Экспорт|submission.csv|

### 11.1. Фильтры

Обязательные:

```
segment_id
category_id
```

Дополнительные:

```
rate_pct
month
```

После применения фильтров пересчитываются:

- KPI выбранной области.
    
- Номинальные расходы.
    
- Ожидаемые выплаты.
    
- Дополнительный оборот.
    
- Дополнительная прибыль.
    
- Уникальный охват.
    
- Графики и таблицы.
    

Общий официальный бюджет кампании остаётся неизменным.

Глобальные KPI должны явно отличаться от KPI отфильтрованной области.

ROI пересчитывается из агрегированных денежных значений, а не усредняется между строками.

### 11.2. What-if Simulator

Входные параметры:

```
{
    "budget_rub": 100000.0,
    "max_categories": 3,
    "lambda_client_value": 0.0,
    "risk_beta": 0.0,
    "allowed_category_ids": None
}
```

Указанные значения являются примерами.

Симулятор:

1. Загружает candidates.parquet.
    
2. Применяет параметры сценария.
    
3. Пересчитывает score.
    
4. Запускает optimizer.py.
    
5. Возвращает новые рекомендации и экономические показатели.
    

Симулятор не переобучает ML.

Симулятор не перезаписывает официальный submission.csv.

Экспериментальные результаты существуют отдельно от официальной кампании.

### 11.3. Пустые результаты

При отсутствии предложений интерфейс показывает:

```
Для выбранных условий выгодные предложения не найдены.
```

Дашборд не должен завершаться ошибкой при пустых таблицах.

---

## 12. Контракт аналитика

Ответственный: Data Analyst / Business Analyst.

Структура:

```
artifacts/analytics/
├── data_quality_report.md
├── campaign_analysis.md
├── business_insights.md
├── economics_validation.json
└── charts/
```

### economics_validation.json

```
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

Аналитик рассчитывает бюджет независимо от ML и оптимизатора.

### business_insights.md

Каждый вывод должен содержать:

```
Гипотеза:
Использованные данные:
Метод проверки:
Полученный результат:
Бизнес-интерпретация:
Ограничения:
```

Нельзя выдавать предположения за доказанные результаты.

Нельзя смешивать исторические фактические показатели и прогнозы будущей кампании.

---

## 13. Контракт Product Manager

Ответственный: Product Manager / Team Lead.

Артефакты:

```
PLAN.md
CONTRACTS.md
CLAUDE.md
TASKS.md
presentation/
```

PM отвечает за:

- Контроль версий контрактов.
    
- Согласование изменений.
    
- Контроль зависимостей.
    
- Приоритизацию.
    
- Проверку соответствия DOCX.
    
- Контроль сроков.
    
- Организацию интеграции.
    
- Проверку согласованности презентации и реальных результатов.
    

Любое изменение обязательной колонки должно быть согласовано с её производителем и потребителями.

---

## 14. Версионирование артефактов

Каждый полноценный запуск pipeline создаёт manifest.json.

```
{
  "contract_version": "1.0.0",
  "run_id": null,
  "created_at": null,
  "git_commit": null,
  "random_state": 42,
  "is_mock": false,
  "selected_model": null,
  "forecast_start": "2025-10",
  "forecast_end": "2025-12",
  "files": {}
}
```

files содержит информацию о созданных артефактах:

```
Имя файла
Количество строк
SHA-256
```

Назначение manifest:

- Не допустить смешивания результатов разных запусков.
    
- Проверить актуальность сегментации.
    
- Проверить согласованность прогнозов и рекомендаций.
    
- Обеспечить воспроизводимость.
    
- Отделить mock-данные от реальных.
    

Финальный дашборд использует только согласованный набор артефактов одного запуска.

---

## 15. Mock Data

Разработчик не должен ждать готовности ML.

Создать скрипт:

```
scripts/generate_mock_data.py
```

Mock-артефакты сохранять отдельно:

```
artifacts/mock/
```

Сгенерировать:

- Несколько тестовых сегментов.
    
- Несколько категорий.
    
- Прогнозы при разных ставках.
    
- Кандидатов с положительной прибылью.
    
- Кандидатов с отрицательной прибылью.
    
- Кандидатов с высокой номинальной стоимостью.
    
- Сегмент без предложений.
    
- Кандидата с нулевой номинальной стоимостью.
    
- Ставки, превышающие допустимые ограничения, для тестирования валидатора.
    

Mock-файлы обязаны соответствовать контрактам.

В manifest.json:

```
{
  "is_mock": true
}
```

В интерфейсе обязательно отображать:

```
DEMO DATA — демонстрационные данные
```

Финальная версия не должна использовать mock-результаты.

---

## 16. Передача артефактов между участниками

Исходные CSV, большие Parquet и модели не загружаются в обычный Git.

Передача осуществляется через согласованную общую папку или архивы между участниками.

Каждая передача должна содержать:

```
Название артефакта.
Версию контракта.
Run ID.
Количество строк.
Краткие результаты проверки.
Известные ограничения.
```

После получения файла необходимо проверить:

- Наличие всех обязательных колонок.
    
- Соответствие типов.
    
- Уникальность ключа.
    
- Отсутствие недопустимых NULL.
    
- Соответствие версии контракта.
    

После успешной проверки потребитель подтверждает принятие артефакта.

---

## 17. Владение файлами

|Файл или директория|Ответственный|
|---|---|
|src/preprocessing.py|ML 1|
|src/features.py|ML 1|
|src/segmentation.py|ML 1|
|data/processed/|ML 1|
|src/baseline.py|ML 2|
|src/uplift.py|ML 2|
|src/forecast.py|ML 2|
|src/evaluation.py|ML 2|
|src/economics.py|Разработчик|
|src/optimizer.py|Разработчик|
|src/validation.py|Разработчик|
|src/pipeline.py|Разработчик|
|dashboard/|Разработчик|
|scripts/generate_mock_data.py|Разработчик|
|notebooks/|Аналитик|
|artifacts/analytics/|Аналитик|
|PLAN.md|PM|
|CONTRACTS.md|PM|
|CLAUDE.md|PM|
|configs/config.yaml|Разработчик по согласованию|
|presentation/|PM|
|tests/|Каждый владелец своего модуля|

Запрещено одновременно редактировать один файл несколькими AI-агентами без согласования.

---

## 18. Минимальные интеграционные тесты

Создать:

```
tests/test_contracts.py
```

Проверки:

- panel.parquet содержит обязательные колонки.
    
- Ключ panel.parquet уникален.
    
- Все клиенты присутствуют в segments.parquet.
    
- Каждый клиент принадлежит ровно одному сегменту.
    
- segment_id согласован между всеми артефактами.
    
- organic_spend рассчитан по правилам валидатора.
    
- Все прогнозы относятся к допустимому периоду.
    
- Baseline одинаков для всех ставок одного кандидата.
    
- Uplift при ставке 0 равен 0.
    
- Все прогнозируемые положительные расходы неотрицательны.
    
- Квартальные прогнозы соответствуют сумме месячных.
    
- Экономические формулы корректны.
    
- Номинальные затраты неотрицательны.
    
- Все рекомендации являются подмножеством candidates.
    
- Не более трёх категорий на сегмент.
    
- Не более одной ставки на категорию.
    
- Официальный бюджет не превышен.
    
- Submission содержит только три обязательные колонки.
    
- В submission отсутствуют дубликаты.
    
- Все клиенты одного сегмента имеют одинаковые предложения.
    
- Официальный валидатор завершается успешно.
    
- Дашборд отображает тот же результат, что и submission.
    
- Финальные артефакты не являются mock-данными.
    

---

## 19. Критерии приёмки по участникам

### ML-разработчик №1

Работа принимается, если:

- Создан полный panel dataset.
    
- Подготовлен organic_spend.
    
- Все клиенты распределены по сегментам.
    
- Признаки не содержат утечек.
    
- Все обязательные файлы соответствуют контракту.
    
- ML-разработчик №2 может начать обучение.
    

### ML-разработчик №2

Работа принимается, если:

- Рассчитаны прогнозы при нулевой и допустимых положительных ставках.
    
- Получены квартальные и месячные прогнозы.
    
- Проведена временная валидация.
    
- Оценки со слабой поддержкой явно обозначены.
    
- Экспортированы predictions.parquet и model_metrics.json.
    
- Оптимизатор может работать без дополнительной ручной подготовки.
    

### Разработчик

Работа принимается, если:

- Экономическая модель работает.
    
- Оптимизатор соблюдает ограничения.
    
- Сформирован submission.csv.
    
- Официальный валидатор проходит.
    
- Дашборд читает реальные артефакты.
    
- Фильтры корректно обновляют результаты.
    

### Аналитик

Работа принимается, если:

- Независимо проверен бюджет.
    
- Проверена экономическая модель.
    
- Подготовлены аналитические графики.
    
- Выводы подтверждены данными.
    
- Ограничения исследования задокументированы.
    

### Product Manager

Работа принимается, если:

- Все требования DOCX закрыты.
    
- Все компоненты интегрированы.
    
- Контракты соблюдаются.
    
- Презентация соответствует фактическим результатам.
    
- Подготовлена рабочая демонстрация.
    

---

## 20. Инструкции для Claude Code

Перед любой реализацией Claude обязан прочитать:

```
PLAN.md
CONTRACTS.md
CLAUDE.md
```

Обязательные правила:

1. Не изменять утверждённые названия колонок.
    
2. Не изменять пути обязательных артефактов.
    
3. Не нарушать типы данных.
    
4. Не выдумывать отсутствующие колонки.
    
5. Не модифицировать официальный валидатор.
    
6. Не смешивать номинальный бюджет и прогнозируемые выплаты.
    
7. Не использовать будущие данные.
    
8. Не подменять реальные результаты mock-данными.
    
9. Не изменять модули других участников без согласования.
    
10. Проверять входные и выходные схемы.
    
11. Запускать тесты после реализации.
    
12. Документировать предположения и ограничения.
    

Если обнаружена необходимость изменить контракт, Claude должен:

- Описать проблему.
    
- Указать затронутые компоненты.
    
- Предложить изменение.
    
- Не вносить несовместимые изменения до согласования.
    

Главный принцип: сначала совместимость компонентов и работающий end-to-end pipeline, затем повышение качества и усложнение алгоритмов.