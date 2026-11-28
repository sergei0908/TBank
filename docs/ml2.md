# ML2 — прогноз расходов и эффекта кешбэка

Прогноз строится для каждого клиента, месяца, доступной категории и положительной ставки. Сегментная политика использует утверждённый ML1 маппинг. Для оценки эффекта ставка берётся из журнала назначений, включая состоявшиеся назначения без покупок.

## Воспроизведение

После подготовки реальных артефактов ML1 из корня репозитория выполнить:

```powershell
python -m scripts.audit_ml2
python -m scripts.run_training
python -m src.segmentation_handoff --predictions artifacts/user_predictions.parquet
python -m src.pipeline --handoff artifacts/ml_handoff.json
python hackathon_cashback/check_submission.py submission.csv --data hackathon_cashback
```

`--baseline-only --bootstrap-draws 0` запускает предварительную интеграционную проверку с заранее заданными параметрами. Полный запуск сохраняет июльскую валидацию и holdout, переобучает выбранную модель по сентябрь включительно и использует 300 повторов клиентского бутстрэпа. `--batch-size` задаёт количество клиентов в одной пачке. Прогнозы записываются в Parquet по пачкам. Финальная проверка схем BE читает клиентский Parquet целиком.

Аудит сохраняет полный JSON локально в `artifacts/ml2/ml2_audit.json` и обновляет краткий отчёт в [docs/ml2_audit.md](ml2_audit.md). Полный запуск сохраняет `artifacts/model_metrics.json` и `artifacts/backtest_results.parquet` рядом с прогнозами. Эти файлы генерируются из переданных артефактов ML1 и сверяются по SHA-256 в `ml_handoff.json`.

В Docker запустите обучение в том же образе, что и BE, после подготовки файлов ML1:

```sh
export TBANK_UID=$(id -u) TBANK_GID=$(id -g) TBANK_REVISION=$(git rev-parse HEAD)
docker compose build
docker compose run --rm batch python -m scripts.run_training
```

Образ записывает ревизию сборки в манифест через `TBANK_REVISION`.

На входе нужны `panel.parquet`, `user_features.parquet`, `organic_spend.parquet`, `segments.parquet` и официальные справочники. Из `user_features.parquet` берётся реестр клиентов. Предикторы строятся из транзакций 2024 года. Номинальная база `organic_spend.parquet` используется для ограничения бюджета при сравнении политик.

`ml_handoff.json` содержит идентификаторы модели и сегментации и SHA-256 входов BE. В прогнозах `as_of=2025-10-01`, исключающая отсечка. В манифесте `history_end=2025-09-30`, последний день истории. Decision Engine выпускает собственный `manifest.json`. Сохранённая модель `artifacts/models/<model_id>.pkl` предназначена для загрузки из доверенного локального запуска.

## Проверки и материалы

`model_metrics.json` содержит настройки и метрики обеих временных выборок, покрытие исторической оценки, парные сравнения политик и статус интервалов. `backtest_results.parquet` хранит индивидуальные фактические и предсказанные расходы для трёх моделей. `treatment_support.parquet` содержит сопоставимые наблюдения, разницы расходов до и после поправки, SMD и флаги поддержки по слою активности. Сводки см. в [карточке модели](model_card.md).

Для генерации графиков установить Matplotlib и выполнить `python -m scripts.plot_ml2`. PNG сохраняются в `artifacts/runs/ml2_report/`. Для замера инференса, записи Parquet и пиковой памяти запустить отдельный процесс для каждого размера:

```powershell
python -m benchmarks.benchmark_inference
python -m benchmarks.benchmark_inference --clients 10000
python -m benchmarks.benchmark_inference --clients 100000
```

Синтетические масштабы повторяют профили реальных клиентов с новыми идентификаторами. Замер относится к инференсу и записи Parquet. Обучение и проверка большого файла схемой BE в замер не входят.

Замер на Windows с Python 3.12 и 512 клиентами в пачке.

| Клиенты | Данные | Строки | Время, с | Строк в секунду | Пик RSS, МиБ | Parquet, МиБ |
|---:|---|---:|---:|---:|---:|---:|
| 1 535 | Реальные | 492 735 | 2,67 | 184 639 | 321 | 1,80 |
| 10 000 | Синтетические | 3 210 000 | 17,23 | 186 284 | 329 | 11,80 |
| 100 000 | Синтетические | 32 100 000 | 152,67 | 210 254 | 344 | 117,19 |
