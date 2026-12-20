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
  let activeTabNumber = Number(data.selectedTab || 1);
  let aiAutoCollapsed = false;
  let aiUserPinnedOnTab2 = false;
  const aiToggle = document.getElementById("toggle-ai");
  function setAiCollapsed(closed) {
    layout.classList.toggle("ai-collapsed", closed);
    if (aiToggle) aiToggle.setAttribute("aria-expanded", String(!closed));
    window.setTimeout(resizePlots, 30);
  }
  function applySmartAiLayout(tabNumber) {
    if (window.innerWidth <= 1100) return;
    if (tabNumber === 2) {
      if (!aiUserPinnedOnTab2 && !layout.classList.contains("ai-collapsed")) {
        aiAutoCollapsed = true;
        setAiCollapsed(true);
      }
    } else if (aiAutoCollapsed) {
      aiAutoCollapsed = false;
      setAiCollapsed(false);
    }
  }
  function selectTab(number, focus = false, preventScroll = false) {
    activeTabNumber = number;
    tabs.forEach(tab => {
      const selected = Number(tab.dataset.tab) === number;
      tab.classList.toggle("active", selected);
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      document.getElementById(`tab-${tab.dataset.tab}`).hidden = !selected;
      if (selected && focus) tab.focus({ preventScroll });
    });
    applySmartAiLayout(number);
    if (number === 4) window.setTimeout(resizePlots, 40);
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
  document.querySelectorAll("[data-go-tab]").forEach(button => button.addEventListener("click", () => {
    const scrollTop = Boolean(button.dataset.scrollTop);
    selectTab(Number(button.dataset.goTab), true, scrollTop);
    if (scrollTop) {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  }));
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
  if (aiToggle) {
    aiToggle.addEventListener("click", () => {
      const closed = !layout.classList.contains("ai-collapsed");
      aiAutoCollapsed = false;
      if (activeTabNumber === 2) {
        aiUserPinnedOnTab2 = !closed;
      }
      setAiCollapsed(closed);
    });
  }
  applySmartAiLayout(activeTabNumber);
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
      if (!submitting && (updateDirty() || (!data.isDemo && data.rows.length > 0 && !(data.payload && data.payload.traces && data.payload.traces.length)))) {
        event.preventDefault();
        event.returnValue = "";
      }
    });
  }
  const inputModeBtns = [...document.querySelectorAll("[data-input-mode]")];
  inputModeBtns.forEach(btn => btn.addEventListener("click", () => {
    const mode = btn.dataset.inputMode;
    inputModeBtns.forEach(b => {
      const active = b.dataset.inputMode === mode;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", String(active));
    });
    const manualPanel = document.getElementById("input-panel-manual");
    const uploadPanel = document.getElementById("input-panel-upload");
    const pastePanel = document.getElementById("input-panel-paste");
    if (manualPanel) manualPanel.hidden = mode !== "manual";
    if (uploadPanel) uploadPanel.hidden = mode !== "upload";
    if (pastePanel) pastePanel.hidden = mode !== "paste";
  }));

  const pasteTextarea = document.getElementById("paste-table-input");
  const pastePreviewStatus = document.getElementById("paste-preview-status");
  const pasteForm = document.getElementById("paste-form");
  function updatePastePreview() {
    if (!pasteTextarea || !pastePreviewStatus) return;
    const raw = pasteTextarea.value.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    const lines = raw.split("\n").filter(l => l.trim().length > 0);
    if (!lines.length) {
      pastePreviewStatus.className = "paste-preview-status muted";
      pastePreviewStatus.textContent = "尚未貼上內容；支援 Tab（Excel 直接貼上）與逗號分隔（CSV）。";
      return;
    }
    const isTsv = lines[0].includes("\t");
    const headers = (isTsv ? lines[0].split("\t") : lines[0].split(",")).map(s => s.trim()).filter(Boolean);
    const dataCount = Math.max(0, lines.length - 1);
    const fmt = isTsv ? "Excel / TSV（Tab 分隔）" : "CSV（逗號分隔）";
    if (dataCount === 0) {
      pastePreviewStatus.className = "paste-preview-status warn";
      pastePreviewStatus.textContent = `偵測到 ${fmt} 標題列（${headers.length} 欄），但尚未包含數據列。`;
      return;
    }
    pastePreviewStatus.className = "paste-preview-status ok";
    pastePreviewStatus.textContent = `✓ 已偵測到 ${fmt}：${headers.length} 個欄位、${dataCount} 筆數據列，可點擊下方按鈕批次檢查並匯入。`;
  }
  if (pasteTextarea) {
    pasteTextarea.addEventListener("input", updatePastePreview);
    pasteTextarea.addEventListener("paste", () => window.setTimeout(updatePastePreview, 10));
  }
  if (pasteForm) {
    pasteForm.addEventListener("submit", event => {
      if (data.rows.length && !window.confirm("批次貼上匯入會覆蓋目前草稿資料並需要重新分析，確定要繼續嗎？")) {
        event.preventDefault();
        return;
      }
      submitting = true;
      const button = pasteForm.querySelector('button[type="submit"]');
      if (button) {
        button.textContent = "檢查中…";
        button.disabled = true;
      }
    });
  }

  const manualRoleSelect = document.getElementById("manual-sample_role");
  const manualRoleHint = document.getElementById("manual-role-hint");
  const MANUAL_ROLE_HINTS = {
    blank: "空白組：用來扣除背景值；已知濃度填 0 或留空，稀釋倍數填 1。",
    standard: "標準品：記得填寫「已知標準濃度」以建立標準曲線。",
    unknown: "未知樣本：若有稀釋，記得填入「稀釋倍數」才能回推原液濃度。",
    marker: "DNA Ladder：記得填入「Ladder 已知大小 (bp)」與對應的遷移距離。",
    positive_ctrl: "陽性對照：確認本次反應是否正常運作（有預期訊號／條帶）。",
    negative_ctrl: "無模板／陰性對照（NTC）：用來檢查是否污染，若無條帶遷移距離填 0。",
    reference: "參考／內參組：用來正規化比較（如內參蛋白、參考基因或基準純化步驟）。",
  };
  function refreshManualRoleHint() {
    if (!manualRoleSelect || !manualRoleHint) return;
    manualRoleHint.textContent = MANUAL_ROLE_HINTS[manualRoleSelect.value] || "";
  }
  if (manualRoleSelect) {
    manualRoleSelect.addEventListener("change", refreshManualRoleHint);
    refreshManualRoleHint();
  }
  const manualAddForm = document.getElementById("manual-add-form");
  if (manualAddForm) manualAddForm.addEventListener("submit", () => { submitting = true; });

  const upload = document.getElementById("upload-form");
  const uploadFileInput = document.getElementById("upload-file");
  const mappingBox = document.getElementById("csv-mapping-box");
  const mappingInput = document.getElementById("column-mapping-input");
  const FRIENDLY_ALIASES = {
    "組別": "group_id", "組別編號": "group_id",
    "樣本編號": "sample_id", "樣本名稱": "sample_id", "樣本id": "sample_id", "樣本": "sample_id", "sample": "sample_id", "條帶編號": "sample_id",
    "樣本類型": "sample_role", "樣本角色": "sample_role", "角色": "sample_role", "類型": "sample_role", "role": "sample_role",
    "生物重複": "biological_repeat_id", "生物重複編號": "biological_repeat_id", "獨立生物重複": "biological_repeat_id", "獨立樣本": "biological_repeat_id", "bio_repeat": "biological_repeat_id",
    "技術重複": "technical_repeat_id", "技術重複編號": "technical_repeat_id", "技術重測": "technical_repeat_id", "重測編號": "technical_repeat_id", "tech_repeat": "technical_repeat_id",
    "量測值": "value", "吸光值": "value", "數值": "value", "讀值": "value", "訊號值": "value", "od": "value", "遷移距離": "value", "距離": "value", "距離(mm)": "value", "距離（mm）": "value", "migration": "value", "rf": "value",
    "單位": "unit", "訊號單位": "unit", "量測單位": "unit", "距離單位": "unit",
    "已知濃度": "known_conc", "標準濃度": "known_conc", "濃度": "known_conc", "conc": "known_conc", "bp": "known_conc", "片段大小": "known_conc", "片段大小(bp)": "known_conc", "片段長度": "known_conc", "ladder大小": "known_conc", "ladder(bp)": "known_conc", "ladder_bp": "known_conc",
    "稀釋倍數": "dilution_factor", "稀釋倍率": "dilution_factor", "dilution": "dilution_factor",
    "孔位": "well_pos", "well": "well_pos",
    "時間": "time_min", "時間(分)": "time_min", "時間（分）": "time_min", "time": "time_min",
    "泳道": "lane_id", "泳道編號": "lane_id", "lane": "lane_id",
  };
  function parseCsvHeaderLine(line) {
    const out = [];
    let cur = "";
    let inQuotes = false;
    for (let i = 0; i < line.length; i++) {
      const ch = line[i];
      if (ch === '"') {
        if (inQuotes && line[i + 1] === '"') { cur += '"'; i++; }
        else inQuotes = !inQuotes;
      } else if (ch === "," && !inQuotes) {
        out.push(cur.trim());
        cur = "";
      } else {
        cur += ch;
      }
    }
    out.push(cur.trim());
    return out.filter(Boolean);
  }
  function updateMappingJson() {
    if (!mappingBox || !mappingInput) return;
    const mapping = {};
    mappingBox.querySelectorAll("select[data-target-col]").forEach(sel => {
      if (sel.value) mapping[sel.value] = sel.dataset.targetCol;
    });
    mappingInput.value = Object.keys(mapping).length ? JSON.stringify(mapping) : "";
  }
  if (uploadFileInput && mappingBox && mappingInput) {
    uploadFileInput.addEventListener("change", () => {
      mappingBox.hidden = true;
      mappingBox.replaceChildren();
      mappingInput.value = "";
      const file = uploadFileInput.files && uploadFileInput.files[0];
      if (!file || !file.name.toLowerCase().endsWith(".csv")) return;
      const reader = new FileReader();
      reader.onload = () => {
        const text = String(reader.result || "").replace(/^\uFEFF/, "");
        const firstLine = text.split(/\r?\n/)[0] || "";
        const headers = parseCsvHeaderLine(firstLine);
        if (!headers.length) return;
        const matched = new Set();
        headers.forEach(h => {
          const norm = h.toLowerCase().replace(/\s+/g, "");
          if (["sample_id", "sample_role", "biological_repeat_id", "technical_repeat_id", "value", "unit", "known_conc", "dilution_factor", "well_pos", "time_min", "lane_id", "group_id"].includes(h)) {
            matched.add(h);
          } else if (FRIENDLY_ALIASES[norm]) {
            matched.add(FRIENDLY_ALIASES[norm]);
          }
        });
        const required = ["sample_id", "sample_role", "biological_repeat_id", "technical_repeat_id", "value", "unit"];
        const missing = required.filter(col => !matched.has(col));
        const labels = data.fieldLabels || {};
        if (!missing.length) {
          const ok = document.createElement("div");
          ok.className = "csv-map-ok";
          ok.textContent = `✓ 已自動識別全部必要欄位（共偵測到 ${headers.length} 欄），可直接匯入。`;
          mappingBox.appendChild(ok);
          mappingBox.hidden = false;
          return;
        }
        const title = document.createElement("strong");
        title.textContent = "部分欄名與範本不同，請指定對應欄位：";
        mappingBox.appendChild(title);
        missing.forEach(col => {
          const rowDiv = document.createElement("div");
          rowDiv.className = "csv-map-row";
          const lbl = document.createElement("label");
          lbl.textContent = `${labels[col] || col} (${col})`;
          const sel = document.createElement("select");
          sel.dataset.targetCol = col;
          const emptyOpt = document.createElement("option");
          emptyOpt.value = "";
          emptyOpt.textContent = "— 請選擇檔案中的對應欄 —";
          sel.appendChild(emptyOpt);
          headers.forEach(h => {
            const opt = document.createElement("option");
            opt.value = h;
            opt.textContent = h;
            sel.appendChild(opt);
          });
          sel.addEventListener("change", updateMappingJson);
          rowDiv.appendChild(lbl);
          rowDiv.appendChild(sel);
          mappingBox.appendChild(rowDiv);
        });
        mappingBox.hidden = false;
      };
      reader.readAsText(file.slice(0, 16384), "utf-8");
    });
  }
  if (upload) upload.addEventListener("submit", event => {
    updateMappingJson();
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
  let editMode = false;
  const pendingEdits = new Map();
  const editableFields = new Set(["sample_id", "sample_role", "biological_repeat_id", "technical_repeat_id", "known_conc", "dilution_factor", "value", "unit", "well_pos", "time_min", "lane_id"]);
  const numericEditFields = new Set(["known_conc", "dilution_factor", "value", "time_min"]);
  function renderRows() {
    if (!tbody) return;
    tbody.replaceChildren();
    const fields = ["sample_id", "sample_role", "biological_repeat_id", "technical_repeat_id", "known_conc", "dilution_factor", "value", "unit", "well_pos", "time_min", "lane_id", "extra"];
    data.rows.slice(page * pageSize, (page + 1) * pageSize).forEach((row, offset) => {
      const index = page * pageSize + offset;
      const tr = document.createElement("tr");
      tr.id = `observation-${index}`;
      if (highlighted.has(index)) tr.classList.add("row-highlight");
      const numTd = document.createElement("td");
      numTd.textContent = String(index + 1);
      tr.appendChild(numTd);
      fields.forEach(field => {
        const td = document.createElement("td");
        const value = row[field];
        const isBlank = value === null || value === undefined || String(value).trim() === "";
        const canEdit = editMode && editableFields.has(field) && (!data.isRedo || isBlank);
        if (canEdit) {
          const key = `${index}:${field}`;
          const input = document.createElement("input");
          input.className = "inline-cell-input";
          input.type = numericEditFields.has(field) ? "number" : "text";
          if (numericEditFields.has(field)) input.step = "any";
          input.value = pendingEdits.has(key) ? pendingEdits.get(key) : (isBlank ? "" : String(value));
          input.placeholder = isBlank ? "可補填" : "";
          input.addEventListener("input", () => {
            pendingEdits.set(key, input.value);
          });
          td.appendChild(input);
        } else {
          td.textContent = isBlank ? "—" : typeof value === "object" ? JSON.stringify(value) : String(value);
        }
        tr.appendChild(td);
      });
      const deleteForm = document.getElementById("delete-row-form");
      if (deleteForm) {
        const delTd = document.createElement("td");
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "link-button";
        delBtn.textContent = "刪除";
        delBtn.addEventListener("click", () => {
          document.getElementById("delete-row-index").value = String(index);
          submitting = true;
          deleteForm.submit();
        });
        delTd.appendChild(delBtn);
        tr.appendChild(delTd);
      }
      tbody.appendChild(tr);
    });
    const total = Math.ceil(data.rows.length / pageSize);
    document.getElementById("rows-page").textContent = `第 ${page + 1} / ${total} 頁，共 ${data.rows.length} 筆`;
    document.getElementById("rows-prev").disabled = page === 0;
    document.getElementById("rows-next").disabled = page >= total - 1;
  }
  const toggleInlineEditBtn = document.getElementById("toggle-inline-edit");
  const editRowsForm = document.getElementById("edit-rows-form");
  const cancelInlineEditBtn = document.getElementById("cancel-inline-edit");
  const editsJsonInput = document.getElementById("edits-json-input");
  function setEditMode(enabled) {
    editMode = enabled;
    if (!enabled) pendingEdits.clear();
    if (editRowsForm) editRowsForm.hidden = !enabled;
    if (toggleInlineEditBtn) toggleInlineEditBtn.hidden = enabled;
    const rawFold = document.getElementById("raw-data-fold");
    if (enabled && rawFold) rawFold.open = true;
    renderRows();
  }
  if (toggleInlineEditBtn) toggleInlineEditBtn.addEventListener("click", () => setEditMode(true));
  if (cancelInlineEditBtn) cancelInlineEditBtn.addEventListener("click", () => setEditMode(false));
  if (editRowsForm && editsJsonInput) {
    editRowsForm.addEventListener("submit", () => {
      const payload = [];
      pendingEdits.forEach((value, key) => {
        const [idxStr, field] = key.split(":");
        payload.push({ index: Number(idxStr), field, value });
      });
      editsJsonInput.value = JSON.stringify(payload);
      submitting = true;
    });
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
  const plotLayoutToggle = document.getElementById("plot-layout-toggle");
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
      const isMulti = figures.length >= 2;
      if (plotLayoutToggle && isMulti) {
        plotLayoutToggle.hidden = false;
        plotLayoutToggle.addEventListener("click", () => {
          const gridOn = plotContainer.classList.toggle("plots-grid-2");
          plotLayoutToggle.setAttribute("aria-pressed", String(gridOn));
          plotLayoutToggle.textContent = gridOn ? "單欄檢視" : "雙圖並排";
          window.setTimeout(resizePlots, 40);
        });
      }
      figures.forEach((figure, index) => {
        const card = document.createElement("div");
        card.className = "plot-card";
        const rawLayout = (figure && figure.layout) ? { ...figure.layout } : {};
        const figTitle = figure && figure.title;
        const layoutTitle = rawLayout.title;
        const resolvedTitle = typeof figTitle === "string"
          ? figTitle
          : (figTitle && figTitle.text) || (typeof layoutTitle === "string" ? layoutTitle : (layoutTitle && layoutTitle.text)) || `圖表 ${index + 1}`;
        if (isMulti || figTitle || !layoutTitle) {
          const heading = document.createElement("h4");
          heading.textContent = resolvedTitle;
          card.appendChild(heading);
          if (isMulti && rawLayout.title) {
            delete rawLayout.title;
            rawLayout.margin = { ...(rawLayout.margin || {}), t: Math.min((rawLayout.margin && rawLayout.margin.t) || 32, 34) };
          }
        }
        const element = document.createElement("div");
        element.className = "plot-area";
        element.setAttribute("aria-label", `互動圖表 ${index + 1}`);
        card.appendChild(element);
        plotContainer.appendChild(card);
        Promise.resolve().then(() => {
          if (!figure || !Array.isArray(figure.traces) || !figure.traces.length) throw new Error("invalid figure");
          return window.Plotly.newPlot(element, figure.traces, rawLayout, {responsive: true, displaylogo: false});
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

  const pcrPrepBtn = document.getElementById("pcr-prep-run");
  const pcrPrepOutput = document.getElementById("pcr-prep-output");
  if (pcrPrepBtn && pcrPrepOutput) {
    pcrPrepBtn.addEventListener("click", async () => {
      pcrPrepBtn.disabled = true;
      pcrPrepBtn.textContent = "試算中…";
      pcrPrepOutput.hidden = false;
      pcrPrepOutput.textContent = "正在計算配液表…";
      try {
        const resp = await fetch("/api/pcr-prep", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            preset: document.getElementById("inline-pcr-preset").value,
            reaction_count: Number(document.getElementById("inline-pcr-count").value),
            per_tube_volume_ul: Number(document.getElementById("inline-pcr-vol").value),
            template_ul: Number(document.getElementById("inline-pcr-tpl").value),
            overage_factor: Number(document.getElementById("inline-pcr-over").value),
          }),
        });
        const plan = await resp.json();
        pcrPrepOutput.replaceChildren();
        if (!resp.ok || plan.error) {
          const err = document.createElement("div");
          err.className = "notice notice-error";
          err.textContent = plan.error || "試算失敗，請檢查輸入數值。";
          pcrPrepOutput.appendChild(err);
          return;
        }
        const wrap = document.createElement("div");
        wrap.className = "table-wrap";
        wrap.style.marginTop = "12px";
        const table = document.createElement("table");
        table.className = "data-table";
        const thead = document.createElement("thead");
        const htr = document.createElement("tr");
        ["共用成分", "規格", "單管 (µL)", `共用總取量 (${plan.reaction_count} 管 × ${plan.overage_factor})`].forEach(label => {
          const th = document.createElement("th");
          th.textContent = label;
          htr.appendChild(th);
        });
        thead.appendChild(htr);
        table.appendChild(thead);
        const tbodyEl = document.createElement("tbody");
        (plan.shared_components || []).forEach(comp => {
          const tr = document.createElement("tr");
          const tdName = document.createElement("td");
          tdName.textContent = comp.name + (comp.low_volume_warning ? "（< 1 µL 警示）" : "");
          const tdSpec = document.createElement("td");
          tdSpec.textContent = comp.spec_label || "-";
          const tdPer = document.createElement("td");
          tdPer.textContent = String(comp.per_tube_ul);
          const tdTot = document.createElement("td");
          const strong = document.createElement("strong");
          strong.textContent = String(comp.total_ul);
          tdTot.appendChild(strong);
          tr.append(tdName, tdSpec, tdPer, tdTot);
          tbodyEl.appendChild(tr);
        });
        const tplTr = document.createElement("tr");
        tplTr.style.background = "#f8fafc";
        ["個別管加入：模板 DNA", "各管分開加（NTC 補等量水）", String(plan.per_tube_template_ul), "不混入 Master Mix"].forEach(text => {
          const td = document.createElement("td");
          td.textContent = text;
          tplTr.appendChild(td);
        });
        tbodyEl.appendChild(tplTr);
        table.appendChild(tbodyEl);
        wrap.appendChild(table);
        pcrPrepOutput.appendChild(wrap);
        if (Array.isArray(plan.notes) && plan.notes.length) {
          const noteDiv = document.createElement("div");
          noteDiv.className = "notice notice-warning";
          const ul = document.createElement("ul");
          plan.notes.forEach(n => {
            const li = document.createElement("li");
            li.textContent = n;
            ul.appendChild(li);
          });
          noteDiv.appendChild(ul);
          pcrPrepOutput.appendChild(noteDiv);
        }
      } catch (err) {
        pcrPrepOutput.textContent = "無法連線計算配液表，請稍後再試。";
      } finally {
        pcrPrepBtn.disabled = false;
        pcrPrepBtn.textContent = "試算配液表";
      }
    });
  }
})();
