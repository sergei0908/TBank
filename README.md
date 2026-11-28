# Cashback Intelligence

Проект хакатона Т-Банка и ВШЭ по персональному кешбэку. Система оценивает, как ставка кешбэка влияет на расходы клиентов, и выбирает для каждого сегмента до трёх категорий на квартал с учётом общего бюджета.

## Запуск модели в Docker одной командой

В корне клона на macOS или Linux с запущенным Docker и установленным Make выполните:

```sh
make model
```

Команда собирает образ с Python 3.12 и зависимостями, обрабатывает официальные транзакции, строит сегменты, обучает модель, выбирает предложения в рамках бюджета и запускает официальный валидатор. Если транзакции ещё не скачаны, команда загружает их через Git LFS. Для первой сборки образа и загрузки данных нужен интернет.

Результаты сохраняются на хосте. Полный прогон перезаписывает `submission.csv` в корне и обновляет расчётные артефакты в `data/processed/` и `artifacts/`. Для независимого воспроизведения используйте отдельный клон.

## Результат на IV квартал 2025 года

| Показатель утверждённой стратегии | Значение |
|---|---:|
| Клиенты с предложением | 1 518 из 1 535 |
| Предложения «сегмент × категория» | 9 |
| Строки в итоговом файле | 4 554 |
| Номинальная стоимость назначений / лимит | 111 402 ₽ / 383 128 ₽ |
| Прогноз дополнительной прибыли за квартал | **103 145 ₽** |

Бюджет проверяется по номинальной стоимости назначений. Прогноз прибыли учитывает ожидаемую выручку и выплаты кешбэка. Показатели относятся к утверждённому снимку. [Манифест расчёта](docs/final_decision_manifest.json) · [Файл сдачи](submission.csv)

## От транзакций до решения

1. **Сегментация.** По покупкам за 2024 год система объединяет клиентов с похожим поведением.
2. **Прогноз.** История случайных назначений за январь–сентябрь 2025 года помогает оценить расходы без кешбэка и при каждой доступной ставке.
3. **Оптимизация.** Для каждого сегмента алгоритм выбирает до трёх категорий с фиксированными ставками на квартал. Все сегменты используют общий бюджет.
4. **Проверка.** Клиентские назначения записываются в `submission.csv` с полями `user_id;category_id;rate_pct` и проходят официальный валидатор.

## Как устроен репозиторий

| Путь | Назначение |
|---|---|
| `hackathon_cashback/` | Исходные данные, правила кейса и официальный валидатор |
| `src/` | Подготовка данных, сегментация, прогноз эффекта кешбэка и оптимизация бюджета |
| `scripts/run_final.py` | Полный расчёт от исходных данных до проверенного файла сдачи |
| `dashboard/site/` | Готовый интерактивный дашборд для быстрого запуска |
| `dashboard/app.py` | Streamlit-приложение для просмотра расчётных снимков |
| `tests/` | Проверки компонентов и контрактов |
| `submission.csv` | Утверждённые назначения по клиентам |

## Просмотр и проверка

Готовую версию дашборда можно открыть локально из [dashboard/site/index.html](dashboard/site/index.html). Для просмотра последнего пересчитанного снимка в окружении с зависимостями проекта запустите `python -m streamlit run dashboard/app.py`.

| Что нужно сделать | Команда в окружении проекта |
|---|---|
| Проверить итоговый CSV | `python hackathon_cashback/check_submission.py submission.csv --data hackathon_cashback` |
| Проверить целостность снимка | `python scripts/validate_artifacts.py artifacts/manifest.json` |
| Запустить тесты | `python -m unittest discover -s tests` |

[Методология](docs/methodology.md) · [Карточка модели](docs/model_card.md) · [Ограничения](docs/limitations.md) · [Контракты данных](CONTRACTS.md)

<details>
<summary><strong>Подробные инструкции для разработки и воспроизведения</strong></summary>

## Финальная сдача

В корне лежит утверждённый `submission.csv` из снимка `decision-028032ee7d143a3b`. SHA-256 файла — `063bae721dafd8c3f5c46911e26039c082ed7b9ede10cfe5b577ff6c69332c56`. [Эталонный манифест](docs/final_decision_manifest.json) содержит ревизию BE, идентификатор ML2 и контрольные суммы девяти файлов снимка.

Для полного расчёта из корня чистого клона нужны Git LFS (`git lfs install --local`, затем `git lfs pull`), Python 3.12 и зависимости из `requirements.txt`. Команда ниже готовит данные, строит сегменты, обучает ML2, публикует снимок, записывает корневой CSV и проверяет его официальным валидатором:

```sh
python -m scripts.run_final
```

Идентификатор BE зависит от ревизии кода, ID поставки ML2, хешей прогнозов, сегментов, реестра и справочников, конфигурации и параметров сценария. Полное переобучение на другой платформе также может изменить двоичное представление модели и Parquet. Для точного повтора исторического снимка используйте отдельный checkout ревизии `7d8593b`, исходный handoff `ml2-a07a47a71d4e2cfa` и его файлы по контрактным путям. Соберите образ с этой ревизией и выполните в нём `python -m src.pipeline --handoff artifacts/ml_handoff.json`. SHA-256 каждого результата можно сверить с эталонным манифестом по ключу `files`.

Контрольный полный прогон на ревизии `8680ea7` в Linux-контейнере дал `decision-51efa29f07d91a09`: совпали все девять выходных SHA-256, все семь хешей входных данных BE и хеш конфигурации. Изменились ревизия BE и ID ML2 (`ml2-700bdd59c4082a28`): в ID ML2 входит хеш сериализованной модели, который при повторном обучении изменился. Контрольные суммы прогнозов совпали. Архивный повтор с исходной ревизией и handoff воспроизвёл и все девять файлов, и исходный ID.

Дашборд автоматически открывает последний опубликованный снимок:

```sh
python -m streamlit run dashboard/app.py
```

Для просмотра архивного снимка укажите его **существующий** каталог. Например, в Windows cmd перед запуском дашборда выполните `set "DASHBOARD_SNAPSHOT=artifacts/runs/decision-028032ee7d143a3b"`. На macOS/Linux используйте `export DASHBOARD_SNAPSHOT=artifacts/runs/decision-028032ee7d143a3b`.

`service_score_rub` — отчётная оценка сервиса за квартал: дополнительный доход минус 70% ожидаемых выплат (180 399,56 ₽); MILP максимизирует прогноз прибыли с учётом 100% выплат, поэтому `total_score_rub = incremental_profit_rub = 103 144,91 ₽`.

## Развёртывание в Docker

Проект запускается как пакетное задание. Команда по умолчанию запускает учебный CatBoost на синтетических данных и записывает `outputs/metrics.json` и `outputs/submission.csv`. Для генерации тестовых артефактов бэкенда используется отдельная команда.

Из корня проекта с Docker Desktop или Docker Engine и Compose выполните на macOS/Linux:

```sh
mkdir -p outputs artifacts
export TBANK_UID=$(id -u) TBANK_GID=$(id -g) TBANK_REVISION=$(git rev-parse HEAD)
docker compose build
docker compose run --rm batch
docker compose run --rm batch python scripts/generate_mock_data.py
docker compose run --rm batch python -m unittest discover -s tests
```

В PowerShell перед командами `docker compose` создайте каталоги через `New-Item -ItemType Directory -Force outputs, artifacts` и задайте `$env:TBANK_REVISION = git rev-parse HEAD`. Compose подключает `hackathon_cashback/` только для чтения. В образ входят код и зависимости. Выходные файлы сохраняются на хосте, контейнер выполняет расчёт без сети.

## CI и доставка релиза

GitHub Actions проверяет Ruff, собирает Linux-образ, запускает тесты контрактов и учебный расчёт при push и pull request. Запуск доступен также из вкладки Actions. Локальная проверка стиля:

```sh
python -m pip install -r requirements-dev.txt
ruff check .
```

Отправка релизного тега вида `v1.2.3` запускает публикацию проверенного образа в GitHub Container Registry. Для публикации репозиторий должен разрешать workflows записывать пакеты. Образ CI собирается для Linux/amd64. На целевом хосте используйте checkout того же тега, подготовьте каталоги и переменные UID/GID как выше, затем укажите опубликованную версию:

```sh
export TBANK_IMAGE=ghcr.io/sergei0908/tbank:v1.2.3
docker compose pull batch
docker compose run --rm --no-build batch
```

Для приватного пакета предварительно выполните `docker login ghcr.io` с доступом на чтение. Для отката выберите предыдущий опубликованный тег и повторите pull/run с соответствующей версией Compose. На ARM-хосте можно собрать нативный образ из того же тега командой `docker compose build` с локальным именем образа.

## Учебный пример без Docker

Если установлен `uv`, он может подобрать Python 3.12 и поставить те же зависимости в отдельное окружение:

```powershell
uv run --no-project --python 3.12 --with-requirements requirements.txt python scripts/train_practice.py
```

## Свои учебные данные

Положите размеченный CSV или Parquet в `data/` и добавьте к команде `--input data/practice.csv --output-dir outputs/practice`. Скрипт ожидает поля `client_id`, `offer_id`, `shown_at`, `accepted`, `offer_type`, `channel`, `monthly_spend` и `reward_pct`. Пары идентификаторов должны быть уникальными, а `accepted` принимает значения 0 и 1. Валидация начинается с границы последних 20% записей по времени. Записи с одинаковым временем остаются по одну сторону границы.

## Тестовые данные для бэкенда

Из корня проекта в окружении с pandas и pyarrow выполните:

```sh
python scripts/generate_mock_data.py
python -m unittest discover -s tests
```

Генератор пишет в журнал путь и идентификатор тестового запуска. Артефакты находятся в `artifacts/mock/`, их контрольные суммы и флаг `is_mock` — в `manifest.json`. Основные интерфейсы описаны в CONTRACTS.md 1.1.0. Команды запуска реальной подготовки данных и сегментации приведены в [инструкции ML1](docs/ml1.md).

## Работа с кодом бэкенда

Настройки проекта находятся в `configs/config.yaml`. Загрузчик сверяет горизонт прогноза с официальными правилами. Публичные функции сопровождаются аннотациями типов и docstring, запуск команд — сообщениями стандартного logging. Обоснования архитектурных решений храним в [docs/adr](docs/adr/003-segment-optimization.md). Для коммитов используем Conventional Commits.

Перед PR запустите те же проверки, что и CI:

```sh
ruff check .
ruff format --check .
python -m unittest discover -s tests
```

## Расчёт квартальной политики

Демо одной командой: `make demo` или `docker compose run --rm batch python -m src.pipeline --mock`.
Читать результаты следует по пути, который напечатал процесс. В каталоге снимка находятся
сегменты, прогнозы для дашборда, кандидаты, рекомендации, клиентские назначения, бюджет и отчёт.
Демофайл называется `preview.csv`. Путь к последнему демоснимку также указан в
`artifacts/mock/decision/manifest.json` в поле `snapshot_path`. При чтении нескольких файлов загрузите общий manifest один раз и откройте все файлы из указанного каталога запуска. Команда `python scripts/validate_artifacts.py artifacts/mock/decision/manifest.json` проверяет контрольные суммы этого снимка даже во время следующей публикации.

Для реального прогона:

1. Получить панель, `organic_spend.parquet` и `segments.parquet` по [инструкции ML1](docs/ml1.md).
2. Принять из **одного** запуска ML2 три файла рядом с входным манифестом: `user_predictions.parquet`,
   `monthly_predictions.parquet`, `predictions.parquet`. Версия контракта — 1.1.0.
   В манифесте из §14 CONTRACTS.md должны быть `is_mock: false`, идентификаторы запуска, модели и
   сегментации, название выбранной модели (значение `model_name` в таблицах), отсечка истории
   и месяцы прогноза. В `files` нужны фактические `rows` и `sha256` трёх таблиц и использованного
   `segments.parquet`. Сегментацию можно передать рядом с прогнозами или оставить в `artifacts/`.
   Файл бюджета читается из `paths.processed_data`. Пример структуры метаданных создаёт `make mock`.
3. Выполнить `make decision HANDOFF=artifacts/incoming/manifest.json`. Без аргумента
   поиск идёт по пути `artifacts/ml_handoff.json`, прогнозы ожидаются в `artifacts/`.
   В Docker: `docker compose run --rm batch python -m src.pipeline --handoff artifacts/incoming/manifest.json --submission outputs/submission.csv`.
4. После успешной проверки передать аналитику каталог снимка, лиду — его `submission.csv`
   и `validation_report.json`. Для проверки целостности: `python scripts/validate_artifacts.py ПУТЬ_К_СНИМКУ/manifest.json`.
   При локальном запуске копия файла для сдачи также сохраняется по `paths.submission`.

Реальный запуск принимает готовые прогнозы. Для повторного расчёта оптимизации обучение не требуется.

## Реальная сдача и дашборд

Из корня checkout с Python 3.12 и официальными CSV в `hackathon_cashback/`:

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m src.preprocessing --data hackathon_cashback
python -m src.segmentation --data hackathon_cashback
python -m src.segmentation_handoff
```

ML2 выпускает архив прогнозов для полученной сегментации и реестра. Сохраните архив конкретного запуска для повторного расчёта. Для новой поставки задайте путь к ZIP в переменной `ML2_ZIP`. Следующие команды распаковывают её в отдельный каталог, проверяют прогнозы через ML1 и публикуют результат BE:

```sh
ML2_DIR=$(mktemp -d)
unzip "$ML2_ZIP" 'artifacts/incoming/*' -d "$ML2_DIR"
HANDOFF="$ML2_DIR/artifacts/incoming/manifest.json"
python -m src.segmentation_handoff --predictions "$ML2_DIR/artifacts/incoming/user_predictions.parquet"
make decision HANDOFF="$HANDOFF"
python scripts/validate_artifacts.py artifacts/manifest.json
python hackathon_cashback/check_submission.py submission.csv --data hackathon_cashback
python -c 'import hashlib,pathlib; print(hashlib.sha256(pathlib.Path("submission.csv").read_bytes()).hexdigest())'
python -m streamlit run dashboard/app.py
```

В новых прогнозах `as_of=2025-10-01`, а в манифесте `history_end=2025-09-30`. Для воспроизведения архивной поставки `ml2-local-e4d65add18fac5b9` с прежним значением `as_of` выполняйте команду BE с флагом `--legacy-inclusive-as-of`. Проверка новой отсечки ML1 относится к новым поставкам.

Осторожный вариант на тех же прогнозах:

```sh
python -m src.pipeline --handoff "$HANDOFF" --exclude-categories 9 22
python scripts/validate_artifacts.py artifacts/scenarios/exclude-9-22/manifest.json
python hackathon_cashback/check_submission.py artifacts/scenarios/exclude-9-22/submission.csv --data hackathon_cashback
```

Для архива добавьте тот же флаг даты. Сценарий имеет собственный CSV, манифест и каталог запуска. Бюджет остаётся общим для всех официально допустимых категорий. Для просмотра конкретного результата передайте `DASHBOARD_SNAPSHOT` с путём к каталогу запуска перед `python -m streamlit run dashboard/app.py`. Без переменной приложение следует `artifacts/manifest.json → snapshot_path`. Поле `dashboard_consistency` подтверждает сверку сохранённых назначений, CSV и глобальных KPI. Исторические исследования аналитика и дополнительные панели проверяются отдельно.

## Публикация статического дашборда

Для публикации скопируйте содержимое `dashboard/site/` в каталог сайта на хостинге. Стартовая страница — `index.html`; ссылки на файлы относительные, навигация по разделам работает через URL-фрагменты. Серверу достаточно раздавать статические файлы. В публичную сборку входит утверждённый CSV с идентификаторами клиентов и назначениями для скачивания на странице стратегии.

Данные привязаны к `docs/final_decision_manifest.json`. Для пересборки при наличии локального снимка и профилей ML1 выполните `python -m scripts.export_dashboard_site`. Экспорт сверяет контрольные суммы и базовый результат MILP; симулятор содержит 15 рассчитанных комбинаций лимита бюджета и числа категорий.

</details>
