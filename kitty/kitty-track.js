/* ============================================================================
   오늘의키티 · 클릭 트래킹 공통 모듈 (index.html / analytics.html 공용)
   ----------------------------------------------------------------------------
   저장 위치 : localStorage["kitty_click_stats"]  (최근 4,000건 유지)
   기록 필드 : id(상품 id) · item(상품명) · store(아이템 판매처) · vendor(클릭한
              판매처/채널 키 — coupang·naver·oliveyoung·musinsa·kream 등)
              · vendorLabel · kind(channel/affiliate/source/banner/
              inquiry) · page · stage · url · ts(밀리초) · day(YYYY-MM-DD)

   공개 훅
   · window.trackClick(record)  : 페이지 어디서든 호출 가능한 기록 함수
   · window.KITTY_TRACK_HOOK(r) : 정의해 두면 record마다 자동 호출됩니다.
                                  GA4/서버로 보낼 때 여기에 붙이세요.

   예) GA4 연결
   window.KITTY_TRACK_HOOK = function (r) {
     if (window.gtag) gtag('event', 'kitty_click', {
       item_id: r.id, item_name: r.item, vendor: r.vendor, click_kind: r.kind
     });
   };
   ========================================================================== */
(function (w) {
  "use strict";

  var KEY = "kitty_click_stats";
  var MAX = 4000;

  var HOSTS = [
    { re: /(^|\.)coupang\.com$/i,                     key: "coupang",     label: "쿠팡(파트너스)" },
    { re: /(^|\.)coupang\.partners|partners\.coupang/i, key: "coupang",     label: "쿠팡(파트너스)" },
    { re: /(^|\.)naver\.com$/i,                        key: "naver",       label: "네이버 쇼핑" },
    { re: /(^|\.)oliveyoung\.co\.kr$/i,                key: "oliveyoung",  label: "올리브영" },
    { re: /(^|\.)musinsa\.com$/i,                      key: "musinsa",     label: "무신사" },
    { re: /(^|\.)kream\.co\.kr$/i,                     key: "kream",       label: "크림(KREAM)" },
    { re: /(^|\.)7-eleven\.co\.kr$/i,                  key: "seveneleven", label: "세븐일레븐" },
    { re: /(^|\.)starbucks\.co\.kr$/i,                 key: "starbucks",   label: "스타벅스" },
    { re: /(^|\.)daisomall\.co\.kr$/i,                 key: "daiso",       label: "다이소" },
    { re: /(^|\.)bgfretail\.com$/i,                    key: "cu",          label: "CU" },
    { re: /(^|\.)instagram\.com$|(^|\.)ig\.me$/i,      key: "instagram",   label: "인스타그램" }
  ];

  var STORE_KEYS = {
    "세븐일레븐": "seveneleven", "스타벅스": "starbucks", "올리브영": "oliveyoung",
    "다이소": "daiso", "CU": "cu", "쿠팡": "coupang", "네이버": "naver",
    "네이버 쇼핑": "naver", "무신사": "musinsa", "크림": "kream", "크림(KREAM)": "kream"
  };

  function pad2(n) { return (n < 10 ? "0" : "") + n; }
  function ymd(d) {
    d = d instanceof Date ? d : new Date(d);
    return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate());
  }

  function readAll() {
    try {
      var raw = w.localStorage.getItem(KEY);
      var list = raw ? JSON.parse(raw) : [];
      return Array.isArray(list) ? list : [];
    } catch (e) { return []; }
  }
  function writeAll(list) {
    try { w.localStorage.setItem(KEY, JSON.stringify(list.slice(-MAX))); } catch (e) {}
  }

  /* URL(또는 판매처명)로 클릭한 채널 키를 추정한다 */
  function detectVendor(urlOrName) {
    var s = String(urlOrName || "");
    if (!s) return { key: "official", label: "원문·공식" };
    if (STORE_KEYS[s]) return { key: STORE_KEYS[s], label: s };
    var host = "";
    try {
      host = /^https?:/i.test(s) ? new URL(s).hostname : s;
    } catch (e) { host = s; }
    for (var i = 0; i < HOSTS.length; i++) {
      if (HOSTS[i].re.test(host)) return { key: HOSTS[i].key, label: HOSTS[i].label };
    }
    return { key: "official", label: "원문·공식" };
  }

  function vendorForStore(name) {
    var k = STORE_KEYS[String(name || "").trim()];
    return k ? { key: k, label: name } : null;
  }

  function track(rec) {
    rec = rec || {};
    var now = new Date();
    var detected = rec.vendor ? { key: rec.vendor, label: rec.vendorLabel || rec.vendor } : detectVendor(rec.url || "");
    var r = {
      id: String(rec.itemId || rec.id || "-"),
      item: String(rec.itemTitle || rec.item || ""),
      store: String(rec.store || ""),
      vendor: String(detected.key || "official"),
      vendorLabel: String(rec.vendorLabel || detected.label || "기타"),
      kind: String(rec.kind || "link"),
      page: String(rec.page || (w.location.pathname.split("/").pop() || "index.html")),
      stage: rec.stage ? String(rec.stage) : "",
      url: rec.url ? String(rec.url).slice(0, 500) : "",
      ts: now.getTime(),
      day: ymd(now)
    };
    var list = readAll();
    list.push(r);
    writeAll(list);
    try { if (typeof w.KITTY_TRACK_HOOK === "function") w.KITTY_TRACK_HOOK(r); } catch (e) {}
    return r;
  }

  function summary(filter) {
    var list = readAll();
    if (filter && filter.since) list = list.filter(function (r) { return r.ts >= filter.since; });
    list.sort(function (a, b) { return a.ts - b.ts; });

    var byVendor = {}, byItem = {}, byDay = {}, byKind = {};
    list.forEach(function (r) {
      var v = byVendor[r.vendor];
      if (!v) { v = byVendor[r.vendor] = { key: r.vendor, label: r.vendorLabel || r.vendor, clicks: 0, first: r.ts, last: r.ts }; }
      v.clicks++;
      if (r.vendorLabel) v.label = r.vendorLabel;
      if (r.ts < v.first) v.first = r.ts;
      if (r.ts > v.last) v.last = r.ts;

      var it = byItem[r.id];
      if (!it) { it = byItem[r.id] = { id: r.id, title: r.item || r.id, store: r.store || "", clicks: 0, vendors: {}, last: r.ts }; }
      it.clicks++;
      if (r.item) it.title = r.item;
      if (r.store) it.store = r.store;
      if (r.ts > it.last) it.last = r.ts;
      it.vendors[r.vendor] = (it.vendors[r.vendor] || 0) + 1;

      var day = r.day || ymd(r.ts);
      byDay[day] = (byDay[day] || 0) + 1;
      byKind[r.kind] = (byKind[r.kind] || 0) + 1;
    });

    return {
      total: list.length,
      today: byDay[ymd(new Date())] || 0,
      byVendor: byVendor, byItem: byItem, byDay: byDay, byKind: byKind,
      list: list
    };
  }

  function clear() { writeAll([]); }

  /* 테스트용 클릭 시뮬레이션 ------------------------------------------------- */
  function seed(opts) {
    opts = opts || {};
    var items = (opts.items || []).filter(Boolean);
    if (!items.length) return 0;
    var count = opts.count || 80;
    var days = opts.days || 7;
    var weights = opts.vendors || [
      { key: "coupang", label: "쿠팡(파트너스)", w: 5 },
      { key: "naver", label: "네이버 쇼핑", w: 3 },
      { key: "oliveyoung", label: "올리브영", w: 2 },
      { key: "musinsa", label: "무신사", w: 2 },
      { key: "kream", label: "크림(KREAM)", w: 1 },
      { key: "seveneleven", label: "세븐일레븐", w: 2 },
      { key: "starbucks", label: "스타벅스", w: 2 },
      { key: "daiso", label: "다이소", w: 1 },
      { key: "cu", label: "CU", w: 1 },
      { key: "official", label: "원문·공식", w: 3 }
    ];
    var bag = [];
    weights.forEach(function (v) { for (var i = 0; i < v.w; i++) bag.push(v); });

    var now = Date.now();
    var made = [];
    for (var i = 0; i < count; i++) {
      var it = items[Math.floor(Math.random() * items.length)];
      var vv = bag[Math.floor(Math.random() * bag.length)];
      // 최근일수록 촘촘하게: 0~1 난수를 제곱해 과거로 밀어 넣는다
      var back = Math.pow(Math.random(), 1.8) * days * 86400000;
      var ts = Math.floor(now - back);
      var d = new Date(ts);
      made.push({
        id: String(it.id), item: String(it.title || it.id), store: String(it.store || ""),
        vendor: vv.key, vendorLabel: vv.label,
        kind: (vv.key === "coupang" || vv.key === "naver" || vv.key === "oliveyoung" || vv.key === "musinsa" || vv.key === "kream") ? "affiliate" : "channel",
        page: "index.html", stage: "", url: "", ts: ts, day: ymd(d)
      });
    }
    writeAll(readAll().concat(made));
    return made.length;
  }

  w.KITTY_TRACK = {
    key: KEY,
    read: readAll,
    write: writeAll,
    clear: clear,
    track: track,
    summary: summary,
    seed: seed,
    detectVendor: detectVendor,
    vendorForStore: vendorForStore,
    ymd: ymd
  };
  if (typeof w.trackClick !== "function") w.trackClick = track;
})(window);
