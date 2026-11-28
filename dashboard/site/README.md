# Cashback Intelligence — сайт-дашборд

Статический сайт по макету: 5 страниц (Overview, Customer Segments, Cashback Strategy,
What-if Simulator, Model Quality). Данные снимка BE и проверок аналитика встроены в
`index.html` — файл открывается двойным щелчком, без сервера и интернета.

Пересборка из корня репозитория (после нового снимка и T8/T9/T12/T13):

```
python dashboard/site/build_site.py --snapshot <каталог снимка decision-...>
```

Без `--snapshot` берётся `artifacts/manifest.json → snapshot_path`. Нужны также
`artifacts/model_metrics.json` (ML2), `artifacts/segment_profiles.parquet` (ML1) и
`artifacts/analytics/*` (аналитик). Шаблон — `template.html`, данные подставляются вместо `__DATA__`.

Фильтры «Сегмент» и «Категория» пересчитывают графики и показатели; лимит бюджета всегда
показан по всей кампании. Симулятор пересчитывает экономику по `candidates.parquet` и не меняет
официальный `submission.csv`. Streamlit-дашборд (`dashboard/app.py`) остаётся рабочим инструментом.
