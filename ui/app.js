/* EnglishQuest 0.7.1 — launcher front end.
   Loaded in <head> so the saved theme applies before first paint; the app boots on DOMContentLoaded. */
(function () {
  "use strict";

  const root = document.documentElement;
  const store = {
    get(k) {
      try { return window.localStorage.getItem(k); } catch (e) { return null; }
    },
    set(k, v) {
      try { window.localStorage.setItem(k, v); } catch (e) { /* storage unavailable */ }
    },
  };
  if (store.get("eq.theme")) root.dataset.theme = store.get("eq.theme");
  if (store.get("eq.accent")) root.dataset.accent = store.get("eq.accent");

  /* ───────────── helpers ───────────── */
  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  const ic = (name, cls = "") => `<svg class="ic ${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const debounce = (fn, ms) => {
    let t = null;
    return (...a) => {
      clearTimeout(t);
      t = setTimeout(() => fn(...a), ms);
    };
  };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  async function apiGet(url) {
    try {
      const r = await fetch(url, { cache: "no-store" });
      return await r.json();
    } catch (e) {
      return { error: "无法连接 EnglishQuest 本地服务" };
    }
  }
  async function apiPost(url, body) {
    try {
      const r = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body || {}),
      });
      return await r.json();
    } catch (e) {
      return { error: "无法连接 EnglishQuest 本地服务" };
    }
  }

  const ACCENTS = [
    { id: "ocean", hex: "#5bb8c9", label: "海洋青" },
    { id: "amber", hex: "#d6a256", label: "琥珀金" },
    { id: "crimson", hex: "#e0697f", label: "绯红" },
  ];
  const accentFromHex = (hex) => (ACCENTS.find((a) => a.hex === String(hex || "").toLowerCase()) || ACCENTS[0]).id;

  const TIERS = {
    A: { name: "原生文本捕获", desc: "LunaHook 原生抓取对白文本，原位悬浮查词与整句精讲，精度最高。" },
    B: { name: "Hook + OCR 对齐", desc: "Hook 获取文本，OCR 校准坐标，适合大多数引擎可注入的游戏。" },
    C: { name: "通用 OCR 识别", desc: "无需注入，按对白框区域识别文字。兼容性最好，精度依赖字体与画面。" },
    D: { name: "独立阅读面板", desc: "不覆盖游戏画面，在独立面板中同步阅读与查词。" },
  };
  const PROVIDERS = {
    steam_local: "Steam 本地缓存",
    steam_store: "Steam 商店",
    steamgriddb: "SteamGridDB",
    local_import: "本地导入",
  };
  const HUES = [212, 24, 158, 338, 42, 262, 190, 12, 228, 96, 300, 176];

  function hueOf(s) {
    let h = 0;
    for (const ch of String(s)) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    return HUES[h % HUES.length];
  }
  function platformLabel(p) {
    const v = String(p || "").toLowerCase();
    if (v === "steam") return "Steam";
    if (!v || v === "standalone" || v === "local") return "PC";
    return v.charAt(0).toUpperCase() + v.slice(1);
  }
  function splitTitle(name) {
    const n = String(name || "Untitled").trim();
    const m = n.match(/^(.+?)\s*(?::|：|\s[-–—]\s?|\s~)\s*(.+)$/);
    if (m && m[1].length >= 2) return [m[1].trim(), m[2].replace(/[-–—~]+$/, "").trim()];
    return [n, ""];
  }
  function durParts(sec) {
    const s = Number(sec || 0);
    if (s < 60) return [s > 0 ? "<1" : "0", "分钟"];
    if (s < 3600) return [String(Math.round(s / 60)), "分钟"];
    return [(s / 3600).toFixed(1).replace(/\.0$/, ""), "小时"];
  }
  function durLabel(g) {
    if (!Number(g.total_playtime_sec) && !g.last_played_at) return "尚未游玩";
    const [n, u] = durParts(g.total_playtime_sec);
    return `${n} ${u}`;
  }
  function relTime(iso) {
    if (!iso) return "";
    const t = new Date(iso).getTime();
    if (!t) return "";
    const d = (Date.now() - t) / 1000;
    if (d < 90) return "刚刚";
    if (d < 3600) return `${Math.round(d / 60)} 分钟前`;
    if (d < 86400) return `${Math.round(d / 3600)} 小时前`;
    if (d < 172800) return "昨天";
    if (d < 86400 * 30) return `${Math.round(d / 86400)} 天前`;
    const dt = new Date(t);
    return `${dt.getFullYear()}年${dt.getMonth() + 1}月${dt.getDate()}日`;
  }
  const yearOf = (g) => (String(g.metadata?.release_date || "").match(/\d{4}/) || [""])[0];
  const coverUrl = (g) => g?.artwork?.cover?.url || "";
  const bgUrl = (g) => g?.artwork?.background?.url || g?.artwork?.hero?.url || "";
  const isRunning = (g) => state.running.includes(g.id);

  /* ───────────── state ───────────── */
  const state = {
    games: [],
    running: [],
    settings: {},
    prefs: {},
    providers: [],
    overview: {},
    favorites: null,
    words: null,
    sentences: null,
    q: "",
    route: "",
    heroId: "",
    study: {
      sentence: "I couldn't help but wonder what she was thinking.",
      selection: "couldn't help but wonder",
      res: null,
      focus: -1,
    },
    vocab: { tab: "fav", game: "", q: "", sel: 0 },
    wiz: null,
  };

  /* ───────────── artwork rendering ───────────── */
  function genCover(g, wide = false) {
    const [t, sub] = splitTitle(g.name);
    const year = yearOf(g);
    return `<div class="gen${wide ? " wide-gen" : ""}" style="--h:${hueOf(g.name)}" aria-hidden="true">
      <div class="gen-frame"></div>
      <div class="gen-top">${esc(platformLabel(g.platform))}</div>
      <div class="gen-title">${esc(t)}</div>
      ${sub ? `<div class="gen-rule"></div><div class="gen-sub">${esc(sub)}</div>` : ""}
      <div class="gen-foot">${esc(year || "EnglishQuest")}</div>
    </div>`;
  }
  function coverHtml(g) {
    const u = coverUrl(g);
    return u
      ? `<img src="${esc(u)}" alt="" loading="lazy" decoding="async" data-fb="${esc(g.id)}" />`
      : genCover(g);
  }
  function wideHtml(g) {
    const u = bgUrl(g);
    return u
      ? `<img src="${esc(u)}" alt="" loading="lazy" decoding="async" data-fb="${esc(g.id)}" data-wide="1" />`
      : genCover(g, true);
  }
  function gameById(id) {
    return state.games.find((x) => x.id === id);
  }

  /* ───────────── data ───────────── */
  async function loadGames() {
    const d = await apiGet("/v07/games?filter=all&q=");
    if (d && Array.isArray(d.games)) {
      state.games = d.games;
      state.running = d.running || [];
    }
    return state.games;
  }
  async function loadFavorites(force = false) {
    if (state.favorites && !force) return state.favorites;
    const rows = await apiGet("/favorites");
    state.favorites = Array.isArray(rows)
      ? rows.map((r) =>
          Array.isArray(r)
            ? { word: r[0], sentence: r[1], game: r[2], queries: r[3], review: r[4] }
            : r
        )
      : [];
    return state.favorites;
  }
  function favoritesFor(g) {
    const key = String(g.name || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim().split(" ")[0];
    if (!key || !state.favorites) return [];
    return state.favorites.filter((f) => String(f.game || "").toLowerCase().replace(/[^a-z0-9]/g, "").startsWith(key));
  }

  /* ───────────── toast & tooltip ───────────── */
  let toastTimer = null;
  function toast(msg, icon = "check") {
    const el = $("#toast");
    el.innerHTML = `${ic(icon, "ic-sm")}<span>${esc(msg)}</span>`;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2800);
  }
  function initTooltips() {
    const tip = $("#tip");
    let cur = null;
    document.addEventListener("mouseover", (e) => {
      const el = e.target.closest("[data-tip]");
      if (el === cur) return;
      cur = el;
      tip.classList.remove("show");
      if (!el) return;
      const inSide = el.closest(".side");
      if (inSide && !$("#app").classList.contains("collapsed")) return;
      if (!inSide && !el.classList.contains("icon-btn")) return;
      tip.textContent = el.dataset.tip;
      const r = el.getBoundingClientRect();
      const tr = tip.getBoundingClientRect();
      if (inSide) {
        tip.style.left = `${r.right + 12}px`;
        tip.style.top = `${r.top + r.height / 2 - tr.height / 2}px`;
      } else {
        tip.style.left = `${Math.max(8, Math.min(innerWidth - tr.width - 8, r.left + r.width / 2 - tr.width / 2))}px`;
        tip.style.top = `${r.bottom + 8}px`;
      }
      tip.classList.add("show");
    });
    document.addEventListener("scroll", () => tip.classList.remove("show"), true);
  }

  /* ───────────── theme ───────────── */
  function applyLook() {
    const s = state.settings;
    const theme = s.theme === "light" ? "light" : "dark";
    root.dataset.theme = theme;
    root.dataset.accent = accentFromHex(s.accent_color);
    store.set("eq.theme", theme);
    store.set("eq.accent", root.dataset.accent);
    document.body.classList.toggle("no-anim", s.animations === false);
    const btn = $("#btnTheme");
    if (btn) btn.innerHTML = ic(theme === "light" ? "moon" : "sun");
  }
  const saveSettings = debounce(async () => {
    await apiPost("/v07/launcher-settings", state.settings);
  }, 250);
  const savePrefs = debounce(async () => {
    await apiPost("/reading/preferences", state.prefs);
  }, 250);
  function setSetting(k, v, quiet) {
    state.settings[k] = v;
    applyLook();
    saveSettings();
    if (!quiet) toast("设置已保存");
  }

  /* ───────────── router ───────────── */
  function currentRoute() {
    const h = decodeURIComponent((location.hash || "").replace(/^#/, ""));
    return h || (state.settings.startup_view === "library" ? "library" : "home");
  }
  async function route() {
    const r = currentRoute();
    const prev = state.route;
    state.route = r;
    closeOverlay(true);
    const base = r.split("/")[0];
    $$(".nav-item").forEach((a) => {
      const n = a.dataset.nav;
      a.classList.toggle("active", n === r || (base === "library" && n === "library" && r === "library"));
    });
    $("#topbar").classList.toggle("has-back", base === "game");
    if (prev !== r) $("#main").scrollTo({ top: 0, behavior: "instant" });
    if (base !== "home") setAmbient("");

    if (r === "wizard") {
      await renderHome();
      openWizard();
    } else if (base === "home") await renderHome();
    else if (base === "library") await renderLibrary(r.split("/")[1] || "all");
    else if (base === "game") await renderDetail(r.slice(5));
    else if (r === "detail") {
      if (!state.games.length) await loadGames();
      if (state.games[0]) location.replace(`#game/${state.games[0].id}`);
      else location.replace("#home");
      return;
    } else if (r === "study") await renderStudy();
    else if (r === "vocab") await renderVocab();
    else if (r === "manage") await renderManage();
    else if (r === "settings") await renderSettings();
    else return void location.replace("#home");
    const v = $("#view");
    v.classList.remove("enter");
    void v.offsetWidth;
    v.classList.add("enter");
    onScroll();
  }
  function go(hash) {
    if (location.hash === hash) route();
    else location.hash = hash;
  }

  function setAmbient(url) {
    const a = $("#ambient");
    if (!a) return;
    if (!url) {
      a.classList.remove("ready");
      return;
    }
    a.style.backgroundImage = `url("${url}")`;
    a.classList.add("ready");
  }

  function onScroll() {
    const st = $("#main").scrollTop;
    $("#topbar").classList.toggle("solid", st > 24);
  }

  /* ───────────── home ───────────── */
  function heroContentHtml(g) {
    const [pn, pu] = durParts(g.total_playtime_sec);
    const running = isRunning(g);
    const desc = g.metadata?.description || "尚无简介。可在详情页补充简介，或直接启动游戏，开始一段新的英语阅读。";
    return `
      <div class="eyebrow"><span class="pip"></span>${esc(platformLabel(g.platform))} · ${esc(g.adapter_tier || "D")} 级适配${running ? " · 运行中" : ""}</div>
      <h1 class="hero-title">${esc(g.name)}</h1>
      <p class="hero-desc">${esc(desc)}</p>
      <div class="stats">
        <span><b>${esc(pn)}</b>${pu}游玩</span>
        <span><b>${Number(g.launch_count || 0)}</b>次启动</span>
        <span><b>${Number(g.learning_stats?.words_queried || 0)}</b>次查词</span>
        <span>${g.last_played_at ? `上次游玩 ${esc(relTime(g.last_played_at))}` : "尚未启动"}</span>
      </div>
      <div class="hero-actions">
        <button class="btn btn-primary btn-lg" data-hero="play">${ic("play", "ic-solid ic-sm")}${running ? "回到游戏" : "立即启动"}</button>
        <button class="btn btn-glass btn-lg" data-hero="detail">详情</button>
        <button class="icon-btn lg glass ${g.favorite ? "on" : ""}" data-hero="fav" data-tip="${g.favorite ? "取消收藏" : "收藏"}" aria-label="收藏">${ic("star")}</button>
      </div>`;
  }
  function paintHeroArt(el, g, { ambient = true } = {}) {
    if (!el) return;
    const url = bgUrl(g) || coverUrl(g);
    el.classList.remove("ready", "gen");
    el.style.background = "";
    if (!url) {
      const h = hueOf(g.name);
      el.classList.add("gen");
      el.style.background = `radial-gradient(70% 90% at 78% 18%, hsl(${h} 30% 30% / .55), transparent 62%), radial-gradient(60% 70% at 40% 100%, hsl(${h + 30} 24% 22% / .45), transparent 70%)`;
      requestAnimationFrame(() => el.classList.add("ready"));
      if (ambient) setAmbient("");
      return;
    }
    const img = new Image();
    img.onload = () => {
      el.style.backgroundImage = `url("${url}")`;
      if (!bgUrl(g)) {
        el.style.backgroundPosition = "center 20%";
        el.style.filter = "blur(28px) brightness(.7) saturate(1.1)";
      } else {
        el.style.filter = "";
      }
      requestAnimationFrame(() => el.classList.add("ready"));
    };
    img.src = url;
    if (ambient) setAmbient(url);
  }
  function featuredGame() {
    const games = state.games;
    return (
      gameById(state.heroId) ||
      games.filter((g) => isRunning(g))[0] ||
      games.filter((g) => g.last_played_at).sort((a, b) => (a.last_played_at < b.last_played_at ? 1 : -1))[0] ||
      games[0]
    );
  }
  function posterHtml(g) {
    const running = isRunning(g);
    return `<div class="poster" data-gid="${esc(g.id)}" tabindex="0" role="button" aria-label="${esc(g.name)}">
      <div class="poster-art">${coverHtml(g)}<div class="veil"></div>
        <button class="fav-mark ${g.favorite ? "on" : ""}" data-act="fav" aria-label="收藏" tabindex="-1">${ic("star")}</button>
        <button class="quick-play" data-act="play" aria-label="启动 ${esc(g.name)}" tabindex="-1">${ic("play", "ic-solid")}</button>
      </div>
      <div class="poster-title">${esc(g.name)}</div>
      <div class="poster-sub">${running ? '<span class="run-dot"></span><span class="run-text">运行中</span>' : esc(durLabel(g))}</div>
    </div>`;
  }
  function wideCardHtml(g) {
    const sub = isRunning(g) ? "运行中" : g.last_played_at ? relTime(g.last_played_at) : "尚未游玩";
    return `<div class="wide" data-gid="${esc(g.id)}" tabindex="0" role="button" aria-label="${esc(g.name)}">
      <div class="wide-art">${wideHtml(g)}<div class="veil"></div>
        <button class="quick-play" data-act="play" aria-label="启动 ${esc(g.name)}" tabindex="-1">${ic("play", "ic-solid")}</button>
      </div>
      <div class="wide-meta"><div class="wide-name">${esc(g.name)}</div><div class="wide-sub">${esc(sub)}</div></div>
    </div>`;
  }

  async function renderHome() {
    await loadGames();
    const v = $("#view");
    const games = state.games;
    if (!games.length) {
      v.innerHTML = `
        <section class="hero hero-empty">
          <div class="hero-art ready gen" style="background:radial-gradient(60% 90% at 80% 10%, hsl(212 26% 26% / .55), transparent 65%)"></div>
          <div class="hero-shade"></div>
          <div class="hero-content">
            <div class="eyebrow"><span class="pip"></span>欢迎使用 EnglishQuest</div>
            <h1 class="hero-title">把你的游戏，变成英语课堂</h1>
            <p class="hero-desc">从 Steam 或本地文件夹导入视觉小说与剧情游戏。启动后自动连接文本适配器，原位查词与整句精讲随时可用。</p>
            <div class="hero-actions" style="margin-top:28px">
              <button class="btn btn-primary btn-lg" data-cmd="add">${ic("plus", "ic-sm")}添加游戏</button>
              <button class="btn btn-glass btn-lg" data-cmd="scan">扫描 Steam 库</button>
            </div>
          </div>
        </section>`;
      return;
    }
    const g = featuredGame();
    state.heroId = g.id;
    const played = games
      .filter((x) => x.last_played_at)
      .sort((a, b) => (a.last_played_at < b.last_played_at ? 1 : -1));
    const strip = (played.length ? played : games).slice(0, 8);
    v.innerHTML = `
      <section class="hero" id="hero">
        <div class="hero-art" id="heroArt"></div>
        <div class="hero-shade"></div>
        <div class="hero-content" id="heroContent">${heroContentHtml(g)}</div>
      </section>
      <section class="section" style="margin-top:12px">
        <div class="sec-head">
          <h2 class="sec-title">${played.length ? "最近游玩" : "从这里开始"}</h2>
          <a class="link" href="#library/recent">查看全部${ic("chev-r", "ic-xs")}</a>
        </div>
        <div class="strip">${strip.map(wideCardHtml).join("")}</div>
      </section>
      <section class="section" style="padding-bottom:96px">
        <div class="sec-head">
          <h2 class="sec-title">全部游戏<span class="sec-note num">${games.length}</span></h2>
          <a class="link" href="#library">在游戏库中浏览${ic("chev-r", "ic-xs")}</a>
        </div>
        <div class="posters ${posterSizeClass()}">${games.map(posterHtml).join("")}</div>
      </section>`;
    paintHeroArt($("#heroArt"), g);
  }
  function posterSizeClass() {
    const s = state.settings.card_size;
    return s === "small" ? "size-s" : s === "large" ? "size-l" : "";
  }

  let heroHoverTimer = null;
  function previewHero(gid) {
    clearTimeout(heroHoverTimer);
    heroHoverTimer = setTimeout(() => {
      const hero = $("#hero");
      if (!hero || state.heroId === gid) return;
      if ($("#main").scrollTop > hero.offsetHeight * 0.55) return;
      const g = gameById(gid);
      if (!g) return;
      state.heroId = gid;
      const c = $("#heroContent");
      const art = $("#heroArt");
      c.style.transition = "opacity .25s";
      c.style.opacity = "0";
      art.classList.remove("ready");
      setTimeout(() => {
        c.innerHTML = heroContentHtml(g);
        c.style.opacity = "1";
        paintHeroArt(art, g);
      }, 260);
    }, 420);
  }

  /* ───────────── library ───────────── */
  const LIB_TITLES = { all: "我的游戏", recent: "最近游玩", favorite: "收藏" };
  async function renderLibrary(filter) {
    if (!LIB_TITLES[filter]) filter = "all";
    const [d] = await Promise.all([
      apiGet(`/v07/games?filter=${encodeURIComponent(filter)}&q=${encodeURIComponent(state.q)}`),
      state.games.length ? null : loadGames(),
    ]);
    const list = (d && d.games) || [];
    if (d && d.running) state.running = d.running;
    const total = list.reduce((s, g) => s + Number(g.total_playtime_sec || 0), 0);
    const [tn, tu] = durParts(total);
    const mode = state.settings.view_mode === "list" ? "list" : "grid";
    const size = state.settings.card_size || "medium";
    const title = state.q ? `搜索“${state.q}”` : LIB_TITLES[filter];
    const sub = list.length ? `${list.length} 款游戏 · 共游玩 ${tn} ${tu}` : "";
    let body;
    if (!list.length) {
      const msg = state.q
        ? ["没有匹配的游戏", "换个关键词试试，或清除搜索查看全部游戏。"]
        : filter === "recent"
          ? ["还没有游玩记录", "从游戏库启动一款游戏，它会出现在这里。"]
          : filter === "favorite"
            ? ["还没有收藏的游戏", "在海报或详情页点亮星标，把常玩的游戏放在手边。"]
            : ["游戏库是空的", "扫描 Steam 库，或手动添加一款游戏。"];
      body = `<div class="empty"><div class="empty-mark">${ic(filter === "favorite" ? "star" : filter === "recent" ? "clock" : "grid", "ic-lg")}</div>
        <div class="empty-title">${msg[0]}</div><p>${msg[1]}</p>
        ${filter === "all" && !state.q ? `<button class="btn btn-primary btn-sm" data-cmd="add">${ic("plus", "ic-sm")}添加游戏</button>` : ""}</div>`;
    } else if (mode === "list") {
      body = `<div class="rows"><div class="row-head"><span></span><span>名称</span><span>平台</span><span>游玩时长</span><span>上次游玩</span><span></span></div>
        ${list
          .map(
            (g) => `<div class="row" data-gid="${esc(g.id)}" tabindex="0" role="button">
            <div class="row-thumb">${coverHtml(g)}</div>
            <div style="min-width:0"><div class="row-name">${esc(g.name)}</div><div class="row-path">${esc(g.metadata?.developer || g.install_dir || "")}</div></div>
            <div class="row-cell">${esc(platformLabel(g.platform))}</div>
            <div class="row-cell">${isRunning(g) ? '<span class="run-text">运行中</span>' : esc(durLabel(g))}</div>
            <div class="row-cell">${esc(relTime(g.last_played_at) || "—")}</div>
            <button class="icon-btn round" data-act="play" data-tip="启动" aria-label="启动">${ic("play", "ic-solid ic-sm")}</button>
          </div>`
          )
          .join("")}</div>`;
    } else {
      body = `<div class="posters ${posterSizeClass()}">${list.map(posterHtml).join("")}</div>`;
    }
    $("#view").innerHTML = `<div class="page">
      <div class="page-head"><div><h1 class="page-title">${esc(title)}</h1>${sub ? `<p class="page-sub num">${sub}</p>` : ""}</div></div>
      <div class="toolbar">
        <div class="seg" role="tablist">
          ${Object.entries(LIB_TITLES)
            .map(([k, t]) => `<button class="${k === filter ? "on" : ""}" data-lib="${k}">${k === "all" ? "全部" : t}</button>`)
            .join("")}
        </div>
        <div class="toolbar-r">
          ${mode === "grid" ? `<div class="seg">${[["small", "小"], ["medium", "中"], ["large", "大"]].map(([k, t]) => `<button class="${k === size ? "on" : ""}" data-size="${k}">${t}</button>`).join("")}</div>` : ""}
          <div class="seg icons">
            <button class="${mode === "grid" ? "on" : ""}" data-mode="grid" aria-label="网格">${ic("grid", "ic-sm")}</button>
            <button class="${mode === "list" ? "on" : ""}" data-mode="list" aria-label="列表">${ic("list", "ic-sm")}</button>
          </div>
        </div>
      </div>
      ${body}
    </div>`;
  }

  /* ───────────── detail ───────────── */
  async function renderDetail(gid) {
    const [g] = await Promise.all([apiGet(`/v07/game/${encodeURIComponent(gid)}`), loadFavorites(), state.games.length ? null : loadGames()]);
    if (!g || g.error) {
      toast("未找到该游戏", "info");
      return void location.replace("#library");
    }
    const idx = state.games.findIndex((x) => x.id === g.id);
    if (idx >= 0) state.games[idx] = g;
    const m = g.metadata || {};
    const lp = g.launch_profile || {};
    const tp = g.translation_profile || {};
    const options = (items, value) => items.map(([key, label]) =>
      `<option value="${key}"${key === value ? " selected" : ""}>${label}</option>`
    ).join("");
    const running = isRunning(g);
    const favs = favoritesFor(g);
    const [pn, pu] = durParts(g.total_playtime_sec);
    const [sn, su] = durParts(g.learning_stats?.total_study_sec);
    const tier = g.adapter_tier || "D";
    const ad = g.adapter_info || null;
    const word = (f) => new RegExp(`\\b(${String(f.word).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})\\b`, "i");
    const metaRows = [
      ["平台", `${platformLabel(g.platform)}${g.app_id ? ` · AppID ${g.app_id}` : ""}`],
      ["开发商", m.developer || "—"],
      ["发行商", m.publisher || "—"],
      ["类型", m.genres ? m.genres.split(/\s*,\s*/).join(" · ") : "—"],
      ["发行日期", m.release_date || "—"],
      ["适配等级", `${tier} · ${ad?.tier_label || TIERS[tier]?.name || ""}`],
      ["文本引擎", ad?.engine_name || "待检测（通用回退）"],
      ["Hook 支持", ad?.hook_support_label || "未配置专有 Hook（非原生 Hook）"],
      ["OCR 回退", ad?.ocr_fallback_label || "变更门控 ROI OCR 备用"],
      ["坐标定位能力", ad?.coordinate_capability_label || "独立阅读与分析面板"],
      [
        "状态",
        running
          ? '<span class="state-ok">运行中</span>'
          : g.exe_exists
            ? '<span class="state-ok">就绪</span>'
            : '<span class="state-warn">未找到可执行文件</span>',
        true,
      ],
      ["启动参数", lp.args || "—"],
      ["封面来源", PROVIDERS[g.artwork?.cover?.provider] || (coverUrl(g) ? "本地缓存" : "自动排版封面")],
      ["安装位置", g.install_dir || g.exe_path || "—", false, true],
    ];
    $("#view").innerHTML = `<div class="detail">
      <div class="d-hero"><div class="hero-art" id="dArt"></div><div class="hero-shade"></div></div>
      <div class="d-head">
        <div class="d-cover">${coverHtml(g)}</div>
        <div class="d-info">
          <div class="eyebrow"><span class="pip"></span>${esc(platformLabel(g.platform))} · ${esc(tier)} 级适配${running ? " · 运行中" : ""}</div>
          <h1 class="d-title">${esc(g.name)}</h1>
          <div class="stats">
            <span><b>${esc(pn)}</b>${pu}游玩</span>
            <span><b>${Number(g.launch_count || 0)}</b>次启动</span>
            <span>${g.last_played_at ? `上次游玩 ${esc(relTime(g.last_played_at))}` : "尚未启动"}</span>
          </div>
          <div class="d-actions">
            <button class="btn btn-primary btn-lg" data-d="play">${ic("play", "ic-solid ic-sm")}${running ? "回到游戏" : "立即启动"}</button>
            <button class="btn btn-glass btn-lg" data-d="plain">仅启动游戏</button>
            <span class="spacer"></span>
            <button class="icon-btn lg glass ${g.favorite ? "on" : ""}" data-d="fav" data-tip="${g.favorite ? "取消收藏" : "收藏"}" aria-label="收藏">${ic("star")}</button>
            <button class="icon-btn lg glass" data-d="art" data-tip="更换封面与背景" aria-label="更换封面">${ic("image")}</button>
            <button class="icon-btn lg glass" data-d="edit" data-tip="编辑信息" aria-label="编辑信息">${ic("pen")}</button>
            <button class="icon-btn lg glass" data-d="remove" data-tip="从游戏库移除" aria-label="移除">${ic("trash")}</button>
          </div>
        </div>
      </div>
      <div class="d-body">
        <div>
          <section class="d-block"><h2 class="d-label">简介</h2><p class="prose">${esc(m.description || "暂无简介。点击右上方的编辑按钮补充简介、开发商与发行信息。")}</p></section>
          <section class="d-block"><h2 class="d-label">游玩与学习</h2>
            <div class="figures">
              <div><div class="figure-v">${esc(pn)}<small>${pu}</small></div><div class="figure-k">游玩时长</div></div>
              <div><div class="figure-v">${esc(sn)}<small>${su}</small></div><div class="figure-k">学习时长</div></div>
              <div><div class="figure-v">${Number(g.learning_stats?.words_queried || 0)}</div><div class="figure-k">查词次数</div></div>
              <div><div class="figure-v">${favs.length}</div><div class="figure-k">收藏例句</div></div>
            </div>
          </section>
          <section class="d-block"><h2 class="d-label">收藏例句${favs.length ? ` <span class="muted num">${favs.length}</span>` : ""}</h2>
            ${
              favs.length
                ? `<div class="quotes">${favs
                    .slice(0, 6)
                    .map(
                      (f) => `<div class="quote"><div class="quote-word">${esc(f.word)}</div>
                      <div class="quote-text">${esc(String(f.sentence || "").replace(/\s*\n\s*/g, " ")).replace(word(f), "<mark>$1</mark>")}</div></div>`
                    )
                    .join("")}</div>
                  ${favs.length > 6 ? `<a class="link" href="#vocab" style="margin-top:14px">在词库中查看全部 ${favs.length} 条${ic("chev-r", "ic-xs")}</a>` : ""}`
                : '<p class="muted" style="font-size:13.5px">游玩时在悬浮窗中收藏的单词与例句会出现在这里。</p>'
            }
          </section>
        </div>
        <aside><h2 class="d-label">信息</h2>
          <dl class="meta-list">${metaRows
            .map(([k, val, raw, mono]) => `<div class="meta-row"><dt>${k}</dt><dd class="${mono ? "mono" : ""}">${raw ? val : esc(val)}</dd></div>`)
            .join("")}</dl>
          <form id="gameTranslationProfile">
            <h2 class="d-label">游戏翻译</h2>
            <label>对白语言 <select class="field" name="language">${options(
              [["auto", "自动识别"], ["en", "英文"], ["ja", "日文"]], tp.language || "auto"
            )}</select></label>
            <label>首选模型 <select class="field" name="model_preference">${options(
              [["auto", "自动选择"], ["hy-mt3-1.8b", "Hy-MT3 1.8B"], ["sakura-7b", "Sakura 7B"], ["hy-mt2-1.8b", "Hy-MT2 1.8B"], ["legacy", "原有离线引擎"]], tp.model_preference || "auto"
            )}</select></label>
            <button type="submit" class="btn btn-quiet btn-sm">保存</button>
          </form>
        </aside>
      </div>
    </div>`;
    state.detail = g;
    paintHeroArt($("#dArt"), g, { ambient: false });
    $("#gameTranslationProfile").onsubmit = async (event) => {
      event.preventDefault();
      const profile = Object.fromEntries(new FormData(event.currentTarget));
      const result = await apiPost("/v08/game/translation-profile", { id: g.id, ...profile });
      toast(result.error || "已保存游戏翻译设置", "info");
    };
  }

  /* ───────────── game actions ───────────── */
  async function launch(gid, learning = true) {
    const g = gameById(gid) || state.detail;
    if (!gid) return;
    toast(`正在启动 ${g ? g.name : "游戏"}…`, "play");
    const r = await apiPost("/v07/game/launch", { id: gid, enable_learning: learning });
    if (r.ok) toast(r.notice || "游戏已启动");
    else toast(r.error || "启动失败，请检查游戏路径", "info");
    await sleep(1200);
    await loadGames();
    pollStatus();
  }
  async function toggleFav(gid) {
    const g = gameById(gid) || (state.detail && state.detail.id === gid ? state.detail : null);
    if (!g) return;
    const next = !g.favorite;
    const r = await apiPost("/v07/game/favorite", { id: gid, favorite: next });
    if (r.error) return toast(r.error, "info");
    g.favorite = next;
    if (state.detail && state.detail.id === gid) state.detail.favorite = next;
    $$(`[data-gid="${CSS.escape(gid)}"] .fav-mark`).forEach((b) => b.classList.toggle("on", next));
    const fb = $('[data-hero="fav"]') || $('[data-d="fav"]');
    if (fb && (state.heroId === gid || (state.detail && state.detail.id === gid))) {
      fb.classList.toggle("on", next);
      fb.dataset.tip = next ? "取消收藏" : "收藏";
    }
    toast(next ? "已加入收藏" : "已取消收藏", "star");
    if (state.route === "library/favorite") renderLibrary("favorite");
  }
  function gamePayload(g, over = {}) {
    const lp = g.launch_profile || {};
    return {
      id: g.id,
      name: g.name,
      exe_path: g.exe_path,
      install_dir: g.install_dir,
      platform: g.platform,
      app_id: g.app_id,
      adapter_id: g.adapter_id,
      adapter_tier: g.adapter_tier,
      args: lp.args || "",
      working_dir: lp.working_dir || g.install_dir || "",
      enable_learning: lp.enable_learning !== 0 && lp.enable_learning !== false,
      auto_attach_adapter: lp.auto_attach_adapter !== 0 && lp.auto_attach_adapter !== false,
      ...over,
    };
  }

  /* Auto artwork: Steam AppID → Steam CDN → F-drive cache (once per session per game) */
  let artBusy = false;
  const artTried = new Set();
  async function autoArtwork() {
    if (artBusy) return;
    artBusy = true;
    let changed = false;
    try {
      for (const g of state.games.slice()) {
        if (!/^\d+$/.test(String(g.app_id || ""))) continue;
        const need = ["cover", "background"].filter((k) => !g.artwork?.[k]?.url);
        if (!need.length || artTried.has(g.id)) continue;
        artTried.add(g.id);
        const r = await apiPost("/v07/metadata/search", { name: g.name, app_id: g.app_id });
        for (const kind of need) {
          const c = (r.candidates || []).find((x) => x.kind === kind);
          if (!c) continue;
          const res = await apiPost("/v07/artwork/apply", {
            game_id: g.id,
            kind,
            url: c.url,
            provider: c.provider,
            confidence: c.confidence,
            is_manual: false,
          });
          if (res.applied) changed = true;
        }
      }
    } finally {
      artBusy = false;
    }
    if (changed) {
      await loadGames();
      const base = state.route.split("/")[0];
      if (["home", "library", "manage"].includes(base) && !$("#overlay").classList.contains("open")) route();
    }
  }

  /* ───────────── study ───────────── */
  const SOURCE_LABEL = { local_nlp: "本地分析", local_contextual: "本地上下文分析", ai_validated: "AI 校验" };
  const CONF_LABEL = { high: "高", medium: "中", low: "低" };
  function cleanLine(s) {
    return String(s || "")
      .replace(/^[\s`'.]+/, "")
      .replace(/[\s`']+$/, "")
      .replace(/\s*\n\s*/g, " ");
  }
  async function renderStudy() {
    if (!state.overview.recent_dialogues) state.overview = (await apiGet("/v06/overview")) || {};
    const st = state.study;
    const recent = (state.overview.recent_dialogues || []).map((d) => cleanLine(d.sentence)).filter(Boolean).slice(0, 4);
    $("#view").innerHTML = `<div class="page">
      <div class="page-head"><div><h1 class="page-title">精讲</h1>
        <p class="page-sub">把游戏里的一句话拆开读懂：译文、主干、语法结构、成因与学习提示。</p></div></div>
      <div class="composer">
        <textarea id="stInput" rows="2" spellcheck="false" placeholder="粘贴或输入一句英文…">${esc(st.sentence)}</textarea>
        <div class="composer-bar">
          <input class="sel-input" id="stSel" value="${esc(st.selection)}" placeholder="聚焦短语（可选）· 也可以在下方句子中拖选" spellcheck="false" />
          <button class="btn btn-primary btn-sm" id="stGo">分析<span class="muted" style="color:inherit;opacity:.5;font-weight:400">Ctrl ↵</span></button>
        </div>
      </div>
      <div class="picks">
        <span>示例</span>
        <button class="pick" data-pick="I couldn't help but wonder what she was thinking." data-psel="couldn't help but wonder">couldn't help but wonder</button>
        <button class="pick" data-pick="I look forward to seeing you." data-psel="look forward to">look forward to</button>
        ${recent.length ? `<span style="margin-left:10px">最近对白</span>${recent.map((s) => `<button class="pick" data-pick="${esc(s)}" data-psel="" title="${esc(s)}">${esc(s)}</button>`).join("")}` : ""}
      </div>
      <div id="stOut"><div class="loading">正在分析…</div></div>
    </div>`;
    if (st.res && st.res.sentence === st.sentence && st.res.selection === st.selection) paintAnalysis();
    else runAnalysis();
  }
  async function runAnalysis() {
    const st = state.study;
    const out = $("#stOut");
    if (!st.sentence.trim()) {
      out.innerHTML = '<div class="empty"><div class="empty-mark">' + ic("book", "ic-lg") + '</div><div class="empty-title">输入一句英文开始精讲</div><p>可以从游戏对白中复制，或点选上方的示例与最近对白。</p></div>';
      return;
    }
    if (out && !st.res) out.innerHTML = '<div class="loading">正在分析…</div>';
    const res = await apiPost("/v06/analyze", { sentence: st.sentence, selection: st.selection });
    if (res.error || !res.tokens) {
      if (out) out.innerHTML = `<div class="empty"><div class="empty-title">暂时无法分析</div><p>${esc(res.error || "请稍后重试")}</p></div>`;
      return;
    }
    st.res = res;
    st.focus = -1;
    if (state.route === "study") paintAnalysis();
  }
  function rangeOf(sentence, part) {
    if (!part) return null;
    const i = sentence.indexOf(part);
    if (i < 0) {
      const j = sentence.toLowerCase().indexOf(String(part).toLowerCase());
      return j < 0 ? null : [j, j + part.length];
    }
    return [i, i + part.length];
  }
  function gramColor(cat) {
    const c = String(cat || "");
    if (/从句/.test(c)) return "var(--r-clause)";
    if (/固定|搭配|短语|习语|句型/.test(c)) return "var(--r-pred)";
    if (/时态|语态|情态/.test(c)) return "var(--r-subj)";
    if (/非谓语|分词|不定式/.test(c)) return "var(--r-obj)";
    return "var(--r-mod)";
  }
  function splitLead(s) {
    const m = String(s).match(/^(.{2,40}?)[：:](.+)$/);
    return m ? `<b style="color:var(--t1);font-weight:600">${esc(m[1])}</b>：${esc(m[2])}` : esc(s);
  }
  function paintAnalysis() {
    const st = state.study;
    const res = st.res;
    const out = $("#stOut");
    if (!out || !res) return;
    const s = res.sentence;
    const sk = res.skeleton || {};
    const ranges = {
      subj: rangeOf(s, sk.subject),
      pred: rangeOf(s, sk.predicate),
      obj: rangeOf(s, sk.object_or_predicative),
    };
    const inR = (t, r) => r && t.start >= r[0] && t.end <= r[1];
    let html = "";
    let pos = 0;
    (res.tokens || []).forEach((t, i) => {
      if (t.start > pos) html += esc(s.slice(pos, t.start));
      const role = inR(t, ranges.subj) ? "r-subj" : inR(t, ranges.pred) ? "r-pred" : inR(t, ranges.obj) ? "r-obj" : "";
      const sel = res.selection_end > res.selection_start && t.start >= res.selection_start && t.end <= res.selection_end;
      html += `<span class="tok ${role} ${sel ? "sel" : ""} ${st.focus === i ? "focus" : ""}" data-i="${i}">${esc(s.slice(t.start, t.end))}</span>`;
      pos = t.end;
    });
    html += esc(s.slice(pos));
    const ph = res.phrase;
    const gram = res.grammar_structures || [];
    out.innerHTML = `<div class="reader">
      <div>
        <div class="reading" id="reading">${html}</div>
        <div class="legend">
          <span><i style="--c:var(--r-subj)"></i>主语</span>
          <span><i style="--c:var(--r-pred)"></i>谓语</span>
          <span><i style="--c:var(--r-obj)"></i>宾语 / 表语</span>
          <span><i style="--c:var(--accent);height:8px;opacity:.5;border-radius:2px"></i>聚焦短语</span>
          <span class="muted">单击查看逐词释义 · 拖选重新聚焦 · 双击单词精讲</span>
        </div>
        <section class="step"><div class="step-no">01</div><div>
          <div class="step-k">整句译文</div>
          <p class="translation">${esc(res.translation || "—")}</p>
          <div class="step-meta">${[res.tense_voice, `置信度 ${CONF_LABEL[res.confidence] || res.confidence || "—"}`, SOURCE_LABEL[res.source_layer] || res.source_layer].filter(Boolean).map(esc).join('<span class="dot-sep"></span>')}</div>
        </div></section>
        <section class="step"><div class="step-no">02</div><div>
          <div class="step-k">句子主干</div>
          <div class="skeleton">
            <div class="sk-col" style="--c:var(--r-subj)"><div class="sk-k">主语</div><div class="sk-v">${esc(sk.subject || "—")}</div></div>
            <div class="sk-col" style="--c:var(--r-pred)"><div class="sk-k">谓语</div><div class="sk-v">${esc(sk.predicate || "—")}</div></div>
            <div class="sk-col" style="--c:var(--r-obj)"><div class="sk-k">宾语 / 表语</div><div class="sk-v">${esc(sk.object_or_predicative || "—")}</div></div>
          </div>
          <div class="sk-pattern">句型：${esc(sk.pattern_type || "—")}${sk.extras ? `<span class="dot-sep"></span>${esc(sk.extras)}` : ""}</div>
        </div></section>
        <section class="step"><div class="step-no">03</div><div>
          <div class="step-k">语法结构</div>
          ${
            gram.length
              ? `<div class="gram">${gram
                  .map(
                    (x) => `<div class="gram-item" style="--c:${gramColor(x.category)}">
                      <div class="gram-top"><span class="gram-span">${esc(x.span)}</span><span class="gram-label">${esc(x.label)}</span></div>
                      <div class="gram-exp">${esc(x.explanation)}</div></div>`
                  )
                  .join("")}</div>`
              : '<p class="muted">这是一个结构简单的句子，没有需要特别标注的语法点。</p>'
          }
        </div></section>
        <section class="step"><div class="step-no">04</div><div>
          <div class="step-k">为什么这样写</div>
          ${(res.key_grammar_notes || []).length ? `<ol class="why">${res.key_grammar_notes.map((n) => `<li>${splitLead(n)}</li>`).join("")}</ol>` : '<p class="muted">—</p>'}
        </div></section>
        <section class="step"><div class="step-no">05</div><div>
          <div class="step-k">学习提示</div>
          ${(res.study_tips || []).length ? `<ul class="why tips">${res.study_tips.map((n) => `<li>${splitLead(n)}</li>`).join("")}</ul>` : '<p class="muted">—</p>'}
        </div></section>
      </div>
      <aside class="aside" id="stAside">
        ${st.focus >= 0 ? `<div class="panel" id="tokPanel">${tokenPanelHtml()}</div>` : ""}
        ${
          ph
            ? `<div class="panel">
            <div class="panel-k"><span>${esc(ph.phrase_type || "短语")}</span>${ph.verified ? `<span class="verified">${ic("check", "ic-xs")}已校验</span>` : ""}</div>
            <div class="panel-word">${esc(ph.text)}</div>
            <div class="panel-mean">${esc(ph.overall_meaning || "")}</div>
            ${ph.grammar_note ? `<p class="panel-note">${esc(ph.grammar_note)}</p>` : ""}
            ${ph.example ? `<div class="panel-ex">${esc(ph.example)}</div>` : ""}
            ${
              (ph.breakdown || []).length > 1
                ? `<div class="breakdown">${ph.breakdown
                    .map(
                      (b) => `<div class="bd-row" data-bstart="${b.start}"><div><div class="bd-w">${esc(b.word)}</div><div class="bd-p">${esc(b.phonetic || "")}</div></div>
                      <div class="bd-m">${esc(b.contextual_note || b.meaning || "")}</div></div>`
                    )
                    .join("")}</div>`
                : ""
            }
          </div>`
            : ""
        }
        ${st.focus < 0 ? `<div class="panel" id="tokPanel">${tokenPanelHtml()}</div>` : ""}
      </aside>
    </div>`;
  }
  function tokenPanelHtml() {
    const st = state.study;
    const t = st.res && st.res.tokens ? st.res.tokens[st.focus] : null;
    if (!t) {
      return `<div class="panel-k"><span>逐词</span></div><p class="panel-note">单击句中任意单词，查看它的读音、词性与在本句中的含义。</p>
        ${st.res && st.res.context_note ? `<div class="panel-ex" style="font-style:normal;font-family:var(--font)">${esc(st.res.context_note)}</div>` : ""}`;
    }
    return `<div class="panel-k"><span>逐词 · ${esc(t.role || t.pos || "")}</span><span class="num">${st.focus + 1} / ${st.res.tokens.length}</span></div>
      <div class="panel-word">${esc(t.word)}</div>
      <div class="panel-phon">${esc([t.phonetic, t.lemma && t.lemma !== t.word.toLowerCase() ? `原形 ${t.lemma}` : "", t.pos].filter(Boolean).join("  ·  "))}</div>
      <div class="panel-mean">${esc(t.meaning || "暂无词典释义")}</div>
      ${t.contextual_note ? `<p class="panel-note">${esc(t.contextual_note)}</p>` : ""}`;
  }
  function focusToken(i) {
    const st = state.study;
    st.focus = i;
    paintAnalysis();
  }
  function initReaderDrag() {
    let start = -1;
    let moved = false;
    document.addEventListener("mousedown", (e) => {
      const t = e.target.closest("#reading .tok");
      if (!t || e.button !== 0) return;
      start = Number(t.dataset.i);
      moved = false;
    });
    document.addEventListener("mouseover", (e) => {
      if (start < 0) return;
      const t = e.target.closest("#reading .tok");
      if (!t) return;
      const i = Number(t.dataset.i);
      if (i !== start) moved = true;
      const [a, b] = [Math.min(start, i), Math.max(start, i)];
      $$("#reading .tok").forEach((el) => {
        const k = Number(el.dataset.i);
        el.classList.toggle("sel", moved && k >= a && k <= b);
      });
    });
    document.addEventListener("mouseup", (e) => {
      if (start < 0) return;
      const t = e.target.closest("#reading .tok");
      const st = state.study;
      const i = t ? Number(t.dataset.i) : start;
      const s0 = start;
      start = -1;
      if (!moved || i === s0) {
        focusToken(i);
        return;
      }
      const toks = st.res.tokens;
      const a = toks[Math.min(s0, i)];
      const b = toks[Math.max(s0, i)];
      st.selection = st.sentence.slice(a.start, b.end);
      const sel = $("#stSel");
      if (sel) sel.value = st.selection;
      runAnalysis();
    });
    document.addEventListener("dblclick", (e) => {
      const t = e.target.closest("#reading .tok");
      if (!t) return;
      const st = state.study;
      st.selection = t.textContent;
      $("#stSel").value = st.selection;
      runAnalysis();
    });
  }

  /* ───────────── vocabulary ───────────── */
  const REVIEW_LABEL = { new: "新词", learning: "学习中", known: "已掌握" };
  const lookupCache = new Map();
  async function renderVocab() {
    const [fav, words, sents] = await Promise.all([
      loadFavorites(true),
      apiGet("/qa/study"),
      apiGet("/reading/sentences"),
    ]);
    state.words = Array.isArray(words) ? words : [];
    state.sentences = Array.isArray(sents) ? sents : [];
    paintVocab();
  }
  function vocabItems() {
    const vs = state.vocab;
    let items;
    if (vs.tab === "fav") items = state.favorites.map((f) => ({ ...f, kind: "fav" }));
    else if (vs.tab === "words") items = state.words.map((w) => ({ ...w, kind: "word", review: w.state }));
    else
      items = state.sentences.map((r) => ({
        kind: "sent",
        word: "",
        sentence: r.sentence || r.text || "",
        translation: r.translation || "",
        game: r.game || "",
      }));
    if (vs.game) items = items.filter((x) => (x.game || "") === vs.game);
    if (vs.q) {
      const q = vs.q.toLowerCase();
      items = items.filter((x) => `${x.word || ""} ${x.sentence || ""}`.toLowerCase().includes(q));
    }
    return items;
  }
  function markWord(sentence, word) {
    const s = esc(String(sentence || "").replace(/\s*\n\s*/g, " "));
    if (!word) return s;
    const w = esc(word).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return s.replace(new RegExp(`(^|[^A-Za-z])(${w})(?=[^A-Za-z]|$)`, "i"), "$1<mark>$2</mark>");
  }
  function paintVocab() {
    const vs = state.vocab;
    const fav = state.favorites;
    const games = [...new Set([...fav, ...state.words].map((x) => x.game).filter(Boolean))];
    const items = vocabItems();
    if (vs.sel >= items.length) vs.sel = 0;
    const tabs = [
      ["fav", "收藏例句", fav.length],
      ["words", "查询词汇", state.words.length],
      ["sent", "收藏句子", state.sentences.length],
    ];
    const list = items.length
      ? items
          .slice(0, 300)
          .map((x, i) => {
            if (x.kind === "word")
              return `<div class="entry ${i === vs.sel ? "on" : ""}" data-entry="${i}"><div style="min-width:0"><div class="entry-word">${esc(x.word)}</div>
                <div class="entry-sent">${esc(x.meaning || (x.sentence ? String(x.sentence) : "在游戏中查询过的词汇"))}</div></div>
                <div class="entry-side">查询 ${Number(x.queries || 0)} 次<br>${esc(REVIEW_LABEL[x.review] || x.review || "")}</div></div>`;
            if (x.kind === "sent")
              return `<div class="entry ${i === vs.sel ? "on" : ""}" data-entry="${i}"><div style="min-width:0"><div class="entry-sent" style="color:var(--t1)">${esc(x.sentence)}</div>
                <div class="entry-sent">${esc(x.translation)}</div></div><div class="entry-side">${esc(x.game || "")}</div></div>`;
            return `<div class="entry ${i === vs.sel ? "on" : ""}" data-entry="${i}"><div style="min-width:0"><div class="entry-word">${esc(x.word)}</div>
              <div class="entry-sent">${markWord(x.sentence, x.word)}</div></div>
              <div class="entry-side">${esc(x.game || "")}<br>查询 ${Number(x.queries || 0)} 次</div></div>`;
          })
          .join("")
      : `<div class="empty"><div class="empty-mark">${ic("words", "ic-lg")}</div><div class="empty-title">${vs.q ? "没有匹配的记录" : "这里还是空的"}</div>
          <p>${vs.tab === "sent" ? "在游戏悬浮窗中点击「收藏句子」，整句会和译文一起保存在这里。" : "游戏中查询和收藏的内容会自动汇总到词库。"}</p></div>`;
    $("#view").innerHTML = `<div class="page">
      <div class="page-head"><div><h1 class="page-title">词库</h1>
        <p class="page-sub num">${fav.length} 条收藏例句 · ${state.words.length} 个查询词汇 · 来自 ${games.length} 款游戏</p></div></div>
      <div class="toolbar">
        <div class="seg">${tabs.map(([k, t, n]) => `<button class="${vs.tab === k ? "on" : ""}" data-vtab="${k}">${t}<span class="num" style="opacity:.55">${n}</span></button>`).join("")}</div>
        <label class="mini-search">${ic("search", "ic-xs")}<input id="vq" placeholder="筛选单词或例句" value="${esc(vs.q)}" spellcheck="false" /></label>
      </div>
      <div class="vocab">
        <div>
          ${games.length > 1 ? `<div class="chips" style="margin-bottom:14px"><button class="chip ${vs.game ? "" : "on"}" data-vgame="">全部游戏</button>${games.map((g) => `<button class="chip ${vs.game === g ? "on" : ""}" data-vgame="${esc(g)}">${esc(g)}</button>`).join("")}</div>` : ""}
          <div class="entries">${list}</div>
        </div>
        <aside class="aside" id="vDetail"></aside>
      </div>
    </div>`;
    paintVocabDetail(items[vs.sel]);
  }
  async function paintVocabDetail(x) {
    const box = $("#vDetail");
    if (!box) return;
    if (!x) {
      box.innerHTML = "";
      return;
    }
    const sentence = cleanLine(x.sentence || "") || x.word;
    const word = x.word || "";
    box.innerHTML = `<div class="panel">
      <div class="panel-k"><span>${x.kind === "sent" ? "收藏句子" : x.kind === "word" ? "查询词汇" : "收藏例句"}</span><span>${esc(REVIEW_LABEL[x.review] || "")}</span></div>
      ${word ? `<div class="e-word">${esc(word)}</div><div class="panel-phon" id="vPhon">&nbsp;</div><div class="panel-mean" id="vMean"><span class="muted">正在查询释义…</span></div>` : ""}
      ${x.sentence ? `<div class="e-context">${markWord(x.sentence, word)}</div>` : ""}
      ${x.translation ? `<p class="panel-note">${esc(x.translation)}</p>` : ""}
      <div class="e-src">${[x.game, x.queries ? `查询 ${x.queries} 次` : ""].filter(Boolean).map(esc).join('<span class="dot-sep"></span>')}</div>
      <button class="btn btn-quiet btn-sm" data-vstudy="1">${ic("book", "ic-sm")}在精讲中分析这句</button>
    </div>`;
    box.querySelector("[data-vstudy]").addEventListener("click", () => {
      state.study.sentence = sentence;
      state.study.selection = word;
      state.study.res = null;
      go("#study");
    });
    if (!word) return;
    const key = `${sentence}|${word}`;
    let info = lookupCache.get(key);
    if (!info) {
      const res = await apiPost("/v06/analyze", { sentence, selection: word });
      const lw = word.toLowerCase();
      const tok = (res.tokens || []).find((t) => t.word.toLowerCase() === lw || t.lemma === lw);
      info = res.phrase && res.phrase.text.toLowerCase() === lw && word.includes(" ")
        ? { mean: res.phrase.overall_meaning, phon: res.phrase.phrase_type, note: res.phrase.grammar_note }
        : tok
          ? { mean: tok.meaning, phon: [tok.phonetic, tok.pos].filter(Boolean).join("  ·  "), note: tok.contextual_note }
          : { mean: "", phon: "", note: "" };
      lookupCache.set(key, info);
    }
    const m = $("#vMean");
    if (!m) return;
    m.textContent = info.mean || "暂无词典释义";
    $("#vPhon").textContent = info.phon || " ";
    if (info.note) m.insertAdjacentHTML("afterend", `<p class="panel-note">${esc(info.note)}</p>`);
  }

  /* ───────────── manage ───────────── */
  async function renderManage() {
    const [adapters] = await Promise.all([apiGet("/v06/adapters"), loadGames()]);
    const list = Array.isArray(adapters) ? adapters : [];
    $("#view").innerHTML = `<div class="page">
      <div class="page-head"><div><h1 class="page-title">游戏管理</h1>
        <p class="page-sub">管理游戏库条目、文本适配器与本地封面缓存。移除条目不会删除游戏文件或学习记录。</p></div>
        <div class="toolbar-r">
          <button class="btn btn-quiet btn-sm" data-cmd="cleanup">${ic("trash", "ic-sm")}清理封面缓存</button>
          <button class="btn btn-primary btn-sm" data-cmd="add">${ic("plus", "ic-sm")}添加游戏</button>
        </div>
      </div>
      <section>
        <div class="sec-head"><h2 class="sec-title">游戏库<span class="sec-note num">${state.games.length}</span></h2></div>
        ${
          state.games.length
            ? `<div class="rows"><div class="row-head manage-row"><span></span><span>名称</span><span>平台</span><span>适配等级</span><span></span></div>
          ${state.games
            .map(
              (g) => `<div class="row manage-row" data-gid="${esc(g.id)}" tabindex="0" role="button">
              <div class="row-thumb">${coverHtml(g)}</div>
              <div style="min-width:0"><div class="row-name">${esc(g.name)}</div><div class="row-path">${esc(g.exe_path || "未设置可执行文件")}</div></div>
              <div class="row-cell">${esc(platformLabel(g.platform))}${g.app_id ? ` · ${esc(g.app_id)}` : ""}</div>
              <div class="row-cell"><span class="tier">${esc(g.adapter_tier || "D")}<small>${esc(TIERS[g.adapter_tier || "D"].name)}</small></span></div>
              <div class="lib-actions">
                <button class="icon-btn" data-act="edit" data-tip="编辑信息" aria-label="编辑">${ic("pen", "ic-sm")}</button>
                <button class="icon-btn" data-act="art" data-tip="更换封面" aria-label="更换封面">${ic("image", "ic-sm")}</button>
                <button class="icon-btn" data-act="remove" data-tip="从游戏库移除" aria-label="移除">${ic("trash", "ic-sm")}</button>
              </div>
            </div>`
            )
            .join("")}</div>`
            : `<div class="empty"><div class="empty-title">游戏库是空的</div><p>添加游戏后可以在这里批量维护。</p></div>`
        }
      </section>
      <section style="margin-top:64px">
        <div class="sec-head"><h2 class="sec-title">适配等级</h2></div>
        <div class="tiers">${Object.entries(TIERS)
          .map(([k, t]) => `<div class="tier-card"><div class="tier-letter">${k}</div><div class="tier-name">${t.name}</div><div class="tier-desc">${t.desc}</div></div>`)
          .join("")}</div>
      </section>
      <section style="margin-top:64px">
        <div class="sec-head"><h2 class="sec-title">已注册适配器<span class="sec-note num">${list.length}</span></h2></div>
        ${list
          .map(
            (a) => `<div class="adapter"><div class="adapter-letter">${esc(a.tier || "D")}</div>
            <div style="min-width:0"><div class="adapter-name">${esc(a.display_name)}</div><div class="adapter-sub">${esc(a.capture_method || "")}<span class="dot-sep"></span>${esc(a.tier_label || "")}</div></div>
            <div class="adapter-sub" style="display:flex;align-items:center;gap:6px">${a.verified_on_real_game ? `${ic("check", "ic-sm")}已在真实游戏中验证` : "通用配置"}</div></div>`
          )
          .join("")}
      </section>
    </div>`;
  }

  /* ───────────── settings ───────────── */
  async function loadSettings() {
    const [ls, rp, pv] = await Promise.all([
      apiGet("/v07/launcher-settings"),
      apiGet("/reading/preferences"),
      apiGet("/v07/providers"),
    ]);
    if (ls && !ls.error) state.settings = ls;
    if (rp && !rp.error) state.prefs = rp;
    if (Array.isArray(pv)) state.providers = pv;
    applyLook();
  }
  function seg(name, value, opts) {
    return `<div class="seg" data-seg="${name}">${opts.map(([v, t]) => `<button class="${String(v) === String(value) ? "on" : ""}" data-v="${esc(v)}">${t}</button>`).join("")}</div>`;
  }
  async function renderSettings() {
    const [, local] = await Promise.all([loadSettings(), apiGet("/v08/local-models")]);
    const s = state.settings;
    const p = state.prefs;
    const sg = state.providers.find((x) => x.provider_id === "steamgriddb") || {};
    const acc = accentFromHex(s.accent_color);
    const row = (lbl, desc, ctl) =>
      `<div class="set-row"><div><div class="set-lbl">${lbl}</div>${desc ? `<div class="set-desc">${desc}</div>` : ""}</div><div class="set-ctl">${ctl}</div></div>`;
    const sw = (name, on, src = "s") => `<input type="checkbox" class="switch" data-sw="${name}" data-src="${src}" ${on ? "checked" : ""} />`;
    $("#view").innerHTML = `<div class="page"><div class="settings">
      <div class="page-head"><div><h1 class="page-title">设置</h1><p class="page-sub">修改会立即生效并保存在本地。</p></div></div>
      <section class="set-group"><h2 class="set-title">外观</h2><div class="set-list">
        ${row("主题", "深色适合夜间沉浸，浅色纸感更适合白天阅读。", seg("theme", s.theme === "light" ? "light" : "dark", [["dark", "深色"], ["light", "浅色"]]))}
        ${row("强调色", "只用于激活指示、细线与语法标注。", `<div class="swatches">${ACCENTS.map((a) => `<button class="swatch ${acc === a.id ? "on" : ""}" style="--c:${a.hex}" data-accent="${a.hex}" data-tip="${a.label}" aria-label="${a.label}"></button>`).join("")}</div>`)}
        ${row("海报尺寸", "", seg("card_size", s.card_size || "medium", [["small", "小"], ["medium", "中"], ["large", "大"]]))}
        ${row("界面动效", "海报悬停、页面切换与背景渐变动画。", sw("animations", s.animations !== false))}
      </div></section>
      <section class="set-group"><h2 class="set-title">启动与游戏库</h2><div class="set-list">
        ${row("启动后显示", "", seg("startup_view", s.startup_view === "library" ? "library" : "home", [["home", "首页"], ["library", "我的游戏"]]))}
        ${row("自动连接适配器", "启动游戏时自动挂接 GameAdapter，开启原位查词。", sw("auto_connect_adapter", s.auto_connect_adapter !== false))}
        ${row("手动封面优先", "你手动选择或导入的封面永远不会被自动匹配覆盖。", sw("manual_artwork_priority", s.manual_artwork_priority !== false))}
        <div class="set-row stack"><div><div class="set-lbl">封面缓存目录</div><div class="set-desc">所有封面与背景图都缓存在本地，断网也能正常显示。</div></div><div class="path">${esc(s.artwork_cache_dir || "—")}</div></div>
      </div></section>
      <section class="set-group"><h2 class="set-title">封面与元数据</h2><div class="set-list">
        <div class="set-row stack"><div><div class="set-lbl">SteamGridDB API Key</div>
          <div class="set-desc">${sg.has_api_key ? `已保存 ${esc(sg.api_key_masked)}。` : "未设置。"}Steam 商店图源无需密钥；填写后可从 SteamGridDB 获取更多候选封面。密钥只保存在本机。</div></div>
          <div class="key-row"><input class="field mono" type="password" id="sgKey" placeholder="${sg.has_api_key ? "输入新的密钥以替换" : "粘贴你的 API Key"}" autocomplete="off" /><button class="btn btn-quiet" id="sgSave">保存</button></div>
        </div>
      </div></section>
      <section class="set-group"><h2 class="set-title">游戏内阅读悬浮窗</h2><div class="set-list">
        ${row("悬停查词", "鼠标停留在单词上时显示释义。", sw("hover_lookup", p.hover_lookup !== false, "p"))}
        ${row("悬停延迟", "", `<input type="range" class="range" id="hoverDelay" min="0" max="600" step="50" value="${Number(p.hover_delay_ms ?? 150)}" /><span class="set-val" id="hoverDelayV">${Number(p.hover_delay_ms ?? 150)} ms</span>`)}
        ${row("译文显示", "", seg("translation_mode", p.translation_mode || "blurred", [["blurred", "模糊"], ["hover", "悬停显示"], ["bilingual", "双语"], ["pure", "隐藏"]]))}
        ${row("发音", "", seg("accent", p.accent || "en-US", [["en-US", "美音"], ["en-GB", "英音"]]))}
      </div></section>
      <section class="set-group"><h2 class="set-title">本地 AI 模型</h2><div class="set-list">
        ${local.error
          ? row("模型服务", esc(local.error), '<span class="set-val" style="color:#e57373">异常</span>')
          : row(
              "CUDA 推理运行时",
              `${esc(local.runtime || "")}<br>${esc(local.runtime_version || "llama.cpp CUDA 12.4")} · 显存 ${Number(local.vram_used_mib || 0)} / ${Number(local.vram_total_mib || 8188)} MiB`,
              `<span class="set-val" style="color:${local.runtime_present && local.cuda_detected ? "#7ac79a" : "#e2a856"}">${local.runtime_present && local.cuda_detected ? "CUDA 已就绪" : "待安装"}</span>`
            )}
        ${row("资源调度策略", "根据 RTX 4060 8GB 剩余显存动态调整 GPU 卸载层数，默认平衡模式。", seg("ai_resource_mode", local.resource_mode || "balanced", [["performance", "性能优先"], ["balanced", "平衡模式"], ["quality", "质量优先"]]))}
        ${row("自动资源管理", "按游戏与显存占用自动调节层数并在游戏退出后清理模型资源。", `<input type="checkbox" class="switch" id="localAutoRes" ${local.auto_resource !== false ? "checked" : ""} />`)}
        ${(local.models || []).map((m) => {
          const badgeColor = m.state === "当前运行模型" || m.state === "推理可用" ? "#7ac79a" : m.state === "加载失败" ? "#e57373" : m.state === "加载中" ? "#5bb8c9" : "#e2a856";
          const shaBadge = m.sha256_verified ? "SHA-256 已校验" : (m.bytes ? "待校验" : "未安装");
          const sizeStr = m.bytes ? `${(m.bytes / 1e9).toFixed(2)} GB` : "—";
          const latStr = m.avg_latency_ms ? `${m.avg_latency_ms} ms` : "—";
          const layerStr = m.gpu_layers !== null && m.gpu_layers !== undefined ? `GPU ${Number(m.gpu_layers)} 层` : esc(m.device || "—");
          const desc = `${esc(m.quantization)} · ${sizeStr} · ${shaBadge} · ${esc(m.backend || "llama.cpp")} · ${layerStr} · 均延迟 ${latStr} · ${esc(m.license)}<br><span class="mono">${esc(m.path)}</span>${m.error ? `<br><span style="color:#e57373">${esc(m.error)}</span>` : ""}`;
          const ctl = `<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;justify-content:flex-end">
            <span class="set-val" style="color:${badgeColor};font-weight:600">${esc(m.state || "未知")}</span>
            ${m.bytes ? `<button class="btn btn-quiet btn-sm" data-mact="start" data-mid="${esc(m.id)}">启动</button><button class="btn btn-quiet btn-sm" data-mact="reload" data-mid="${esc(m.id)}">重载</button>` : ""}
          </div>`;
          return row(esc(m.name), desc, ctl);
        }).join("")}
        ${local.analysis ? (() => {
          const a = local.analysis;
          const aColor = a.state === "当前运行模型" || a.state === "推理可用" ? "#7ac79a" : a.state === "加载失败" ? "#e57373" : "#e2a856";
          const aSize = a.bytes ? `${(a.bytes / 1e9).toFixed(2)} GB` : "—";
          const aSha = a.sha256_verified ? "SHA-256 已校验" : (a.bytes ? "待校验" : "未安装");
          const aLat = a.avg_latency_ms ? `${a.avg_latency_ms} ms` : "—";
          const aLayer = a.gpu_layers !== null && a.gpu_layers !== undefined ? `GPU ${Number(a.gpu_layers)} 层` : esc(a.device || "CPU");
          const aDesc = `句子深度分析 · ${esc(a.quantization || "Q4_K_M")} · ${aSize} · ${aSha} · ${esc(a.backend || "llama.cpp")} · ${aLayer} · 均延迟 ${aLat} · ${esc(a.license || "Apache-2.0")}<br><span class="mono">${esc(a.path || "")}</span>`;
          const aCtl = `<div style="display:flex;align-items:center;gap:6px">
            <span class="set-val" style="color:${aColor};font-weight:600">${esc(a.state || (a.gguf_ready ? "推理可用" : "未安装"))}</span>
            ${a.gguf_ready ? `<button class="btn btn-quiet btn-sm" data-mact="start" data-mid="${esc(a.id)}">启动</button><button class="btn btn-quiet btn-sm" data-mact="reload" data-mid="${esc(a.id)}">重载</button>` : ""}
          </div>`;
          return row(esc(a.model), aDesc, aCtl);
        })() : ""}
        <div class="set-row stack">
          <label for="localModelText" class="set-lbl">测试翻译 / 句子分析</label>
          <div class="key-row">
            <input id="localModelText" class="field" maxlength="1000" placeholder="输入英文或日文原句（例：I couldn't help but wonder what she was thinking.）" />
            <select id="localModelChoice" class="field" aria-label="测试模型">
              ${(local.models || []).map((m) => `<option value="${esc(m.id)}">${esc(m.name)}</option>`).join("")}
            </select>
            <button class="btn btn-quiet" id="localModelTest">测试翻译</button>
            <button class="btn btn-quiet" id="localModelTestAnalysis">测试句子分析</button>
          </div>
          <div id="localModelResult" class="set-desc" role="status"></div>
          <div class="key-row">
            <input id="localImportPath" class="field mono" placeholder="手动导入 GGUF 文件路径（如 F:\\英语\\models\\...gguf）" />
            <select id="localImportChoice" class="field" aria-label="导入目标模型">
              ${(local.models || []).map((m) => `<option value="${esc(m.id)}">${esc(m.name)}</option>`).join("")}
              ${local.analysis ? `<option value="${esc(local.analysis.id)}">${esc(local.analysis.model)}</option>` : ""}
            </select>
            <button class="btn btn-quiet btn-sm" id="localModelImport">手动导入</button>
          </div>
          <div class="key-row">
            <button class="btn btn-quiet btn-sm" id="localModelScan">扫描本地模型</button>
            <button class="btn btn-quiet btn-sm" id="localModelUnload">停止并卸载服务</button>
          </div>
        </div>
      </div></section>
      <section class="set-group"><h2 class="set-title">诊断与恢复</h2><div class="set-list">
        ${row("紧急恢复鼠标", "游戏内鼠标被锁定或覆盖层无法关闭时，按下快捷键立即释放。", "<span style='display:flex;gap:4px'><kbd>Ctrl</kbd><kbd>Shift</kbd><kbd>F12</kbd></span>")}
        ${row("鼠标诊断包", "导出最近的输入诊断日志，便于排查问题。", `<button class="btn btn-quiet btn-sm" data-cmd="diag">${ic("export", "ic-sm")}导出</button>`)}
      </div></section>
      <section class="set-group"><h2 class="set-title">关于</h2><div class="set-list">
        ${row("EnglishQuest", "通用游戏启动器 · 本地英日双语 AI 沉浸式学习", '<span class="set-val">0.8.0 Local AI Edition</span>')}
      </div></section>
    </div></div>`;
    const modelJob = async (route, body) => {
      const started = await apiPost("/v08/local-models/" + route, body);
      if (started.error) return started;
      for (let i = 0; i < 180; i++) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        const result = await apiPost("/v08/local-models/poll", {job: started.job});
        if (!result.pending) return result;
      }
      return {error: "等待本地模型超时。"};
    };
    const savePolicy = async (mode, autoRes) => {
      const out = $("#localModelResult");
      const res = await apiPost("/v08/local-models/config", { resource_mode: mode, auto_resource: autoRes });
      if (res.error) out.textContent = res.error;
      else if (state.route === "settings") await renderSettings();
    };
    $$('[data-seg="ai_resource_mode"] button').forEach((btn) => {
      btn.onclick = () => savePolicy(btn.dataset.v, $("#localAutoRes")?.checked !== false);
    });
    if ($("#localAutoRes")) {
      $("#localAutoRes").onchange = (ev) => savePolicy(local.resource_mode || "balanced", ev.currentTarget.checked);
    }
    $$("[data-mact]").forEach((btn) => {
      btn.onclick = async () => {
        const out = $("#localModelResult");
        const act = btn.dataset.mact;
        const mid = btn.dataset.mid;
        btn.disabled = true;
        out.textContent = act === "reload" ? `正在重新加载 ${mid}…` : `正在启动 ${mid}…`;
        try {
          const res = await modelJob(act, { model: mid });
          if (res.error) out.textContent = res.error;
          else if (state.route === "settings") await renderSettings();
        } finally {
          btn.disabled = false;
        }
      };
    });
    $("#localModelScan").onclick = async () => {
      const out = $("#localModelResult");
      out.textContent = "正在扫描并核对模型清单…";
      const res = await modelJob("scan", { verify_hash: false });
      if (res.error) out.textContent = res.error;
      else if (state.route === "settings") await renderSettings();
    };
    $("#localModelImport").onclick = async () => {
      const out = $("#localModelResult");
      const srcPath = $("#localImportPath").value.trim();
      const mid = $("#localImportChoice").value;
      if (!srcPath || !mid) {
        out.textContent = "请选择目标模型并填写本地 GGUF 路径。";
        return;
      }
      out.textContent = "正在校验 SHA-256 并导入模型…";
      const res = await modelJob("import", { model: mid, path: srcPath });
      if (res.error) out.textContent = res.error;
      else {
        out.textContent = `导入成功：${res.result?.path || mid}`;
        if (state.route === "settings") await renderSettings();
      }
    };
    $("#localModelUnload").onclick = async () => {
      const output = $("#localModelResult");
      output.textContent = "正在停止并释放模型服务…";
      const result = await modelJob("unload", {});
      if (result.error) output.textContent = result.error;
      else if (state.route === "settings") await renderSettings();
    };
    $("#localModelTest").onclick = async (event) => {
      const button = event.currentTarget;
      const output = $("#localModelResult");
      const text = $("#localModelText").value.trim();
      const model = $("#localModelChoice").value;
      if (!text || !model) {
        output.textContent = "请选择模型并输入原文。";
        return;
      }
      button.disabled = true;
      output.textContent = "正在测试真实模型翻译…";
      try {
        const response = await modelJob("test", { model, text });
        if (response.error) output.textContent = response.error;
        else {
          const [translation, metrics] = response.result;
          output.textContent = `${translation} · ${metrics.latency_ms} ms · GPU 层数 ${metrics.gpu_layers} · ${metrics.usage?.completion_tokens ?? "—"} tokens`;
        }
      } finally {
        button.disabled = false;
      }
    };
    $("#localModelTestAnalysis").onclick = async (event) => {
      const button = event.currentTarget;
      const output = $("#localModelResult");
      const text = $("#localModelText").value.trim();
      if (!text) {
        output.textContent = "请输入英文或日文原句进行深度分析测试。";
        return;
      }
      button.disabled = true;
      output.textContent = "正在调用 Qwen3 进行结构化句子分析…";
      try {
        const response = await modelJob("test-analysis", { text });
        if (response.error) output.textContent = response.error;
        else {
          const r = response.result || {};
          const st = r.structured || {};
          output.textContent = st.natural_translation
            ? `译文：${st.natural_translation} ｜ 结构：${st.sentence_structure || ""} ｜ 要点：${st.learning_notes || ""}`
            : (r["句子主干"] || "未返回结构化分析结果，请确认 Qwen3 权重已就绪。");
        }
      } finally {
        button.disabled = false;
      }
    };
  }

  /* ───────────── overlay / dialogs ───────────── */
  function openOverlay(html, cls = "") {
    const o = $("#overlay");
    o.innerHTML = `<div class="dialog ${cls}">${html}</div>`;
    o.classList.add("open");
    const f = o.querySelector("[autofocus]");
    if (f) setTimeout(() => f.focus(), 60);
    return o.firstElementChild;
  }
  function closeOverlay(silent) {
    const o = $("#overlay");
    if (!o.classList.contains("open")) return;
    o.classList.remove("open");
    o.innerHTML = "";
    state.wiz = null;
    if (!silent && location.hash === "#wizard") history.replaceState(null, "", "#home");
  }

  function confirmRemove(g) {
    const d = openOverlay(`
      <div class="dialog-head"><div><div class="dialog-title">从游戏库移除「${esc(g.name)}」？</div>
      <p class="dialog-sub">只会移除 EnglishQuest 中的条目。游戏文件、存档与学习记录都会保留。</p></div></div>
      <div class="dialog-foot"><button class="btn btn-ghost" data-x>取消</button><button class="btn btn-danger-solid" data-ok>移除</button></div>`);
    d.querySelector("[data-x]").onclick = () => closeOverlay();
    d.querySelector("[data-ok]").onclick = async () => {
      const r = await apiPost("/v07/game/remove", { id: g.id });
      closeOverlay();
      toast(r.ok ? "已从游戏库移除" : r.error || "移除失败", r.ok ? "check" : "info");
      await loadGames();
      if (state.route.startsWith("game/")) go("#library");
      else route();
    };
  }

  function openEdit(g) {
    const m = g.metadata || {};
    const d = openOverlay(`
      <button class="icon-btn dialog-close" data-x aria-label="关闭">${ic("x")}</button>
      <div class="dialog-head"><div><div class="dialog-title">编辑游戏信息</div><p class="dialog-sub">这些信息只保存在本地游戏库中。</p></div></div>
      <div class="dialog-body"><div class="form-grid">
        <div class="full"><label class="field-label">名称</label><input class="field" id="eName" value="${esc(g.name)}" autofocus /></div>
        <div class="full"><label class="field-label">简介</label><textarea class="field" id="eDesc" rows="3">${esc(m.description || "")}</textarea></div>
        <div><label class="field-label">开发商</label><input class="field" id="eDev" value="${esc(m.developer || "")}" /></div>
        <div><label class="field-label">发行商</label><input class="field" id="ePub" value="${esc(m.publisher || "")}" /></div>
        <div><label class="field-label">类型</label><input class="field" id="eGen" value="${esc(m.genres || "")}" placeholder="Visual Novel, Drama" /></div>
        <div><label class="field-label">发行日期</label><input class="field" id="eDate" value="${esc(m.release_date || "")}" placeholder="2007-05-15" /></div>
        <div class="full"><label class="field-label">启动参数</label><input class="field mono" id="eArgs" value="${esc(g.launch_profile?.args || "")}" placeholder="可选，例如 --window" /></div>
      </div></div>
      <div class="dialog-foot"><button class="btn btn-ghost" data-x>取消</button><button class="btn btn-primary" data-ok>保存</button></div>`, "");
    $$("[data-x]", d).forEach((b) => (b.onclick = () => closeOverlay()));
    d.querySelector("[data-ok]").onclick = async () => {
      const r = await apiPost(
        "/v07/game/save",
        gamePayload(g, {
          name: $("#eName").value.trim() || g.name,
          args: $("#eArgs").value.trim(),
          description: $("#eDesc").value.trim(),
          developer: $("#eDev").value.trim(),
          publisher: $("#ePub").value.trim(),
          genres: $("#eGen").value.trim(),
          release_date: $("#eDate").value.trim(),
        })
      );
      closeOverlay();
      toast(r.saved ? "游戏信息已保存" : r.error || "保存失败", r.saved ? "check" : "info");
      await loadGames();
      route();
    };
  }

  /* Artwork picker — shared by the detail page and step 3 of the wizard */
  function artPickerHtml(g, ctx) {
    const pickCover = ctx.pick.cover || coverUrl(g);
    const preview = pickCover
      ? `<img src="${esc(pickCover)}" alt="" />`
      : genCover(g);
    const cands = ctx.cands;
    const group = (kind, title, wide) => {
      const list = cands.filter((c) => c.kind === kind);
      if (!list.length) return "";
      return `<div class="cand-k">${title}</div><div class="cands ${wide ? "wide-c" : ""}">${list
        .map(
          (c) => `<button class="cand ${ctx.pick[kind] === c.url ? "on" : ""}" data-cand="${esc(c.url)}" data-kind="${kind}" aria-label="${title}候选">
          <img src="${esc(c.url)}" alt="" referrerpolicy="no-referrer" /><span class="cand-src">${esc(PROVIDERS[c.provider] || c.provider)}</span></button>`
        )
        .join("")}</div>`;
    };
    const body = ctx.loading
      ? '<div class="loading">正在从 Steam 与 SteamGridDB 检索候选…</div>'
      : cands.length
        ? group("cover", "竖版封面", false) + group("background", "横版背景", true)
        : `<div class="note">${ic("info", "ic-sm")}<span>没有找到在线候选${g.app_id ? "（可能处于离线状态）" : "，填写 Steam AppID 可获得官方图源"}。EnglishQuest 会使用右侧这样的自动排版封面，你也可以导入本地图片。</span></div>`;
    return `<div class="art-picker">
      <div class="art-preview"><div class="poster-art">${preview}</div>
        <div class="art-preview-cap">${ctx.pick.cover ? "已选择新的封面" : coverUrl(g) ? "当前封面" : "自动排版封面"}</div></div>
      <div>
        ${body}
        ${(ctx.warnings || []).filter((w) => !/未配置/.test(w)).map((w) => `<div class="note" style="margin-bottom:14px">${ic("info", "ic-sm")}<span>${esc(w)}</span></div>`).join("")}
        <div class="cand-k" style="margin-top:6px">使用本地图片</div>
        <div class="key-row">
          <div class="seg" data-seg="artKind">${[["cover", "封面"], ["background", "背景"]].map(([k, t]) => `<button class="${ctx.localKind === k ? "on" : ""}" data-v="${k}">${t}</button>`).join("")}</div>
          <input class="field mono" id="artPath" placeholder="F:\\Images\\cover.jpg" value="${esc(ctx.localPath || "")}" />
        </div>
        <p class="field-hint">手动选择与导入的图片优先级最高，不会被自动匹配覆盖。</p>
      </div>
    </div>`;
  }
  async function loadCandidates(g, ctx, rerender) {
    ctx.loading = true;
    rerender();
    const r = await apiPost("/v07/metadata/search", { name: g.name, app_id: g.app_id || "" });
    ctx.loading = false;
    ctx.cands = r.candidates || [];
    ctx.warnings = r.warnings || [];
    rerender();
  }
  function bindArtPicker(box, ctx, rerender) {
    box.addEventListener("click", (e) => {
      const c = e.target.closest("[data-cand]");
      if (c) {
        const k = c.dataset.kind;
        ctx.pick[k] = ctx.pick[k] === c.dataset.cand ? null : c.dataset.cand;
        rerender();
        return;
      }
      const sb = e.target.closest('[data-seg="artKind"] button');
      if (sb) {
        ctx.localKind = sb.dataset.v;
        ctx.localPath = ($("#artPath") || {}).value || "";
        rerender();
      }
    });
    box.addEventListener("input", (e) => {
      if (e.target.id === "artPath") ctx.localPath = e.target.value;
    });
  }
  async function applyArt(g, ctx) {
    let applied = 0;
    let failed = "";
    for (const kind of ["cover", "background"]) {
      const url = ctx.pick[kind];
      if (!url) continue;
      const c = ctx.cands.find((x) => x.url === url) || {};
      const r = await apiPost("/v07/artwork/apply", {
        game_id: g.id,
        kind,
        url,
        provider: c.provider || "steam_store",
        confidence: c.confidence || 0.95,
        is_manual: true,
      });
      if (r.applied) applied++;
      else failed = r.message || "下载失败";
    }
    if (ctx.localPath && ctx.localPath.trim()) {
      const r = await apiPost("/v07/artwork/import", { game_id: g.id, kind: ctx.localKind, path: ctx.localPath.trim() });
      if (r.applied) applied++;
      else failed = r.error || "本地图片不存在或无法读取";
    }
    return { applied, failed };
  }
  function openArtwork(g) {
    const ctx = { cands: [], pick: { cover: null, background: null }, loading: true, localKind: "cover", localPath: "" };
    const d = openOverlay(`
      <button class="icon-btn dialog-close" data-x aria-label="关闭">${ic("x")}</button>
      <div class="dialog-head"><div><div class="dialog-title">封面与背景</div><p class="dialog-sub">${esc(g.name)}</p></div></div>
      <div class="dialog-body" id="artBox"></div>
      <div class="dialog-foot"><button class="btn btn-ghost" data-x>取消</button><button class="btn btn-primary" data-ok>应用</button></div>`, "wide");
    d.style.height = "auto";
    const box = $("#artBox");
    const rerender = () => (box.innerHTML = artPickerHtml(g, ctx));
    bindArtPicker(box, ctx, rerender);
    loadCandidates(g, ctx, rerender);
    $$("[data-x]", d).forEach((b) => (b.onclick = () => closeOverlay()));
    d.querySelector("[data-ok]").onclick = async (e) => {
      e.target.disabled = true;
      const { applied, failed } = await applyArt(g, ctx);
      closeOverlay();
      if (failed) toast(failed, "info");
      else if (applied) toast("封面已更新并缓存到本地");
      await loadGames();
      route();
    };
  }

  /* ───────────── add-game wizard ───────────── */
  const WIZ_STEPS = [
    ["导入方式", "从哪里添加游戏？", "选择一种方式。扫描只会读取你指定的位置，绝不扫描整块硬盘。"],
    ["确认识别", "确认游戏信息", "检查识别结果，选择接下来要完善的那一款。"],
    ["封面", "选择封面与背景", "挑选喜欢的海报与横幅，实时预览效果。"],
    ["启动参数", "启动设置", "确认主程序与启动参数，通常保持默认即可。"],
    ["适配器", "文本适配等级", "决定 EnglishQuest 如何读取游戏中的英文对白。"],
    ["完成", "已加入游戏库", "一切就绪。"],
  ];
  function openWizard() {
    state.wiz = {
      step: 1,
      source: "steam",
      folder: "",
      found: [],
      foundSel: 0,
      form: { name: "", app_id: "", exe_path: "" },
      game: null,
      art: { cands: [], pick: { cover: null, background: null }, loading: false, localKind: "cover", localPath: "" },
      launch: { exe_path: "", args: "", working_dir: "", enable_learning: true, auto_attach: true },
      tier: "C",
      busy: false,
    };
    openOverlay(`<div class="wiz" id="wiz"></div>`, "wide");
    paintWizard();
  }
  function wizBody(w) {
    if (w.step === 1) {
      const opt = (k, icon, t, dsc) => `<button class="option ${w.source === k ? "on" : ""}" data-src="${k}">
        <span class="option-ic">${ic(icon, "ic-lg")}</span><span><div class="option-t">${t}</div><div class="option-d">${dsc}</div></span><span class="radio"></span></button>`;
      return `<div class="options">
        ${opt("steam", "steam", "扫描 Steam 库", "读取 libraryfolders.vdf 与 appmanifest，自动导入已安装的游戏与本地封面。")}
        ${opt("folder", "folder", "扫描本地文件夹", "只扫描你指定的目录，自动跳过安装、卸载与辅助程序。")}
        ${w.source === "folder" ? `<div class="option-extra"><input class="field mono" id="wFolder" placeholder="F:\\Games" value="${esc(w.folder)}" autofocus /></div>` : ""}
        ${opt("manual", "term", "手动添加", "直接指定游戏主程序 EXE，可选填写 Steam AppID 以获取官方封面。")}
      </div>`;
    }
    if (w.step === 2) {
      if (w.source === "manual") {
        return `<div class="form-grid">
          <div class="full"><label class="field-label">游戏名称</label><input class="field" id="wName" value="${esc(w.form.name)}" placeholder="例如 Narcissu Side 2nd" autofocus /></div>
          <div class="full"><label class="field-label">主程序路径</label><input class="field mono" id="wExe" value="${esc(w.form.exe_path)}" placeholder="F:\\Games\\MyGame\\game.exe" /></div>
          <div><label class="field-label">Steam AppID（可选）</label><input class="field mono" id="wApp" value="${esc(w.form.app_id)}" placeholder="264380" /></div>
          <div class="field-hint" style="align-self:end;margin-bottom:12px">填写后会自动从 Steam 获取高清封面。</div>
        </div>`;
      }
      if (!w.found.length) {
        return `<div class="empty" style="padding:40px 0"><div class="empty-mark">${ic("search", "ic-lg")}</div><div class="empty-title">没有找到游戏</div>
          <p>${w.source === "steam" ? "没有在本机检测到 Steam 库。" : "这个文件夹中没有可识别的游戏程序。"}可以返回上一步改用手动添加。</p></div>`;
      }
      return `<p class="dialog-sub" style="margin:0 0 16px">已导入 ${w.found.length} 款游戏。选择一款继续完善封面与启动设置：</p>
        <div class="found">${w.found
          .map(
            (g, i) => `<button class="option ${i === w.foundSel ? "on" : ""}" data-found="${i}">
            <span class="row-thumb">${coverHtml(g)}</span>
            <span style="min-width:0"><div class="option-t" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(g.name)}</div>
            <div class="option-d" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(g.exe_path || g.install_dir || "")}</div></span><span class="radio"></span></button>`
          )
          .join("")}</div>`;
    }
    if (w.step === 3) return `<div id="wArt">${artPickerHtml(w.game, w.art)}</div>`;
    if (w.step === 4) {
      const L = w.launch;
      return `<div class="form-grid">
        <div class="full"><label class="field-label">主程序</label><input class="field mono" id="wLExe" value="${esc(L.exe_path)}" placeholder="F:\\Games\\MyGame\\game.exe" /></div>
        <div class="full"><label class="field-label">工作目录</label><input class="field mono" id="wLDir" value="${esc(L.working_dir)}" placeholder="默认为主程序所在目录" /></div>
        <div class="full"><label class="field-label">启动参数</label><input class="field mono" id="wLArgs" value="${esc(L.args)}" placeholder="可选，例如 --window" /></div>
      </div>
      <div class="set-list" style="margin-top:22px;background:var(--field);box-shadow:none">
        <div class="set-row"><div><div class="set-lbl">启动时启用英语学习</div><div class="set-desc">自动打开悬浮查词与整句精讲。</div></div><input type="checkbox" class="switch" id="wLLearn" ${L.enable_learning ? "checked" : ""} /></div>
        <div class="set-row"><div><div class="set-lbl">自动连接适配器</div><div class="set-desc">游戏窗口出现后自动挂接文本适配器。</div></div><input type="checkbox" class="switch" id="wLAuto" ${L.auto_attach ? "checked" : ""} /></div>
      </div>`;
    }
    if (w.step === 5) {
      const rec = w.game && w.game.adapter_id ? "A" : "C";
      return `<div class="options">${Object.entries(TIERS)
        .map(
          ([k, t]) => `<button class="option ${w.tier === k ? "on" : ""}" data-tier="${k}">
          <span class="option-ic letter">${k}</span><span><div class="option-t">${t.name}${k === rec ? "<em>推荐</em>" : ""}</div><div class="option-d">${t.desc}</div></span><span class="radio"></span></button>`
        )
        .join("")}</div>`;
    }
    const g = w.game;
    return `<div class="done-wrap">
      <div class="poster-art" style="box-shadow:var(--poster-shadow-hover)">${coverHtml(g)}</div>
      <div>
        <div class="d-title" style="font-size:30px;margin-bottom:6px">${esc(g.name)}</div>
        <p class="dialog-sub" style="margin:0">已加入游戏库，随时可以开始。</p>
        <dl class="meta-list summary">
          <div class="meta-row"><dt>平台</dt><dd>${esc(platformLabel(g.platform))}${g.app_id ? ` · AppID ${esc(g.app_id)}` : ""}</dd></div>
          <div class="meta-row"><dt>适配</dt><dd>${esc(g.adapter_tier)} · ${esc(TIERS[g.adapter_tier]?.name || "")}</dd></div>
          <div class="meta-row"><dt>封面</dt><dd>${coverUrl(g) ? "已缓存到本地" : "自动排版封面"}</dd></div>
          <div class="meta-row"><dt>主程序</dt><dd class="mono">${esc(g.exe_path || "—")}</dd></div>
        </dl>
      </div>
    </div>`;
  }
  function paintWizard() {
    const w = state.wiz;
    const box = $("#wiz");
    if (!w || !box) return;
    const [, title, desc] = WIZ_STEPS[w.step - 1];
    const nextLabel = w.step === 5 ? "加入游戏库" : w.step === 1 && w.source !== "manual" ? "开始扫描" : "下一步";
    const canNext = !(w.step === 2 && w.source !== "manual" && !w.found.length);
    box.innerHTML = `
      <div class="wiz-rail">
        <div class="wiz-brand">添加游戏</div>
        <ol class="wiz-steps">${WIZ_STEPS.map(
          ([n], i) => `<li class="wiz-step ${i + 1 < w.step ? "done" : i + 1 === w.step ? "cur" : ""}"><span class="n">${i + 1 < w.step ? ic("check", "ic-xs") : i + 1}</span>${n}</li>`
        ).join("")}</ol>
        <div class="wiz-rail-foot">导入只会在 EnglishQuest 中建立条目，不会移动或修改游戏文件。</div>
      </div>
      <div class="wiz-main">
        <div class="wiz-head"><div class="wiz-kicker">第 ${w.step} 步，共 6 步</div><div class="wiz-title">${title}</div><p class="wiz-desc">${desc}</p></div>
        <div class="wiz-body" id="wizBody">${wizBody(w)}</div>
        <div class="wiz-foot">
          ${w.step < 6 ? `<button class="btn btn-ghost" data-w="cancel">取消</button>` : ""}
          <span class="grow"></span>
          ${
            w.step === 6
              ? `<button class="btn btn-ghost" data-w="detail">查看详情</button><button class="btn btn-quiet" data-w="close">完成</button><button class="btn btn-primary" data-w="launch">${ic("play", "ic-solid ic-sm")}立即启动</button>`
              : `${w.step > 1 ? `<button class="btn btn-quiet" data-w="back">${ic("chev-l", "ic-sm")}上一步</button>` : ""}
                 ${w.step === 3 ? `<button class="btn btn-ghost" data-w="skip">跳过</button>` : ""}
                 <button class="btn btn-primary" data-w="next" ${canNext && !w.busy ? "" : "disabled"}>${w.busy ? "请稍候…" : nextLabel}${w.busy ? "" : ic("chev-r", "ic-sm")}</button>`
          }
        </div>
      </div>`;
    const f = box.querySelector("[autofocus]");
    if (f) f.focus();
    if (w.step === 3) {
      const wa = $("#wArt");
      bindArtPicker(wa, w.art, () => (wa.innerHTML = artPickerHtml(w.game, w.art)));
    }
  }
  function readWizInputs(w) {
    const v = (id) => ($(id) ? $(id).value.trim() : null);
    if (w.step === 1 && v("#wFolder") !== null) w.folder = v("#wFolder");
    if (w.step === 2 && w.source === "manual") {
      w.form = { name: v("#wName") || "", exe_path: v("#wExe") || "", app_id: v("#wApp") || "" };
    }
    if (w.step === 4) {
      w.launch.exe_path = v("#wLExe") || "";
      w.launch.working_dir = v("#wLDir") || "";
      w.launch.args = v("#wLArgs") || "";
      w.launch.enable_learning = $("#wLLearn").checked;
      w.launch.auto_attach = $("#wLAuto").checked;
    }
  }
  function setGameForWizard(w, g) {
    w.game = g;
    const lp = g.launch_profile || {};
    w.launch = {
      exe_path: g.exe_path || "",
      working_dir: lp.working_dir && lp.working_dir !== g.install_dir ? lp.working_dir : "",
      args: lp.args || "",
      enable_learning: lp.enable_learning !== 0,
      auto_attach: lp.auto_attach_adapter !== 0,
    };
    w.tier = g.adapter_id ? g.adapter_tier || "A" : g.adapter_tier && g.adapter_tier !== "D" ? g.adapter_tier : "C";
    w.art = { cands: [], pick: { cover: null, background: null }, loading: true, localKind: "cover", localPath: "" };
  }
  async function wizNext() {
    const w = state.wiz;
    readWizInputs(w);
    const busy = (b) => {
      w.busy = b;
      paintWizard();
    };
    if (w.step === 1) {
      if (w.source === "manual") {
        w.step = 2;
        return paintWizard();
      }
      if (w.source === "folder" && !w.folder) return toast("请输入要扫描的文件夹路径", "info");
      busy(true);
      const r = w.source === "steam" ? await apiPost("/v07/scan/steam", {}) : await apiPost("/v07/scan/folder", { folder: w.folder });
      w.busy = false;
      if (r.error) {
        paintWizard();
        return toast(r.error, "info");
      }
      w.found = (r.games || []).filter(Boolean);
      w.foundSel = 0;
      w.step = 2;
      loadGames();
      return paintWizard();
    }
    if (w.step === 2) {
      let g;
      if (w.source === "manual") {
        if (!w.form.name && !w.form.exe_path) return toast("请至少填写游戏名称或主程序路径", "info");
        busy(true);
        const r = await apiPost("/v07/game/save", {
          name: w.form.name,
          exe_path: w.form.exe_path,
          app_id: w.form.app_id,
          platform: w.form.app_id ? "steam" : "standalone",
          adapter_tier: "C",
        });
        if (!r.saved) {
          busy(false);
          return toast(r.error || "保存失败", "info");
        }
        g = r.game;
      } else {
        const sel = w.found[w.foundSel];
        g = (await apiGet(`/v07/game/${encodeURIComponent(sel.id)}`)) || sel;
        if (g.error) g = sel;
      }
      setGameForWizard(w, g);
      w.busy = false;
      w.step = 3;
      paintWizard();
      const wa = () => $("#wArt");
      loadCandidates(w.game, w.art, () => {
        if (state.wiz === w && w.step === 3 && wa()) wa().innerHTML = artPickerHtml(w.game, w.art);
      });
      return;
    }
    if (w.step === 3) {
      busy(true);
      const { failed } = await applyArt(w.game, w.art);
      if (failed) toast(failed, "info");
      const fresh = await apiGet(`/v07/game/${encodeURIComponent(w.game.id)}`);
      if (fresh && !fresh.error) w.game = fresh;
      w.busy = false;
      w.step = 4;
      return paintWizard();
    }
    if (w.step === 4) {
      w.step = 5;
      return paintWizard();
    }
    if (w.step === 5) {
      busy(true);
      const L = w.launch;
      const r = await apiPost(
        "/v07/game/save",
        gamePayload(w.game, {
          exe_path: L.exe_path,
          install_dir: L.exe_path ? L.exe_path.replace(/[\\/][^\\/]*$/, "") : w.game.install_dir,
          working_dir: L.working_dir,
          args: L.args,
          enable_learning: L.enable_learning,
          auto_attach_adapter: L.auto_attach,
          adapter_tier: w.tier,
        })
      );
      w.busy = false;
      if (!r.saved) {
        paintWizard();
        return toast(r.error || "保存失败", "info");
      }
      w.game = r.game;
      w.step = 6;
      await loadGames();
      return paintWizard();
    }
  }
  function initWizardEvents() {
    $("#overlay").addEventListener("click", async (e) => {
      const w = state.wiz;
      if (e.target.id === "overlay") return closeOverlay();
      if (!w) return;
      const t = e.target;
      const src = t.closest("[data-src]");
      if (src && w.step === 1) {
        readWizInputs(w);
        w.source = src.dataset.src;
        return paintWizard();
      }
      const fo = t.closest("[data-found]");
      if (fo) {
        w.foundSel = Number(fo.dataset.found);
        $$("[data-found]").forEach((b) => b.classList.toggle("on", b === fo));
        return;
      }
      const ti = t.closest("[data-tier]");
      if (ti) {
        w.tier = ti.dataset.tier;
        $$("[data-tier]").forEach((b) => b.classList.toggle("on", b === ti));
        return;
      }
      const a = t.closest("[data-w]");
      if (!a) return;
      const act = a.dataset.w;
      if (act === "cancel" || act === "close") {
        closeOverlay();
        route();
      } else if (act === "back") {
        readWizInputs(w);
        w.step = Math.max(1, w.step - 1);
        paintWizard();
      } else if (act === "skip") {
        w.art.pick = { cover: null, background: null };
        w.art.localPath = "";
        w.step = 4;
        paintWizard();
      } else if (act === "next") wizNext();
      else if (act === "detail") {
        const id = w.game.id;
        closeOverlay(true);
        go(`#game/${id}`);
      } else if (act === "launch") {
        const id = w.game.id;
        closeOverlay();
        await route();
        launch(id, true);
      }
    });
  }

  /* ───────────── status polling ───────────── */
  async function pollStatus() {
    const ov = await apiGet("/v06/overview");
    if (!ov || ov.error) {
      $("#conn").classList.remove("on");
      $("#connText").textContent = "本地服务未连接";
      return;
    }
    state.overview = ov;
    const on = Boolean(ov.active_pid);
    $("#conn").classList.toggle("on", on);
    $("#connText").textContent = on ? `已连接 · ${ov.active_game || "游戏"}` : ov.hook_status || "等待游戏启动";
  }

  /* ───────────── global events ───────────── */
  function initEvents() {
    const main = $("#main");
    main.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("hashchange", route);

    $("#btnCollapse").addEventListener("click", () => {
      const app = $("#app");
      app.classList.toggle("collapsed");
      const c = app.classList.contains("collapsed");
      store.set("eq.collapsed", c ? "1" : "0");
      $("#btnCollapse").dataset.tip = c ? "展开侧栏" : "收起侧栏";
      $("#tip").classList.remove("show");
    });
    $("#btnTheme").addEventListener("click", () => {
      setSetting("theme", state.settings.theme === "light" ? "dark" : "light", true);
      if (state.route === "settings") renderSettings();
    });
    $("#btnBack").addEventListener("click", () => (history.length > 1 ? history.back() : go("#library")));
    $("#btnAdd").addEventListener("click", openWizard);
    $("#btnScan").addEventListener("click", scanSteam);

    const search = $("#search");
    const doSearch = debounce(() => {
      state.q = search.value.trim();
      if (!state.route.startsWith("library")) go("#library");
      else route();
    }, 220);
    search.addEventListener("input", doSearch);
    search.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        search.value = "";
        if (state.q) {
          state.q = "";
          route();
        }
        search.blur();
      }
    });

    document.addEventListener("keydown", (e) => {
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "");
      if (e.key === "/" && !typing) {
        e.preventDefault();
        search.focus();
        search.select();
      } else if (e.key === "Escape" && $("#overlay").classList.contains("open")) {
        closeOverlay();
      } else if (e.key === "Enter" && !typing) {
        const card = document.activeElement?.closest?.("[data-gid]");
        if (card) go(`#game/${card.dataset.gid}`);
      } else if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && document.activeElement?.id === "stInput") {
        e.preventDefault();
        $("#stGo").click();
      }
    });

    // Fallback for broken artwork files → editorial cover
    document.addEventListener(
      "error",
      (e) => {
        const img = e.target;
        if (!(img instanceof HTMLImageElement)) return;
        if (img.dataset.fb) {
          const g = gameById(img.dataset.fb) || state.detail;
          if (g) img.outerHTML = genCover(g, Boolean(img.dataset.wide));
        } else if (img.closest(".cand")) {
          img.closest(".cand").style.display = "none";
        }
      },
      true
    );

    const view = $("#view");
    view.addEventListener("mouseover", (e) => {
      const p = e.target.closest(".posters [data-gid], .strip [data-gid]");
      if (p && state.route === "home") previewHero(p.dataset.gid);
    });
    view.addEventListener("click", async (e) => {
      const t = e.target;
      const cmd = t.closest("[data-cmd]");
      if (cmd) return runCmd(cmd.dataset.cmd);

      const hero = t.closest("[data-hero]");
      if (hero) {
        const id = state.heroId;
        if (hero.dataset.hero === "play") return launch(id, true);
        if (hero.dataset.hero === "detail") return go(`#game/${id}`);
        if (hero.dataset.hero === "fav") return toggleFav(id);
      }
      const d = t.closest("[data-d]");
      if (d && state.detail) {
        const g = state.detail;
        const k = d.dataset.d;
        if (k === "play") return launch(g.id, true);
        if (k === "plain") return launch(g.id, false);
        if (k === "fav") return toggleFav(g.id);
        if (k === "art") return openArtwork(g);
        if (k === "edit") return openEdit(g);
        if (k === "remove") return confirmRemove(g);
      }
      const card = t.closest("[data-gid]");
      const act = t.closest("[data-act]");
      if (card && act) {
        e.stopPropagation();
        const g = gameById(card.dataset.gid);
        const a = act.dataset.act;
        if (a === "play") return launch(card.dataset.gid, true);
        if (a === "fav") return toggleFav(card.dataset.gid);
        if (!g) return;
        if (a === "edit") return openEdit(g);
        if (a === "art") return openArtwork(g);
        if (a === "remove") return confirmRemove(g);
        return;
      }
      if (card) return go(`#game/${card.dataset.gid}`);

      // library toolbar
      const lib = t.closest("[data-lib]");
      if (lib) return go(lib.dataset.lib === "all" ? "#library" : `#library/${lib.dataset.lib}`);
      const size = t.closest("[data-size]");
      if (size) {
        setSetting("card_size", size.dataset.size, true);
        return route();
      }
      const mode = t.closest("[data-mode]");
      if (mode) {
        setSetting("view_mode", mode.dataset.mode, true);
        return route();
      }

      // study
      if (t.closest("#stGo")) {
        const st = state.study;
        st.sentence = $("#stInput").value.trim();
        st.selection = $("#stSel").value.trim();
        st.res = null;
        return runAnalysis();
      }
      const pick = t.closest("[data-pick]");
      if (pick) {
        const st = state.study;
        st.sentence = pick.dataset.pick;
        st.selection = pick.dataset.psel || "";
        st.res = null;
        $("#stInput").value = st.sentence;
        $("#stSel").value = st.selection;
        return runAnalysis();
      }
      const bd = t.closest("[data-bstart]");
      if (bd && state.study.res) {
        const i = state.study.res.tokens.findIndex((x) => x.start === Number(bd.dataset.bstart));
        if (i >= 0) focusToken(i);
        return;
      }

      // vocab
      const vt = t.closest("[data-vtab]");
      if (vt) {
        state.vocab.tab = vt.dataset.vtab;
        state.vocab.sel = 0;
        return paintVocab();
      }
      const vg = t.closest("[data-vgame]");
      if (vg) {
        state.vocab.game = vg.dataset.vgame;
        state.vocab.sel = 0;
        return paintVocab();
      }
      const en = t.closest("[data-entry]");
      if (en) {
        state.vocab.sel = Number(en.dataset.entry);
        $$("[data-entry]").forEach((x) => x.classList.toggle("on", x === en));
        return paintVocabDetail(vocabItems()[state.vocab.sel]);
      }

      // settings
      const sb = t.closest("[data-seg] button");
      if (sb && state.route === "settings") {
        const name = sb.parentElement.dataset.seg;
        $$("button", sb.parentElement).forEach((b) => b.classList.toggle("on", b === sb));
        if (["translation_mode", "accent"].includes(name)) {
          state.prefs[name] = sb.dataset.v;
          savePrefs();
          toast("设置已保存");
        } else setSetting(name, sb.dataset.v);
        return;
      }
      const ac = t.closest("[data-accent]");
      if (ac && ac.classList.contains("swatch")) {
        $$(".swatch").forEach((b) => b.classList.toggle("on", b === ac));
        return setSetting("accent_color", ac.dataset.accent);
      }
      if (t.closest("#sgSave")) {
        const k = $("#sgKey").value.trim();
        if (!k) return toast("请先粘贴 API Key", "info");
        await apiPost("/v07/providers", { provider_id: "steamgriddb", enabled: true, api_key: k });
        toast("SteamGridDB API Key 已保存到本机");
        return renderSettings();
      }
    });
    view.addEventListener("change", (e) => {
      const t = e.target;
      if (t.matches("[data-sw]")) {
        if (t.dataset.src === "p") {
          state.prefs[t.dataset.sw] = t.checked;
          savePrefs();
          toast("设置已保存");
        } else setSetting(t.dataset.sw, t.checked);
      }
      if (t.id === "hoverDelay") {
        state.prefs.hover_delay_ms = Number(t.value);
        savePrefs();
        toast("设置已保存");
      }
    });
    view.addEventListener("input", (e) => {
      const t = e.target;
      if (t.id === "hoverDelay") $("#hoverDelayV").textContent = `${t.value} ms`;
      if (t.id === "vq") {
        state.vocab.q = t.value;
        state.vocab.sel = 0;
        clearTimeout(t._t);
        t._t = setTimeout(() => {
          const pos = t.selectionStart;
          paintVocab();
          const n = $("#vq");
          n.focus();
          n.setSelectionRange(pos, pos);
        }, 200);
      }
      if (t.id === "stInput") {
        t.style.height = "auto";
        t.style.height = `${t.scrollHeight}px`;
      }
    });
  }

  async function scanSteam() {
    toast("正在扫描 Steam 库…", "refresh");
    const r = await apiPost("/v07/scan/steam", {});
    if (r.error) return toast(r.error, "info");
    toast(r.count ? `已导入或更新 ${r.count} 款 Steam 游戏` : "没有发现新的 Steam 游戏", r.count ? "check" : "info");
    await loadGames();
    route();
    autoArtwork();
  }
  async function runCmd(c) {
    if (c === "add") return openWizard();
    if (c === "scan") return scanSteam();
    if (c === "cleanup") {
      const r = await apiPost("/v07/artwork/cleanup", {});
      return toast(`已清理 ${r.removed || 0} 个无用封面缓存`);
    }
    if (c === "diag") {
      const r = await apiPost("/v07/diagnostics/export", {});
      return toast(r.ok ? `诊断包已导出：${r.path}` : "导出诊断包失败", r.ok ? "check" : "info");
    }
  }

  /* ───────────── boot ───────────── */
  async function init() {
    if (store.get("eq.collapsed") === "1") {
      $("#app").classList.add("collapsed");
      $("#btnCollapse").dataset.tip = "展开侧栏";
    }
    initTooltips();
    initEvents();
    initWizardEvents();
    initReaderDrag();
    await loadSettings();
    await loadGames();
    await route();
    pollStatus();
    setInterval(pollStatus, 5000);
    setTimeout(autoArtwork, 600);
    window.EQ = { state, route, go, openWizard, setSetting, autoArtwork };
  }
  document.addEventListener("DOMContentLoaded", init);
})();
