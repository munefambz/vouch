(function () {
  "use strict";

  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // User dropdown menu
  const userBtn = $("#user-menu-btn");
  const userDropdown = $("#user-dropdown");
  if (userBtn && userDropdown) {
    userBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      const open = userDropdown.hidden;
      userDropdown.hidden = !open;
      userBtn.setAttribute("aria-expanded", open ? "true" : "false");
    });
    document.addEventListener("click", (event) => {
      if (!userDropdown.hidden && !userDropdown.contains(event.target) && event.target !== userBtn) {
        userDropdown.hidden = true;
        userBtn.setAttribute("aria-expanded", "false");
      }
    });
  }

  // Mobile navigation drawer
  const mobileDrawer = $("#mobile-nav-drawer");
  const overlay = $("#drawer-overlay");
  const mobileToggle = $("#mobile-toggle");
  const mobileClose = $("#mobile-close");

  function setDrawer(open) {
    mobileDrawer?.classList.toggle("open", open);
    overlay?.classList.toggle("show", open);
  }
  mobileToggle?.addEventListener("click", () => setDrawer(!mobileDrawer?.classList.contains("open")));
  mobileClose?.addEventListener("click", () => setDrawer(false));
  overlay?.addEventListener("click", () => setDrawer(false));

  // Status card Σ / % toggle
  const statusToggleBtns = $$("[data-status-mode]");
  if (statusToggleBtns.length) {
    statusToggleBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.statusMode;
        statusToggleBtns.forEach((b) => b.classList.toggle("active", b === btn));
        $$("[data-count-val]").forEach((el) => {
          el.textContent = mode === "pct" ? el.dataset.pctVal : el.dataset.countVal;
        });
      });
    });
  }

  // Activity trend day pills
  const dayBtns = $$("[data-trend-day]");
  if (dayBtns.length) {
    const activePill = $("#trend-pill-active");
    const pausePill = $("#trend-pill-pause");
    const focusLine = $("#trend-focus-line");
    const focusDotA = $("#trend-focus-dot-a");
    const focusDotB = $("#trend-focus-dot-b");

    dayBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        dayBtns.forEach((b) => b.classList.toggle("active", b === btn));
        if (activePill && btn.dataset.activeLabel) activePill.textContent = btn.dataset.activeLabel;
        if (pausePill && btn.dataset.pauseLabel) pausePill.textContent = btn.dataset.pauseLabel;
        if (focusLine && btn.dataset.x) {
          focusLine.setAttribute("x1", btn.dataset.x);
          focusLine.setAttribute("x2", btn.dataset.x);
        }
        if (focusDotA && btn.dataset.x && btn.dataset.ya) {
          focusDotA.setAttribute("cx", btn.dataset.x);
          focusDotA.setAttribute("cy", btn.dataset.ya);
        }
        if (focusDotB && btn.dataset.x && btn.dataset.yb) {
          focusDotB.setAttribute("cx", btn.dataset.x);
          focusDotB.setAttribute("cy", btn.dataset.yb);
        }
      });
    });
  }

  // Confirm destructive actions
  $$("[data-confirm]").forEach((el) => {
    el.addEventListener("submit", (event) => {
      if (!window.confirm(el.dataset.confirm || "Are you sure?")) event.preventDefault();
    });
  });

  // Auto-dismiss informational flashes
  $$(".flash.info").forEach((el) => {
    window.setTimeout(() => { el.style.transition = "opacity .3s"; el.style.opacity = "0"; }, 6000);
  });

  // Make whole KPI cards clickable without hijacking their inner links/buttons.
  $$('.kpi-card[data-href]').forEach((card) => {
    const go = () => { window.location.href = card.dataset.href; };
    card.setAttribute('role', 'link');
    card.tabIndex = 0;
    card.addEventListener('click', (event) => {
      if (event.target.closest('a, button')) return;
      go();
    });
    card.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        go();
      }
    });
  });

  // Assistant (FambisAi: text, file attachment, and Web Speech API voice input)
  const composer = $("#assistant-form");
  if (composer) {
    const input = $("#assistant-question");
    const send = $("#assistant-send");
    const log = $("#assistant-log");
    const fileInput = $("#assistant-file");
    const attachBtn = $("#assistant-attach-btn");
    const fileChipRow = $("#assistant-file-chip");
    const voiceBtn = $("#assistant-voice-btn");

    let selectedFile = null;

    // Grow the composer with the text, up to the CSS max-height.
    function autoGrow() {
      if (!input) return;
      input.style.height = "auto";
      const next = Math.min(input.scrollHeight, 160);
      input.style.height = next + "px";
      input.style.overflowY = input.scrollHeight > 160 ? "auto" : "hidden";
    }
    input?.addEventListener("input", autoGrow);
    autoGrow();

    function renderFileChip() {
      if (!fileChipRow) return;
      fileChipRow.innerHTML = "";
      if (!selectedFile) {
        fileChipRow.hidden = true;
        return;
      }
      fileChipRow.hidden = false;
      const chip = document.createElement("span");
      chip.className = "file-chip";
      chip.textContent = selectedFile.name;
      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.setAttribute("aria-label", "Remove attached file");
      removeBtn.textContent = "×";
      removeBtn.addEventListener("click", () => {
        selectedFile = null;
        if (fileInput) fileInput.value = "";
        renderFileChip();
      });
      chip.appendChild(removeBtn);
      fileChipRow.appendChild(chip);
    }

    attachBtn?.addEventListener("click", () => fileInput?.click());
    fileInput?.addEventListener("change", () => {
      selectedFile = fileInput.files && fileInput.files[0] ? fileInput.files[0] : null;
      renderFileChip();
    });

    // Voice detection via Web Speech API
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (voiceBtn) {
      if (!SpeechRecognition) {
        voiceBtn.title = "Voice input is not supported in this browser";
        voiceBtn.addEventListener("click", () => {
          window.alert("Voice input requires a browser with Web Speech API support (e.g. Chrome, Edge, or Safari).");
        });
      } else {
        const SPEECH_LANG_MAP = { en: "en-ZW", sn: "sn-ZW", nd: "nd-ZW" };
        const uiLang = (document.documentElement.dataset.lang || "en").toLowerCase();
        const recognition = new SpeechRecognition();
        recognition.lang = SPEECH_LANG_MAP[uiLang] || "en-ZW";
        recognition.interimResults = true;
        recognition.continuous = false;
        let isRecording = false;
        let baseText = "";
        let retriedFallback = false;

        voiceBtn.addEventListener("click", () => {
          if (isRecording) {
            recognition.stop();
          } else {
            retriedFallback = false;
            const currentLang = (document.documentElement.dataset.lang || "en").toLowerCase();
            recognition.lang = SPEECH_LANG_MAP[currentLang] || "en-ZW";
            baseText = (input.value || "").trim();
            recognition.start();
          }
        });
        recognition.onstart = () => {
          isRecording = true;
          voiceBtn.classList.add("recording");
          voiceBtn.title = `Listening (${recognition.lang})… click to stop`;
        };
        recognition.onresult = (event) => {
          let transcript = "";
          for (let i = 0; i < event.results.length; i++) {
            transcript += event.results[i][0].transcript;
          }
          input.value = (baseText ? baseText + " " : "") + transcript.trim();
          autoGrow();
        };
        recognition.onerror = (event) => {
          if (event.error === "language-not-supported" && !retriedFallback && recognition.lang !== "en-ZW") {
            retriedFallback = true;
            recognition.lang = "en-ZW";
            recognition.start();
            return;
          }
          isRecording = false;
          voiceBtn.classList.remove("recording");
          voiceBtn.title = "Speak your question";
        };
        recognition.onend = () => {
          isRecording = false;
          voiceBtn.classList.remove("recording");
          voiceBtn.title = "Speak your question";
          input.focus();
        };
      }
    }

    composer.addEventListener("submit", async (event) => {
      event.preventDefault();
      const question = (input.value || "").trim();
      if (!question && !selectedFile) return;

      const convId = composer.dataset.conversation;
      const target = log.querySelector(".chat-inner") || log;
      const empty = target.querySelector(".chat-empty");
      if (empty) empty.remove();

      const displayMsg = question || `Review attached file: ${selectedFile.name}`;
      const userMsg = document.createElement("div");
      userMsg.className = "msg user";
      userMsg.textContent = selectedFile ? `${displayMsg}\n[Attached: ${selectedFile.name}]` : displayMsg;
      target.appendChild(userMsg);

      const fileToSend = selectedFile;
      input.value = "";
      autoGrow();
      selectedFile = null;
      if (fileInput) fileInput.value = "";
      renderFileChip();
      send.disabled = true;

      const pending = document.createElement("div");
      pending.className = "msg thinking";
      pending.innerHTML = '<span class="thinking-spin"></span><span class="thinking-text">Reading your business profile…</span><span class="thinking-dots"><i></i><i></i><i></i></span>';
      target.appendChild(pending);
      const thinkingSteps = [
        "Reading your business profile…",
        "Checking opportunities and assessments…",
        "Comparing your documents to the requirements…",
        "Writing a clear, grounded answer…",
      ];
      let step = 0;
      const thinkingTimer = window.setInterval(() => {
        step = (step + 1) % thinkingSteps.length;
        const label = pending.querySelector(".thinking-text");
        if (label) label.textContent = thinkingSteps[step];
      }, 1400);
      log.scrollTop = log.scrollHeight;

      try {
        let response;
        if (fileToSend) {
          const formData = new FormData();
          formData.append("question", question);
          formData.append("file", fileToSend);
          response = await fetch(`/assistant/${convId}/ask`, {
            method: "POST",
            headers: { "X-CSRF-Token": csrf() },
            body: formData,
          });
        } else {
          response = await fetch(`/assistant/${convId}/ask`, {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf() },
            body: JSON.stringify({ question }),
          });
        }
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Request failed");
        window.clearInterval(thinkingTimer);
        pending.className = "msg";
        pending.innerHTML = data.html || data.content;
        if (data.sources && data.sources.length) {
          const sources = document.createElement("span");
          sources.className = "sources";
          sources.textContent = "Sources: " + data.sources.join(" · ");
          pending.appendChild(sources);
        }
      } catch (err) {
        window.clearInterval(thinkingTimer);
        pending.className = "msg";
        pending.textContent = "The assistant could not complete this request: " + err.message;
        pending.style.color = "var(--danger)";
      } finally {
        window.clearInterval(thinkingTimer);
        send.disabled = false;
        log.scrollTop = log.scrollHeight;
      }
    });

    // Clickable prompt suggestions make the assistant self-explanatory.
    $$(".suggestion").forEach((button) => {
      button.addEventListener("click", () => {
        input.value = button.dataset.question || button.textContent.trim();
        input.focus();
        composer.requestSubmit();
      });
    });
  }

  // Open collapsed detail sections when their tab/anchor is used.
  function openTarget(hash) {
    if (!hash || hash.length < 2) return;
    const el = document.querySelector(hash);
    if (el && el.tagName === "DETAILS") el.open = true;
  }
  document.addEventListener("click", (event) => {
    const link = event.target.closest('a[href^="#"]');
    if (link) openTarget(link.getAttribute("href"));
  });
  openTarget(window.location.hash);

  // Quick filter by card state
  $$("[data-filter-target]").forEach((control) => {
    control.addEventListener("change", () => {
      const target = control.dataset.filterTarget;
      const value = (control.value || "").toLowerCase();
      $$(target).forEach((card) => {
        card.hidden = !!value && !(card.dataset.filterValue || "").toLowerCase().includes(value);
      });
    });
  });

  // Option picker pills (+ Other) for onboarding & business profile
  $$("[data-pick-field]").forEach((group) => {
    const field = group.dataset.pickField;
    const mode = group.dataset.pickMode || "multi";
    const hiddenInput = group.querySelector(`input[type="hidden"][name="${field}"]`);
    const otherToggle = group.querySelector("[data-other-toggle]");
    const otherPill = otherToggle?.closest(".pick-pill");
    const otherBox = document.querySelector(`[data-other-box="${field}"]`);
    const otherInput = document.querySelector(`[data-other-input="${field}"]`);
    const otherAddBtn = document.querySelector(`[data-other-add="${field}"]`);

    function syncPicker() {
      const selected = [];
      group.querySelectorAll(".pick-pill").forEach((pill) => {
        const inp = pill.querySelector("input");
        if (!inp) return;
        pill.classList.toggle("selected", inp.checked);
        if (inp.checked && inp.value !== "__other__") {
          selected.push(inp.value);
        }
      });
      if (otherToggle && otherBox) {
        otherBox.hidden = !otherToggle.checked;
        if (otherToggle.checked && otherInput && otherInput.value.trim()) {
          otherInput.value
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean)
            .forEach((v) => {
              if (!selected.includes(v)) selected.push(v);
            });
        }
      }
      if (hiddenInput) hiddenInput.value = selected.join(", ");
    }

    function addCustomEntries() {
      if (!otherInput) return;
      const items = otherInput.value
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      if (!items.length) return;

      items.forEach((val) => {
        const existing = Array.from(group.querySelectorAll('input[type="checkbox"], input[type="radio"]'))
          .find((i) => i.value.toLowerCase() === val.toLowerCase());
        if (existing) {
          existing.checked = true;
          return;
        }
        if (mode === "single") {
          group.querySelectorAll('input[type="radio"]').forEach((r) => { r.checked = false; });
        }
        const label = document.createElement("label");
        label.className = "pick-pill selected";
        const inp = document.createElement("input");
        inp.type = mode === "single" ? "radio" : "checkbox";
        inp.name = `_pick_${field}`;
        inp.value = val;
        inp.checked = true;
        const span = document.createElement("span");
        span.textContent = val;
        label.appendChild(inp);
        label.appendChild(span);
        if (otherPill) {
          group.insertBefore(label, otherPill);
        } else {
          group.appendChild(label);
        }
      });

      otherInput.value = "";
      if (mode === "single" && otherToggle) {
        otherToggle.checked = false;
      }
      syncPicker();
      otherInput.focus();
    }

    group.addEventListener("change", (event) => {
      syncPicker();
      if (event.target === otherToggle && otherToggle.checked && otherInput) {
        otherInput.focus();
      }
    });
    otherInput?.addEventListener("input", syncPicker);
    otherInput?.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        event.stopPropagation();
        addCustomEntries();
      }
    });
    otherAddBtn?.addEventListener("click", addCustomEntries);
    syncPicker();
  });

  // Prevent accidental Enter-key submission inside onboarding/profile text inputs
  $$("form.profile-form").forEach((form) => {
    form.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && event.target.tagName === "INPUT" && event.target.type !== "submit") {
        event.preventDefault();
      }
    });
  });
})();
