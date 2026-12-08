(() => {
  "use strict";

  const POS_TAGS = new Set(["上方修正", "自社株買い", "増配・特別配当", "TOB・M&A", "株式分割", "株主優待", "提携・受注", "新製品・承認"]);
  const NEG_TAGS = new Set(["下方修正", "希薄化・増資", "減配・無配", "不祥事・リスク"]);

  const state = {
    category: "all",
    sentiment: "all",
    minImportance: 1,
    tag: "",
    q: "",
    sort: "latest",
    savedMode: "watch", // watch | bookmarks
    watchlist: loadJson("jp_radar_watchlist", ["7203", "6758", "9984", "8035"]),
    bookmarks: loadJson("jp_radar_bookmarks", []),
    readIds: new Set(loadJson("jp_radar_read", [])),
    items: [],
    sources: [],
    deferredPrompt: null,
    isLoading: false,
    authEnabled: false,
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

  function showToast(msg, duration = 2800) {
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
    if (diffMin >= 1 && diffMin < 60) return `${diffMin}分前 (${hh}:${mm})`;
    if (diffMin >= 60 && diffMin < 360) return `${Math.floor(diffMin / 60)}時間前 (${hh}:${mm})`;
    const isToday = d.toDateString() === now.toDateString();
    return isToday ? `今日 ${hh}:${mm}` : `${mo}/${da} ${hh}:${mm}`;
  }

  function starsHtml(n) {
    const score = Math.max(1, Math.min(5, Number(n) || 1));
    return "★".repeat(score) + '<span style="opacity:.25">' + "★".repeat(5 - score) + "</span>";
  }

  function sentimentLabel(s) {
    if (s === "positive") return "好材料";
    if (s === "negative") return "悪材料";
    return "中立";
  }

  function initTheme() {
    const saved = localStorage.getItem("jp_radar_theme") || "dark";
    applyTheme(saved);
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", theme === "light" ? "#f1f5f9" : "#0b1120");
    const btn = document.getElementById("btnTheme");
    if (btn) btn.textContent = theme === "light" ? "🌙" : "☀";
    localStorage.setItem("jp_radar_theme", theme);
  }

  function renderWatchlistChips() {
    const wrap = document.getElementById("watchChips");
    if (!state.watchlist.length) {
      wrap.innerHTML = '<span style="font-size:12px;color:var(--text-muted)">監視銘柄が未登録です。上の入力欄または各ニュースの「監視」ボタンから追加できます。</span>';
      return;
    }
    wrap.innerHTML = state.watchlist
      .map(
        (code) =>
          `<span class="watch-chip">
            <span data-filter-code="${escHtml(code)}" style="cursor:pointer">${escHtml(code)}</span>
            <button data-remove-watch="${escHtml(code)}" title="削除">✕</button>
          </span>`
      )
      .join("");
  }

  function updateCategoryUI() {
    document.querySelectorAll("[data-cat]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.cat === state.category);
    });
    const wlPanel = document.getElementById("watchlistPanel");
    wlPanel.classList.toggle("visible", state.category === "saved");
    document.getElementById("segWatch").classList.toggle("active", state.savedMode === "watch");
    document.getElementById("segBookmarks").classList.toggle("active", state.savedMode === "bookmarks");
    renderWatchlistChips();
    updateSavedCounter();
  }

  function updateSavedCounter() {
    const el = document.getElementById("cnt-saved");
    if (el) el.textContent = state.bookmarks.length + state.watchlist.length;
  }

  function updateKpiActiveStates() {
    document.getElementById("kpiAll").classList.toggle("active", state.sentiment === "all" && state.minImportance === 1);
    document.getElementById("kpiHigh").classList.toggle("active", state.minImportance >= 4 && state.sentiment === "all");
    document.getElementById("kpiPos").classList.toggle("active", state.sentiment === "positive");
    document.getElementById("kpiNeg").classList.toggle("active", state.sentiment === "negative");
  }

  async function fetchItems() {
    const params = new URLSearchParams();
    if (state.category === "saved") {
      if (state.savedMode === "bookmarks") {
        if (!state.bookmarks.length) {
          state.items = [];
          renderFeed();
          return;
        }
        params.set("ids", state.bookmarks.join(","));
      } else {
        if (!state.watchlist.length) {
          state.items = [];
          renderFeed();
          return;
        }
        params.set("codes", state.watchlist.join(","));
      }
    } else if (state.category !== "all") {
      params.set("category", state.category);
    }

    if (state.sentiment !== "all") params.set("sentiment", state.sentiment);
    if (state.minImportance > 1) params.set("min_importance", String(state.minImportance));
    if (state.tag) params.set("tag", state.tag);
    if (state.q.trim()) params.set("q", state.q.trim());
    params.set("sort", state.sort);
    params.set("limit", "140");

    try {
      const res = await fetch(`/api/items?${params.toString()}`);
      if (res.status === 401) {
        showAuthOverlay();
        return;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.items = data.items || [];
      renderStats(data.stats || {});
      renderFeed();
      updateBanner();
    } catch (err) {
      showToast("データ読み込みエラー: " + err.message);
    }
  }

  function renderStats(stats) {
    document.getElementById("kpiTodayVal").textContent = stats.today_count ?? 0;
    document.getElementById("kpiHighVal").textContent = stats.high_impact ?? 0;
    document.getElementById("kpiPosVal").textContent = stats.positive ?? 0;
    document.getElementById("kpiNegVal").textContent = stats.negative ?? 0;

    const byCat = stats.by_category || {};
    document.getElementById("cnt-all").textContent = stats.total ?? 0;
    document.getElementById("cnt-tdnet").textContent = byCat.tdnet ?? 0;
    document.getElementById("cnt-news").textContent = byCat.news ?? 0;
    document.getElementById("cnt-edinet").textContent = byCat.edinet ?? 0;
    document.getElementById("cnt-prtimes").textContent = byCat.prtimes ?? 0;
    updateSavedCounter();

    const upd = document.getElementById("lastUpdated");
    if (stats.last_updated) {
      upd.textContent = `最終更新: ${formatTime(stats.last_updated)} / 計${stats.total ?? 0}件`;
    } else {
      upd.textContent = "初回データ取得中…";
    }
  }

  function renderFeed() {
    const list = document.getElementById("feedList");
    if (!state.items.length) {
      const hint =
        state.category === "saved"
          ? state.savedMode === "bookmarks"
            ? "保存済みの記事がありません。気になるカードの「★ 保存」を押してください。"
            : "監視銘柄に一致する直近のニュース・開示はまだありません。"
          : "条件に一致するニュース・適時開示がありません。フィルタを緩めるか「更新」を押してください。";
      list.innerHTML = `<div class="empty-state">
        <div style="font-size:26px;margin-bottom:6px">📭</div>
        <div style="font-weight:700;margin-bottom:6px;color:var(--text)">該当データなし</div>
        <div style="font-size:12.5px">${escHtml(hint)}</div>
      </div>`;
      return;
    }

    list.innerHTML = state.items.map(renderCardHtml).join("");
  }

  function renderCardHtml(item) {
    const sent = item.effective_sentiment || "neutral";
    const imp = item.effective_importance || 2;
    const isRead = state.readIds.has(item.id);
    const isBookmarked = state.bookmarks.includes(item.id);
    const isWatched = item.stock_code && state.watchlist.includes(item.stock_code);

    const tagsHtml = (item.tags || [])
      .map((t) => {
        const cls = POS_TAGS.has(t) ? "tag-pos" : NEG_TAGS.has(t) ? "tag-neg" : "";
        return `<span class="tag-pill ${cls}" data-click-tag="${escHtml(t)}">#${escHtml(t)}</span>`;
      })
      .join("");

    const insightHtml = item.is_ai_analyzed
      ? `<div class="insight-box ai-box">
          <div class="insight-header">
            <span>✦ AI 株価インパクト分析</span>
            <span style="opacity:.75">${escHtml(item.ai_model || "")}</span>
          </div>
          <div>${escHtml(item.ai_summary || "")}</div>
          ${item.ai_impact_reason ? `<div class="insight-reason">💡 ${escHtml(item.ai_impact_reason)}</div>` : ""}
        </div>`
      : `<div class="insight-box">
          <div>${escHtml(item.rule_reason || item.summary || "")}</div>
          ${item.summary && item.rule_reason && !item.summary.startsWith("企業:") ? `<div class="insight-reason">${escHtml(item.summary)}</div>` : ""}
        </div>`;

    return `
      <article class="card sent-${escHtml(sent)} ${isRead ? "is-read" : ""}" data-id="${escHtml(item.id)}">
        <div class="card-meta">
          <span class="src-badge src-${escHtml(item.category)}">${escHtml(item.source_name)}</span>
          ${item.stock_code ? `<span class="code-badge" data-filter-code="${escHtml(item.stock_code)}" title="この銘柄で絞り込む">${escHtml(item.stock_code)}</span>` : ""}
          ${item.company_name ? `<span class="company-name" title="${escHtml(item.company_name)}">${escHtml(item.company_name)}</span>` : ""}
          <span class="sent-pill ${escHtml(sent)}">${sentimentLabel(sent)}</span>
          <span class="stars" title="重要度 ${imp}/5">${starsHtml(imp)}</span>
          <span class="time-label">${escHtml(formatTime(item.published_at))}</span>
        </div>

        <a class="card-title" href="${escHtml(item.url)}" target="_blank" rel="noopener" data-mark-read="${escHtml(item.id)}">
          ${escHtml(item.title)}
        </a>

        ${tagsHtml ? `<div class="tag-row">${tagsHtml}</div>` : ""}
        ${insightHtml}

        <div class="card-actions">
          <button class="act-btn ai-trigger" data-ai-id="${escHtml(item.id)}">
            ✦ ${item.is_ai_analyzed ? "AI再分析" : "AI分析"}
          </button>
          <button class="act-btn ${isBookmarked ? "active" : ""}" data-bm-id="${escHtml(item.id)}">
            ${isBookmarked ? "★ 保存済" : "☆ 保存"}
          </button>
          ${item.stock_code ? `<button class="act-btn ${isWatched ? "active" : ""}" data-watch-code="${escHtml(item.stock_code)}">${isWatched ? "👁 監視中" : "＋ 監視"}</button>` : ""}
          ${item.stock_code ? `<a class="act-btn" href="https://kabutan.jp/stock/?code=${encodeURIComponent(item.stock_code)}" target="_blank" rel="noopener">株探 ↗</a>` : ""}
          <a class="act-btn link-open" href="${escHtml(item.url)}" target="_blank" rel="noopener" data-mark-read="${escHtml(item.id)}">
            ${item.category === "tdnet" ? "開示PDF ↗" : "元記事 ↗"}
          </a>
        </div>
      </article>
    `;
  }

  async function refreshFeeds(silent = false) {
    const icon = document.getElementById("refreshIcon");
    const btn = document.getElementById("btnRefresh");
    icon.classList.add("spin");
    btn.disabled = true;
    try {
      const res = await fetch("/api/refresh", { method: "POST" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      await Promise.all([fetchItems(), fetchSources()]);
      if (!silent) {
        showToast(`最新データを更新しました（${data.total_saved}件処理）`);
      }
    } catch (err) {
      if (!silent) showToast("更新に失敗しました: " + err.message);
    } finally {
      icon.classList.remove("spin");
      btn.disabled = false;
    }
  }

  async function analyzeOne(itemId, btnEl) {
    const orig = btnEl.textContent;
    btnEl.disabled = true;
    btnEl.textContent = "✦ 分析中…";
    try {
      const res = await fetch(`/api/items/${encodeURIComponent(itemId)}/analyze`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "AI分析エラー", 4200);
        if (res.status === 400) openSettingsModal();
        return;
      }
      const idx = state.items.findIndex((i) => i.id === itemId);
      if (idx >= 0 && data.item) {
        state.items[idx] = data.item;
        renderFeed();
      }
      showToast("AI分析が完了しました");
    } catch (err) {
      showToast("通信エラー: " + err.message);
    } finally {
      btnEl.disabled = false;
      btnEl.textContent = orig;
    }
  }

  async function analyzeBatch() {
    const btn = document.getElementById("btnBatchAi");
    btn.disabled = true;
    showToast("重要ニュース（★4以上）をAIで一括分析中…", 6000);
    try {
      const res = await fetch("/api/analyze-batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ limit: 5, min_importance: 4 }),
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "一括AI分析エラー", 4200);
        if (res.status === 400) openSettingsModal();
        return;
      }
      await fetchItems();
      showToast(data.analyzed ? `${data.analyzed}件の重要ニュースをAI分析しました` : (data.message || "完了しました"));
    } catch (err) {
      showToast("AI一括分析に失敗: " + err.message);
    } finally {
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
      updateBanner();
    } catch {}
  }

  function updateBanner() {
    const banner = document.getElementById("infoBanner");
    const text = document.getElementById("infoBannerText");
    const edinet = state.sources.find((s) => s.source_id === "edinet");
    if (state.category === "edinet" && edinet && edinet.status === "needs_key") {
      text.textContent = "EDINET APIキー未設定のため現在は大量保有・TOB速報ニュースを表示中。設定で無料キーを登録すると金融庁の一次書類を直接取得できます。";
      banner.classList.add("visible");
    } else {
      banner.classList.remove("visible");
    }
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
      const data = await res.json();
      const s = data.settings || {};
      document.getElementById("setAiProvider").value = s.ai_provider || "auto";
      document.getElementById("setGeminiKey").value = s.gemini_api_key || "";
      document.getElementById("geminiKeyBadge").textContent = s.has_gemini_key ? "✓ 登録済" : "";
      document.getElementById("setGeminiModel").value = s.gemini_model || "gemini-2.5-flash";
      document.getElementById("setOllamaUrl").value = s.ollama_url || "http://127.0.0.1:11434";
      document.getElementById("setOllamaModel").value = s.ollama_model || "";
      document.getElementById("setEdinetKey").value = s.edinet_api_key || "";
      document.getElementById("edinetKeyBadge").textContent = s.has_edinet_key ? "✓ 登録済" : "";
      document.getElementById("setRefreshMin").value = s.auto_refresh_minutes || 10;

      const olBadge = document.getElementById("ollamaStatusBadge");
      olBadge.textContent = data.ollama_available ? `✓ 稼働中 (${data.ollama_models.length}モデル)` : "未起動";
      olBadge.style.color = data.ollama_available ? "var(--pos)" : "var(--text-muted)";

      const dl = document.getElementById("ollamaModelList");
      dl.innerHTML = (data.ollama_models || []).map((m) => `<option value="${escHtml(m)}"></option>`).join("");
    } catch {}
  }

  async function saveSettingsForm() {
    const payload = {
      ai_provider: document.getElementById("setAiProvider").value,
      gemini_api_key: document.getElementById("setGeminiKey").value.trim(),
      gemini_model: document.getElementById("setGeminiModel").value,
      ollama_url: document.getElementById("setOllamaUrl").value.trim(),
      ollama_model: document.getElementById("setOllamaModel").value.trim(),
      edinet_api_key: document.getElementById("setEdinetKey").value.trim(),
      auto_refresh_minutes: Number(document.getElementById("setRefreshMin").value) || 10,
    };
    try {
      const res = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      document.getElementById("settingsModal").classList.remove("open");
      showToast("設定を保存しました");
    } catch (err) {
      showToast("設定の保存に失敗: " + err.message);
    }
  }

  async function openMobileModal() {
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

  function toggleBookmark(id) {
    const idx = state.bookmarks.indexOf(id);
    if (idx >= 0) {
      state.bookmarks.splice(idx, 1);
      showToast("保存を解除しました");
    } else {
      state.bookmarks.unshift(id);
      showToast("保存リストに追加しました");
    }
    saveJson("jp_radar_bookmarks", state.bookmarks);
    updateSavedCounter();
    renderFeed();
  }

  function toggleWatch(code) {
    const clean = code.trim().toUpperCase();
    if (!clean) return;
    const idx = state.watchlist.indexOf(clean);
    if (idx >= 0) {
      state.watchlist.splice(idx, 1);
      showToast(`銘柄 ${clean} の監視を解除しました`);
    } else {
      state.watchlist.unshift(clean);
      showToast(`銘柄 ${clean} を監視リストに追加しました`);
    }
    saveJson("jp_radar_watchlist", state.watchlist);
    renderWatchlistChips();
    updateSavedCounter();
    if (state.category === "saved") fetchItems();
    else renderFeed();
  }

  function bindEvents() {
    // Category tabs (desktop + mobile bottom nav)
    document.querySelectorAll("[data-cat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.category = btn.dataset.cat;
        updateCategoryUI();
        fetchItems();
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
    });

    // KPI quick filters
    document.getElementById("kpiAll").addEventListener("click", () => {
      state.sentiment = "all";
      state.minImportance = 1;
      document.getElementById("importanceSelect").value = "1";
      updateKpiActiveStates();
      fetchItems();
    });
    document.getElementById("kpiHigh").addEventListener("click", () => {
      state.sentiment = "all";
      state.minImportance = state.minImportance >= 4 ? 1 : 4;
      document.getElementById("importanceSelect").value = String(state.minImportance);
      updateKpiActiveStates();
      fetchItems();
    });
    document.getElementById("kpiPos").addEventListener("click", () => {
      state.sentiment = state.sentiment === "positive" ? "all" : "positive";
      updateKpiActiveStates();
      fetchItems();
    });
    document.getElementById("kpiNeg").addEventListener("click", () => {
      state.sentiment = state.sentiment === "negative" ? "all" : "negative";
      updateKpiActiveStates();
      fetchItems();
    });

    // Search
    let searchTimer = null;
    const searchInput = document.getElementById("searchInput");
    const searchClear = document.getElementById("searchClear");
    searchInput.addEventListener("input", () => {
      state.q = searchInput.value;
      searchClear.classList.toggle("visible", !!state.q);
      clearTimeout(searchTimer);
      searchTimer = setTimeout(fetchItems, 260);
    });
    searchClear.addEventListener("click", () => {
      searchInput.value = "";
      state.q = "";
      searchClear.classList.remove("visible");
      fetchItems();
    });

    // Sort & Importance select
    document.getElementById("sortSelect").addEventListener("change", (e) => {
      state.sort = e.target.value;
      fetchItems();
    });
    document.getElementById("importanceSelect").addEventListener("change", (e) => {
      state.minImportance = Number(e.target.value) || 1;
      updateKpiActiveStates();
      fetchItems();
    });

    // Catalyst chips
    document.getElementById("tagBar").addEventListener("click", (e) => {
      const btn = e.target.closest(".chip");
      if (!btn) return;
      state.tag = btn.dataset.tag || "";
      document.querySelectorAll("#tagBar .chip").forEach((c) => c.classList.toggle("active", c === btn));
      fetchItems();
    });

    // Feed delegated actions
    document.getElementById("feedList").addEventListener("click", (e) => {
      const aiBtn = e.target.closest("[data-ai-id]");
      if (aiBtn) {
        analyzeOne(aiBtn.dataset.aiId, aiBtn);
        return;
      }
      const bmBtn = e.target.closest("[data-bm-id]");
      if (bmBtn) {
        toggleBookmark(bmBtn.dataset.bmId);
        return;
      }
      const watchBtn = e.target.closest("[data-watch-code]");
      if (watchBtn) {
        toggleWatch(watchBtn.dataset.watchCode);
        return;
      }
      const codeBadge = e.target.closest("[data-filter-code]");
      if (codeBadge) {
        const code = codeBadge.dataset.filterCode;
        searchInput.value = code;
        state.q = code;
        searchClear.classList.add("visible");
        fetchItems();
        return;
      }
      const tagPill = e.target.closest("[data-click-tag]");
      if (tagPill) {
        const t = tagPill.dataset.clickTag;
        state.tag = state.tag === t ? "" : t;
        document.querySelectorAll("#tagBar .chip").forEach((c) => c.classList.toggle("active", (c.dataset.tag || "") === state.tag));
        fetchItems();
        return;
      }
      const readLink = e.target.closest("[data-mark-read]");
      if (readLink) {
        const id = readLink.dataset.markRead;
        state.readIds.add(id);
        saveJson("jp_radar_read", Array.from(state.readIds).slice(-400));
        const card = readLink.closest(".card");
        if (card) card.classList.add("is-read");
      }
    });

    // Watchlist panel controls
    document.getElementById("segWatch").addEventListener("click", () => {
      state.savedMode = "watch";
      updateCategoryUI();
      fetchItems();
    });
    document.getElementById("segBookmarks").addEventListener("click", () => {
      state.savedMode = "bookmarks";
      updateCategoryUI();
      fetchItems();
    });
    document.getElementById("btnAddWatch").addEventListener("click", () => {
      const input = document.getElementById("watchCodeInput");
      const raw = input.value.trim();
      if (!raw) return;
      raw.split(/[,、\s]+/).forEach((c) => {
        const clean = c.trim().toUpperCase();
        if (clean && !state.watchlist.includes(clean)) {
          state.watchlist.unshift(clean);
        }
      });
      input.value = "";
      saveJson("jp_radar_watchlist", state.watchlist);
      renderWatchlistChips();
      updateSavedCounter();
      fetchItems();
    });
    document.getElementById("watchChips").addEventListener("click", (e) => {
      const rem = e.target.closest("[data-remove-watch]");
      if (rem) {
        toggleWatch(rem.dataset.removeWatch);
        return;
      }
      const filt = e.target.closest("[data-filter-code]");
      if (filt) {
        searchInput.value = filt.dataset.filterCode;
        state.q = filt.dataset.filterCode;
        searchClear.classList.add("visible");
        fetchItems();
      }
    });

    // Header actions
    document.getElementById("btnRefresh").addEventListener("click", () => refreshFeeds(false));
    document.getElementById("btnBatchAi").addEventListener("click", analyzeBatch);
    document.getElementById("btnSettings").addEventListener("click", openSettingsModal);
    document.getElementById("infoBannerBtn").addEventListener("click", openSettingsModal);
    document.getElementById("btnMobile").addEventListener("click", openMobileModal);
    document.getElementById("btnTheme").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "dark";
      applyTheme(cur === "dark" ? "light" : "dark");
    });

    // Auth lock form & manual lock button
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

    // Modals close & actions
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
    document.getElementById("btnSaveSettings").addEventListener("click", saveSettingsForm);
    document.getElementById("btnCopyUrl").addEventListener("click", async () => {
      const val = document.getElementById("mobileUrlInput").value;
      try {
        await navigator.clipboard.writeText(val);
        showToast("URLをコピーしました");
      } catch {
        showToast("コピーに失敗しました");
      }
    });

    // PWA native install prompt (Android Chrome / Desktop Edge/Chrome)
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

  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
  }

  function showAuthOverlay() {
    document.getElementById("authOverlay").classList.add("open");
    setTimeout(() => document.getElementById("authPasscodeInput")?.focus(), 80);
  }

  function hideAuthOverlay() {
    document.getElementById("authOverlay").classList.remove("open");
  }

  async function bootData() {
    await Promise.all([fetchItems(), fetchSources()]);
    // If database is empty on first boot (e.g. cold start on cloud), trigger an immediate live refresh
    if (!state.items.length) {
      await refreshFeeds(true);
    }
  }

  async function init() {
    initTheme();
    bindEvents();
    updateCategoryUI();
    updateKpiActiveStates();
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

    // Periodic UI sync every 3 minutes
    setInterval(() => {
      if (!document.getElementById("authOverlay").classList.contains("open")) {
        fetchItems();
      }
    }, 180000);
  }

  init();
})();
