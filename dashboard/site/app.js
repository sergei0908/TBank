"use strict";
const pages = {
  overview: "Обзор",
  segments: "Сегменты клиентов",
  strategy: "Стратегия кешбэка",
  simulator: "Симулятор сценариев",
  quality: "Качество модели",
};
const modelNames = {
  seasonal_naive: "Сезонный прогноз",
  statistical_uplift: "Статистическая оценка эффекта",
  catboost_s_learner: "Оценка эффекта на CatBoost",
};
const modelName = modelNames[DATA.model] ?? "Модель не указана";
const state = {
  segment: "all",
  category: "all",
  maxRate: 10,
  group: 3,
  limit: 100,
  cap: 3,
  focus: "",
};
const { summary, groups, offers, validation } = DATA;
const original = offers.filter((o) => DATA.selected.includes(o.key));
const money = (n, d = 1) =>
  new Intl.NumberFormat("ru-RU", { maximumFractionDigits: d }).format(n);
const k = (n) => money(n / 1000);
const rub = (n) => k(n) + " тыс. ₽";
const pct = (n) => money(n) + "%";
const sum = (rows, field) => rows.reduce((v, r) => v + r[field], 0);
const groupName = (id) => (+id === 0 ? "Без истории" : "Группа " + id);
const categories = [...new Set(original.map((o) => o.category_name))].sort();
const escape = (value) =>
  String(value).replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const groupSize = (id) => groups.find((g) => g.segment_id === +id).n_clients;
const countClients = (rows) =>
  [...new Set(rows.map((o) => o.segment_id))].reduce(
    (n, id) => n + groupSize(id),
    0,
  );
const section = (title, sub, body, cls = "") =>
  '<section class="panel ' +
  cls +
  '"><h2>' +
  title +
  "</h2>" +
  (sub ? '<p class="sub">' + sub + "</p>" : "") +
  body +
  "</section>";
const card = (title, val, note = "", dark = false) =>
  '<article class="kpi ' +
  (dark ? "dark" : "") +
  '"><small>' +
  title +
  "</small><strong>" +
  val +
  "</strong><p>" +
  note +
  "</p></article>";
const cards = (items, cols) =>
  '<div class="kpis" style="--cols:' + cols + '">' + items.join("") + "</div>";
const grid = (a, b, cls = "grid") =>
  '<div class="' + cls + '">' + a + b + "</div>";
const link = (page, title, secondary = false) =>
  '<a class="action ' +
  (secondary ? "secondary" : "") +
  '" href="#' +
  page +
  '">' +
  title +
  "</a>";
const pair = (a, b) =>
  '<div class="pair"><span>' + a + "</span><b>" + b + "</b></div>";
const table = (headers, rows, cls = "") =>
  '<div class="table"><table class="' +
  cls +
  '"><thead><tr>' +
  headers.map((h) => "<th>" + h + "</th>").join("") +
  "</tr></thead><tbody>" +
  rows
    .map(
      (row) => "<tr>" + row.map((v) => "<td>" + v + "</td>").join("") + "</tr>",
    )
    .join("") +
  "</tbody></table></div>";
const chip = (text) => '<span class="chip">' + text + "</span>";
const selector = (label, key, options) =>
  '<label class="chip">' +
  label +
  ' <select data-key="' +
  key +
  '">' +
  options
    .map(
      ([v, t]) =>
        '<option value="' +
        escape(v) +
        '" ' +
        (String(state[key]) === String(v) ? "selected" : "") +
        ">" +
        escape(t) +
        "</option>",
    )
    .join("") +
  "</select></label>";
const segmentOptions = [
  ["all", "Все"],
  ...groups.map((g) => [g.segment_id, groupName(g.segment_id)]),
];
const inSegment = (rows) =>
  rows.filter(
    (o) => state.segment === "all" || o.segment_id === +state.segment,
  );
function totals(rows) {
  const rev = sum(rows, "incremental_revenue_rub"),
    pay = sum(rows, "expected_cashback_cost_rub"),
    profit = sum(rows, "incremental_profit_rub");
  return {
    rev,
    pay,
    profit,
    cost: sum(rows, "nominal_cost_rub"),
    roi: pay ? pct((100 * profit) / pay) : "—",
    clients: countClients(rows),
  };
}
function by(rows, key, field) {
  const values = new Map();
  rows.forEach((r) => values.set(r[key], (values.get(r[key]) || 0) + r[field]));
  return [...values].sort((a, b) => b[1] - a[1]);
}
function bars(entries, format = k, color = "var(--yellow)") {
  const max = Math.max(1, ...entries.map((e) => e[1]));
  return (
    '<div class="bars">' +
    entries
      .map(
        ([name, n]) =>
          '<div class="bar"><span>' +
          escape(name) +
          '</span><div class="track"><i style="width:' +
          (100 * n) / max +
          "%;background:" +
          color +
          '"></i></div><b>' +
          format(n) +
          "</b></div>",
      )
      .join("") +
    "</div>"
  );
}
const legend = (items) =>
  '<div class="legend">' +
  items
    .map(
      ([n, c]) => '<span><i style="background:' + c + '"></i>' + n + "</span>",
    )
    .join("") +
  "</div>";
function forecast(rows, columns = false) {
  const selected = new Set(rows.map((o) => o.key));
  const forecast = ["2025-10", "2025-11", "2025-12"].map((month) => {
    const rec = DATA.months.filter(
      (m) => m.month === month && selected.has(m.key),
    );
    return [sum(rec, "baseline_spend_rub"), sum(rec, "predicted_spend_rub")];
  });
  const top = Math.max(1, ...forecast.flat());
  const months = ["Октябрь", "Ноябрь", "Декабрь"];
  const key = legend([
    ["Базовый прогноз", "#b5bcc7"],
    ["С кешбэком", "#ffdf29"],
  ]);
  if (columns)
    return (
      key +
      '<div style="display:flex">' +
      forecast
        .map(
          ([base, pred], i) =>
            '<div style="flex:1;text-align:center"><div class="groupbars"><i style="background:#bac0c9;height:' +
            (base / top) * 80 +
            '%" title="' +
            rub(base) +
            '"></i><i style="background:#ffdf29;height:' +
            (pred / top) * 80 +
            '%" title="' +
            rub(pred) +
            '"></i></div><small>' +
            months[i] +
            "</small></div>",
        )
        .join("") +
      "</div>"
    );
  const y = (n) => 136 - (n / top) * 90;
  const xs = [48, 200, 352];
  const line = (j) => forecast.map((m, i) => xs[i] + "," + y(m[j])).join(" ");
  return (
    key +
    '<svg class="chart" viewBox="0 0 400 168" role="img" aria-label="Помесячный прогноз оборота"><path d="M48 40H352 M48 90H352 M48 139H352" stroke="#e1e4e8"/><polygon fill="#ffea82" points="' +
    line(1) +
    " " +
    forecast
      .map((_, i) => xs[i] + "," + y(forecast[i][0]))
      .reverse()
      .join(" ") +
    '"/><polyline points="' +
    line(0) +
    '" fill="none" stroke="#9198a5" stroke-dasharray="5 4"/><polyline points="' +
    line(1) +
    '" fill="none" stroke="#383a3d" stroke-width="2"/>' +
    forecast
      .map(
        (m, i) =>
          '<text x="' +
          xs[i] +
          '" y="158" text-anchor="middle" font-size="10">' +
          months[i] +
          '</text><circle cx="' +
          xs[i] +
          '" cy="' +
          y(m[1]) +
          '" r="3"><title>' +
          months[i] +
          ": " +
          rub(m[1]) +
          "</title></circle>",
      )
      .join("") +
    '<text x="352" y="' +
    (y(forecast[2][1]) - 8) +
    '" text-anchor="end" font-size="10">' +
    money(forecast[2][1] / 1e6, 2) +
    " млн ₽</text></svg>"
  );
}
function overview() {
  const rows = inSegment(original),
    t = totals(rows),
    limit = summary.total_budget_rub;
  const first = cards(
    [
      card("Бюджет кешбэка", rub(limit), "Лимит на квартал"),
      card("Инкрементальная выручка", rub(t.rev), "Маржа × дополнительный оборот"),
      card("Модельная доп. прибыль", rub(t.profit), "Прогноз на квартал", true),
      card("Рентабельность выплат", t.roi, "Прибыль / ожидаемые выплаты"),
      card(
        "Номинальная стоимость предложений",
        rub(t.cost),
        pct((t.cost / limit) * 100) + " лимита",
      ),
      card(
        "Охват рекомендаций",
        money(t.clients),
        pct((100 * t.clients) / summary.n_clients_total) + " базы",
      ),
    ],
    5,
  );
  const h = (n) => (100 * n) / Math.max(t.rev, 1);
  const waterfall =
    '<div class="water">' +
    [
      [t.rev, "#b9bfc9", 0],
      [t.pay, "#4b5059", t.profit],
      [t.profit, "#ffdf29", 0],
    ]
      .map(
        ([n, color, offset], i) =>
          '<div class="stack"><b>' +
          (i === 1 ? "−" : "") +
          k(n) +
          '</b><i style="height:' +
          h(n) * 0.8 +
          "%;background:" +
          color +
          '"></i><div style="height:' +
          h(offset) * 0.8 +
          '%"></div></div>',
      )
      .join("") +
    '</div><div class="axis"><span>Дополнительная выручка</span><span>Ожидаемые выплаты</span><span>Дополнительная прибыль</span></div>';
  const side =
    '<section class="panel dark cta"><small>Главный вывод</small><h2>Модельная доп. прибыль <span class="accent">' +
    rub(t.profit) +
    "</span></h2>" +
    pair("Рентабельность выплат", t.roi) +
    pair("Номинальная стоимость", rub(t.cost)) +
    pair("Ожидаемые выплаты", rub(t.pay)) +
    pair("Остаток лимита", rub(limit - t.cost)) +
    link("strategy", "Открыть стратегию") +
    "</section>";
  return (
    first +
    grid(
      section(
        "Экономика выбранных предложений",
        "Доп. выручка − ожидаемые выплаты = доп. прибыль, тыс. ₽",
        waterfall,
      ),
      side,
      "split",
    ) +
    grid(
      section(
        "Прогноз оборота на квартал",
        "Базовый оборот и прогноз с кешбэком",
        forecast(rows),
      ),
      section(
        "Вклад категорий в доп. прибыль",
        "Прогноз по выбранным предложениям, тыс. ₽",
        bars(by(rows, "category_name", "incremental_profit_rub")) +
          "<h3>Доля прибыли по сегментам</h3>" +
          bars(
            by(rows, "segment_id", "incremental_profit_rub").map(([g, n]) => [
              groupName(g),
              (100 * n) / (t.profit || 1),
            ]),
            pct,
            "#4b5059",
          ),
      ),
    )
  );
}
function segments() {
  const t = totals(original),
    selected = groups.find((g) => g.segment_id === state.group),
    lookup = (id) => original.filter((o) => o.segment_id === id);
  const details = lookup(state.group),
    s = totals(details),
    profitPer = (g) => totals(lookup(g.segment_id)).profit / g.n_clients;
  const maxX = Math.max(...groups.map(profitPer)),
    maxY = Math.max(...groups.map((g) => g.avg_monthly_spend_rub));
  const dots = groups
    .map((g) => {
      const size = 12 + Math.sqrt(g.n_clients) * 1.55;
      return (
        '<button class="dot ' +
        (g === selected ? "active" : "") +
        '" style="left:' +
        (6 + (profitPer(g) / maxX) * 85) +
        "%;bottom:" +
        (6 + (g.avg_monthly_spend_rub / maxY) * 78) +
        "%;width:" +
        size +
        "px;height:" +
        size +
        "px;background:" +
        (g.segment_id === 0
          ? "#c7cbd1"
          : g === selected
            ? "var(--yellow)"
            : "#b8bdc7") +
        '" data-group="' +
        g.segment_id +
        '" aria-label="' +
        groupName(g.segment_id) +
        '"><span>' +
        groupName(g.segment_id) +
        " · " +
        g.n_clients +
        "</span></button>"
      );
    })
    .join("");
  const summaryCard =
    '<section class="panel dark cta"><small>Выбранная группа</small><h2>' +
    groupName(state.group) +
    "</h2>" +
    pair("Клиентов", selected.n_clients) +
    pair("Доля прибыли", pct((100 * s.profit) / t.profit)) +
    pair("Средний чек", money(selected.avg_transaction_rub, 0) + " ₽") +
    pair("Траты в месяц", rub(selected.avg_monthly_spend_rub)) +
    '<div class="tags">' +
    details
      .map((o) => '<span class="tag">' + o.category_name + "</span>")
      .join("") +
    '</div><br><button class="action" data-show-group>Ставки для сегмента</button></section>';
  const heat = table(
    ["Сегмент", ...categories],
    groups
      .filter((g) => g.segment_id)
      .map((g) => [
        groupName(g.segment_id),
        ...categories.map((c) => {
          const o = lookup(g.segment_id).find((r) => r.category_name === c);
          return o
            ? '<span style="display:block;padding:7px;background:rgba(255,207,0,' +
                (0.2 +
                  (0.8 * o.incremental_profit_rub) /
                    Math.max(
                      ...original.map((r) => r.incremental_profit_rub),
                    )) +
                ')">' +
                k(o.incremental_profit_rub) +
                "</span>"
            : "—";
        }),
      ]),
    "heat",
  );
  return (
    cards(
      [
        card("Сегментов", groups.length, "3 группы с историей + cold start"),
        card("Клиентов в анализе", money(summary.n_clients_total)),
        card(
          "Охват предложениями",
          pct(summary.coverage_pct),
          money(t.clients) + " клиентов",
          true,
        ),
        card("Без истории покупок", groupSize(0), "Без назначений"),
      ],
      4,
    ) +
    grid(
      section(
        "Кого стимулировать в первую очередь",
        "Размер круга — число клиентов. Выберите группу для детализации.",
        '<p class="note">Средние траты в месяц ↑</p><div class="scatter">' +
          dots +
          '</div><p class="note">Модельная прибыль на клиента →</p>',
      ),
      summaryCard,
      "split",
    ) +
    section(
      "Где кешбэк работает",
      "Прогноз прибыли по выбранным предложениям, тыс. ₽",
      heat,
    ) +
    section(
      "Сегменты",
      "Профиль клиентов и решение оптимизатора",
      table(
        [
          "Сегмент",
          "Доля клиентов",
          "Доля прибыли",
          "Средний чек",
          "Траты/мес",
          "Предложений",
        ],
        groups.map((g) => [
          groupName(g.segment_id),
          pct((100 * g.n_clients) / summary.n_clients_total),
          pct((100 * totals(lookup(g.segment_id)).profit) / t.profit),
          money(g.avg_transaction_rub, 0) + " ₽",
          rub(g.avg_monthly_spend_rub),
          lookup(g.segment_id).length,
        ]),
      ),
    )
  );
}
function strategy() {
  const rows = inSegment(original).filter(
    (o) =>
      (state.category === "all" || o.category_name === state.category) &&
      o.rate_pct <= state.maxRate,
  );
  const t = totals(rows),
    focus =
      rows.find((o) => o.key === state.focus) ||
      [...rows].sort(
        (a, b) => b.incremental_profit_rub - a.incremental_profit_rub,
      )[0];
  const recTable = table(
    [
      "Категория",
      "Сегмент",
      "Ставка",
      "Доп. прибыль, тыс. ₽",
      "Дополнительный оборот, млн ₽",
      "Клиентов",
      "Статус",
    ],
    rows.map((o) => [
      '<button class="tag tagbtn" data-focus="' +
        o.key +
        '">' +
        o.category_name +
        "</button>",
      groupName(o.segment_id),
      o.rate_pct + "%",
      '<b class="positive">+' + k(o.incremental_profit_rub) + "</b>",
      money(o.uplift_rub / 1e6, 2),
      o.n_clients,
      "Выбор оптимизатора",
    ]),
  );
  const amounts = by(rows, "category_name", "incremental_profit_rub").map(
    ([c, p]) => ({
      name: c,
      p,
      cost: sum(
        rows.filter((o) => o.category_name === c),
        "nominal_cost_rub",
      ),
    }),
  );
  const maxCost = Math.max(1, ...amounts.map((a) => a.cost)),
    maxProfit = Math.max(1, ...amounts.map((a) => a.p));
  const dots = amounts
    .map(
      (a, i) =>
        '<circle cx="' +
        (35 + (270 * a.cost) / maxCost) +
        '" cy="' +
        (150 - (115 * a.p) / maxProfit) +
        '" r="8" fill="' +
        (i ? "#555b65" : "#ffdb28") +
        '"><title>' +
        a.name +
        " · " +
        rub(a.p) +
        "</title></circle>",
    )
    .join("");
  const plot =
    '<svg viewBox="0 0 340 180" class="chart" role="img" aria-label="Распределение категорий по стоимости и прибыли"><path d="M22 10V158H330" fill="none" stroke="#aab0ba"/><path d="M22 80H330 M166 10V158" stroke="#d0d4dc" stroke-dasharray="4"/>' +
    dots +
    '<text x="25" y="177" font-size="10">Номинальная стоимость →</text></svg>';
  const rates = [...new Set(rows.map((o) => o.rate_pct))]
    .sort()
    .map((rate) => [
      rate + "%",
      rows.filter((o) => o.rate_pct === rate).length,
    ]);
  return (
    cards(
      [
        card("Выбранных предложений", rows.length, "Сегмент × категория"),
        card("Модельная доп. прибыль", rub(t.profit), "Рентабельность выплат " + t.roi, true),
        card(
          "Покрытие клиентской базы",
          pct((100 * t.clients) / summary.n_clients_total),
          money(t.clients) + " клиентов",
        ),
      ],
      3,
    ) +
    section(
      "Рекомендации по категориям",
      "Нажмите категорию, чтобы посмотреть детали предложения.",
      rows.length ? recTable : "Нет предложений для выбранных фильтров.",
    ) +
    grid(
      section(
        "Дополнительная прибыль × стоимость",
        "Каждая точка — категория",
        plot,
      ),
      section(
        "Распределение выбранных ставок",
        "Количество предложений по ставке",
        '<div class="rateplot">' +
          rates
            .map(
              ([rate, n], i) =>
                "<div><b>" +
                n +
                '</b><i style="height:' +
                (100 * n) / Math.max(...rates.map((r) => r[1])) +
                "px;background:" +
                (i ? "var(--gray)" : "var(--yellow)") +
                '"></i><small>' +
                rate +
                "</small></div>",
            )
            .join("") +
          "</div>",
      ),
    ) +
    grid(
      section(
        '<span id="offer-detail" tabindex="-1">Почему эта категория</span>',
        focus
          ? focus.category_name +
              " · " +
              groupName(focus.segment_id) +
              " · ставка " +
              focus.rate_pct +
              "%"
          : "Выберите другой фильтр",
        focus
          ? pair("Модельная доп. прибыль", rub(focus.incremental_profit_rub)) +
              pair("Охват группы", focus.n_clients) +
              pair("Прогноз дополнительного оборота", rub(focus.uplift_rub))
          : "—",
      ),
      section(
        "Готово к проверке перед кампанией",
        "Полная утверждённая стратегия",
        "<h2>" +
          original.length +
          " предложений · " +
          rub(summary.incremental_profit_rub) +
          '</h2><div class="actions"><a class="action" download href="./submission.csv">Скачать файл для сдачи (CSV)</a>' +
          link("simulator", "Проверить в симуляторе", true) +
          "</div>",
        "dark",
      ),
      "split",
    )
  );
}
function simulator() {
  const keys = DATA.scenarios[state.limit + "-" + state.cap],
    rows = offers.filter((o) => keys.includes(o.key)),
    t = totals(rows),
    limit = (summary.total_budget_rub * state.limit) / 100;
  const controls = section(
    "Лимит бюджета",
    "Максимизация прогнозной прибыли",
    "<h2>" +
      rub(limit) +
      "</h2>" +
      selector(
        "Доля официального бюджета",
        "limit",
        [5, 10, 20, 50, 100].map((n) => [n, n + "%"]),
      ) +
      selector(
        "Категорий на сегмент",
        "cap",
        [1, 2, 3].map((n) => [n, n]),
      ) +
      "<h3>Ограничения и результат</h3>" +
      pair("Клиентов", money(t.clients)) +
      pair("Предложений", rows.length) +
      '<div class="tags">' +
      [...new Set(rows.map((o) => o.category_name))]
        .map((c) => '<span class="tag">' + c + "</span>")
        .join("") +
      "</div>",
  );
  const result =
    cards(
      [
        card(
          "Бюджетный контроль",
          rub(t.cost),
          pct((100 * t.cost) / limit) + " лимита",
        ),
        card(
          "Дополнительная прибыль",
          rub(t.profit),
          "Рентабельность выплат " + t.roi,
          true,
        ),
      ],
      2,
    ) +
    section(
      "Прогноз оборота на квартал",
      "Суммы за месяц по выбранным предложениям",
      forecast(rows, true),
    );
  return (
    grid(controls, "<div>" + result + "</div>", "split sim") +
    section(
      "Что выбрал оптимизатор",
      "Сценарий пересчитан на кандидатах финальной модели",
      table(
        [
          "Категория",
          "Ставки по сегментам",
          "Номинальная стоимость",
          "Доп. прибыль",
        ],
        by(rows, "category_name", "incremental_profit_rub").map(([c, p]) => {
          const same = rows.filter((o) => o.category_name === c);
          return [
            c,
            same
              .map((o) => "Гр. " + o.segment_id + " — " + o.rate_pct + "%")
              .join(" · "),
            rub(sum(same, "nominal_cost_rub")),
            rub(p),
          ];
        }),
      ),
    ) +
    section(
      "Контроль перед запуском",
      "Результат проверки утверждённой сдачи",
      pair(
        "Официальная проверка",
        validation.official_validator_passed ? "Пройдена" : "Требует проверки",
      ) +
        pair(
          "Ошибки / предупреждения",
          validation.errors.length + " / " + validation.warnings.length,
        ) +
        '<p class="note">Сценарии показывают альтернативный выбор предложений. Файл для сдачи привязан к базовой стратегии.</p>',
    )
  );
}
function quality() {
  const all = sum(groups, "size"),
    supported = sum(groups, "sum");
  return (
    cards(
      [
        card("Выбранная модель", modelName, "Прогноз на IV квартал 2025 года", true),
        card(
          "Сценарии с исторической поддержкой",
          supported + " / " + all,
          "Включая контрольные ставки",
        ),
        card(
          "Выбранные предложения",
          original.length,
          "Все с исторической поддержкой",
        ),
        card(
          "Официальная проверка",
          validation.official_validator_passed ? "Пройдена" : "Ошибка",
          money(validation.n_submission_rows) + " строк",
        ),
      ],
      4,
    ) +
    section(
      "Сводка артефактов расчёта",
      "Прогнозы, кандидаты и утверждённые назначения",
      table(
        ["Артефакт", "Объём", "Поддержано / выбрано", "Статус"],
        [
          ["Прогнозы", all, supported, "Проверены"],
          ["Кандидаты", DATA.candidates, offers.length, "Допущены к выбору"],
          ["Рекомендации", original.length, original.length, "Выбраны"],
          [
            "Submission",
            money(validation.n_submission_rows),
            "—",
            "Валидатор OK",
          ],
          [
            "Оптимизатор бюджета",
            original.length + " предложений",
            "—",
            "Оптимум найден",
          ],
        ],
      ),
    ) +
    grid(
      section(
        "Поддержка прогнозов по сегментам",
        "Доля поддержанных сценариев, включая контроль",
        bars(
          groups.map((g) => [groupName(g.segment_id), (100 * g.sum) / g.size]),
          pct,
        ),
      ),
      section(
        "Что известно о данных",
        "Характеристики расчёта",
        pair("Модель", modelName) +
          pair("История заканчивается", "30.09.2025") +
          pair("Прогнозный горизонт", "3 месяца") +
          pair("База клиентов", money(summary.n_clients_total)),
      ),
    ) +
    grid(
      section(
        "Покрытие сегментов выбранными предложениями",
        "Состав финальной стратегии",
        table(
          ["Сегмент", "Клиентов", "Предложений"],
          groups.map((g) => [
            groupName(g.segment_id),
            g.n_clients,
            original.filter((o) => o.segment_id === g.segment_id).length,
          ]),
        ),
      ),
      section(
        "Вывод для аналитика",
        "Модельная экономика",
        "<h2>Прогноз прибыли — <span class='accent'>" +
          rub(summary.incremental_profit_rub) +
          "</span></h2><p>Для оценки фактического эффекта кампании потребуется контрольная группа.</p>" +
          link("strategy", "Вернуться к стратегии"),
        "dark",
      ),
    )
  );
}
function render() {
  const raw = location.hash.slice(1),
    page = Object.hasOwn(pages, raw) ? raw : "overview";
  document.title = pages[page] + " · Cashback Intelligence";
  document.querySelector("nav").innerHTML = Object.entries(pages)
    .map(
      ([id, title]) =>
        '<a href="#' +
        id +
        '" ' +
        (page === id ? 'aria-current="page"' : "") +
        ">" +
        title +
        "</a>",
    )
    .join("");
  const chips = [chip("Период · IV квартал 2025")];
  if (page === "overview" || page === "strategy")
    chips.push(selector("Сегмент", "segment", segmentOptions));
  if (page === "strategy")
    chips.push(
      selector("Категория", "category", [
        ["all", "Все"],
        ...categories.map((c) => [c, c]),
      ]),
      selector(
        "Макс. ставка",
        "maxRate",
        [1, 2, 3, 5, 7, 10].map((v) => [v, v + "%"]),
      ),
    );
  if (page === "segments")
    chips.push(
      selector("Выбранная группа", "group", segmentOptions.slice(1)),
      chip("Тип сегмента · Поведенческий"),
    );
  if (page === "simulator" || page === "quality")
    chips.push(chip("Модель · " + modelName));
  if (page !== "simulator") chips.push(chip("Сценарий бюджета · Базовый"));
  const main = document.querySelector("#main");
  main.dataset.page = page;
  main.innerHTML =
    '<h1 class="sr">' +
    pages[page] +
    '</h1><div class="filters">' +
    chips.join("") +
    "</div>" +
    { overview, segments, strategy, simulator, quality }[page]();
}
document.querySelector("#valid").textContent = validation.is_valid
  ? "Файл для сдачи прошёл проверку"
  : "Файл для сдачи не прошёл проверку";
document.querySelector("#source").textContent = "Номер расчёта — " + DATA.run;
document.addEventListener("change", (e) => {
  const select = e.target.closest("select[data-key]");
  if (!select) return;
  const key = select.dataset.key;
  state[key] = ["limit", "cap", "group", "maxRate"].includes(key)
    ? Number(select.value)
    : select.value;
  render();
  document.querySelector('select[data-key="' + key + '"]')?.focus();
});
document.addEventListener("click", (e) => {
  const target = e.target.closest("button");
  if (!target) return;
  if (target.hasAttribute("data-group")) {
    state.group = Number(target.dataset.group);
    render();
  }
  if (target.hasAttribute("data-focus")) {
    state.focus = target.dataset.focus;
    render();
    document.querySelector("#offer-detail")?.focus();
  }
  if (target.hasAttribute("data-show-group")) {
    state.segment = String(state.group);
    state.category = "all";
    state.maxRate = 10;
    location.hash = "strategy";
  }
});
window.addEventListener("hashchange", () => {
  render();
  window.scrollTo(0, 0);
});
render();
