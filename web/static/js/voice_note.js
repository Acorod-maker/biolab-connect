// BioPrep-Voice 語音操作紀錄元件 (web/static/js/voice_note.js)
// 對應任務卡：TASKS.md -> 4-3
// 使用瀏覽器 Web Speech API 將實驗口述事件轉為文字，經人工核對確認後再寫入操作紀錄欄位。

(function () {
  "use strict";

  const QUICK_CHIPS = [
    "已重新混合均勻",
    "已更換新微量吸頭",
    "已確認空白組歸零",
    "樣本已進行 10 倍稀釋",
    "反應管發現微小氣泡已排除",
    "移液時出現些微偏差待核對",
  ];

  let activeRecognition = null;
  let activeModal = null;

  function injectStylesOnce() {
    if (document.getElementById("bioprep-voice-style")) return;
    const style = document.createElement("style");
    style.id = "bioprep-voice-style";
    style.textContent = `
      .bpv-backdrop {
        position: fixed;
        inset: 0;
        background: rgba(15, 41, 66, 0.48);
        display: flex;
        align-items: center;
        justify-content: center;
        z-index: 9999;
        padding: 16px;
      }
      .bpv-dialog {
        background: #ffffff;
        border: 1px solid #dce5e5;
        border-radius: 12px;
        width: 100%;
        max-width: 520px;
        box-shadow: 0 18px 48px rgba(15, 41, 66, 0.22);
        padding: 20px;
        color: #203643;
      }
      .bpv-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 12px;
        margin-bottom: 10px;
      }
      .bpv-header h3 {
        margin: 0;
        font-size: 1.08rem;
        color: #183143;
      }
      .bpv-close {
        background: none;
        border: 1px solid #dce5e5;
        border-radius: 6px;
        padding: 4px 10px;
        cursor: pointer;
        color: #687d85;
      }
      .bpv-status {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
        background: #f5f8f8;
        border: 1px solid #dce5e5;
        border-radius: 8px;
        padding: 10px 12px;
        margin-bottom: 12px;
        font-size: 0.88rem;
      }
      .bpv-dot {
        display: inline-block;
        width: 9px;
        height: 9px;
        border-radius: 50%;
        background: #94a3b8;
        margin-right: 7px;
      }
      .bpv-dot.listening {
        background: #dc2626;
        box-shadow: 0 0 0 4px rgba(220, 38, 38, 0.2);
      }
      .bpv-textarea {
        width: 100%;
        min-height: 92px;
        padding: 10px 12px;
        border: 1px solid #cddada;
        border-radius: 8px;
        resize: vertical;
        font-size: 0.94rem;
        line-height: 1.5;
      }
      .bpv-chips {
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
        margin: 10px 0 12px;
      }
      .bpv-chip {
        background: #edf7f4;
        color: #087c73;
        border: 1px solid #cde5df;
        border-radius: 99px;
        padding: 3px 10px;
        font-size: 0.8rem;
        cursor: pointer;
      }
      .bpv-chip:hover {
        background: #d9f0ea;
      }
      .bpv-options {
        display: flex;
        align-items: center;
        justify-content: space-between;
        flex-wrap: wrap;
        gap: 10px;
        font-size: 0.84rem;
        color: #536a73;
        margin-bottom: 14px;
      }
      .bpv-actions {
        display: flex;
        justify-content: flex-end;
        flex-wrap: wrap;
        gap: 8px;
      }
      .bpv-warn {
        background: #fff8e6;
        border: 1px solid #f59e0b;
        color: #92400e;
        border-radius: 6px;
        padding: 8px 10px;
        font-size: 0.82rem;
        margin-bottom: 10px;
      }
    `;
    document.head.appendChild(style);
  }

  function formatNowHHMM() {
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    return `${hh}:${mm}`;
  }

  function stopRecognition() {
    if (activeRecognition) {
      try {
        activeRecognition.onresult = null;
        activeRecognition.onerror = null;
        activeRecognition.onend = null;
        activeRecognition.stop();
      } catch (_) {
        // 忽略已停止的辨識器狀態
      }
      activeRecognition = null;
    }
  }

  function closeModal() {
    stopRecognition();
    if (activeModal && activeModal.parentNode) {
      activeModal.parentNode.removeChild(activeModal);
    }
    activeModal = null;
  }

  function translateSpeechError(code) {
    const map = {
      "not-allowed": "麥克風權限被拒絕，請於瀏覽器網址列允許麥克風存取，或改由下方手動輸入。",
      "service-not-allowed": "瀏覽器停用了語音辨識服務，請改用 Chrome/Edge 或手動輸入。",
      "no-speech": "未偵測到語音輸入，請靠近麥克風再試一次。",
      "audio-capture": "找不到可用的麥克風裝置，請檢查音訊設定。",
      network: "無法連線至瀏覽器語音辨識服務，可先直接手動編修或點選快速片語。",
      aborted: "已中止語音錄音。",
    };
    return map[code] || `語音辨識發生錯誤（${code}），請重試或手動輸入。`;
  }

  window.startVoiceNote = function (targetInputId, options) {
    injectStylesOnce();
    closeModal();

    const targetEl = document.getElementById(targetInputId);
    if (!targetEl) {
      alert("找不到對應的操作紀錄輸入欄位（" + targetInputId + "）。");
      return;
    }

    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    const isSupported = Boolean(SpeechRecognition);
    const defaultLang = (options && options.lang) || "zh-TW";

    const backdrop = document.createElement("div");
    backdrop.className = "bpv-backdrop";
    backdrop.setAttribute("role", "dialog");
    backdrop.setAttribute("aria-modal", "true");
    backdrop.setAttribute("aria-label", "BioPrep-Voice 語音操作紀錄");

    backdrop.innerHTML = `
      <div class="bpv-dialog">
        <div class="bpv-header">
          <h3>🎙️ BioPrep-Voice 語音操作紀錄</h3>
          <button type="button" class="bpv-close" data-bpv="close" aria-label="關閉">✕</button>
        </div>
        <div class="bpv-warn">
          語音辨識結果僅供快速草擬，<strong>務必人工核對數值與專有名詞後</strong>再點擊「確認寫入操作紀錄」。
        </div>
        <div class="bpv-status">
          <div><span class="bpv-dot" data-bpv="dot"></span><span data-bpv="status-text">準備就緒</span></div>
          <select data-bpv="lang" aria-label="辨識語言" style="padding:4px 8px; border:1px solid #cddada; border-radius:6px; background:#fff;">
            <option value="zh-TW">繁體中文 (zh-TW)</option>
            <option value="en-US">English (en-US)</option>
          </select>
        </div>
        <textarea class="bpv-textarea" data-bpv="text" placeholder="口述的實驗事件會即時顯示於此，也可直接手動修改..."></textarea>
        <div class="bpv-chips" data-bpv="chips"></div>
        <div class="bpv-options">
          <label><input type="checkbox" data-bpv="timestamp" checked> 自動加上時間戳記（如 [${formatNowHHMM()}]）</label>
          <span style="font-size:0.78rem; color:#687d85;">目標欄位：<code>${targetInputId}</code></span>
        </div>
        <div class="bpv-actions">
          <button type="button" class="btn btn-outline btn-small" data-bpv="toggle-rec">開始錄音</button>
          <button type="button" class="btn btn-outline btn-small" data-bpv="clear">清空</button>
          <button type="button" class="btn btn-outline btn-small" data-bpv="close">取消</button>
          <button type="button" class="btn btn-small" data-bpv="confirm">確認寫入操作紀錄</button>
        </div>
      </div>
    `;

    document.body.appendChild(backdrop);
    activeModal = backdrop;

    const dotEl = backdrop.querySelector('[data-bpv="dot"]');
    const statusTextEl = backdrop.querySelector('[data-bpv="status-text"]');
    const langEl = backdrop.querySelector('[data-bpv="lang"]');
    const textEl = backdrop.querySelector('[data-bpv="text"]');
    const chipsEl = backdrop.querySelector('[data-bpv="chips"]');
    const timestampEl = backdrop.querySelector('[data-bpv="timestamp"]');
    const toggleBtn = backdrop.querySelector('[data-bpv="toggle-rec"]');

    langEl.value = defaultLang;

    QUICK_CHIPS.forEach(function (phrase) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "bpv-chip";
      chip.textContent = "+ " + phrase;
      chip.addEventListener("click", function () {
        const cur = textEl.value.trim();
        textEl.value = cur ? cur + "；" + phrase : phrase;
        textEl.focus();
      });
      chipsEl.appendChild(chip);
    });

    function setListeningUI(listening, message) {
      dotEl.classList.toggle("listening", listening);
      statusTextEl.textContent = message;
      toggleBtn.textContent = listening ? "停止錄音" : "開始錄音";
    }

    function beginListening() {
      if (!isSupported) {
        setListeningUI(false, "此瀏覽器未支援 Web Speech API，請改用 Chrome/Edge 或直接輸入／點選片語。");
        return;
      }
      stopRecognition();
      const rec = new SpeechRecognition();
      rec.lang = langEl.value;
      rec.interimResults = true;
      rec.continuous = false;
      const baseText = textEl.value.trim();

      rec.onstart = function () {
        setListeningUI(true, "正在聆聽中…請說出實驗操作事件");
      };

      rec.onresult = function (event) {
        let finalChunk = "";
        let interimChunk = "";
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const piece = event.results[i][0].transcript;
          if (event.results[i].isFinal) {
            finalChunk += piece;
          } else {
            interimChunk += piece;
          }
        }
        const combined = (finalChunk || interimChunk).trim();
        if (combined) {
          textEl.value = baseText ? baseText + "；" + combined : combined;
        }
        if (interimChunk) {
          setListeningUI(true, "辨識中：「" + interimChunk.trim() + "」");
        }
      };

      rec.onerror = function (event) {
        setListeningUI(false, translateSpeechError(event.error));
        activeRecognition = null;
      };

      rec.onend = function () {
        activeRecognition = null;
        if (dotEl.classList.contains("listening")) {
          setListeningUI(false, "錄音結束，請核對下方文字後點擊「確認寫入操作紀錄」。");
        }
      };

      activeRecognition = rec;
      try {
        rec.start();
      } catch (err) {
        setListeningUI(false, "無法啟動麥克風：" + err.message);
        activeRecognition = null;
      }
    }

    toggleBtn.addEventListener("click", function () {
      if (activeRecognition) {
        stopRecognition();
        setListeningUI(false, "已停止錄音，可修改文字後寫入。");
      } else {
        beginListening();
      }
    });

    backdrop.querySelector('[data-bpv="clear"]').addEventListener("click", function () {
      textEl.value = "";
      textEl.focus();
    });

    backdrop.querySelectorAll('[data-bpv="close"]').forEach(function (btn) {
      btn.addEventListener("click", closeModal);
    });

    backdrop.addEventListener("click", function (event) {
      if (event.target === backdrop) closeModal();
    });

    backdrop.querySelector('[data-bpv="confirm"]').addEventListener("click", function () {
      const cleaned = textEl.value.trim();
      if (!cleaned) {
        statusTextEl.textContent = "請先語音口述或輸入操作事件內容再寫入。";
        textEl.focus();
        return;
      }
      const entry = timestampEl.checked ? `[${formatNowHHMM()}] ${cleaned}` : cleaned;
      const existing = (targetEl.value || "").trim();
      targetEl.value = existing ? existing + "；" + entry : entry;
      targetEl.dispatchEvent(new Event("input", { bubbles: true }));
      targetEl.dispatchEvent(new Event("change", { bubbles: true }));
      targetEl.focus();
      closeModal();
    });

    if (isSupported) {
      beginListening();
    } else {
      toggleBtn.disabled = true;
      setListeningUI(false, "此瀏覽器未支援 Web Speech API，請改用 Chrome/Edge 或手動輸入／點選快速片語。");
      textEl.focus();
    }
  };
})();
