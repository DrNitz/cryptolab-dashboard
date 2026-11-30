(function () {
  "use strict";

  var state = { data: null, pair: "all", variant: "all" };
  var statusEl = document.getElementById("status");
  var cardsEl = document.getElementById("cards");
  var updatedEl = document.getElementById("updated");
  var pairFilter = document.getElementById("pair-filter");
  var variantFilter = document.getElementById("variant-filter");
  var refreshBtn = document.getElementById("refresh");

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function setStatus(message, kind) {
    statusEl.className = "status" + (kind ? " " + kind : "");
    statusEl.textContent = message;
  }

  function showError(message) {
    statusEl.className = "status error";
    statusEl.textContent = "";
    statusEl.appendChild(document.createTextNode(message + " "));
    var retry = make("button", "", "Retry");
    retry.type = "button";
    retry.addEventListener("click", function () { loadData(true); });
    statusEl.appendChild(retry);
  }

  function fmt(value, digits) {
    if (value === null || value === undefined || isNaN(Number(value))) return "n/a";
    return Number(value).toLocaleString("en-US", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits
    });
  }

  function shortTime(value) {
    if (!value) return "n/a";
    var d = new Date(value);
    if (isNaN(d.getTime())) return String(value);
    return d.toISOString().slice(0, 16).replace("T", " ") + " UTC";
  }

  function fillSelect(select, values, labelKey) {
    var selected = select.value;
    while (select.options.length > 1) select.remove(1);
    values.forEach(function (item) {
      var opt = document.createElement("option");
      opt.value = item[0];
      opt.textContent = item[1] || item[0];
      select.appendChild(opt);
    });
    select.value = selected;
  }

  function metric(label, value) {
    var wrap = make("div", "metric");
    wrap.appendChild(make("span", "metric-label", label));
    wrap.appendChild(make("span", "metric-value", value));
    return wrap;
  }

  function renderCard(card) {
    var node = make("article", "card");
    var head = make("div", "card-head");
    var title = make("div");
    title.appendChild(make("span", "card-title", card.symbol));
    title.appendChild(make("span", "card-variant", "  " + card.strategy + " / " + card.tf));
    head.appendChild(title);
    var stateName = card.direction === "NO TRADE" || card.direction === "NO DATA"
      ? "neutral" : card.direction.toLowerCase();
    head.appendChild(make("span", "state " + stateName, card.direction));
    node.appendChild(head);

    var metrics = make("div", "metrics");
    metrics.appendChild(metric("Score", card.score === null ? "n/a" : card.score + "/100"));
    metrics.appendChild(metric("Price", fmt(card.price, 2)));
    metrics.appendChild(metric("RSI", fmt(card.rsi, 1)));
    metrics.appendChild(metric("Volume", fmt(card.vol_ratio, 2) + "x"));
    node.appendChild(metrics);

    if (card.notes && card.notes.length) {
      var list = make("ul", "notes");
      card.notes.forEach(function (note) { list.appendChild(make("li", "", note)); });
      node.appendChild(list);
    }

    if (card.direction !== "NO TRADE" && card.direction !== "NO DATA" && card.stop) {
      var setup = make("div", "setup");
      var dl = make("dl");
      [
        ["Entry", fmt(card.entry_low, 2) + " to " + fmt(card.entry_high, 2)],
        ["Stop", fmt(card.stop, 2)],
        ["Target 1", fmt(card.target1, 2)],
        ["Target 2", fmt(card.target2, 2)],
        ["R:R", fmt(card.rr, 2) + " : 1"]
      ].forEach(function (row) {
        dl.appendChild(make("dt", "", row[0]));
        dl.appendChild(make("dd", "", row[1]));
      });
      setup.appendChild(dl);
      node.appendChild(setup);
    }

    if (card.news && card.news.flagged && card.news.flagged.length) {
      var news = make("div", "news");
      news.appendChild(make("h3", "", "News driving the tone score"));
      card.news.flagged.forEach(function (item) {
        news.appendChild(make("p", "", shortTime(item.time) + "  " + item.source + ": " + item.title));
      });
      node.appendChild(news);
    }
    return node;
  }

  function fillTable(target, rows, cells) {
    while (target.firstChild) target.removeChild(target.firstChild);
    if (!rows.length) {
      var tr = make("tr");
      var td = make("td", "", "No records yet");
      td.colSpan = cells.length;
      tr.appendChild(td);
      target.appendChild(tr);
      return;
    }
    rows.forEach(function (row) {
      var tr = make("tr");
      cells.forEach(function (cell, index) {
        var td = make("td", index === 1 && cells.length > 3 ? "" : (cell.num ? "num" : ""),
          cell.get(row));
        if (cell.tag) td.className = cell.tag(row);
        tr.appendChild(td);
      });
      target.appendChild(tr);
    });
  }

  function renderTables() {
    var d = state.data;
    fillTable(document.getElementById("leaderboard"), d.leaderboard || [], [
      { get: function (r) { return r.strategy; } },
      { get: function (r) { return r.runs; }, num: true },
      { get: function (r) { return r.pass; }, num: true },
      { get: function (r) { return fmt(r.avg_expectancy, 3) + "%"; }, num: true },
      { get: function (r) { return r.avg_trades; }, num: true },
      { get: function (r) { return r.status; }, tag: function (r) {
        return r.status === "QUALIFIED" ? "pass" : r.status === "NO DATA" ? "wait" : "fail";
      } }
    ]);

    fillTable(document.getElementById("runs"), d.recent_runs || [], [
      { get: function (r) { return r.window || "n/a"; } },
      { get: function (r) { return r.strategy; } },
      { get: function (r) { return r.trades === undefined ? "n/a" : r.trades; }, num: true },
      { get: function (r) { return fmt(r.expectancy_pct, 3) + "%"; }, num: true },
      { get: function (r) { return fmt(r.profit_factor, 2); }, num: true },
      { get: function (r) { return r.verdict || r.phase; }, tag: function (r) {
        return r.verdict === "PASS" ? "pass" : r.verdict === "FAIL" ? "fail" : "wait";
      } }
    ]);

    var dataRows = [];
    (d.data_status || []).forEach(function (group) {
      (group.pairs || []).forEach(function (p) {
        dataRows.push({ tf: group.timeframe, pair: p.pair, bars: p.bars,
          from: p.from, to: p.to });
      });
    });
    fillTable(document.getElementById("data-status"), dataRows, [
      { get: function (r) { return r.tf; } },
      { get: function (r) { return r.pair; } },
      { get: function (r) { return r.bars; }, num: true },
      { get: function (r) { return shortTime(r.from); } },
      { get: function (r) { return shortTime(r.to); } }
    ]);
  }

  function renderPaper(paper) {
    var box = document.getElementById("paper-summary");
    var table = document.getElementById("paper-trades");
    box.textContent = "";
    table.textContent = "";
    if (!paper) {
      box.appendChild(metric("Paper feed", "not available"));
      return;
    }
    [
      ["Equity", fmt(paper.equity, 2)],
      ["Return", fmt(paper.total_return_pct, 2) + "%"],
      ["Closed", paper.closed_trades],
      ["Open", paper.open_positions]
    ].forEach(function (pair) { box.appendChild(metric(pair[0], pair[1])); });

    var trades = paper.recent_trades || [];
    if (!trades.length) {
      var tr = make("tr");
      var td = make("td", "", "No simulated trades yet");
      td.colSpan = 5;
      tr.appendChild(td);
      table.appendChild(tr);
    } else {
      trades.forEach(function (t) {
        var tr = make("tr");
        [
          shortTime(t.close_time),
          t.pair,
          t.strategy,
          t.exit_reason,
          fmt(t.profit_abs, 2)
        ].forEach(function (v, i) { tr.appendChild(make("td", i === 4 ? "num" : "", v)); });
        table.appendChild(tr);
      });
    }
  }

  function renderActivity(a) {
    var box = document.getElementById("activity-summary");
    var table = document.getElementById("activity-events");
    var note = document.getElementById("activity-explanation");
    box.textContent = "";
    table.textContent = "";
    if (!a) {
      note.textContent = "Automation activity feed is not available yet.";
      box.appendChild(metric("Activity feed", "not available"));
      return;
    }
    note.textContent = a.explanation || "Hourly simulation notes.";
    box.appendChild(metric("Last run", shortTime(a.updated_at)));
    box.appendChild(metric("Bars processed", a.bars_processed_this_run));

    var events = a.recent_events || [];
    if (!events.length) {
      var tr = make("tr");
      var td = make("td", "", "No analysed bars recorded yet");
      td.colSpan = 7;
      tr.appendChild(td);
      table.appendChild(tr);
      return;
    }
    events.forEach(function (e) {
      var tr = make("tr");
      tr.appendChild(make("td", "", shortTime(e.time)));
      tr.appendChild(make("td", "", e.pair));
      tr.appendChild(make("td", "", e.strategy + " " + e.tf));
      tr.appendChild(make("td", "", e.direction));
      tr.appendChild(make("td", "num", e.score === null ? "n/a" : e.score + "/100"));
      tr.appendChild(make("td", "", e.action));
      tr.appendChild(make("td", "", (e.evidence || []).join(" ")));
      table.appendChild(tr);
    });
  }

  function render() {
    if (!state.data) return;
    var cards = (state.data.cards || []).filter(function (c) {
      return (state.pair === "all" || c.symbol === state.pair) &&
        (state.variant === "all" || c.strategy === state.variant);
    });
    cardsEl.textContent = "";
    if (!cards.length) {
      setStatus("No signals match these filters. Change the pair or variant.", "empty");
    } else {
      setStatus("Showing " + cards.length + " signal cards. " +
        (state.data.mode || "Simulation only."));
    }
    cards.forEach(function (c) { cardsEl.appendChild(renderCard(c)); });
    renderTables();
    updatedEl.textContent = "Feed: " + shortTime(state.data.generated_at);
  }

  function loadData(force) {
    setStatus("Loading signal feed.");
    var url = "data/data.json" + (force ? "?t=" + Date.now() : "");
    fetch(url, { cache: "no-store" })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(function (data) {
        state.data = data;
        fillSelect(pairFilter, (data.pairs || []).map(function (p) { return [p, p]; }), true);
        fillSelect(variantFilter, (data.variants || []).map(function (v) {
          return [v.strategy, v.strategy + " (" + v.timeframe + ")"];
        }), true);
        pairFilter.value = state.pair;
        variantFilter.value = state.variant;
        render();
        fetch("data/paper.json", { cache: "no-store" })
          .then(function (res) { return res.ok ? res.json() : null; })
          .then(function (paper) { renderPaper(paper); })
          .catch(function () { renderPaper(null); });
        fetch("data/cloud_activity.json", { cache: "no-store" })
          .then(function (res) { return res.ok ? res.json() : null; })
          .then(function (activity) { renderActivity(activity); })
          .catch(function () { renderActivity(null); });
      })
      .catch(function (err) {
        showError("Could not load the signal feed: " + err.message + ".");
      });
  }

  pairFilter.addEventListener("change", function () {
    state.pair = pairFilter.value;
    render();
  });

  variantFilter.addEventListener("change", function () {
    state.variant = variantFilter.value;
    render();
  });

  refreshBtn.addEventListener("click", function () { loadData(true); });

  loadData(false);
  window.setInterval(function () { if (!document.hidden) loadData(true); }, 300000);
}());
