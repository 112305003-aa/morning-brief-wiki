/* 財經早報 Wiki：純靜態網站，讀 pages.json 與 Markdown 檔案 */
(() => {
  const app = document.getElementById("app");
  let PAGES = [], BY = {}, STATS = null;
  const STATUS = { fact: ["已發生", "s-fact"], expectation: ["預期", "s-exp"], opinion: ["看法", "s-op"] };
  const TYPE_ZH = { news: "新聞卡", brief: "早報", topic: "主題", company: "公司", run: "Agent 紀錄", meta: "說明" };

  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const stripFM = (t) => t.replace(/^---\n[\s\S]*?\n---\n?/, "");

  function wikiLinks(md, ctxType) {
    // 保護程式碼區段，避免範例 [[slug]] 被轉換
    const keep = [];
    md = md.replace(/```[\s\S]*?```|`[^`\n]*`/g, (m) => { keep.push(m); return `\u0000${keep.length - 1}\u0000`; });
    md = md.replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_, slug, label) => {
      slug = slug.trim();
      const p = BY[slug];
      if (!p) return `<span class="broken">${esc(label || slug)}</span>`;
      if (!label && p.type === "news" && (ctxType === "topic" || ctxType === "company")) {
        return `<a class="chip" href="#/p/${slug}" title="${esc(p.title)}">📰 ${esc(p.source || "來源")}</a>`;
      }
      return `<a href="#/p/${slug}">${esc(label || p.title || slug)}</a>`;
    });
    return md.replace(/\u0000(\d+)\u0000/g, (_, i) => keep[+i]);
  }

  const render = (md, ctxType) => DOMPurify.sanitize(marked.parse(wikiLinks(stripFM(md), ctxType)), { ADD_ATTR: ["target"] });
  const fetchText = (path) => fetch(path + "?v=" + (STATS?.built || "")).then((r) => (r.ok ? r.text() : Promise.reject(r.status)));

  function setNav(key) {
    document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("on", a.dataset.nav === key));
  }

  function badge(p) {
    const s = STATUS[p.status];
    return s ? `<span class="badge ${s[1]}">${s[0]}</span>` : "";
  }

  // ------------------------------------------------ 圖表：知識庫成長
  function growthChart() {
    const g = STATS?.growth || [];
    if (!g.length) return "";
    const W = 340, H = 150, pad = 26, n = g.length;
    const maxBar = Math.max(...g.map((d) => d.news), 1), maxLine = Math.max(...g.map((d) => d.timeline_total), 1);
    const bw = (W - pad * 2) / n;
    const bars = g.map((d, i) => {
      const h = (d.news / maxBar) * (H - pad * 2) * 0.55;
      return `<rect x="${pad + i * bw + 1}" y="${H - pad - h}" width="${Math.max(1, bw - 2)}" height="${h}" rx="1.5" class="bar"><title>${d.date}：${d.news} 則</title></rect>`;
    }).join("");
    const pts = g.map((d, i) => `${pad + i * bw + bw / 2},${H - pad - (d.timeline_total / maxLine) * (H - pad * 2)}`).join(" ");
    const last = g[g.length - 1];
    return `<figure class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="知識庫成長">
      <line x1="${pad}" y1="${H - pad}" x2="${W - pad}" y2="${H - pad}" class="axis"/>
      ${bars}<polyline points="${pts}" class="line"/>
      <text x="${pad}" y="${H - 8}" class="lab">${g[0].date.slice(5)}</text>
      <text x="${W - pad}" y="${H - 8}" class="lab" text-anchor="end">${last.date.slice(5)}</text>
      <text x="${W - pad}" y="${pad - 8}" class="lab strong" text-anchor="end">時間軸 ${last.timeline_total} 行</text>
    </svg><figcaption><span class="k bar"></span>每天收錄的新聞　<span class="k line"></span>主題頁時間軸累積行數</figcaption></figure>`;
  }

  // ------------------------------------------------ 頁面
  async function home() {
    setNav("home");
    const briefs = PAGES.filter((p) => p.type === "brief").sort((a, b) => b.date.localeCompare(a.date));
    const topics = PAGES.filter((p) => p.type === "topic").sort((a, b) => (b.updated || "").localeCompare(a.updated || ""));
    if (!briefs.length) { app.innerHTML = `<p class="muted">還沒有早報。</p>`; return; }
    const md = await fetchText(briefs[0].path);
    const s = STATS || {};
    app.innerHTML = `<div class="home">
      <article class="paper"><div class="kicker">${esc(briefs[0].date)}　今日早報</div>${render(md, "brief")}</article>
      <aside class="side">
        <section class="panel"><h3>知識庫規模</h3>
          <div class="stats"><div><b>${(s.growth || []).length}</b><span>天</span></div><div><b>${s.news || 0}</b><span>新聞卡</span></div>
          <div><b>${s.topics || 0}</b><span>主題頁</span></div><div><b>${s.companies || 0}</b><span>公司頁</span></div></div>
          ${growthChart()}</section>
        <section class="panel"><h3>主題最新動態</h3><ul class="tlist">${topics.map((t) =>
          `<li><a href="#/p/${t.slug}"><b>${esc(t.title)}</b><span>${esc(t.news_count || 0)} 則・${esc(t.updated || "-")}</span></a><p>${esc(t.state || "")}</p></li>`).join("")}</ul></section>
        <section class="panel"><h3>歷史早報</h3><ul class="blist">${briefs.slice(1, 8).map((b) =>
          `<li><a href="#/p/${b.slug}">${esc(b.date)}</a></li>`).join("")}</ul><a class="more" href="#/briefs">全部 ${briefs.length} 份 →</a></section>
      </aside></div>`;
  }

  function list(kind) {
    setNav(kind);
    const type = { briefs: "brief", topics: "topic", companies: "company", runs: "run" }[kind];
    let items = PAGES.filter((p) => p.type === type);
    const title = { briefs: "歷史早報", topics: "總經主題", companies: "公司", runs: "Agent 每日執行紀錄" }[kind];
    if (type === "brief" || type === "run") items.sort((a, b) => b.date.localeCompare(a.date));
    else items.sort((a, b) => (+b.news_count || 0) - (+a.news_count || 0));
    const intro = {
      briefs: "每天一份，整理前一天的台美新聞，依經濟與股市影響排序 10 則。",
      topics: "每頁有「最新狀態」（每句附新聞卡來源）、「時間軸」和「狀態演變」。",
      companies: "Agent 遇到重大公司新聞時會自動新增公司頁。",
      runs: "每天 Agent 的規劃（Planning）、審查（Reflection）、工具呼叫（Tool Use）與 lint 結果。",
    }[kind];
    const cards = items.map((p) => type === "topic" || type === "company"
      ? `<a class="card" href="#/p/${p.slug}"><h3>${esc(p.title)}</h3><div class="meta">${esc(p.news_count || 0)} 則新聞・更新 ${esc(p.updated || "-")}</div><p>${esc(p.state || p.summary || "")}</p></a>`
      : `<a class="row" href="#/p/${p.slug}"><b>${esc(p.date)}</b><span>${esc(p.summary || p.title)}</span></a>`).join("");
    app.innerHTML = `<section class="wide"><h1>${title}</h1><p class="muted">${intro}</p><div class="${type === "topic" || type === "company" ? "grid" : "rows"}">${cards || "<p class='muted'>尚無資料</p>"}</div></section>`;
  }

  async function page(slug) {
    const p = BY[slug];
    if (!p) { app.innerHTML = `<p class="muted">找不到頁面：${esc(slug)}</p>`; return; }
    setNav({ brief: "briefs", topic: "topics", company: "companies", run: "runs" }[p.type] || (slug === "agents" ? "agents" : ""));
    const md = await fetchText(p.path);
    let head = "";
    if (p.type === "news") {
      head = `<div class="newsmeta">${badge(p)}<span>${esc(p.source)}</span><span>${esc(p.date)}</span>
        <span>排名 #${esc(p.rank)}・影響分數 ${esc(p.score)}</span></div>`;
    } else if (p.type === "topic" || p.type === "company") {
      head = `<div class="newsmeta"><span class="badge s-topic">${TYPE_ZH[p.type]}</span><span>${esc(p.news_count || 0)} 則新聞</span><span>最後更新 ${esc(p.updated || "-")}</span></div>`;
    }
    app.innerHTML = `<article class="paper single"><div class="kicker">${TYPE_ZH[p.type] || ""}</div><h1>${esc(p.title)}</h1>${head}${render(md, p.type).replace(/^<h1>.*?<\/h1>/, "")}</article>`;
    window.scrollTo(0, 0);
  }

  function search(q) {
    setNav("");
    const k = q.toLowerCase();
    const hit = PAGES.filter((p) => ["news", "topic", "company", "brief"].includes(p.type) &&
      `${p.title} ${p.summary || ""} ${p.source || ""}`.toLowerCase().includes(k)).sort((a, b) => (b.date || b.updated || "").localeCompare(a.date || a.updated || "")).slice(0, 60);
    app.innerHTML = `<section class="wide"><h1>搜尋「${esc(q)}」</h1><p class="muted">${hit.length} 筆</p><div class="rows">${hit.map((p) =>
      `<a class="row" href="#/p/${p.slug}"><b>${esc(p.date || p.updated || "")}</b><span>${badge(p)} <em>${TYPE_ZH[p.type]}</em> ${esc(p.title)}</span></a>`).join("")}</div></section>`;
  }

  function route() {
    const h = decodeURIComponent(location.hash.slice(1) || "/");
    const [, a, b] = h.split("/");
    if (!a) return home();
    if (a === "p") return page(b);
    if (a === "search") return search(b || "");
    if (["briefs", "topics", "companies", "runs"].includes(a)) return list(a);
    return home();
  }

  document.getElementById("q").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.value.trim()) location.hash = "#/search/" + encodeURIComponent(e.target.value.trim());
  });

  Promise.all([fetch("pages.json?" + Date.now()).then((r) => r.json()), fetch("data/stats.json?" + Date.now()).then((r) => r.json()).catch(() => null)])
    .then(([pages, stats]) => {
      PAGES = pages; STATS = stats; BY = Object.fromEntries(pages.map((p) => [p.slug, p]));
      window.addEventListener("hashchange", route);
      route();
    })
    .catch(() => (app.innerHTML = `<p class="muted">資料載入失敗。本機預覽請用 <code>python3 -m http.server</code>。</p>`));
})();
