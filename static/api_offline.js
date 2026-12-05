// 离线演示包的数据层: 全部从本地 data/*.js 读取, 不访问网络
// 由 web/build_display.py 一起打包到 display/assets/api_offline.js
(function () {
  const DEMO = window.DEMO || { strategies: [], details: {}, months: {}, days: {} };

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = src;
      s.onload = () => resolve();
      s.onerror = () => reject(new Error("加载失败: " + src));
      document.head.appendChild(s);
    });
  }

  function rolling(arr, n) {
    const out = new Array(arr.length).fill(null);
    let sum = 0, cnt = 0;
    for (let i = 0; i < arr.length; i++) {
      const v = arr[i];
      if (v === null || v === undefined) { continue; }
      sum += v; cnt++;
      if (i - n >= 0) {
        const old = arr[i - n];
        if (old !== null && old !== undefined) { sum -= old; cnt--; }
      }
      if (cnt === n) out[i] = Math.round((sum / n) * 100) / 100;
    }
    return out;
  }

  function decode(code, raw) {
    const n = raw.ds.length;
    const rows = [];
    for (let i = 0; i < n; i++) {
      rows.push([
        raw.ds[i],
        raw.o[i] / 100, raw.c[i] / 100, raw.l[i] / 100, raw.h[i] / 100,
        raw.v[i] * 1e4,                                  // 还原成股, 与在线版一致
        (raw.t[i] === null || raw.t[i] === undefined) ? null : raw.t[i] / 100,
        raw.lu ? raw.lu[i] : 0,
        raw.zb ? raw.zb[i] : 0,
        (raw.cap[i] === null || raw.cap[i] === undefined) ? null : raw.cap[i] / 10,
      ]);
    }
    const close = rows.map((r) => r[2]);
    return {
      code: code, name: raw.n, industry: raw.ind || "", boards: raw.bd || "",
      dates: raw.ds, rows: rows,
      ma5: rolling(close, 5), ma10: rolling(close, 10),
      ma20: rolling(close, 20), ma60: rolling(close, 60),
      signal: {},
    };
  }

  window.__API__ = {
    strategies: async () => DEMO.strategies,
    detail: async (k) => DEMO.details[k] || {},
    months: async (k) => DEMO.months[k] || [],
    latest: async () => DEMO.latest || [],

    days: async (k, opt) => {
      const bucket = DEMO.days[k] || {};
      const lim = opt.limit || 30;
      const keys = opt.months ? opt.months : [opt.month];
      let out = [];
      keys.forEach((ym) => {
        (bucket[ym] || []).forEach((day) => {
          const st = day.stocks.slice(0, lim);
          out.push(Object.assign({}, day, { shown: st.length, stocks: st }));
        });
      });
      out.sort((a, b) => (a.date < b.date ? 1 : -1));
      return out;
    },
    kline: async (code, date, strategy) => {
      window.KL = window.KL || {};
      if (!window.KL[code]) {
        await loadScript("data/kline/" + code + ".js");
      }
      const raw = window.KL[code];
      if (!raw) throw new Error("演示包中没有该股票的K线数据");
      const data = decode(code, raw);
      // 信号日指标: 从本地网格数据里找
      const bucket = (DEMO.days[strategy] || {});
      const ym = String(date).slice(0, 7);
      let hit = null;
      (bucket[ym] || []).forEach((day) => {
        if (day.date === date) day.stocks.forEach((s) => {
          if (s.code === code) hit = s;
        });
      });
      if (hit) {
        data.signal = {
          price: hit.price, float_cap: hit.fcap, subtype: hit.subtype,
          score: hit.score, lu_next15: hit.lu15, lu_next30: hit.lu30,
          fwd_max_ret: hit.ret, pos120: hit.pos120, gain15: hit.gain15,
          dd15: hit.dd15, date: date,
        };
      }
      return data;
    },
  };
})();
