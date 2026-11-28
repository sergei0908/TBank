# TASKS — Analyst

Задачи аналитика по AGENTS.md §17–18 и CONTRACTS.md §12–13. Общий `TASKS.md` команды ведёт PM.

Обновлено: 2026-11-28 15:55. Финальный кандидат: `decision-028032ee7d143a3b` (ML2 `ml2-a07a47a71d4e2cfa`). Профиль: `segment_quarter`, контракт 1.1.0.

| # | Задача | Артефакт | Зависит от | Срок | Статус |
|---|---|---|---|---|---|
| T1 | README data_v1: пометка «устарело», расхождения с контрактом, предупреждение ML1 | `data_v1/README_v1.md` | — | 11:20 | DONE |
| T2 | Независимый бюджет: 383 128,15 ₽, совпадает с ML1 (разница 0,003 ₽) | `notebooks/t2_budget_check.py`, `artifacts/analytics/economics_validation.json` | — | 11:35 | DONE |
| T3 | Качество данных (§17.1): 16 проблем, решения и владельцы | `notebooks/t3_data_quality.py`, `artifacts/analytics/data_quality_report.md`, `data_quality_findings.json`, `charts/dq_*.png` | — | 12:30 | DONE (открытые пункты переданы ML2/BE/ML1) |
| T4 | Клиентская аналитика (§17.2) | раздел в `business_insights.md` + charts | ML1 panel, segments | 13:15 | TODO |
| T5 | Анализ кампаний (§17.3): баланс групп, эффект treatment vs control по ставкам/категориям/сегментам, экономика | `notebooks/t5_campaign_analysis.py`, `artifacts/analytics/campaign_*`, `charts/campaign_*.png` | ML1 panel, segments | 13:45 | DONE |
| T6 | Дашборд v1: раздел «Решение Q4» на снимке BE (Обзор, Стратегия, Реакция на ставку, Сегменты, Проверки, What-if-заглушка) + раздел «История» на реальных данных (Сегменты 2024, Эффект кешбэка); фильтры; DEMO-плашка | `dashboard/` | BE снимок, ML1, T5 | 14:00 | DONE (решение — на mock до ML2) |
| T7 | Дашборд к защите: «Проверки» — модель ML2, T9, T12 по предложениям и периодам, T13 walk-forward, T8; What-if симулятор: своя стратегия из кандидатов, стресс-тест эффекта, точка безубыточности (51% прогноза), предупреждения о неподдержанных и конфликтных сценариях | `dashboard/` | BE, ML2, T8, T9, T12, T13 | 15:30 | DONE |
| T8 | Независимая проверка экономики (§17.4) снимка decision-028032ee7d143a3b: 7/7 ✅, 9 предложений, конфликтов с историей нет. Ранее: decision-76db516ce5196a6d — 4 из 9 убыточны по истории (такси, путешествия) → исключены ML2 | `notebooks/t8_economics_validation.py`, `artifacts/analytics/economics_validation.json`, `.md`, `economics_crosscheck.parquet` | BE, ML2 | 16:15 | DONE |
| T9 | Проверка модели ML2 (§17.6) на ml2-a07a47a71d4e2cfa: временное разбиение, 3 метода, метрики из backtest совпали, калибровка лучше Naive; Popularity −127 326 ₽; CatBoost vs Statistical — разница не доказана; 3 предложения сегмента 2 на пуле | `notebooks/t9_model_review.py`, `artifacts/analytics/model_review.json`, `.md`, `charts/model_review_residuals.png` | ML2 | 16:15 | DONE |
| T10 | Бизнес-выводы (§17.5): 9 выводов по шаблону §12.2, числа из артефактов; вывод 7 — по финальному снимку | `notebooks/t10_business_insights.py`, `artifacts/analytics/business_insights.md`, `charts/insight_*.png` | T3, T5, T8, T9, ML1 | 16:30 | DONE |
| T11 | Сценарий 2-минутного демо + скриншоты 7 страниц на decision-028032ee7d143a3b | `artifacts/analytics/demo_script.md`, `charts/dashboard_*.png` | T7 | 16:45 | DONE (прогон с таймером — PM) |
| T12 | Ворота по истории 2025, бутстрэп по клиентам: decision-028032ee7d143a3b проходит — весь 2025 +97 886 ₽ (95% ДИ 27 354…172 896), янв–июл +110 659 ₽, независимые авг–сен +51 856 ₽ (−68 970…173 840, P>0 78%); decision-76db516… не проходит | `notebooks/t12_strategy_gate.py`, `artifacts/analytics/strategy_gate.*`, `strategy_gate_periods.parquet`, `history_screen_exclusions.csv`, `charts/strategy_gate.png` | BE, ML2 | 16:30 | DONE |
| T13 | Walk-forward: решение по янв–июл, проверка на авг–сен. Устойчивые ворота (P>0 ≥ 90%) +24 095 ₽; ворота по точечной оценке −77 956 ₽ (путешествия, тяжёлый хвост); наивный uplift −101 284 ₽; популярные категории 1% −452 399 ₽ | `notebooks/t13_walk_forward.py`, `artifacts/analytics/walk_forward.md`, `.json`, `.parquet`, `charts/walk_forward.png` | T12 | 16:30 | DONE |
| T14 | Сайт-дашборд по макету Cashback Intelligence: 5 страниц, фильтры сегмент/категория, рабочий симулятор, выгрузка submission.csv; собирается из снимка одной командой, открывается без сервера | `dashboard/site/build_site.py`, `template.html`, `index.html`, `README.md` | T8, T9, T12, T13 | 17:00 | DONE |

## Детали

**T3.** Объём (1 535 клиентов, 2 959 621 операция, 13 658 назначений, 24 категории / 22 eligible); ошибки 47 092 (1,6%) по типам; кешбэк на 952 ошибочных операциях; возвраты; нули 2 366; дубли 2; крупные покупки (Путешествия); пропуски и написания в анкете; user_id 199 без истории; неактивные категории.

**T4.** Расходы по категориям, средний чек, частота, активность, сезонность 2024, распределение расходов, online/offline, банковские сегменты mass/affluent/premium.

**T5.** Распределение ставок и категорий назначений; баланс treatment/control по тратам 2024; поддержка категория × ставка; эффект: treatment vs control в том же месяце и категории (не к среднему 2024); фактический кешбэк; взаимодействие назначений.

**T8.** Пересчёт от `organic_spend` (validator) × rate × 3; ожидаемые выплаты ≠ номинальная стоимость; прибыль = m_c × uplift − выплаты; ROI из агрегатов; охват по уникальным клиентам; `check_submission.py`.

## Открытые вопросы

- `data_v1/` перенесён тимлидом в `artifacts/analytics/legacy_v1/`.
- `streamlit`, `plotly` добавлены BE в `requirements.txt` — закрыто.
- ML2: `docs/model_card.md` описывает ml2-700bdd59c4082a28 (Popularity −117 752 ₽), а финальный снимок построен на ml2-a07a47a71d4e2cfa (Popularity −127 326 ₽, покрытие 34,8%). Обновить карточку под финальный запуск.
- Файлы ML2 для дашборда (`model_metrics.json`, `backtest_results.parquet`, `treatment_support.parquet`) лежат в `artifacts/` локально, в git не попадают (§16).
