# TASKS — Analyst

Задачи аналитика по AGENTS.md §17–18 и CONTRACTS.md §12–13. Общий `TASKS.md` команды ведёт PM.

Обновлено: 2026-11-28 11:45. Профиль: `segment_quarter`, контракт 1.1.0.

| # | Задача | Артефакт | Зависит от | Срок | Статус |
|---|---|---|---|---|---|
| T1 | README data_v1: пометка «устарело», расхождения с контрактом, предупреждение ML1 | `data_v1/README_v1.md` | — | 11:20 | DONE |
| T2 | Независимый бюджет: 383 128,15 ₽, совпадает с ML1 (разница 0,003 ₽) | `notebooks/t2_budget_check.py`, `artifacts/analytics/economics_validation.json` | — | 11:35 | DONE |
| T3 | Качество данных (§17.1) | `artifacts/analytics/data_quality_report.md` + charts | ML1 `data_quality.json` | 12:30 | TODO |
| T4 | Клиентская аналитика (§17.2) | раздел в `business_insights.md` + charts | ML1 panel, segments | 13:15 | TODO |
| T5 | Анализ кампаний (§17.3) | `artifacts/analytics/campaign_analysis.md` + charts | ML1 panel | 13:45 | TODO |
| T6 | Дашборд v1 на mock/ML1-данных: вкладки Overview, Segments, Strategy; фильтры segment_id, category_id | `dashboard/app.py` | mock BE | 14:00 | TODO |
| T7 | Дашборд на реальных артефактах BE + Rate-response, Model Quality | `dashboard/` | BE, ML2 | 15:30 | TODO |
| T8 | Независимая проверка экономики (§17.4): стоимость, выплаты, доход, прибыль, ROI, охват, консистентность сегментов, официальный валидатор | `economics_validation.json` | BE | 16:15 | TODO |
| T9 | Поддержка ML2 (§17.6): временная валидация, residuals, калибровка | заметки + charts | ML2 | 16:15 | TODO |
| T10 | Бизнес-выводы 5–10 (§17.5) по шаблону §12.2 | `artifacts/analytics/business_insights.md` | T3–T5, T8 | 16:30 | TODO |
| T11 | Скриншоты дашборда, графики и демо-сценарий для PM | `artifacts/analytics/charts/` | T7 | 16:45 | TODO |

## Детали

**T3.** Объём (1 535 клиентов, 2 959 621 операция, 13 658 назначений, 24 категории / 22 eligible); ошибки 47 092 (1,6%) по типам; кешбэк на 952 ошибочных операциях; возвраты; нули 2 366; дубли 2; крупные покупки (Путешествия); пропуски и написания в анкете; user_id 199 без истории; неактивные категории.

**T4.** Расходы по категориям, средний чек, частота, активность, сезонность 2024, распределение расходов, online/offline, банковские сегменты mass/affluent/premium.

**T5.** Распределение ставок и категорий назначений; баланс treatment/control по тратам 2024; поддержка категория × ставка; эффект: treatment vs control в том же месяце и категории (не к среднему 2024); фактический кешбэк; взаимодействие назначений.

**T8.** Пересчёт от `organic_spend` (validator) × rate × 3; ожидаемые выплаты ≠ номинальная стоимость; прибыль = m_c × uplift − выплаты; ROI из агрегатов; охват по уникальным клиентам; `check_submission.py`.

## Открытые вопросы

- Удаление `data_v1/`, `hackathon_cashback/` из Git — решение PM (CONTRACTS §5.1, §16).
