(() => {
  "use strict";
  const data = JSON.parse(document.getElementById("workspace-data").textContent);
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  const layout = document.getElementById("workbench");
  const message = document.getElementById("client-message");
  const form = document.getElementById("analysis-form");

  function resizePlots() {
    if (window.Plotly) document.querySelectorAll(".plot-area").forEach(el => {
      if (el.offsetWidth && el.data) window.Plotly.Plots.resize(el);
    });
  }
  function selectTab(number, focus = false) {
    tabs.forEach(tab => {
      const selected = Number(tab.dataset.tab) === number;
      tab.classList.toggle("active", selected);
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      document.getElementById(`tab-${tab.dataset.tab}`).hidden = !selected;
      if (selected && focus) tab.focus();
    });
    if (number === 4) window.setTimeout(resizePlots, 30);
  }
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => selectTab(Number(tab.dataset.tab)));
    tab.addEventListener("keydown", event => {
      let next = index;
      if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
      else if (event.key === "ArrowLeft") next = (index - 1 + tabs.length) % tabs.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = tabs.length - 1;
      else return;
      event.preventDefault();
      selectTab(Number(tabs[next].dataset.tab), true);
    });
  });
  document.querySelectorAll("[data-go-tab]").forEach(button => button.addEventListener("click", () => selectTab(Number(button.dataset.goTab), true)));
  const navDrawer = document.getElementById("workspace-nav");
  const navBackdrop = document.getElementById("nav-backdrop");
  const navToggle = document.getElementById("toggle-nav");
  const navEdgeHandle = document.getElementById("drawer-edge-handle");
  const navClose = document.getElementById("close-nav");
  function setDrawerOpen(open) {
    layout.classList.toggle("drawer-open", open);
    if (navDrawer) navDrawer.setAttribute("aria-hidden", String(!open));
    if (navBackdrop) navBackdrop.hidden = !open;
    [navToggle, navEdgeHandle].forEach(btn => {
      if (btn) btn.setAttribute("aria-expanded", String(open));
    });
  }
  if (navToggle) navToggle.addEventListener("click", () => setDrawerOpen(!layout.classList.contains("drawer-open")));
  if (navEdgeHandle) navEdgeHandle.addEventListener("click", () => setDrawerOpen(true));
  if (navClose) navClose.addEventListener("click", () => setDrawerOpen(false));
  if (navBackdrop) navBackdrop.addEventListener("click", () => setDrawerOpen(false));
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && layout.classList.contains("drawer-open")) {
      setDrawerOpen(false);
      if (navToggle) navToggle.focus();
    }
  });
  const aiToggle = document.getElementById("toggle-ai");
  if (aiToggle) {
    aiToggle.addEventListener("click", () => {
      const closed = layout.classList.toggle("ai-collapsed");
      aiToggle.setAttribute("aria-expanded", String(!closed));
      window.setTimeout(resizePlots, 30);
    });
  }
  window.addEventListener("resize", resizePlots);
  if ("ResizeObserver" in window) new ResizeObserver(resizePlots).observe(document.querySelector(".workspace-main"));

  if (data.draftId && !location.pathname.includes("/draft/")) {
    history.replaceState(null, "", `${location.pathname}/draft/${data.draftId}`);
  }

  const inputs = form ? [...document.querySelectorAll('[form="analysis-form"][name]')] : [];
  const baseline = inputs.map(el => el.value);
  const cacheKey = `biolab-form:${data.draftId}`;
  let dirty = false;
  let submitting = false;
  function updateDirty() {
    dirty = inputs.some((el, index) => el.value !== baseline[index]);
    document.getElementById("stale-analysis").hidden = !dirty;
    if (dirty) {
      const ready = document.getElementById("assistant-ready");
      const stale = document.getElementById("assistant-stale");
      const readonly = document.getElementById("assistant-readonly");
      if (ready) ready.hidden = true;
      if (stale) stale.hidden = false;
      if (readonly) readonly.hidden = true;
      try {
        sessionStorage.setItem(cacheKey, JSON.stringify({revision: data.revision, values: inputs.map(el => el.value)}));
      } catch (error) {
        message.textContent = "瀏覽器無法暫存未提交的表單；重新載入前請先記錄或分析。";
        message.hidden = false;
      }
    } else {
      try {
        sessionStorage.removeItem(cacheKey);
      } catch (error) {
        message.textContent = "瀏覽器無法清除表單暫存；重新載入後請核對輸入。";
        message.hidden = false;
      }
    }
    return dirty;
  }
  if (form) {
    try {
      const cached = JSON.parse(sessionStorage.getItem(cacheKey) || "null");
      if (cached && cached.revision === data.revision && cached.values.length === inputs.length) {
        inputs.forEach((el, index) => { el.value = cached.values[index]; });
        updateDirty();
      } else if (cached) sessionStorage.removeItem(cacheKey);
    } catch (error) {
      message.textContent = "瀏覽器無法讀取表單暫存；請檢查目前輸入。";
      message.hidden = false;
    }
    inputs.forEach(el => {
      el.addEventListener("input", updateDirty);
      el.addEventListener("change", updateDirty);
    });
    document.getElementById("assistant-column").addEventListener("click", event => {
      if (updateDirty() && event.target.closest("#assistant-ready")) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    }, true);
    form.addEventListener("submit", event => {
      const button = event.submitter;
      if (button && button.formAction.endsWith("/save") && updateDirty()) {
        event.preventDefault();
        message.textContent = "條件或待新增紀錄已變更，請先執行分析，再保存版本。";
        message.hidden = false;
        selectTab(3, true);
        return;
      }
      submitting = true;
      if (!button || !button.formAction.endsWith("/save")) {
        message.textContent = "正在處理紀錄或分析，請稍候…";
        message.hidden = false;
      }
    });
    window.addEventListener("beforeunload", event => {
      if (!submitting && (updateDirty() || data.rows.length > 0)) {
        event.preventDefault();
        event.returnValue = "";
      }
    });
  }
  const upload = document.getElementById("upload-form");
  if (upload) upload.addEventListener("submit", event => {
    if (data.rows.length && !window.confirm("重新匯入會覆蓋目前資料並需要重新分析，確定要繼續嗎？")) {
      event.preventDefault();
      return;
    }
    submitting = true;
    const button = upload.querySelector('button[type="submit"]');
    button.textContent = "檢查中…";
    button.disabled = true;
  });
  document.querySelectorAll(".report-download").forEach(link => link.addEventListener("click", async event => {
    event.preventDefault();
    const status = document.getElementById("export-message");
    status.textContent = "正在準備匯出…";
    try {
      const response = await fetch(link.href);
      const disposition = response.headers.get("Content-Disposition") || "";
      if (!response.ok || !disposition.toLowerCase().includes("attachment")) {
        const page = new DOMParser().parseFromString(await response.text(), "text/html");
        const message = page.querySelector(".message-stack .notice-error");
        throw new Error(message ? message.textContent.trim() : "匯出失敗，請稍後再試。");
      }
      const blob = await response.blob();
      const filename = /filename="?([^";]+)"?/i.exec(disposition);
      const url = URL.createObjectURL(blob);
      const download = document.createElement("a");
      download.href = url;
      download.download = filename ? filename[1] : "analysis";
      download.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      status.textContent = "已開始下載報告。";
    } catch (error) {
      status.textContent = error.message || "匯出失敗，請稍後再試。";
    }
  }));

  const tbody = document.getElementById("observation-body");
  const pageSize = 100;
  let page = 0;
  let highlighted = new Set();
  function renderRows() {
    if (!tbody) return;
    tbody.replaceChildren();
    const fields = ["sample_id", "sample_role", "biological_repeat_id", "technical_repeat_id", "known_conc", "dilution_factor", "value", "unit", "well_pos", "time_min", "lane_id", "extra"];
    data.rows.slice(page * pageSize, (page + 1) * pageSize).forEach((row, offset) => {
      const index = page * pageSize + offset;
      const tr = document.createElement("tr");
      tr.id = `observation-${index}`;
      if (highlighted.has(index)) tr.classList.add("row-highlight");
      [index + 1, ...fields.map(field => row[field])].forEach(value => {
        const td = document.createElement("td");
        td.textContent = value === null || value === undefined ? "—" : typeof value === "object" ? JSON.stringify(value) : String(value);
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    const total = Math.ceil(data.rows.length / pageSize);
    document.getElementById("rows-page").textContent = `第 ${page + 1} / ${total} 頁，共 ${data.rows.length} 筆`;
    document.getElementById("rows-prev").disabled = page === 0;
    document.getElementById("rows-next").disabled = page >= total - 1;
  }
  if (tbody) {
    document.getElementById("rows-prev").addEventListener("click", () => { page--; renderRows(); });
    document.getElementById("rows-next").addEventListener("click", () => { page++; renderRows(); });
    renderRows();
  }
  function locate(indices, description) {
    if (!indices.length || indices.some(index => !Number.isInteger(index) || index < 0 || index >= data.rows.length)) return false;
    highlighted = new Set(indices);
    page = Math.floor(indices[0] / pageSize);
    selectTab(2);
    const rawFold = document.getElementById("raw-data-fold");
    if (rawFold) rawFold.open = true;
    renderRows();
    document.getElementById("row-location").textContent = `${description}：共 ${highlighted.size} 筆。`;
    document.getElementById(`observation-${indices[0]}`).scrollIntoView({block: "center", behavior: "smooth"});
    return true;
  }
  document.querySelectorAll(".sample-lookup").forEach(button => button.addEventListener("click", () => {
    const indices = data.rows.flatMap((row, index) => row.sample_id === button.dataset.sample ? [index] : []);
    if (!locate(indices, `樣本 ${button.dataset.sample}`)) {
      message.textContent = "在目前資料中找不到此樣本。";
      message.hidden = false;
    }
  }));
  const plotContainer = document.getElementById("plot-container");
  if (plotContainer) {
    const payload = data.payload || {};
    const figures = [];
    if (Array.isArray(payload.traces) && payload.traces.length) figures.push(payload);
    if (Array.isArray(payload.figures)) figures.push(...payload.figures);
    plotContainer.replaceChildren();
    if (!figures.length) {
      plotContainer.textContent = "目前沒有圖表資料。";
    } else if (!window.Plotly) {
      plotContainer.textContent = "圖表暫時無法載入，仍可查看下方結果表。";
    } else {
      figures.forEach((figure, index) => {
        const title = figure && figure.title;
        if (title || !(figure && figure.layout && figure.layout.title)) {
          const heading = document.createElement("h4");
          heading.textContent = typeof title === "string" ? title : (title && title.text) || `圖表 ${index + 1}`;
          plotContainer.appendChild(heading);
        }
        const element = document.createElement("div");
        element.className = "plot-area";
        element.setAttribute("aria-label", `互動圖表 ${index + 1}`);
        plotContainer.appendChild(element);
        Promise.resolve().then(() => {
          if (!figure || !Array.isArray(figure.traces) || !figure.traces.length) throw new Error("invalid figure");
          return window.Plotly.newPlot(element, figure.traces, figure.layout || {}, {responsive: true, displaylogo: false});
        }).then(() => {
          element.on("plotly_click", event => {
            const custom = event.points[0].customdata;
            let indices = [];
            if (custom && Array.isArray(custom.row_indices)) indices = custom.row_indices;
            else if (custom && Array.isArray(custom.row_ids)) {
              const keys = ["sample_id", "biological_repeat_id", "technical_repeat_id"];
              for (const id of custom.row_ids) {
                if (!id || !keys.every(key => typeof id[key] === "string" && id[key])) { indices = []; break; }
                const matches = data.rows.flatMap((row, i) => Object.keys(id).every(key => Object.prototype.hasOwnProperty.call(row, key) && row[key] === id[key]) ? [i] : []);
                if (matches.length !== 1) { indices = []; break; }
                indices.push(matches[0]);
              }
            }
            if (!locate(indices, "對應原始數據")) document.getElementById("plot-message").textContent = "此資料點無法對應到單一原始資料列。";
          });
        }).catch(() => { element.textContent = "圖表暫時無法顯示，請查看下方結果表。"; });
      });
    }
  }
})();
