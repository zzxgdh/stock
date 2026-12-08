// 起飞策略复盘 - 前端逻辑
const state = {
  strategy: null, strats: [], months: [], days: [],
  flat: [], idx: -1, chart: null,
};

const $ = (id) => document.getElementById(id);
const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v)) ? "-" : Number(v).toFixed(d);
const nn = (v, d) => (v === undefined || v === null ? d : v);   // 兼容老浏览器 (不用 ??)


async function getJSON(url) {
  const r = await fetch(url);
  const txt = await r.text();
  if (!r.ok) throw new Error(`HTTP ${r.status} · ${txt.slice(0, 120)}`);
  try {
    return JSON.parse(txt);
  } catch (e) {
    throw new Error("返回数据非法: " + txt.slice(0, 100));
  }
}

// 数据层: 在线走 HTTP 接口; 离线演示包由 api_offline.js 覆盖 window.__API__
const DEFAULT_API = {
  strategies: () => getJSON("/api/strategies"),
  detail: (k) => getJSON(`/api/strategy_detail?strategy=${k}`),
  months: (k) => getJSON(`/api/months?strategy=${k}`),
  latest: () => getJSON("/api/latest"),
  days: (k, opt) => {

    const q = opt.months ? `months=${opt.months.join(",")}` : `month=${opt.month || ""}`;
    const lim = opt.limit ? `&limit=${opt.limit}` : "";
    return getJSON(`/api/days?strategy=${k}&${q}${lim}`);
  },
  kline: (code, date, k, opt) => {
    const o = opt || {};
    let q = `/api/kline?code=${code}&date=${date || ""}&strategy=${k}`;
    if (o.before) q += `&before=${o.before}`;
    if (o.after) q += `&after=${o.after}`;
    if (o.all) q += "&all=1";
    if (o.limit) q += `&limit=${o.limit}`;
    if (o.days) q += `&days=${o.days}`;
    return getJSON(q);
  },
};
const API = window.__API__ || DEFAULT_API;



// ---------------- 策略 ----------------
async function loadStrategies() {
  state.strats = await API.strategies();

  const box = $("strategyTabs");
  box.innerHTML = "";
  // 第 4 个按钮: 今日推荐
  const today = document.createElement("div");
  today.className = "tab today";
  today.dataset.key = "__today__";
  today.textContent = "🔥 今日推荐";
  today.onclick = () => selectToday();
  box.appendChild(today);
  state.strats.forEach((s) => {
    const el = document.createElement("div");
    el.className = "tab";
    el.textContent = s.label;
    el.dataset.key = s.key;
    el.onclick = () => selectStrategy(s.key);
    box.appendChild(el);
  });
}


async function selectStrategy(key) {
  state.strategy = key;
  state.lastStrategy = key;
  state.tier = null;

  document.querySelectorAll(".tab").forEach((t) =>
    t.classList.toggle("active", t.dataset.key === key));
  const s = state.strats.find((x) => x.key === key);
  $("strategyDesc").textContent = s ? s.desc : "";
  renderStatBar(s);
  buildTierBar(key);
  loadStrategyPanel(key);

  state.months = await API.months(key);

  renderMonths();
  if (state.months.length) selectMonth(state.months[0].ym);
  else $("gridArea").innerHTML = '<div class="empty">该策略暂无信号</div>';
}

// ---------------- 策略详情面板 ----------------
async function loadStrategyPanel(key) {
  const box = $("strategyPanel");
  box.innerHTML = '<div class="sp-head"><span class="t">策略详情</span>'
                + '<span class="tagline">加载中…</span></div>';
  let m;
  try {
    m = await API.detail(key);

  } catch (e) {
    box.innerHTML = `<div class="sp-head"><span class="t">策略详情</span>
      <span class="tagline" style="color:#ff8f8f">加载失败: ${e.message}</span></div>`;
    return;
  }
  const st = m.stats || {};
  const types = m.type_count || {};
  const conds = (m.conditions || []).map(([k, v, d]) =>
    `<div class="k">${k}</div><div class="v">${v}</div>` +
    (d ? `<div class="d">${d}</div>` : "")).join("");
  const subs = Object.entries(m.subtypes || {}).map(([nm, ds]) =>
    `<div class="row"><span class="nm">${nm}</span><span class="ds">${ds}</span>
       <span class="ct">${types[nm] !== undefined ? types[nm] + " 次" : "-"}</span></div>`).join("");
  const kvs = [
    ["信号总数", nn(st.signals, "-"), ""], ["交易日", nn(st.days, "-"), ""],
    ["未来15日≥3板", nn(st.ge3, "-") + "%", "hi"], ["≥2板", nn(st.ge2, "-") + "%", ""],
    ["≥5板", nn(st.ge5, "-") + "%", ""],
    ["平均最大涨幅", nn(st.avg_ret, "-") + "%", ""], ["中位", nn(st.med_ret, "-") + "%", ""],
    ["涨幅≥20%占比", nn(st.win20, "-") + "%", ""],
  ].map(([k, v, cls]) => `<div class="kv ${cls}">${k}<b>${v}</b></div>`).join("");

  const yearly = (m.yearly || []).map((r) =>
    `<tr><td>${r.year}</td><td>${r.signals}</td><td>${r.ge3}</td>
       <td class="${r.hit_rate >= 12 ? "pos" : ""}">${r.hit_rate}%</td>
       <td>${nn(r.avg_ret, "-")}%</td><td>${r.ge5}</td></tr>`).join("");

  box.className = "sp";
  box.innerHTML = `
    <div class="sp-head" id="spHead">
      <span class="t">策略详情 · ${nn(m.title, key)}</span>
      <span class="tagline">${nn(st.start, "")} ~ ${nn(st.end, "")}</span>
      <span class="fold" id="spFold">收起 ▴</span>
    </div>
    <div class="sp-body">
      <div>
        <div class="sp-block-title">核心逻辑</div>
        <div class="sp-logic">${nn(m.logic, "")}</div>
      </div>
      <div class="sp-cols">
        <div>
          <div class="sp-block-title">选股条件（全部满足才入选）</div>
          <div class="sp-cond">${conds}</div>
        </div>
        <div>
          <div class="sp-block-title">子类型（信号内部细分）</div>
          <div class="sp-sub">${subs}</div>
          <div class="sp-block-title" style="margin-top:10px">统计口径</div>
          <div class="sp-note">${nn(m.hit_def, "")}<br>${nn(m.usage, "")}</div>
          <div class="sp-block-title" style="margin-top:10px">低位 / 股性阈值（可调）</div>
          <div class="sp-note">低位：信号日收盘在近 120 日区间的位置 ≤ ${nn((m.lowpos || {}).pos120_max, "-")}%<br>
            股性：排除「前 15 日涨幅 &gt; ${nn((m.lowpos || {}).overheat_gain, "-")}% 且 从高点回落 ≥ ${Math.abs(nn((m.lowpos || {}).overheat_dd, 0))}%」的过山车<br>
            修改位置：web/strategies.py 的 LOWPOS，改完重跑 build_signals.py</div>
        </div>
      </div>
      <div>
        <div class="sp-block-title">整体表现（2020 至今，全部信号）</div>
        <div class="sp-kv">${kvs}</div>
      </div>
      <div>
        <div class="sp-block-title">逐年表现</div>
        <table class="sp-table">
          <thead><tr><th>年份</th><th>信号数</th><th>≥3板</th><th>命中率</th>
            <th>平均最大涨幅</th><th>≥5板</th></tr></thead>
          <tbody>${yearly}</tbody>
        </table>
      </div>
    </div>`;
  $("spHead").onclick = () => {
    box.classList.toggle("collapsed");
    $("spFold").textContent = box.classList.contains("collapsed") ? "展开 ▾" : "收起 ▴";
  };
}


function renderStatBar(s) {
  if (!s) return;
  $("statBar").innerHTML = `
    <div>信号 <b>${nn(s.signals, 0)}</b> 条 / <b>${nn(s.days, 0)}</b> 个交易日</div>
    <div>区间 <b>${nn(s.start, "-")} ~ ${nn(s.end, "-")}</b></div>
    <div>未来15日≥3板 <b class="hit">${fmt(s.ge3, 1)}%</b></div>
    <div>≥2板 <b>${fmt(s.ge2, 1)}%</b></div>
    <div>平均最大涨幅 <b>${fmt(s.avg_ret, 1)}%</b> · 中位 <b>${fmt(s.med_ret, 1)}%</b></div>`;

}

// ---------------- 数据更新 (手动按钮) ----------------
let updTimer = null;

function setUpdStatus(text, cls) {
  const el = $("updStatus");
  if (!el) return;
  el.textContent = text;
  el.className = "updstatus" + (cls ? " " + cls : "");
}

function fmtUpdStatus(st) {
  const stageName = { raw: "原始行情", enrich: "换手率/涨跌停", candidates: "候选池",
                      signals: "信号表", xlsx: "导出xlsx" };
  if (st.running || st.state === "running") {
    const s = st.stage ? (stageName[st.stage] || st.stage) : "准备中";
    const el = (st.elapsed === null || st.elapsed === undefined)
      ? "" : ` · 已跑 ${Math.floor(st.elapsed / 60)}分${st.elapsed % 60}秒`;
    const msg = st.message ? ` · ${st.message}` : "";
    return [`更新中 · ${s} ${st.progress ? st.progress + "%" : ""}${msg}${el}`, "run"];
  }
  if (st.state === "error") return ["更新失败: " + (st.message || ""), "err"];
  if (st.state === "done")
    return [`上次更新 ${st.finished || st.updated_at}`, "ok"];
  return ["未更新", ""];
}

async function pollUpdate() {
  let st;
  try {
    st = await getJSON("/api/update/status");
  } catch (e) {
    setUpdStatus("状态获取失败", "err");
    return;
  }
  const [txt, cls] = fmtUpdStatus(st);
  setUpdStatus(txt, cls);
  const running = st.running || st.state === "running";
  $("btnUpdate").disabled = running;
  if (st.xlsx && st.xlsx.exists) {
    $("btnXlsx").style.display = "";
    $("btnXlsx").title = "最近一周数据 · 生成于 " + (st.xlsx.updated_at || "-");
  } else {
    $("btnXlsx").style.display = "none";
  }
  if (running) {
    clearTimeout(updTimer);
    updTimer = setTimeout(pollUpdate, 2000);
  } else if (st.state === "done") {
    // 更新完成 → 刷新页面数据
    clearTimeout(updTimer);
    setTimeout(async () => {
      await loadStrategies();
      if (state.strategy === "__today__") await renderToday();
      else if (state.strategy) await selectStrategy(state.strategy);
      else await selectStrategy(state.strats[0].key);
      setUpdStatus("数据已刷新 ✓", "ok");
    }, 600);
  }
}

async function startUpdate() {
  $("btnUpdate").disabled = true;
  setUpdStatus("正在启动更新…", "run");
  try {
    const r = await fetch("/api/update", { method: "POST" });
    const j = await r.json().catch(() => ({}));
    if (!r.ok && r.status === 409) {
      setUpdStatus("已有更新任务在运行", "run");
    } else if (!r.ok) {
      setUpdStatus("启动失败: " + (j.message || r.status), "err");
      $("btnUpdate").disabled = false;
      return;
    }
    pollUpdate();
  } catch (e) {
    setUpdStatus("启动失败: " + e.message, "err");
    $("btnUpdate").disabled = false;
  }
}


async function selectToday() {
  state.strategy = "__today__";
  state.tier = null;
  document.querySelectorAll(".tab").forEach((t) =>
    t.classList.toggle("active", t.dataset.key === "__today__"));
  $("strategyDesc").textContent = "三大策略最近一次有信号的交易日 · 各自最推荐的标的";
  $("strategyPanel").innerHTML = "";
  $("tierBar").innerHTML = "";
  $("statBar").innerHTML = "";
  document.querySelectorAll(".month-item").forEach((x) => x.classList.remove("active"));
  document.querySelectorAll(".quick").forEach((x) => x.classList.remove("active"));
  $("gridArea").innerHTML = '<div class="loading">加载今日推荐…</div>';
  await renderToday();
}

async function renderToday() {
  const area = $("gridArea");
  let data;
  try {
    data = await API.latest();
  } catch (e) {
    area.innerHTML = `<div class="empty">加载失败：${e.message}</div>`;
    return;
  }
  if (!data || !data.length) {
    area.innerHTML = '<div class="empty">暂无数据</div>';
    return;
  }
  const total = data.reduce((a, s) => a + (s.picks || []).length, 0);
  const secs = data.map((s) => {
    const isSup = s.key === "support";
    const chips = (s.picks || []).map((p) => {
      const luN = isSup ? nn(p.lu20, p.lu15) : p.lu15;
      const luTxt = isSup ? "20日" : "15日";
      const hit = luN !== null && luN !== undefined && (isSup ? luN >= 4 : luN >= 3);
      return `<div class="chip" data-code="${p.code}" data-date="${s.date}"
                   data-strategy="${s.key}">
          <div class="c-row1">
            <span class="c-name">${p.name}</span>
            <span class="c-code">${p.code}</span>
            <span class="c-win">胜率 ${fmt(p.win, 1)}%</span>
          </div>
          <div class="c-tags">
            <span class="tag grey">${p.subtype}</span>
            ${p.industry ? `<span class="tag grey">${p.industry}</span>` : ""}
            ${p.pos120 !== null && p.pos120 !== undefined
              ? `<span class="tag">低位${fmt(p.pos120, 0)}</span>` : ""}
            ${luN !== null && luN !== undefined
              ? `<span class="tag ${hit ? "hot" : ""}">${luTxt}${luN}板</span>` : ""}
            ${p.ret !== null && p.ret !== undefined
              ? `<span class="tag good">+${fmt(p.ret, 0)}%</span>` : ""}
          </div>
          <div class="c-tags">
            ${p.price ? `<span class="tag grey">价 ${fmt(p.price, 2)}</span>` : ""}
            ${p.fcap ? `<span class="tag grey">流通 ${fmt(p.fcap, 0)} 亿</span>` : ""}
          </div>
        </div>`;
    }).join("");
    return `<div class="today-sec">
        <div class="today-sec-head">
          <span class="ts-label">${s.label}</span>
          <span class="ts-date">${s.date}（周${s.weekday}）· 当日命中 ${s.count} 只</span>
          <span class="ts-desc">${s.desc}</span>
        </div>
        <div class="chips">${chips || '<span class="ts-none">该策略当日无信号</span>'}</div>
      </div>`;
  }).join("");

  area.innerHTML = `
    <div class="today-card">
      <div class="today-head">
        <span class="today-title">🔥 今日推荐</span>
        <span class="today-sub">三大策略最近一次有信号的交易日 · 共 ${total} 只 · 按历史胜率排序</span>
      </div>
      ${secs}
    </div>`;
  area.querySelectorAll(".chip").forEach((el) => {
    el.onclick = () =>
      openModalByCode(el.dataset.code, el.dataset.date, el.dataset.strategy);
  });
}



async function openModalByCode(code, date, strategy) {
  return openKlineModal(code, date, strategy || state.strategy, null, null, true);
}


const HP_TIERS = {           // 「高概率档」包含的子类型
  support: ["支撑·极致高概率", "支撑·低位高概率"],
};
function buildTierBar(key) {
  const bar = $("tierBar");
  const s = state.strats.find((x) => x.key === key);
  const types = (s && s.types) || {};
  const list = Object.keys(types);
  if (!list.length) { bar.innerHTML = ""; return; }
  // 高概率档排在最前
  const hp = HP_TIERS[key] || [];
  const hpList = list.filter((t) => hp.indexOf(t) >= 0);
  const rest = list.filter((t) => hp.indexOf(t) < 0);
  const cnt = (t) => `<span class="cnt">${types[t]}</span>`;
  let html = `<div class="tier" data-tier="__all__">全部<span class="cnt">${nn(s.signals, 0)}</span></div>`;
  if (hpList.length) {
    const n = hpList.reduce((a, t) => a + (types[t] || 0), 0);
    html += `<div class="tier hp" data-tier="__hp__">🔥 仅高概率档<span class="cnt">${n}</span></div>`;
    hpList.forEach((t) => {
      html += `<div class="tier hp" data-tier="${t}">${t}${cnt(t)}</div>`;
    });
  }
  rest.forEach((t) => {
    html += `<div class="tier" data-tier="${t}">${t}${cnt(t)}</div>`;
  });
  bar.innerHTML = html;
  bar.querySelectorAll(".tier").forEach((el) => {
    el.onclick = () => {
      const v = el.dataset.tier;
      state.tier = (v === "__all__") ? null
        : (v === "__hp__" ? HP_TIERS[key].slice() : [v]);
      bar.querySelectorAll(".tier").forEach((x) => x.classList.remove("active"));
      el.classList.add("active");
      renderGrid();
    };
  });
  // 默认显示「全部」；高概率档按钮已在首位, 点它只看高命中子集
  state.tier = null;
  const elAll = bar.querySelector('[data-tier="__all__"]');
  if (elAll) elAll.classList.add("active");
  if (hpList.length) {
    const n = hpList.reduce((a, t) => a + (types[t] || 0), 0);
    const tip = document.createElement("span");
    tip.className = "hint";
    tip.innerHTML = `🔥 高概率档 ${n} 条：之后涨停更密集（点橙色按钮只看这些）`;
    bar.appendChild(tip);
  }
}



function renderMonths() {
  const box = $("monthList");
  box.innerHTML = "";
  state.months.forEach((m) => {
    const el = document.createElement("div");
    el.className = "month-item";
    el.dataset.ym = m.ym;
    el.innerHTML = `<span>${m.ym}</span><span class="n">${m.signals}</span>`;
    el.onclick = () => selectMonth(m.ym);
    box.appendChild(el);
  });
}

async function selectMonth(ym) {
  if (state.strategy === "__today__") {
    selectStrategy(state.lastStrategy || state.strats[0].key);
    return;
  }
  document.querySelectorAll(".month-item").forEach((x) =>
    x.classList.toggle("active", x.dataset.ym === ym));
  document.querySelectorAll(".quick").forEach((b) => b.classList.remove("active"));
  $("gridArea").innerHTML = '<div class="loading">加载中…</div>';
  state.days = await API.days(state.strategy, { month: ym });

  state.flat = [];
  state.days.forEach((d) => d.stocks.forEach((st) => state.flat.push({ day: d, st })));
  renderGrid();
}

// 连续多个月视图 (近1/3/12月)
async function selectRecent(n) {
  if (state.strategy === "__today__") {
    selectStrategy(state.lastStrategy || state.strats[0].key);
    return;
  }
  document.querySelectorAll(".month-item").forEach((x) => x.classList.remove("active"));

  document.querySelectorAll(".quick").forEach((b) =>
    b.classList.toggle("active", b.dataset.recent === String(n)));
  const yms = state.months.slice(0, n).map((m) => m.ym);
  $("gridArea").innerHTML = '<div class="loading">加载中…</div>';
  state.days = await API.days(state.strategy, { months: yms, limit: 12 });

  state.flat = [];
  state.days.forEach((d) => d.stocks.forEach((st) => state.flat.push({ day: d, st })));
  renderGrid();
}


// ---------------- K线弹窗 ----------------
// 分段懒加载: 先取「信号日前后约半年」(10~20KB), 更早/更晚的按需异步拉取
async function openModal(i) {
  if (i < 0 || i >= state.flat.length) return;
  state.idx = i;
  const { day, st } = state.flat[i];
  return openKlineModal(st.code, day.date, state.strategy,
                        `${st.code} ${st.name}　信号日 ${day.date}（${st.subtype}）`, st);
}


async function openKlineModal(code, date, strat, title, st) {
  state.kline = { loading: false, winStart: null, winSize: null, zoomBound: false };
  $("modal").classList.remove("hidden");
  $("modalTitle").textContent = title || `${code}　信号日 ${date}`;
  $("sigInfo").innerHTML = '<span>加载中…</span>';
  $("klineBar").innerHTML = "";
  try {
    const data = await API.kline(code, date, strat);      // 默认 ±110 天窗口
    $("modalTitle").textContent =
      `${code} ${data.name}　信号日 ${date}` + (title && title.indexOf("（") > 0
        ? title.slice(title.indexOf("（")) : "");
    const s = st || { code: code, v: null, fcap: (data.signal || {}).float_cap,
                      pos120: (data.signal || {}).pos120, gain15: (data.signal || {}).gain15,
                      dd15: (data.signal || {}).dd15, lu15: (data.signal || {}).lu_next15,
                      lu20: (data.signal || {}).lu_next20, lu30: (data.signal || {}).lu_next30,
                      ret: (data.signal || {}).fwd_max_ret, industry: data.industry };
    const prevStrat = state.strategy;
    state.strategy = strat;
    renderSignalInfo(s, data);
    state.strategy = prevStrat;
    drawChart(data, date);
    renderKlineBar();
  } catch (err) {
    $("sigInfo").innerHTML = `<span style="color:#ff8f8f">取K线失败：${err.message}</span>`;
  }
}


function renderKlineBar(busy) {
  const bar = $("klineBar");
  const k = state.kline || {};
  const d = k.data;
  if (!d || !d.meta) { bar.innerHTML = ""; return; }
  const m = d.meta;
  const btn = (t, act, on, cls) =>
    `<button class="kb-btn ${cls || ""}" ${on ? "" : "disabled"} data-act="${act}">${t}</button>`;
  bar.innerHTML = `
    <span class="kb-info">已加载 <b>${m.count}</b> / ${m.total} 根 ·
      ${m.first} ~ ${m.last}</span>
    ${btn("⬅ 更早", "prev", m.has_prev)}
    ${btn("更晚 ➡", "next", m.has_next)}
    ${btn("全部加载", "all", m.count < m.total)}
    <span class="kb-loading">${busy ? "加载中…" : ""}</span>`;
  bar.querySelectorAll(".kb-btn").forEach((b) => {
    b.onclick = () => {
      const a = b.dataset.act;
      if (a === "prev") loadMoreKline("prev");
      else if (a === "next") loadMoreKline("next");
      else if (a === "all") loadAllKline();
    };
  });
}


async function loadMoreKline(dir) {
  const k = state.kline;
  if (!k || !k.data || !k.data.meta || k.loading) return;
  const m = k.data.meta;
  if (dir === "prev" && !m.has_prev) return;
  if (dir === "next" && !m.has_next) return;
  k.loading = true;
  renderKlineBar(true);
  try {
    const chunk = await API.kline(k.data.code, k.markDate, state.strategy,
      dir === "prev" ? { before: m.prev_end, limit: 250 }
                     : { after: m.next_start, limit: 250 });
    const add = chunk.dates.length;
    if (!add) return;
    if (dir === "prev") {
      k.data.dates = chunk.dates.concat(k.data.dates);
      k.data.rows = chunk.rows.concat(k.data.rows);
      ["ma5", "ma10", "ma20", "ma60"].forEach((x) => { k.data[x] = chunk[x].concat(k.data[x]); });
      if (k.winStart !== null) k.winStart += add;          // 视窗跟着右移, 画面不跳
    } else {
      k.data.dates = k.data.dates.concat(chunk.dates);
      k.data.rows = k.data.rows.concat(chunk.rows);
      ["ma5", "ma10", "ma20", "ma60"].forEach((x) => { k.data[x] = k.data[x].concat(chunk[x]); });
    }
    const cm = chunk.meta;
    k.data.meta = Object.assign({}, m, {
      count: k.data.dates.length,
      first: k.data.dates[0],
      last: k.data.dates[k.data.dates.length - 1],
      has_prev: dir === "prev" ? cm.has_prev : m.has_prev,
      prev_end: dir === "prev" ? cm.prev_end : m.prev_end,
      has_next: dir === "next" ? cm.has_next : m.has_next,
      next_start: dir === "next" ? cm.next_start : m.next_start,
    });
    drawChart(k.data, k.markDate);
  } catch (e) {
    $("sigInfo").insertAdjacentHTML("beforeend",
      `<span style="color:#ff8f8f">　加载更多失败: ${e.message}</span>`);
  } finally {
    k.loading = false;
    renderKlineBar(false);
  }
}


async function loadAllKline() {
  const k = state.kline;
  if (!k || !k.data || k.loading) return;
  k.loading = true;
  renderKlineBar(true);
  try {
    const full = await API.kline(k.data.code, k.markDate, state.strategy, { all: 1 });
    // 保持当前视窗位置: 用日期定位
    const firstDate = k.data.dates[k.winStart || 0];
    const total = full.dates.length;
    full.meta = Object.assign({}, full.meta, { count: total });
    k.data = full;
    k.winStart = Math.max(0, full.dates.indexOf(firstDate));
  } catch (e) {
    $("sigInfo").insertAdjacentHTML("beforeend",
      `<span style="color:#ff8f8f">　全部加载失败: ${e.message}</span>`);
  } finally {
    k.loading = false;
    drawChart(k.data, k.markDate);
    renderKlineBar(false);
  }
}


function renderSignalInfo(st, data) {
  const v = (k) => (st.v && st.v[k] !== undefined && st.v[k] !== null ? fmt(st.v[k], 2) : "-");
  const sig = data.signal || {};
  let fields;
  if (state.strategy === "2buy") {
    fields = [
      ["周四涨跌幅%", v(0)], ["周四换手%", v(1)], ["周五换手%", v(2)],
      ["两日累计%", v(3)], ["竞价高开%", v(4)],
    ];
  } else {
    fields = [
      ["横盘天数", v(0)], ["横盘振幅%", v(1)], ["连续小红", v(2)],
      ["20日涨停数", v(3)], ["当日额/20日均", v(4)],
    ];
  }
  fields.push(
    ["流通市值(亿)", fmt(st.fcap !== undefined && st.fcap !== null ? st.fcap : sig.float_cap, 1)],
    ["信号价", fmt(sig.price, 2)],
    ["120日位置%", nn(st.pos120, "-")],
    ["前15日涨幅%", nn(st.gain15, "-")],
    ["前15日回落%", nn(st.dd15, "-")],
    ["未来15日涨停", nn(st.lu15, "-")], ["未来30日涨停", nn(st.lu30, "-")],
    ["15日最大涨幅", (st.ret === null || st.ret === undefined) ? "-" : st.ret + "%"]);

  const indName = st.industry || data.industry || "";
  const ind = indName ? `<span>行业 <b>${indName}</b></span>` : "";
  const bd = data.boards
    ? `<span>板块 <b>${data.boards.split("|").slice(0, 8).join(" / ")}</b></span>` : "";

  $("sigInfo").innerHTML = ind + bd +
    fields.map(([k, val]) => `<span>${k} <b>${val}</b></span>`).join("");
}


function stockChip(day, st) {
  const tags = [`<span class="tag grey">${st.subtype}</span>`];
  if (st.auction_low) tags.push('<span class="tag">竞价低开</span>');
  if (st.pos120 !== null && st.pos120 !== undefined)
    tags.push(`<span class="tag">低位${fmt(st.pos120, 0)}</span>`);
  if (st.industry) tags.push(`<span class="tag grey">${st.industry}</span>`);
  const isSup = state.strategy === "support";
  const luN = isSup ? nn(st.lu20, st.lu15) : st.lu15;
  const luTxt = isSup ? "20日" : "15日";
  if (luN !== null && luN !== undefined) {
    const hit = isSup ? luN >= 4 : luN >= 3;
    tags.push(`<span class="tag ${hit ? "hot" : ""}">${luTxt}${luN}板</span>`);
  }
  if (st.ret !== null && st.ret >= 20)
    tags.push(`<span class="tag good">+${fmt(st.ret, 0)}%</span>`);
  return `<div class="chip" data-code="${st.code}" data-date="${day.date}">
      <div class="c-row1">
        <span class="c-name">${st.name}</span>
        <span class="c-code">${st.code}</span>
        <span class="c-win">胜率 ${fmt(st.win, 1)}%</span>
      </div>
      <div class="c-tags">${tags.join("")}</div>
    </div>`;
}




function renderGrid() {
  const area = $("gridArea");
  if (!state.days.length) {
    area.innerHTML = '<div class="empty">该月没有信号</div>';
    return;
  }
  const allow = (st) => !state.tier || state.tier.indexOf(st.subtype) >= 0;
  const days = state.days.map((d) => {
    const list = d.stocks.filter(allow);
    return Object.assign({}, d, { stocks: list, shown: list.length });
  }).filter((d) => d.shown > 0);

  if (!days.length) {
    area.innerHTML = '<div class="empty">该月没有「' +
      (state.tier ? state.tier.join(" / ") : "全部") +
      '」档位的信号，可切换到其它档位或月份</div>';
    return;
  }
  area.innerHTML = days.map((d) => `
    <div class="day-card">
      <div class="day-head">
        <span class="day-date">${d.date}</span>
        <span class="day-week">周${d.weekday}</span>
        <span class="day-count">${d.count} 只${d.shown < d.count ? `（显示 ${d.shown}）` : ""}</span>
      </div>
      <div class="chips">${d.stocks.map((st) => stockChip(d, st)).join("")}</div>
    </div>`).join("");

  area.querySelectorAll(".chip").forEach((el) => {
    el.onclick = () => {
      const i = state.flat.findIndex((x) =>
        x.st.code === el.dataset.code && x.day.date === el.dataset.date);
      if (i >= 0) openModal(i);
    };
  });
}


// ---------------- 画K线 ----------------
function drawChart(data, markDate, win) {
  if (!state.chart) state.chart = echarts.init($("chart"));
  const k = state.kline = state.kline || {};
  k.data = data;
  k.markDate = markDate;
  const dates = data.dates;
  const ohlc = data.rows.map((r) => [r[1], r[2], r[3], r[4]]);   // 开 收 低 高
  const vol = data.rows.map((r) => ({
    value: r[5] / 100,                                            // 股 -> 手
    itemStyle: { color: r[2] >= r[1] ? "#ef232a" : "#14b143" },
  }));
  const markIdx = dates.indexOf(markDate);
  const n = dates.length;
  // 视窗(用索引定位, 便于分段加载后保持画面不跳)
  let size, startIdx;
  if (k.winStart !== null && k.winStart !== undefined) {
    size = k.winSize || k.win || 120;
    startIdx = k.winStart;
  } else {
    size = Math.min(win || k.win || 120, n);
    startIdx = markIdx >= 0
      ? Math.max(0, Math.min(markIdx - Math.floor(size / 2), n - size))
      : Math.max(0, n - size);
  }
  startIdx = Math.max(0, Math.min(startIdx, Math.max(0, n - 1)));
  size = Math.max(10, Math.min(size, n - startIdx));
  k.winStart = startIdx;
  k.winSize = size;
  const upColor = "#ef232a", downColor = "#14b143";



  const option = {
    backgroundColor: "transparent",
    animation: false,
    tooltip: {
      trigger: "axis", axisPointer: { type: "cross" },
      backgroundColor: "rgba(18,23,30,.95)", borderColor: "#3b4c61",
      textStyle: { color: "#d6dbe3", fontSize: 12 },
      formatter: (ps) => {
        const i = ps[0].dataIndex, r = data.rows[i];
        const pct = i > 0 ? (r[2] / data.rows[i - 1][2] - 1) * 100 : 0;
        const wd = "日一二三四五六"[new Date(r[0] + "T00:00:00Z").getUTCDay()];
        const cap = (r[9] === null || r[9] === undefined) ? "-" : r[9].toFixed(1) + " 亿";
        return `<b>${r[0]}（周${wd}）</b><br/>
          开 ${fmt(r[1])}　高 ${fmt(r[4])}<br/>
          低 ${fmt(r[3])}　收 <b style="color:${r[2] >= r[1] ? upColor : downColor}">${fmt(r[2])}</b>
          （${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%）<br/>
          量 ${(r[5] / 100 / 10000).toFixed(2)} 万手　换手 ${r[6] === null ? "-" : r[6] + "%"}<br/>
          流通市值 ${cap}<br/>
          ${r[7] ? "收盘涨停(封板)　" : ""}${r[8] ? "曾触板/炸板" : ""}`;
      },

    },
    axisPointer: { link: [{ xAxisIndex: "all" }] },
    grid: [
      { left: 62, right: 18, top: 18, height: "60%" },
      { left: 62, right: 18, top: "73%", height: "15%" },
    ],
    xAxis: [
      { type: "category", data: dates, boundaryGap: false,
        axisLine: { lineStyle: { color: "#3b4c61" } },
        axisLabel: { color: "#9fb0c4", fontSize: 11 }, splitLine: { show: false } },
      { type: "category", gridIndex: 1, data: dates, boundaryGap: false,
        axisLine: { lineStyle: { color: "#3b4c61" } },
        axisLabel: { show: false }, axisTick: { show: false } },
    ],
    yAxis: [
      { scale: true, position: "right", axisLine: { show: false },
        axisLabel: { color: "#9fb0c4", fontSize: 11 },
        splitLine: { lineStyle: { color: "#33414f" } } },
      { scale: true, gridIndex: 1, position: "right", axisLine: { show: false },
        axisLabel: { color: "#8fa0b4", fontSize: 10 }, splitLine: { show: false } },
    ],
    dataZoom: [
      { type: "inside", xAxisIndex: [0, 1],
        startValue: startIdx, endValue: startIdx + size - 1 },
      { type: "slider", xAxisIndex: [0, 1],
        startValue: startIdx, endValue: startIdx + size - 1, height: 16,
        bottom: 6, borderColor: "#3b4c61", backgroundColor: "#2a3644",
        fillerColor: "rgba(61,126,255,.15)", handleStyle: { color: "#3d7eff" },
        textStyle: { color: "#9fb0c4", fontSize: 10 } },
    ],
    series: [
      {
        name: "日K", type: "candlestick", data: ohlc,
        itemStyle: { color: upColor, color0: downColor,
                     borderColor: upColor, borderColor0: downColor },
        markLine: markIdx >= 0 ? {
          symbol: "none", silent: true, label: { show: false },
          lineStyle: { color: "#ffd166", type: "dashed", width: 1 },
          data: [{ xAxis: dates[markIdx] }],
        } : undefined,
        markPoint: markIdx >= 0 ? {
          symbol: "pin", symbolSize: 34, itemStyle: { color: "#ffd166" },
          label: { color: "#101418", fontSize: 10, formatter: "信号" },
          data: [{ coord: [dates[markIdx], ohlc[markIdx][3] * 1.03], value: "信号" }],
        } : undefined,
      },
      { name: "MA5", type: "line", data: data.ma5, smooth: true, symbol: "none",
        lineStyle: { width: 1, color: "#ffd166" } },
      { name: "MA10", type: "line", data: data.ma10, smooth: true, symbol: "none",
        lineStyle: { width: 1, color: "#4fd18b" } },
      { name: "MA20", type: "line", data: data.ma20, smooth: true, symbol: "none",
        lineStyle: { width: 1, color: "#c792ea" } },
      { name: "MA60", type: "line", data: data.ma60, smooth: true, symbol: "none",
        lineStyle: { width: 1, color: "#6fa8dc" } },
      { name: "成交量", type: "bar", xAxisIndex: 1, yAxisIndex: 1, data: vol },
    ],
  };
  k.rendering = true;
  state.chart.setOption(option, true);
  state.chart.resize();
  setTimeout(() => { k.rendering = false; }, 300);

  // 缩放/平移 → 记录视窗位置; 拖到最左端自动加载更早的数据
  if (!k.zoomBound) {
    k.zoomBound = true;
    state.chart.on("datazoom", (e) => {
      const cur = state.kline;
      if (!cur || !cur.data || cur.rendering) return;
      const dz = (e.batch && e.batch[0]) || e;
      const nn2 = cur.data.dates.length;
      const s = Math.max(0, Math.round(dz.start / 100 * nn2));
      const en = Math.min(nn2, Math.round(dz.end / 100 * nn2));
      cur.winStart = s;
      cur.winSize = Math.max(10, en - s);
      // 已经看到最左边 且 还有更早的数据 → 静默续拉
      if (dz.start <= 0.5 && cur.data.meta && cur.data.meta.has_prev && !cur.loading) {
        loadMoreKline("prev");
      }
    });
  }
}

function closeModal() { $("modal").classList.add("hidden"); }

function step(d) {
  const n = state.idx + d;
  if (n >= 0 && n < state.flat.length) openModal(n);
}

// ---------------- 初始化 ----------------
window.addEventListener("DOMContentLoaded", async () => {
  $("btnClose").onclick = closeModal;
  $("btnPrev").onclick = () => step(-1);
  $("btnNext").onclick = () => step(1);
  $("modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeModal();
    if ($("modal").classList.contains("hidden")) return;
    if (e.key === "ArrowLeft") step(-1);
    if (e.key === "ArrowRight") step(1);
  });
  window.addEventListener("resize", () => state.chart && state.chart.resize());
  document.querySelectorAll(".win").forEach((b) => {
    b.onclick = () => {
      if (!state.kline || !state.kline.data) return;
      state.win = parseInt(b.dataset.win, 10);
      document.querySelectorAll(".win").forEach((x) =>
        x.classList.toggle("active", x.dataset.win === b.dataset.win));
      // 重新以信号日为中心
      state.kline.winStart = null;
      state.kline.winSize = state.win;
      drawChart(state.kline.data, state.kline.markDate, state.win);
    };
  });
  await loadStrategies();
  await selectStrategy(state.strats.length ? state.strats[0].key : "2buy");

  document.querySelectorAll(".quick").forEach((b) => {
    b.onclick = () => selectRecent(parseInt(b.dataset.recent, 10));
  });
  if (state.strats.length) selectStrategy(state.strats[0].key);
  const bu = $("btnUpdate");
  if (bu) {
    bu.onclick = startUpdate;
    // 打开页面时同步一次更新状态 (若上次更新过/正在跑)
    pollUpdate();
  }
});



