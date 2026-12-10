(() => {
  "use strict";

  const state = {
    tab: "politics_economy", // politics_economy | game | manga | saved
    q: "",
    items: [],
    digest: null,
    status: {
      refreshing: false,
      enriching: false,
      last_updated: null,
      date_jst: "",
      show_thumbnails: true,
    },
    manga: {
      date_jst: "",
      offset: 0,
      picks: [],
      total_pool: 0,
    },
    savedArticleIds: loadJson("newsre_saved_articles", []),
    savedManga: loadJson("newsre_saved_manga", []), // list of manga objects
    readIds: new Set(loadJson("newsre_read_ids", [])),
    sources: [],
    deferredPrompt: null,
    authEnabled: false,
    pollTimer: null,
  };

  function loadJson(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch {
      return fallback;
    }
  }

  function saveJson(key, val) {
    try {
      localStorage.setItem(key, JSON.stringify(val));
    } catch {}
  }

  function escHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showToast(msg, duration = 2500) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.remove("show"), duration);
  }

  function formatTime(isoStr) {
    if (!isoStr) return "";
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return isoStr.slice(0, 16);
    const now = new Date();
    const diffMin = Math.floor((now - d) / 60000);
    const hh = String(d.getHours()).padStart(2, "0");
    const mm = String(d.getMinutes()).padStart(2, "0");
    const mo = d.getMonth() + 1;
    const da = d.getDate();

    if (diffMin >= 0 && diffMin < 1) return "たった今";
    if (diffMin >= 1 && diffMin < 60) return `${diffMin}分前`;
    if (diffMin >= 60 && diffMin < 360) return `${Math.floor(diffMin / 60)}時間前 (${hh}:${mm})`;
    const isToday = d.toDateString() === now.toDateString();
    return isToday ? `今日 ${hh}:${mm}` : `${mo}/${da} ${hh}:${mm}`;
  }

  function formatJpDate(dateStr) {
    if (!dateStr) return "";
    const parts = dateStr.split("-");
    if (parts.length !== 3) return dateStr;
    const d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
    const days = ["日", "月", "火", "水", "木", "金", "土"];
    return `${Number(parts[1])}月${Number(parts[2])}日(${days[d.getDay()]})`;
  }

  function initTheme() {
    applyTheme(localStorage.getItem("newsre_theme") || "dark");
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", theme === "light" ? "#f6f7f9" : "#0d1117");
    const btn = document.getElementById("btnTheme");
    if (btn) btn.textContent = theme === "light" ? "🌙" : "☀";
    localStorage.setItem("newsre_theme", theme);
  }

  function updateSavedBadge() {
    const el = document.getElementById("savedBadge");
    if (el) el.textContent = state.savedArticleIds.length + state.savedManga.length;
  }

  function updateTabVisibility() {
    document.querySelectorAll("[data-tab]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === state.tab);
    });

    const isManga = state.tab === "manga";
    const isPol = state.tab === "politics_economy";
    const isGame = state.tab === "game";
    const isSaved = state.tab === "saved";

    document.getElementById("mangaView").classList.toggle("visible", isManga);
    document.getElementById("feedList").style.display = isManga ? "none" : "flex";
    document.getElementById("searchRow").style.display = isPol || isGame ? "block" : "none";
    document.getElementById("gameIntro").classList.toggle("visible", isGame);
    document.getElementById("digestCard").classList.toggle(
      "visible",
      isPol && !state.q.trim() && state.digest && (state.digest.bullets || []).length > 0
    );

    if (isSaved) {
      document.getElementById("wakeBanner").classList.remove("visible");
    }
  }

  function updateSyncIndicators() {
    const st = state.status || {};
    const pill = document.getElementById("syncPill");
    const pillText = document.getElementById("syncPillText");
    const wake = document.getElementById("wakeBanner");
    const wakeText = document.getElementById("wakeText");
    const upd = document.getElementById("lastUpdated");

    if (st.last_updated) {
      const dateLabel = st.date_jst ? `${formatJpDate(st.date_jst)} ・ ` : "";
      upd.textContent = `${dateLabel}更新 ${formatTime(st.last_updated)}`;
    } else if (st.refreshing) {
      upd.textContent = "最新ニュースを取得中…";
    } else {
      upd.textContent = formatJpDate(st.date_jst) || "準備中…";
    }

    const showWake =
      state.tab !== "manga" &&
      state.tab !== "saved" &&
      !state.items.length &&
      (st.refreshing || st.enriching);
    wake.classList.toggle("visible", showWake);
    if (showWake) {
      wakeText.textContent = st.refreshing
        ? "最新ニュースを取得しています…（Render復帰時は数秒かかります）"
        : "記事の本文要約を整えています…";
    }

    const showPill = !showWake && (st.refreshing || st.enriching);
    pill.classList.toggle("visible", showPill);
    if (showPill) {
      pillText.textContent = st.refreshing ? "取得中" : "要約補完中";
    }

    scheduleAutoPoll(st.refreshing || st.enriching);
  }

  function scheduleAutoPoll(active) {
    clearTimeout(state.pollTimer);
    if (!active) return;
    const delay = !state.items.length ? 2200 : 3800;
    state.pollTimer = setTimeout(async () => {
      if (state.tab === "manga") {
        await fetchManga();
      } else {
        await fetchFeed(true);
      }
    }, delay);
  }

  function renderDigest() {
    const card = document.getElementById("digestCard");
    const list = document.getElementById("digestList");
    const show =
      state.tab === "politics_economy" &&
      !state.q.trim() &&
      state.digest &&
      Array.isArray(state.digest.bullets) &&
      state.digest.bullets.length > 0;

    card.classList.toggle("visible", show);
    if (!show) return;

    document.getElementById("digestDate").textContent = formatJpDate(state.digest.date_jst || state.status.date_jst);
    document.getElementById("digestMode").textContent = state.digest.mode === "ai" ? "✦ AI要約" : "自動要約";

    list.innerHTML = state.digest.bullets
      .map((b) => {
        const lbl = b.label || "主要";
        let cls = "";
        if (lbl.includes("政治")) cls = "pill-politics";
        else if (lbl.includes("経済")) cls = "pill-economy";
        else if (lbl.includes("国際")) cls = "pill-world";
        return `
          <li class="digest-item">
            <span class="digest-pill ${cls}">${escHtml(lbl)}</span>
            <a class="digest-link" href="${escHtml(b.url || "#")}" target="_blank" rel="noopener">
              ${escHtml(b.text || "")}
              ${b.source_name ? `<span class="digest-src">(${escHtml(b.source_name)})</span>` : ""}
            </a>
          </li>
        `;
      })
      .join("");
  }

  function renderArticleCardHtml(item) {
    const isRead = state.readIds.has(item.id);
    const isSaved = state.savedArticleIds.includes(item.id);
    const showThumb = state.status.show_thumbnails !== false && item.image_url;
    const summary = item.display_summary || "";
    const isPendingSummary = !summary && !item.enriched && state.status.enriching;

    const summaryHtml = summary
      ? `<p class="news-summary">${escHtml(summary)}</p>`
      : isPendingSummary
      ? `<p class="news-summary pending">記事の要点を取得中…</p>`
      : "";

    const thumbHtml = showThumb
      ? `<a class="news-thumb-wrap" href="${escHtml(item.url)}" target="_blank" rel="noopener" data-mark-read="${escHtml(item.id)}">
          <img class="news-thumb" src="${escHtml(item.image_url)}" alt="" loading="lazy" referrerpolicy="no-referrer" />
        </a>`
      : "";

    return `
      <article class="news-card ${isRead ? "is-read" : ""}" data-id="${escHtml(item.id)}">
        <div class="news-card-body">
          <div class="news-main">
            <div class="news-meta">
              <span class="news-source">${escHtml(item.source_name)}</span>
              <span>・</span>
              <span class="news-time">${escHtml(formatTime(item.published_at))}</span>
            </div>
            <a class="news-title" href="${escHtml(item.url)}" target="_blank" rel="noopener" data-mark-read="${escHtml(item.id)}">
              ${escHtml(item.title)}
            </a>
            ${summaryHtml}
          </div>
          ${thumbHtml}
        </div>
        <div class="news-footer">
          <button class="foot-btn ${isSaved ? "saved" : ""}" data-save-article="${escHtml(item.id)}">
            ${isSaved ? "🔖 保存済み" : "🔖 あとで読む"}
          </button>
          <a class="foot-link" href="${escHtml(item.url)}" target="_blank" rel="noopener" data-mark-read="${escHtml(item.id)}">
            元記事を読む ↗
          </a>
        </div>
      </article>
    `;
  }

  function attachImageFallbacks(rootEl) {
    rootEl.querySelectorAll("img.news-thumb").forEach((img) => {
      img.addEventListener("error", () => {
        const wrap = img.closest(".news-thumb-wrap");
        if (wrap) wrap.remove();
      });
    });
    rootEl.querySelectorAll("img.manga-cover").forEach((img) => {
      img.addEventListener("error", () => {
        const wrap = img.closest(".manga-cover-wrap");
        if (!wrap) return;
        const title = img.dataset.fallbackTitle || "";
        const demo = img.dataset.fallbackDemo || "";
        wrap.innerHTML = `<div class="manga-cover-fallback">
          <div class="manga-cover-fallback-demo">${escHtml(demo)}漫画</div>
          <div class="manga-cover-fallback-title">${escHtml(title)}</div>
        </div>`;
      });
    });
  }

  function renderFeed() {
    const list = document.getElementById("feedList");
    if (state.tab === "saved") {
      renderSavedView();
      return;
    }

    if (!state.items.length) {
      if (state.status.refreshing) {
        list.innerHTML = `<div class="skeleton-card"></div><div class="skeleton-card"></div><div class="skeleton-card"></div>`;
        return;
      }
      list.innerHTML = `<div class="empty-state">
        <div style="font-size:26px;margin-bottom:6px">📰</div>
        <div style="font-weight:700;margin-bottom:6px;color:var(--text)">記事が見つかりません</div>
        <div style="font-size:12.5px">検索条件を変えるか、右上の「更新」を押してください。</div>
      </div>`;
      return;
    }

    list.innerHTML = state.items.map(renderArticleCardHtml).join("");
    attachImageFallbacks(list);
  }

  function renderSavedView() {
    const list = document.getElementById("feedList");
    const hasArticles = state.items.length > 0;
    const hasManga = state.savedManga.length > 0;

    if (!hasArticles && !hasManga) {
      list.innerHTML = `<div class="empty-state">
        <div style="font-size:26px;margin-bottom:6px">🔖</div>
        <div style="font-weight:700;margin-bottom:6px;color:var(--text)">保存した記事・漫画はありません</div>
        <div style="font-size:12.5px">気になる記事の「あとで読む」や漫画の「気になる保存」を押すとここに並びます。</div>
      </div>`;
      return;
    }

    let html = "";
    if (hasManga) {
      html += `<div class="saved-section-title">📚 保存した漫画 (${state.savedManga.length})</div>`;
      html += `<div class="manga-grid ${state.savedManga.length > 1 ? "two-cols" : ""}">${state.savedManga.map(renderMangaCardHtml).join("")}</div>`;
    }
    if (hasArticles) {
      html += `<div class="saved-section-title" style="margin-top:${hasManga ? "14px" : "0"}">📰 保存した記事 (${state.items.length})</div>`;
      html += state.items.map(renderArticleCardHtml).join("");
    }
    list.innerHTML = html;
    attachImageFallbacks(list);
  }

  function renderMangaCardHtml(m) {
    const isSaved = state.savedManga.some((x) => x.id === m.id);
    const demoCls = m.demographic === "青年" ? "demo-seinen" : "demo-shonen";
    const cmoaUrl = `https://www.cmoa.jp/search/result/?header_word=${encodeURIComponent(m.title)}`;
    const amazonUrl = `https://www.amazon.co.jp/s?k=${encodeURIComponent(m.title + " 漫画")}`;

    const coverHtml = m.cover_url
      ? `<img class="manga-cover" src="${escHtml(m.cover_url)}" alt="${escHtml(m.title)}" loading="lazy" referrerpolicy="no-referrer" data-fallback-title="${escHtml(m.title)}" data-fallback-demo="${escHtml(m.demographic)}" />`
      : `<div class="manga-cover-fallback">
          <div class="manga-cover-fallback-demo">${escHtml(m.demographic)}漫画</div>
          <div class="manga-cover-fallback-title">${escHtml(m.title)}</div>
        </div>`;

    const genresHtml = (m.genres || [])
      .slice(0, 4)
      .map((g) => `<span class="genre-pill">${escHtml(g)}</span>`)
      .join("");

    const metaLines = [
      m.author ? `作：${m.author}` : "",
      m.magazine ? `掲載：${m.magazine}` : "",
      [m.start_year ? `${m.start_year}年〜` : "", m.status_label || ""].filter(Boolean).join(" / "),
    ].filter(Boolean);

    return `
      <article class="manga-card" data-manga-id="${escHtml(m.id)}">
        <div class="manga-top">
          <div class="manga-cover-wrap">${coverHtml}</div>
          <div class="manga-info">
            <div class="manga-badges">
              <span class="demo-pill ${demoCls}">${escHtml(m.demographic)}漫画</span>
              ${genresHtml}
            </div>
            <h2 class="manga-title">${escHtml(m.title)}</h2>
            <div class="manga-meta">
              ${metaLines.map((line) => `<span>${escHtml(line)}</span>`).join("")}
            </div>
          </div>
        </div>

        <div>
          <div class="manga-block-label">あらすじ</div>
          <p class="manga-synopsis">${escHtml(m.synopsis || "")}</p>
        </div>

        ${
          m.highlight
            ? `<div class="manga-highlight">
                <div class="manga-block-label" style="color:var(--accent-2)">注目ポイント</div>
                <div>${escHtml(m.highlight)}</div>
              </div>`
            : ""
        }

        <div class="manga-actions">
          <a class="manga-link-btn primary" href="${cmoaUrl}" target="_blank" rel="noopener">試し読みを探す ↗</a>
          <a class="manga-link-btn" href="${amazonUrl}" target="_blank" rel="noopener">Amazonで見る ↗</a>
          <button class="manga-link-btn ${isSaved ? "saved" : ""}" data-save-manga="${escHtml(m.id)}">
            ${isSaved ? "🔖 保存済み" : "🔖 気になる保存"}
          </button>
        </div>
      </article>
    `;
  }

  function renderManga() {
    const grid = document.getElementById("mangaGrid");
    const dateLabel = document.getElementById("mangaDateLabel");
    const btnToday = document.getElementById("btnMangaToday");

    const jpDate = formatJpDate(state.manga.date_jst);
    dateLabel.textContent = state.manga.offset > 0 ? `${jpDate} ・ 別の話題作` : `${jpDate} の日替わりピックアップ`;
    btnToday.style.display = state.manga.offset > 0 ? "inline-flex" : "none";

    const picks = state.manga.picks || [];
    grid.classList.toggle("two-cols", picks.length >= 2);
    if (!picks.length) {
      grid.innerHTML = `<div class="empty-state">注目漫画を読み込んでいます…</div>`;
      return;
    }

    grid.innerHTML = picks.map(renderMangaCardHtml).join("");
    attachImageFallbacks(grid);
  }

  async function fetchFeed(silent = false) {
    const params = new URLSearchParams();
    params.set("tab", state.tab);
    if (state.tab === "saved") {
      if (!state.savedArticleIds.length) {
        state.items = [];
        renderFeed();
        return;
      }
      params.set("ids", state.savedArticleIds.join(","));
    } else if (state.q.trim()) {
      params.set("q", state.q.trim());
    }
    params.set("limit", state.tab === "game" ? "30" : "55");

    try {
      const res = await fetch(`/api/feed?${params.toString()}`);
      if (res.status === 401) {
        showAuthOverlay();
        return;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.items = data.items || [];
      state.digest = data.digest || null;
      if (data.status) state.status = data.status;

      updateTabVisibility();
      renderDigest();
      renderFeed();
      updateSyncIndicators();
    } catch (err) {
      if (!silent) showToast("読み込みエラー: " + err.message);
    }
  }

  async function fetchManga() {
    try {
      const res = await fetch(`/api/manga?offset=${encodeURIComponent(state.manga.offset)}`);
      if (res.status === 401) {
        showAuthOverlay();
        return;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.manga = {
        date_jst: data.date_jst || "",
        offset: Number(data.offset) || 0,
        picks: data.picks || [],
        total_pool: Number(data.total_pool) || 0,
      };
      renderManga();
    } catch (err) {
      showToast("漫画データの読み込みに失敗: " + err.message);
    }
  }

  async function refreshAll(silent = false) {
    const icon = document.getElementById("refreshIcon");
    const btn = document.getElementById("btnRefresh");
    icon.classList.add("spin");
    btn.disabled = true;
    try {
      const res = await fetch("/api/refresh", { method: "POST" });
      if (res.status === 401) {
        showAuthOverlay();
        return;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await Promise.all([
        state.tab === "manga" ? fetchManga() : fetchFeed(true),
        fetchSources(),
      ]);
      if (!silent) showToast("最新ニュースを更新しました");
    } catch (err) {
      if (!silent) showToast("更新に失敗しました: " + err.message);
    } finally {
      icon.classList.remove("spin");
      btn.disabled = false;
    }
  }

  async function fetchSources() {
    try {
      const res = await fetch("/api/sources");
      if (!res.ok) return;
      const data = await res.json();
      state.sources = data.sources || [];
      renderSourceStatuses();
    } catch {}
  }

  function renderSourceStatuses() {
    const el = document.getElementById("sourceStatusList");
    if (!state.sources.length) {
      el.innerHTML = '<div style="font-size:12px;color:var(--text-muted)">まだ取得履歴がありません。</div>';
      return;
    }
    el.innerHTML = state.sources
      .map(
        (s) => `
        <div class="source-row">
          <div>
            <span class="status-dot dot-${escHtml(s.status)}"></span>
            <strong>${escHtml(s.source_name)}</strong>
            <div style="font-size:11px;color:var(--text-muted);margin-left:14px">${escHtml(s.message)}</div>
          </div>
          <div style="text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums">
            <strong>${s.item_count}件</strong>
            <div style="font-size:10px;color:var(--text-muted)">${escHtml(formatTime(s.last_fetched_at))}</div>
          </div>
        </div>`
      )
      .join("");
  }

  async function openSettingsModal() {
    document.getElementById("settingsModal").classList.add("open");
    await fetchSources();
    try {
      const res = await fetch("/api/settings");
      if (!res.ok) return;
      const data = await res.json();
      const s = data.settings || {};
      document.getElementById("setShowThumbs").checked = s.show_thumbnails !== false;
      document.getElementById("setMangaCount").value = String(s.manga_daily_count || 2);
      document.getElementById("setRefreshMin").value = s.auto_refresh_minutes || 20;
      document.getElementById("setGeminiKey").value = s.gemini_api_key || "";
      document.getElementById("geminiKeyBadge").textContent = s.has_gemini_key ? "✓ 登録済" : "";
      document.getElementById("setGeminiModel").value = s.gemini_model || "gemini-2.5-flash";
    } catch {}
  }

  async function saveSettingsForm() {
    const payload = {
      show_thumbnails: document.getElementById("setShowThumbs").checked,
      manga_daily_count: Number(document.getElementById("setMangaCount").value) || 2,
      auto_refresh_minutes: Number(document.getElementById("setRefreshMin").value) || 20,
      gemini_api_key: document.getElementById("setGeminiKey").value.trim(),
      gemini_model: document.getElementById("setGeminiModel").value,
    };
    try {
      const res = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      state.status.show_thumbnails = payload.show_thumbnails;
      document.getElementById("settingsModal").classList.remove("open");
      showToast("設定を保存しました");
      if (state.tab === "manga") await fetchManga();
      else renderFeed();
    } catch (err) {
      showToast("設定の保存に失敗: " + err.message);
    }
  }

  async function openMobileModal() {
    document.getElementById("settingsModal").classList.remove("open");
    document.getElementById("mobileModal").classList.add("open");
    try {
      const res = await fetch("/api/mobile-info");
      const data = await res.json();
      document.getElementById("mobileQrWrap").innerHTML = data.qr_svg || "";
      document.getElementById("mobileUrlInput").value = data.primary_url || location.origin;
    } catch {
      document.getElementById("mobileUrlInput").value = location.origin;
    }
  }

  function toggleSavedArticle(id) {
    const idx = state.savedArticleIds.indexOf(id);
    if (idx >= 0) {
      state.savedArticleIds.splice(idx, 1);
      showToast("保存を解除しました");
    } else {
      state.savedArticleIds.unshift(id);
      showToast("あとで読むに保存しました");
    }
    saveJson("newsre_saved_articles", state.savedArticleIds);
    updateSavedBadge();
    if (state.tab === "saved") fetchFeed(true);
    else renderFeed();
  }

  function toggleSavedManga(mangaId) {
    const idx = state.savedManga.findIndex((x) => x.id === mangaId);
    if (idx >= 0) {
      state.savedManga.splice(idx, 1);
      showToast("漫画の保存を解除しました");
    } else {
      const found = state.manga.picks.find((x) => x.id === mangaId);
      if (found) {
        state.savedManga.unshift(found);
        showToast(`『${found.title}』を保存しました`);
      }
    }
    saveJson("newsre_saved_manga", state.savedManga);
    updateSavedBadge();
    if (state.tab === "saved") renderSavedView();
    else renderManga();
  }

  function bindEvents() {
    // Primary tabs (desktop + mobile bottom nav)
    document.querySelectorAll("[data-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextTab = btn.dataset.tab;
        if (!nextTab) return;
        state.tab = nextTab;
        updateTabVisibility();
        if (state.tab === "manga") {
          fetchManga();
        } else {
          fetchFeed();
        }
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
    });

    // Search
    let searchTimer = null;
    const searchInput = document.getElementById("searchInput");
    const searchClear = document.getElementById("searchClear");
    searchInput.addEventListener("input", () => {
      state.q = searchInput.value;
      searchClear.classList.toggle("visible", !!state.q);
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => fetchFeed(true), 240);
    });
    searchClear.addEventListener("click", () => {
      searchInput.value = "";
      state.q = "";
      searchClear.classList.remove("visible");
      fetchFeed(true);
    });

    // Manga shuffle / reset
    document.getElementById("btnMangaNext").addEventListener("click", () => {
      state.manga.offset += 1;
      fetchManga();
    });
    document.getElementById("btnMangaToday").addEventListener("click", () => {
      state.manga.offset = 0;
      fetchManga();
    });

    // Delegated clicks on feed & manga containers
    document.getElementById("feedList").addEventListener("click", (e) => {
      const saveArt = e.target.closest("[data-save-article]");
      if (saveArt) {
        toggleSavedArticle(saveArt.dataset.saveArticle);
        return;
      }
      const saveManga = e.target.closest("[data-save-manga]");
      if (saveManga) {
        toggleSavedManga(saveManga.dataset.saveManga);
        return;
      }
      const readLink = e.target.closest("[data-mark-read]");
      if (readLink) {
        const id = readLink.dataset.markRead;
        state.readIds.add(id);
        saveJson("newsre_read_ids", Array.from(state.readIds).slice(-350));
        const card = readLink.closest(".news-card");
        if (card) card.classList.add("is-read");
      }
    });

    document.getElementById("mangaGrid").addEventListener("click", (e) => {
      const saveManga = e.target.closest("[data-save-manga]");
      if (saveManga) {
        toggleSavedManga(saveManga.dataset.saveManga);
      }
    });

    // Topbar actions
    document.getElementById("btnRefresh").addEventListener("click", () => refreshAll(false));
    document.getElementById("btnSettings").addEventListener("click", openSettingsModal);
    document.getElementById("btnOpenMobile").addEventListener("click", openMobileModal);
    document.getElementById("btnTheme").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "dark";
      applyTheme(cur === "dark" ? "light" : "dark");
    });

    // Settings / Modals
    document.getElementById("btnSaveSettings").addEventListener("click", saveSettingsForm);
    document.querySelectorAll("[data-close]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.getElementById(btn.dataset.close).classList.remove("open");
      });
    });
    document.querySelectorAll(".modal-backdrop").forEach((bd) => {
      bd.addEventListener("click", (e) => {
        if (e.target === bd) bd.classList.remove("open");
      });
    });
    document.getElementById("btnCopyUrl").addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(document.getElementById("mobileUrlInput").value);
        showToast("URLをコピーしました");
      } catch {
        showToast("コピーに失敗しました");
      }
    });

    // Auth overlay
    document.getElementById("authForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = document.getElementById("authPasscodeInput");
      const errEl = document.getElementById("authError");
      const btn = document.getElementById("btnAuthSubmit");
      errEl.textContent = "";
      btn.disabled = true;
      btn.textContent = "確認中…";
      try {
        const res = await fetch("/api/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ passcode: input.value }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          errEl.textContent = data.detail || "パスコードが正しくありません。";
          input.select();
          return;
        }
        input.value = "";
        hideAuthOverlay();
        await bootData();
      } catch {
        errEl.textContent = "通信エラーが発生しました。";
      } finally {
        btn.disabled = false;
        btn.textContent = "ロック解除";
      }
    });

    document.getElementById("btnLockApp").addEventListener("click", async () => {
      await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
      document.getElementById("settingsModal").classList.remove("open");
      state.items = [];
      renderFeed();
      showAuthOverlay();
      showToast("アプリをロックしました");
    });

    // PWA Install Prompt
    window.addEventListener("beforeinstallprompt", (e) => {
      e.preventDefault();
      state.deferredPrompt = e;
      const btn = document.getElementById("btnPwaInstall");
      if (btn) btn.style.display = "inline-flex";
    });
    document.getElementById("btnPwaInstall").addEventListener("click", async () => {
      if (!state.deferredPrompt) return;
      state.deferredPrompt.prompt();
      await state.deferredPrompt.userChoice;
      state.deferredPrompt = null;
      document.getElementById("btnPwaInstall").style.display = "none";
    });
  }

  function showAuthOverlay() {
    document.getElementById("authOverlay").classList.add("open");
    setTimeout(() => document.getElementById("authPasscodeInput")?.focus(), 80);
  }

  function hideAuthOverlay() {
    document.getElementById("authOverlay").classList.remove("open");
  }

  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
  }

  async function bootData() {
    await fetchFeed(true);
    // Render free-plan cold start: if DB is empty and background loop hasn't populated yet, trigger refresh
    if (!state.items.length && !state.status.refreshing) {
      refreshAll(true);
    }
  }

  async function init() {
    initTheme();
    bindEvents();
    updateSavedBadge();
    updateTabVisibility();
    registerServiceWorker();

    try {
      const res = await fetch("/api/auth/status");
      if (res.ok) {
        const authInfo = await res.json();
        state.authEnabled = !!authInfo.auth_enabled;
        const lockBtn = document.getElementById("btnLockApp");
        if (lockBtn) lockBtn.style.display = state.authEnabled ? "inline-flex" : "none";
        if (authInfo.auth_enabled && !authInfo.authenticated) {
          showAuthOverlay();
          return;
        }
      }
    } catch {}

    await bootData();

    // Gentle UI sync every 5 minutes
    setInterval(() => {
      if (document.visibilityState === "visible" && state.tab !== "manga") {
        fetchFeed(true);
      }
    }, 5 * 60 * 1000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
