/* Clause Gap — frontend. Vanilla JS, no external dependencies. */
(function () {
  "use strict";

  const STATUS_ORDER = ["present_valid", "potentially_invalid", "missing", "unverified", "hold"];
  const STATUS_LABELS = {
    present_valid: "Present & Valid",
    potentially_invalid: "Potentially Invalid",
    missing: "Missing",
    unverified: "Unverified",
    hold: "Hold",
  };
  const KIND_LABELS = {
    contradiction: "Contradiction",
    misleading_omission: "Misleading omission",
    compatible: "Compatible",
  };

  const state = {
    status: null,
    report: null,
    activeFinding: null,
    auditFilter: null,
    month: 0,
    calcSeq: 0,
    files: { screen: [], terms: [] },
    ui: { cards: new Map(), claimBoxes: new Map(), marks: new Map() },
  };

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    const p = props || {};
    for (const key of Object.keys(p)) {
      const v = p[key];
      if (v === null || v === undefined || v === false) continue;
      if (key === "class") node.className = v;
      else if (key === "text") node.textContent = v;
      else if (key === "dataset") Object.assign(node.dataset, v);
      else if (key.startsWith("on") && typeof v === "function") node.addEventListener(key.slice(2).toLowerCase(), v);
      else node.setAttribute(key, v === true ? "" : String(v));
    }
    for (const c of children.flat(Infinity)) {
      if (c === null || c === undefined || c === false) continue;
      node.appendChild(typeof c === "object" ? c : document.createTextNode(String(c)));
    }
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  let toastTimer = null;
  function toast(message) {
    const t = $("#toast");
    t.textContent = message;
    t.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove("show"), 2600);
  }

  async function api(path, options) {
    const res = await fetch(path, options);
    let data = null;
    try { data = await res.json(); } catch (e) { /* non-JSON */ }
    if (!res.ok || (data && data.ok === false)) {
      const msg = (data && data.error && data.error.message) || ("Request failed (HTTP " + res.status + ")");
      const err = new Error(msg);
      err.status = res.status;
      err.code = data && data.error && data.error.code;
      throw err;
    }
    return data;
  }

  function escapeRegExp(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function findQuoteRange(text, quote) {
    if (!quote) return null;
    let idx = text.indexOf(quote);
    if (idx >= 0) return { start: idx, end: idx + quote.length };
    const tokens = quote.trim().split(/\s+/).map(escapeRegExp);
    if (!tokens.length) return null;
    const re = new RegExp(tokens.join("\\s+"), "i");
    const m = re.exec(text);
    if (m) return { start: m.index, end: m.index + m[0].length };
    return null;
  }

  /* ------------------------------------------------------------------ */
  /* Boot                                                                */
  /* ------------------------------------------------------------------ */

  async function init() {
    bindDemoButtons();
    bindLiveForm();
    bindSlider();
    bindNoticeActions();
    bindTabs();
    const frame = $("#screen-frame");
    if (frame) frame.addEventListener("click", () => { if (state.activeFinding) setActive(null); });
    try {
      const st = await api("/api/status");
      state.status = st;
      renderStatus(st);
    } catch (err) {
      const pill = $("#status-pill");
      pill.classList.add("offline");
      $("#status-text").textContent = "Server unreachable";
    }
  }

  function bindTabs() {
    $$(".sub-tab").forEach((tab) => {
      tab.addEventListener("click", () => activateTab(tab.dataset.tab, false));
    });
    $$(".topnav a[data-tab]").forEach((link) => {
      link.addEventListener("click", () => activateTab(link.dataset.tab, false));
    });
  }

  function activateTab(name, scroll) {
    if (!name) return;
    $$(".sub-tab").forEach((tab) => {
      const on = tab.dataset.tab === name;
      tab.classList.toggle("active", on);
      tab.setAttribute("aria-selected", on ? "true" : "false");
    });
    $$(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === name);
    });
    if (scroll) {
      const target = $("#" + name);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  function setStatusPill(text, live) {
    const pill = $("#status-pill");
    const node = $("#status-text");
    if (!pill || !node) return;
    pill.classList.remove("offline");
    pill.classList.toggle("live", Boolean(live));
    node.textContent = text;
  }

  function renderStatus(st) {
    const pill = $("#status-pill");
    const text = $("#status-text");
    // Boot state never claims a live run — the live pill is set only by a live scan result.
    if (pill) pill.classList.remove("live");
    if (st.live && st.live.nebius) {
      text.textContent = "Live ready · key configured (no live scan yet)";
    } else {
      text.textContent = "Demo mode · no API key";
    }

    const liveState = $("#live-state");
    const runBtn = $("#run-live");
    const hint = $("#live-hint");
    if (st.live && st.live.nebius) {
      liveState.textContent = "Live: configured";
      liveState.classList.add("ok");
      runBtn.disabled = false;
      hint.textContent = "Live inference: nvidia/Nemotron-3.5-Super-VL via Nebius Token Factory" + (st.live.tavily ? " · Tavily statute search on" : " · Tavily off (statute snapshot only)");
    } else {
      liveState.textContent = "Live mode unavailable";
      runBtn.disabled = true;
      hint.textContent = "Set NEBIUS_API_KEY on the server to enable live inference. Demo mode works without a key.";
    }

    const demoCount = (st.demos || []).length;
    $("#scan-hint").textContent =
      "Model: " + st.model.id + " on " + st.model.provider +
      " · " + demoCount + " synthetic scenarios · demo runs replay a recorded extraction through the same deterministic verifier, audit and calculator.";
  }

  /* ------------------------------------------------------------------ */
  /* Scan launcher                                                       */
  /* ------------------------------------------------------------------ */

  function bindDemoButtons() {
    $$(".demo-btn").forEach((btn) => {
      btn.addEventListener("click", () => runDemo(btn.dataset.demo, btn));
    });
  }

  async function runDemo(demoId, btn) {
    if (btn) btn.setAttribute("aria-busy", "true");
    showLoading();
    try {
      const data = await api("/api/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ demo_id: demoId }),
      });
      state.auditFilter = null;
      renderReport(data.report);
      showResults();
    } catch (err) {
      hideLoading();
      toast("Scan failed: " + err.message);
    } finally {
      if (btn) btn.removeAttribute("aria-busy");
    }
  }

  function showLoading() {
    const res = $("#results");
    res.classList.remove("hidden");
    res.classList.add("loading");
  }

  function hideLoading() {
    const res = $("#results");
    res.classList.remove("loading");
    if (!state.report) res.classList.add("hidden");
  }

  function showResults() {
    const res = $("#results");
    res.classList.remove("loading", "hidden");
    const anchor = $("#results");
    window.requestAnimationFrame(() => {
      anchor.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }

  /* ------------------------------------------------------------------ */
  /* Live form                                                           */
  /* ------------------------------------------------------------------ */

  function readFileAsDataURL(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(new Error("Could not read " + file.name));
      reader.readAsDataURL(file);
    });
  }

  async function imageFileToDataUrl(file) {
    if (file.size <= 550 * 1024 && /^image\/(png|jpeg|webp)$/.test(file.type)) {
      return await readFileAsDataURL(file);
    }
    const raw = await readFileAsDataURL(file);
    const img = await new Promise((resolve, reject) => {
      const i = new Image();
      i.onload = () => resolve(i);
      i.onerror = () => reject(new Error("Unsupported image: " + file.name));
      i.src = raw;
    });
    const maxW = 1280;
    const scale = Math.min(1, maxW / (img.naturalWidth || maxW));
    const w = Math.max(1, Math.round((img.naturalWidth || maxW) * scale));
    const h = Math.max(1, Math.round((img.naturalHeight || maxW) * scale));
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(img, 0, 0, w, h);
    return canvas.toDataURL("image/jpeg", 0.82);
  }

  function bindLiveForm() {
    ["screen", "terms"].forEach((side) => {
      const zone = $("#" + side + "-drop");
      const input = $("#" + side + "-file");
      zone.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        input.click();
      });
      zone.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); }
      });
      input.addEventListener("change", async () => {
        await addFiles(side, input.files);
        input.value = "";
      });
      ["dragenter", "dragover"].forEach((ev) =>
        zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.add("dragover"); })
      );
      ["dragleave", "drop"].forEach((ev) =>
        zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.remove("dragover"); })
      );
      zone.addEventListener("drop", async (e) => {
        if (e.dataTransfer && e.dataTransfer.files) await addFiles(side, e.dataTransfer.files);
      });
    });
    $("#run-live").addEventListener("click", runLive);
  }

  async function addFiles(side, fileList) {
    const files = Array.from(fileList || []);
    for (const file of files) {
      try {
        if (file.type.startsWith("image/")) {
          if (state.files[side].filter((f) => f.type === "image").length >= 4) {
            toast("Up to 4 images per side.");
            continue;
          }
          const dataUrl = await imageFileToDataUrl(file);
          state.files[side].push({ type: "image", name: file.name, dataUrl });
        } else if (/\.(txt|md|text)$/i.test(file.name) || file.type.startsWith("text/")) {
          const text = await file.text();
          const box = $("#" + side + "-text");
          box.value = (box.value ? box.value + "\n\n" : "") + text;
        } else {
          toast("Unsupported file: " + file.name + " (images, .txt or .md)");
        }
      } catch (err) {
        toast(err.message || "Could not read file");
      }
    }
    renderFileChips(side);
  }

  function renderFileChips(side) {
    const box = $("#" + side + "-files");
    clear(box);
    state.files[side].forEach((f, idx) => {
      const chip = el(
        "span",
        { class: "file-chip" },
        el("img", { src: f.dataUrl, alt: "" }),
        el("span", { class: "fc-name", text: f.name, title: f.name }),
        el("button", {
          type: "button",
          "aria-label": "Remove " + f.name,
          text: "×",
          onclick: (e) => {
            e.stopPropagation();
            state.files[side].splice(idx, 1);
            renderFileChips(side);
          },
        })
      );
      box.appendChild(chip);
    });
  }

  async function runLive() {
    const errBox = $("#live-error");
    errBox.classList.add("hidden");
    const sidePayload = (side) => ({
      text: ($("#" + side + "-text").value || "").trim(),
      images: state.files[side].map((f) => f.dataUrl),
    });
    const screen = sidePayload("screen");
    const terms = sidePayload("terms");
    if (!screen.text && !screen.images.length) {
      return showLiveError("Add a checkout screenshot or paste the screen text first.");
    }
    if (!terms.text && !terms.images.length) {
      return showLiveError("Add the terms (images or pasted text) first.");
    }
    const fee = parseFloat($("#f-fee").value);
    const contract = {
      monthly_fee: isFinite(fee) ? fee : 0,
      currency: $("#f-currency").value,
      contract_months: parseInt($("#f-months").value, 10) || 12,
      penalty_rate: (parseFloat($("#f-rate").value) || 0) / 100,
      withdrawal_window_days: parseInt($("#f-window").value, 10) || 0,
      elapsed_days: parseInt($("#f-elapsed").value, 10) || 0,
    };
    const payload = {
      mode: "live",
      locale: $("#f-locale").value,
      service_name: ($("#f-service").value || "").trim() || undefined,
      triple_read: Boolean($("#f-triple") && $("#f-triple").checked),
      screen,
      terms,
      contract,
    };
    const btn = $("#run-live");
    const original = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Scanning…";
    showLoading();
    try {
      const data = await api("/api/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      // show the uploaded screenshot under the claim boxes when one was provided
      if (screen.images.length && data.report && data.report.documents && data.report.documents.screen) {
        data.report.documents.screen.image = screen.images[0];
      }
      state.auditFilter = null;
      renderReport(data.report);
      showResults();
    } catch (err) {
      hideLoading();
      showLiveError(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = original;
    }
  }

  function showLiveError(message) {
    const errBox = $("#live-error");
    errBox.textContent = message;
    errBox.classList.remove("hidden");
    errBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  /* ------------------------------------------------------------------ */
  /* Render report                                                       */
  /* ------------------------------------------------------------------ */

  function renderReport(report) {
    state.report = report;
    state.activeFinding = null;
    state.month = 0;
    const isDemoResult = Boolean(report.recorded) || report.mode === "demo";
    if (isDemoResult) setStatusPill("Recorded demo · 0 live calls", false);
    else setStatusPill("Live · Nemotron 3.5 Super VL", true);
    renderMeta(report);
    renderPromiseVsPrint(report);
    renderAudit(report);
    renderExit(report);
    activateTab("gaps", false);
  }

  function renderMeta(report) {
    const meta = $("#result-meta");
    clear(meta);
    const rec = report.recorded;
    meta.appendChild(
      el("span", { class: "meta-chip " + (rec ? "mode-demo" : "mode-live") },
        rec ? "Recorded demo run · synthetic documents" : "Live scan · Nemotron 3.5 Super VL"
      )
    );
    meta.appendChild(el("span", { class: "meta-chip" }, "Service: ", el("strong", { text: report.service.name || "—" })));
    meta.appendChild(el("span", { class: "meta-chip" }, "Scan ", el("strong", { text: report.scan_id })));
    meta.appendChild(el("span", { class: "meta-chip" }, "Model ", el("strong", { text: report.model.id })));
    const tel = report.telemetry || {};
    if (rec) {
      meta.appendChild(el("span", {
        class: "meta-chip tel-chip",
        title: "Recorded demo run — no live inference call was made.",
        text: "Demo · 0 calls · $0.00",
      }));
    } else {
      const calls = tel.calls || 0;
      const secs = ((tel.latency_ms || 0) / 1000).toFixed(2);
      const tokens = (tel.prompt_tokens || 0) + (tel.completion_tokens || 0);
      const cost = "$" + Number(tel.estimated_cost_usd || 0).toFixed(4);
      meta.appendChild(el("span", {
        class: "meta-chip tel-chip mode-live",
        title: "Measured telemetry: " + (tel.prompt_tokens || 0) + " prompt + " + (tel.completion_tokens || 0) + " completion tokens across " + calls + " model calls.",
        text: "Live · " + calls + " calls · " + secs + " s · " + tokens.toLocaleString("en-US") + " tok · " + cost,
      }));
    }
    if (report.jurisdiction) {
      meta.appendChild(el("span", { class: "meta-chip" }, "Law ", el("strong", { text: report.jurisdiction_label || report.jurisdiction })));
    }
    const st = report.stats || {};
    meta.appendChild(
      el("span", { class: "meta-chip" },
        "Grounded ", el("strong", { text: (st.clauses_verified || 0) + "/" + (st.clauses || 0) }),
        " clauses · ",
        el("strong", { text: (st.claims_verified || 0) + "/" + (st.claims || 0) }),
        " claims"
      )
    );
    const cons = report.consensus || {};
    meta.appendChild(
      el("span", { class: "meta-chip" },
        el("strong", { text: String(st.confirmed_conflicts || 0) }), " confirmed · ",
        el("strong", { text: String(st.possible_conflicts || 0) }), " possible · ",
        el("strong", { text: String(st.insufficient_evidence || 0) }), " insufficient · ",
        el("strong", { text: String(st.abstained || 0) }), " abstaining",
        cons.enabled ? " (" + cons.reads + " reads)" : ""
      )
    );
    if (report.exit_cost && report.exit_cost.as_of) {
      meta.appendChild(el("span", { class: "meta-chip" }, "As of ", el("strong", { text: report.exit_cost.as_of })));
    }
  }

  /* ---------------- D1 ---------------- */

  const EV_CLASS = {
    CONFIRMED_CONFLICT: "st-confirmed",
    POSSIBLE_CONFLICT: "st-possible",
    NO_CONFLICT_FOUND: "st-noconflict",
    INSUFFICIENT_EVIDENCE: "st-insufficient",
  };

  function evClass(status) {
    return EV_CLASS[status] || "st-possible";
  }

  function renderPromiseVsPrint(report) {
    state.ui.cards = new Map();
    state.ui.claimBoxes = new Map();
    state.ui.marks = new Map();

    const st = report.stats || {};
    const notIssued = (st.insufficient_evidence || 0) + (st.abstained || 0) + (st.rejected || 0);
    $("#d1-count").textContent =
      (st.confirmed_conflicts || 0) + " confirmed · " +
      (st.possible_conflicts || 0) + " possible" +
      (notIssued ? " · " + notIssued + " not issued" : "");

    renderScreenPanel(report);
    renderTermsPanel(report);
    renderPairs(report);
    renderAbstain(report);
    renderNotIssued(report);
    renderVerifierBox(report);
  }

  function renderScreenPanel(report) {
    const screen = report.documents.screen || {};
    const img = $("#screen-img");
    const overlay = $("#screen-overlay");
    const fallback = $("#screen-fallback");
    clear(overlay);
    $("#screen-title").textContent = screen.title || "";
    overlay.classList.remove("has-active");

    const hasImage = Boolean(screen.image);
    img.hidden = !hasImage;
    fallback.classList.toggle("hidden", hasImage);
    if (hasImage) {
      img.onerror = () => {
        img.hidden = true;
        fallback.classList.remove("hidden");
        fallback.textContent = screen.text || "";
      };
      img.src = screen.image;
      img.alt = screen.title || "Checkout screen under audit";
    } else {
      fallback.textContent = screen.text || "No screen text was supplied.";
    }

    const findingByClaim = new Map();
    (report.findings || []).forEach((f) => findingByClaim.set(f.claim, f));
    const claimBoxes = new Map();

    // A box is drawn ONLY when its location was snapped to the quote's own text line.
    (report.claims || [])
      .filter((c) => c.verification && c.verification.verified && c.verification.location_verified && c.box)
      .forEach((c) => {
        const [x0, y0, x1, y1] = c.box;
        const f = findingByClaim.get(c.id);
        const cls = f ? evClass(f.evidence_status) : "st-none";
        const tag = c.id + (f ? " · " + (f.evidence_status === "CONFIRMED_CONFLICT" ? "CONFIRMED" : "POSSIBLE") : "");
        const box = el("button", {
          type: "button",
          class: "claim-box " + cls,
          dataset: { claim: c.id },
          title: c.id + ": " + c.text + (f ? " — " + f.evidence_label : ""),
          style: "left:" + (x0 / 10) + "%;top:" + (y0 / 10) + "%;width:" + ((x1 - x0) / 10) + "%;height:" + ((y1 - y0) / 10) + "%;",
        }, el("span", { class: "claim-tag", text: tag }));
        box.addEventListener("click", (e) => {
          e.stopPropagation();
          if (f) toggleFinding(f.id);
        });
        overlay.appendChild(box);
        claimBoxes.set(c.id, box);
      });
    state.ui.claimBoxes = claimBoxes;

    const st = report.stats || {};
    const hidden = (report.location_unverified || []).length;
    $("#screen-foot").textContent =
      (st.claims_verified || 0) + " of " + (st.claims || 0) +
      " claims grounded as exact text on the screen" +
      (hasImage ? " · boxes are snapped to the text's own line" : "") +
      (hidden ? " · " + hidden + " box" + (hidden === 1 ? "" : "es") + " hidden (Location unverified)" : "");

    const chipBox = $("#location-chips");
    if (chipBox) {
      clear(chipBox);
      (report.location_unverified || []).forEach((loc) => {
        chipBox.appendChild(
          el("span", { class: "loc-chip", title: "reason: " + (loc.reason || "unverified"),
            text: (loc.kind === "claim" ? "claim " : "clause ") + loc.id + " · " + (loc.chip || "Location unverified") })
        );
      });
    }
  }

  function clauseRole(clauseId, report) {
    const invalidIds = new Set();
    (report.audit.rules || []).forEach((r) => {
      if (r.status === "potentially_invalid" && r.evidence_clause) invalidIds.add(r.evidence_clause);
    });
    if ((report.findings || []).some((f) => f.clause === clauseId)) return "role-contradiction";
    if (invalidIds.has(clauseId)) return "role-invalid";
    return "role-ok";
  }

  function renderTermsPanel(report) {
    const body = $("#terms-body");
    clear(body);
    const terms = report.documents.terms || {};
    $("#terms-title").textContent = terms.title || "Terms of service";

    const clauses = report.clauses || [];
    const marks = new Map();
    const usedClauseIds = new Set();
    const pages = (terms.pages || []).filter((p) => p && p.text);

    if (!pages.length) {
      body.appendChild(el("p", { class: "terms-empty", text: "No text layer was supplied — showing the grounded clause quotes extracted from the page images." }));
      clauses.filter((k) => k.verification && k.verification.verified).forEach((k) => {
        const role = clauseRole(k.id, report);
        const mark = buildMark(k, role, report, marks);
        const p = el("p", { class: "terms-text" }, (k.ref ? k.ref + " · " : ""), mark);
        body.appendChild(p);
      });
    } else {
      pages.forEach((page) => {
        const pageBox = el("section", { class: "terms-page" });
        pageBox.appendChild(
          el("div", { class: "terms-page-head" },
            el("span", { class: "pg-num", text: "Page " + page.page }),
            el("span", { text: page.heading || "" })
          )
        );
        const textEl = el("div", { class: "terms-text" });
        const text = page.text || "";
        const ranges = [];
        clauses.forEach((k) => {
          if (!k.verification || !k.verification.verified || usedClauseIds.has(k.id)) return;
          const r = findQuoteRange(text, k.quote);
          if (r) ranges.push({ start: r.start, end: r.end, clause: k });
        });
        ranges.sort((a, b) => a.start - b.start || (b.end - b.start) - (a.end - a.start));
        let cursor = 0;
        ranges.forEach((r) => {
          if (r.start < cursor) return; // skip overlapping duplicate
          if (r.start > cursor) textEl.appendChild(document.createTextNode(text.slice(cursor, r.start)));
          const role = clauseRole(r.clause.id, report);
          const mark = buildMark(r.clause, role, report, marks, text.slice(r.start, r.end));
          textEl.appendChild(mark);
          usedClauseIds.add(r.clause.id);
          cursor = r.end;
        });
        if (cursor < text.length) textEl.appendChild(document.createTextNode(text.slice(cursor)));
        pageBox.appendChild(textEl);
        body.appendChild(pageBox);
      });
    }
    state.ui.marks = marks;

    const foot = $("#terms-foot");
    clear(foot);
    foot.className = "doc-foot dark";
    foot.appendChild(el("div", { class: "clause-legend" },
      el("span", {}, el("i", { class: "lg-swatch lg-contra" }), "Conflicts with the screen"),
      el("span", {}, el("i", { class: "lg-swatch lg-invalid" }), "Flagged potentially invalid"),
      el("span", {}, el("i", { class: "lg-swatch lg-ok" }), "Grounded, other clause")
    ));
    if (terms.effective) foot.appendChild(el("div", { text: "Effective " + terms.effective }));
  }

  function buildMark(clause, role, report, marks, displayText) {
    const mark = el("mark", {
      class: "clause-mark " + role,
      dataset: { clause: clause.id },
      title: (clause.ref || clause.id) + " — " + clause.topic,
      text: displayText || clause.quote,
    });
    mark.addEventListener("click", (e) => {
      e.stopPropagation();
      const f = (report.findings || []).find((x) => x.clause === clause.id);
      if (f) toggleFinding(f.id);
    });
    if (!marks.has(clause.id)) marks.set(clause.id, []);
    marks.get(clause.id).push(mark);
    return mark;
  }

  function chainChips(f) {
    const chain = f.evidence_chain || {};
    const chips = [];
    const toClass = (ok) => (ok === true ? "ok" : ok === false ? "bad" : "warn");
    const toMark = (ok) => (ok === true ? "✓" : ok === false ? "✕" : "?");

    const pp = chain.product_plan || {};
    chips.push(el("span", { class: "vchip " + toClass(pp.ok), title: (pp.claim_product || "?") + " ↔ " + (pp.clause_scope || "?"),
      text: toMark(pp.ok) + " same product/plan" }));

    const ap = chain.applicability || {};
    chips.push(el("span", { class: "vchip " + toClass(ap.ok), title: (ap.claim_applies_to || "?") + " ↔ " + (ap.clause_applies_to || "?"),
      text: toMark(ap.ok) + " applies-to" }));

    const cd = chain.conditions || {};
    let condText;
    if (cd.ok === true) condText = "✓ no stated exception";
    else if (cd.exceptions_state === "present") condText = "! clause states an exception";
    else condText = "! exceptions unverified";
    if (cd.effective_date) condText += " · eff. " + cd.effective_date;
    chips.push(el("span", { class: "vchip " + toClass(cd.ok), text: condText }));

    const loc = chain.location || {};
    const locOk = loc.ok === true;
    chips.push(el("span", { class: "vchip " + (locOk ? "ok" : "warn"), text: locOk ? "✓ location on line" : "! Location unverified" }));

    const v = f.verification || {};
    chips.push(el("span", { class: "vchip " + (v.clause_quote_ok ? "ok" : "bad"), text: (v.clause_quote_ok ? "✓" : "✕") + " clause quote in source" }));
    chips.push(el("span", { class: "vchip " + (v.claim_quote_ok ? "ok" : "bad"), text: (v.claim_quote_ok ? "✓" : "✕") + " claim on screen" }));
    return chips;
  }

  function renderPairs(report) {
    const list = $("#pairs-list");
    clear(list);
    const findings = report.findings || [];
    const st = report.stats || {};
    $("#pairs-count").textContent =
      (st.confirmed_conflicts || 0) + " confirmed · " + (st.possible_conflicts || 0) + " possible";
    if (!findings.length) {
      list.appendChild(el("div", { class: "pairs-empty", text: "No conflict pair survived the evidence chain. Nothing is claimed that the documents do not show." }));
      return;
    }
    const cards = new Map();
    findings.forEach((f) => {
      const cls = evClass(f.evidence_status);
      const card = el("article", {
        class: "pair-card " + cls,
        tabindex: "0",
        role: "button",
        "aria-label": "Highlight " + f.id + ": " + (f.evidence_label || f.evidence_status),
        dataset: { finding: f.id },
      });
      card.appendChild(
        el("div", { class: "pair-top" },
          el("span", { class: "ev-badge " + cls, text: f.evidence_label || f.evidence_status }),
          el("span", { class: "kind-label", text: KIND_LABELS[f.kind] || f.kind }),
          el("span", { class: "pair-id", text: f.id })
        )
      );
      const sides = el("div", { class: "pair-sides" },
        el("div", { class: "pair-side screen" },
          el("div", { class: "side-label" }, el("i", { class: "dot dot-screen" }), "Checkout screen · " + f.claim,
            f.claim_location_chip ? el("span", { class: "vchip warn loc-inline", text: f.claim_location_chip }) : null),
          el("blockquote", { text: "“" + f.claim_quote + "”" })
        ),
        el("div", { class: "pair-vs", text: f.kind === "misleading_omission" ? "hidden condition" : "contradicts terms" }),
        el("div", { class: "pair-side terms" },
          el("div", { class: "side-label" }, el("i", { class: "dot dot-terms" }),
            "Terms " + (f.clause_ref || f.clause) + (f.clause_page ? " · p." + f.clause_page : "") + " · " + f.clause),
          el("blockquote", { text: "“" + f.clause_quote + "”" })
        )
      );
      card.appendChild(sides);
      card.appendChild(el("p", { class: "pair-why", text: f.why }));
      card.appendChild(el("div", { class: "verify-row" }, chainChips(f)));

      if (f.evidence_status !== "CONFIRMED_CONFLICT" && f.downgrades && f.downgrades.length) {
        card.appendChild(el("p", { class: "pair-downgrade", text: "Why not confirmed: " + f.downgrades.join(" · ") }));
      }

      card.addEventListener("click", () => toggleFinding(f.id));
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleFinding(f.id); }
      });
      card.addEventListener("mouseenter", () => { if (!state.activeFinding) setActive(f.id, false); });
      card.addEventListener("mouseleave", () => { if (!state.activeFinding) setActive(state.activeFinding, false); });

      list.appendChild(card);
      cards.set(f.id, card);
    });
    state.ui.cards = cards;
  }

  function renderAbstain(report) {
    const box = $("#abstain-list");
    if (!box) return;
    clear(box);
    const cons = report.consensus || {};
    const items = cons.abstained || [];
    if (!items.length) return;
    box.appendChild(el("div", { class: "pairs-title" },
      el("span", { text: "Abstaining — cannot confirm" }),
      el("span", { class: "pairs-count", text: items.length + " item" + (items.length === 1 ? "" : "s") })
    ));
    items.forEach((it) => {
      const card = el("article", { class: "abstain-card" });
      card.appendChild(el("div", { class: "pair-top" },
        el("span", { class: "ev-badge st-abstain", text: it.label || "UNVERIFIED — Abstaining" }),
        el("span", { class: "kind-label", text: (it.side === "claim" ? "screen" : "terms") + " · " + it.id + (it.ref ? " " + it.ref : "") + (it.page ? " · p." + it.page : "") }),
        el("span", { class: "pair-id", text: it.agreement + " agreed" })
      ));
      card.appendChild(el("p", { class: "abstain-why", text:
        (it.reason === "missing_in_read"
          ? "One of the independent reads did not return this item."
          : it.reads + " independent reads disagreed on this text") +
        " — it is not used as evidence. Rather than confidently showing a wrong contradiction, we abstain." }));
      const vars = el("div", { class: "abstain-variants" });
      (it.variants || []).forEach((v) => {
        vars.appendChild(el("div", { class: "abstain-variant" },
          el("span", { class: "av-count", text: v.count + "/" + it.reads }),
          el("span", { class: "av-quote", text: "“" + v.quote + "”" })
        ));
      });
      card.appendChild(vars);
      box.appendChild(card);
    });
  }

  function renderNotIssued(report) {
    const box = $("#not-issued");
    if (!box) return;
    clear(box);
    const ins = report.insufficient_evidence || [];
    const noc = report.no_conflict || [];
    if (!ins.length && !noc.length) return;
    box.appendChild(el("div", { class: "pairs-title" },
      el("span", { text: "Not issued as conflicts" }),
      el("span", { class: "pairs-count", text: ins.length + " insufficient · " + noc.length + " no conflict" })
    ));
    ins.forEach((it) => {
      box.appendChild(el("article", { class: "ni-card st-insufficient" },
        el("div", { class: "pair-top" },
          el("span", { class: "ev-badge st-insufficient", text: it.label || "INSUFFICIENT EVIDENCE" }),
          el("span", { class: "kind-label", text: it.id + " · " + it.claim + " ↔ " + it.clause }),
          el("span", { class: "pair-id", text: "no card issued" })
        ),
        el("p", { class: "ni-why", text: it.why || "" }),
        el("p", { class: "ni-reasons", text: "evidence chain: " + (it.reasons || []).join(" · ") }),
        el("span", { class: "ni-quote", text: "“" + (it.clause_quote || "") + "”" })
      ));
    });
    noc.forEach((it) => {
      box.appendChild(el("article", { class: "ni-card st-noconflict" },
        el("div", { class: "pair-top" },
          el("span", { class: "ev-badge st-noconflict", text: it.label || "NO CONFLICT FOUND" }),
          el("span", { class: "kind-label", text: it.id + " · " + it.claim + (it.clause ? " ↔ " + it.clause : "") }),
          el("span", { class: "pair-id", text: it.kind || "" })
        ),
        el("p", { class: "ni-why", text: it.why || "" })
      ));
    });
  }

  function renderVerifierBox(report) {
    const box = $("#verifier-box");
    clear(box);
    const st = report.stats || {};
    box.appendChild(el("div", { class: "verifier-title" }, "◎ Grounding verifier"));
    const rate = st.grounding_rate === null || st.grounding_rate === undefined ? "—" : Math.round(st.grounding_rate * 100) + "%";
    box.appendChild(
      el("p", { class: "verifier-line" },
        el("strong", { text: (st.clauses_verified || 0) + "/" + (st.clauses || 0) }),
        " clauses and ",
        el("strong", { text: (st.claims_verified || 0) + "/" + (st.claims || 0) }),
        " claims matched the source text character for character (" + rate + "). The model proposes; this code disposes."
      )
    );
    const cons = report.consensus || {};
    if (cons.enabled) {
      box.appendChild(
        el("p", { class: "verifier-line" },
          "Triple independent read: ", el("strong", { text: String(cons.reads) }), " reads · ",
          el("strong", { text: String((cons.abstained || []).length) }), " abstaining (UNVERIFIED — Abstaining) · ",
          el("strong", { text: String(cons.threshold) }), "/", String(cons.reads), " needed to quote."
        )
      );
    }

    const drops = [];
    (report.dropped_clauses || []).forEach((d) => {
      drops.push({ title: "Dropped clause · " + d.id + (d.ref ? " " + d.ref : ""), quote: d.quote, reason: d.reason });
    });
    (report.rejected || []).forEach((r) => {
      const already = (report.dropped_clauses || []).some((d) => d.id === r.clause);
      if (already) return;
      drops.push({ title: "Rejected pair · " + r.id, quote: r.quote || r.why, reason: r.reason });
    });

    if (!drops.length) {
      box.appendChild(el("p", { class: "verifier-line", text: "Every candidate quote passed — zero demotions." }));
      return;
    }
    drops.forEach((d) => {
      box.appendChild(
        el("div", { class: "verifier-drop" },
          el("div", { class: "vd-head", text: "Unverified — not relied on · " + d.title }),
          el("span", { class: "vd-quote", text: "“" + (d.quote || "") + "”" }),
          el("span", { class: "vd-reason", text: "reason: " + d.reason })
        )
      );
    });
  }

  function toggleFinding(id) {
    if (state.activeFinding === id) setActive(null);
    else setActive(id, true);
  }

  function setActive(id, scroll) {
    state.activeFinding = id || null;
    const report = state.report;
    const f = id ? (report.findings || []).find((x) => x.id === id) : null;

    state.ui.cards.forEach((card, key) => card.classList.toggle("active", key === id));

    const overlay = $("#screen-overlay");
    overlay.classList.toggle("has-active", Boolean(id));
    state.ui.claimBoxes.forEach((box, claimId) => {
      box.classList.toggle("active", Boolean(f) && f.claim === claimId);
    });

    let targetMarks = [];
    state.ui.marks.forEach((marks, clauseId) => {
      const isTarget = Boolean(f) && f.clause === clauseId;
      marks.forEach((m) => {
        m.classList.toggle("active", isTarget);
        m.classList.toggle("dimmed", Boolean(id) && !isTarget);
      });
      if (isTarget) targetMarks = marks;
    });

    if (scroll && targetMarks.length) {
      const panel = $(".doc-panel.paper");
      const mark = targetMarks[0];
      if (panel && mark) {
        const panelRect = panel.getBoundingClientRect();
        const markRect = mark.getBoundingClientRect();
        const top = panel.scrollTop + (markRect.top - panelRect.top) - panel.clientHeight / 2 + markRect.height / 2;
        panel.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
      }
    }
  }

  /* ---------------- D2 ---------------- */

  function renderAudit(report) {
    const audit = report.audit || {};
    const summary = audit.summary || {};
    const rules = audit.rules || [];
    const labels = Object.assign({}, STATUS_LABELS, audit.status_labels || {});
    const order = Object.keys(summary).length ? Object.keys(summary) : STATUS_ORDER;
    $("#d2-total").textContent =
      (audit.jurisdiction_label ? audit.jurisdiction_label + " · " : "") +
      (audit.total || rules.length) + " rules checked";

    const lawBox = $("#law-status");
    if (lawBox) {
      clear(lawBox);
      if (audit.jurisdiction) {
        lawBox.appendChild(el("span", { class: "law-chip law-jur", text: audit.jurisdiction_label || audit.jurisdiction }));
      }
      (audit.law_status_badges || []).forEach((b) => {
        lawBox.appendChild(el("span", { class: "law-chip law-" + (b.status || "note"), title: b.note || "", text: b.text }));
      });
      if (audit.as_of) lawBox.appendChild(el("span", { class: "law-asof", text: "law as of " + audit.as_of }));
      const domains = audit.live_search_domains || [];
      if (domains.length) {
        const liveChecked = rules.some((r) => (r.statutes || []).some((s) => s.live_search && s.live_search.checked));
        lawBox.appendChild(el("span", {
          class: "law-domains",
          title: "Tavily include_domains whitelist for this jurisdiction — live statute checks search only these official sources.",
          text: "official domains: " + domains.join(", ") + " · " + (liveChecked ? "live-checked via Tavily" : "snapshot-verified (no live query)"),
        }));
      }
    }

    const sumBox = $("#audit-summary");
    clear(sumBox);
    order.forEach((status) => {
      const chip = el("button", {
        type: "button",
        class: "sum-chip st-" + status + (state.auditFilter === status ? " active" : ""),
        dataset: { status },
        "aria-pressed": state.auditFilter === status ? "true" : "false",
      },
        el("span", { class: "sum-dot" }),
        el("span", { text: labels[status] || status }),
        el("span", { class: "sum-count", text: String(summary[status] || 0) })
      );
      chip.addEventListener("click", () => {
        state.auditFilter = state.auditFilter === status ? null : status;
        applyAuditFilter();
      });
      sumBox.appendChild(chip);
    });

    const grid = $("#rules-grid");
    clear(grid);
    rules.forEach((rule) => {
      const card = el("article", { class: "rule-card status-" + rule.status, dataset: { rule: rule.rule_id, status: rule.status } });

      card.appendChild(
        el("div", { class: "rule-head" },
          el("span", { class: "status-badge " + rule.status, text: rule.status_label }),
          el("h3", { class: "rule-title", text: rule.title }),
          rule.severity ? el("span", { class: "sev-tag", text: rule.severity }) : null
        )
      );
      card.appendChild(el("p", { class: "rule-reason", text: rule.reason || "" }));

      // evidence
      const evBox = el("div", { class: "rule-evidence" });
      if (rule.evidence_quote) {
        evBox.appendChild(el("span", { class: "ev-label", text: "Evidence in the terms" }));
        evBox.appendChild(
          el("div", {},
            el("span", { class: "ev-ref", text: (rule.evidence_ref || "") + " · " + (rule.evidence_clause || "") }),
            el("span", { class: "ev-quote", text: "“" + rule.evidence_quote + "”" })
          )
        );
      } else if (rule.dropped_candidates && rule.dropped_candidates.length) {
        evBox.appendChild(el("span", { class: "ev-label", text: "Candidate dropped by grounding verifier" }));
        rule.dropped_candidates.forEach((d) => {
          evBox.appendChild(
            el("div", {},
              el("span", { class: "ev-ref", text: d.id }),
              el("span", { class: "ev-quote", text: "“" + (d.quote || "") + "”" }),
              el("div", { class: "ev-none", text: "Not in the source text (" + (d.reason || "unverified") + ") — this rule is not decided on a hallucinated quote." })
            )
          );
        });
      } else {
        evBox.appendChild(el("span", { class: "ev-label", text: "Evidence in the terms" }));
        evBox.appendChild(el("span", { class: "ev-none", text: "No matching clause found in the terms." }));
      }
      card.appendChild(evBox);

      // statutes
      (rule.statutes || []).forEach((st) => {
        const statuteBox = el("div", { class: "rule-statute" });
        const head = el("div", { class: "statute-head" });
        head.appendChild(el("span", { text: (st.short || st.law || "Statute") + " " + (st.article || "") }));
        head.appendChild(
          el("span", { class: "vchip " + (st.verified ? "ok" : "bad"), text: st.verified ? "✓ statute verified" : "✕ unverified", title: st.source || "" })
        );
        if (st.url) {
          head.appendChild(el("a", { href: st.url, target: "_blank", rel: "noopener noreferrer", text: "source ↗" }));
        }
        statuteBox.appendChild(head);
        if (st.citation) statuteBox.appendChild(el("div", { class: "statute-cite", text: st.citation }));
        if (st.quote) statuteBox.appendChild(el("blockquote", { class: "statute-quote", text: "“" + st.quote + "”" }));
        (st.quote_prongs || []).forEach((p) => statuteBox.appendChild(el("div", { class: "statute-prong", text: p })));
        if (st.status) statuteBox.appendChild(el("div", { class: "statute-status", text: st.status }));
        card.appendChild(statuteBox);
      });

      if (rule.impact) card.appendChild(el("p", { class: "rule-impact", text: rule.impact }));
      grid.appendChild(card);
    });

    applyAuditFilter();
  }

  function applyAuditFilter() {
    $$(".sum-chip").forEach((chip) => {
      const on = state.auditFilter === chip.dataset.status;
      chip.classList.toggle("active", on);
      chip.setAttribute("aria-pressed", on ? "true" : "false");
    });
    $$(".rule-card").forEach((card) => {
      const hide = Boolean(state.auditFilter) && card.dataset.status !== state.auditFilter;
      card.classList.toggle("filtered-out", hide);
    });
  }

  /* ---------------- D3 ---------------- */

  function renderExit(report) {
    const ec = report.exit_cost;
    const calcCard = $(".calc-card");
    const slider = $("#month-slider");
    const notice = report.notice || {};

    $("#notice-subject").textContent = notice.subject || "Cancellation notice";
    $("#notice-deadline").textContent = notice.deadline ? "Respond by " + notice.deadline : "";
    $("#notice-body").value = notice.body || "";

    if (!ec || ec.error || !ec.curve) {
      $("#d3-basis").textContent = "";
      clear($("#calc-chart"));
      $("#calc-value").textContent = "—";
      $("#calc-label").textContent = "Loss calculator unavailable";
      $("#calc-sub").textContent = (ec && ec.error) || "Supply contract numbers to price a cancellation.";
      $("#calc-formula").textContent = "";
      clear($("#calc-inputs"));
      $("#calc-window-pill").textContent = "";
      $("#calc-window-pill").className = "calc-pill none";
      $("#calc-method").textContent = "";
      slider.disabled = true;
      return;
    }
    slider.disabled = false;

    const months = ec.inputs.contract_months;
    $("#d3-basis").textContent = "Basis: " + (ec.basis.penalty_ref || ec.basis.penalty_clause || "—") + " · grounded in the terms";

    slider.min = "0";
    slider.max = String(months);
    slider.value = "0";
    state.month = 0;

    renderSliderTicks(months);
    renderChart(ec.curve);
    updateCalcUI(ec.curve[0], ec);

    // inputs + quoted basis
    const inputs = $("#calc-inputs");
    clear(inputs);
    const ci = (label, value, extraClass) =>
      el("div", { class: "ci" + (extraClass ? " " + extraClass : "") },
        el("div", { class: "ci-l", text: label }),
        el("div", { class: "ci-v", text: value })
      );
    inputs.appendChild(ci("Monthly fee", ec.inputs.monthly_fee_display));
    inputs.appendChild(ci("Commitment", ec.inputs.contract_months + " months"));
    inputs.appendChild(ci("Penalty rate", ec.inputs.penalty_rate_display));
    inputs.appendChild(ci("Withdrawal window", ec.inputs.withdrawal_window_days + " days"));
    inputs.appendChild(ci("Elapsed", ec.inputs.elapsed_days + " days"));
    if (ec.basis.penalty_quote) {
      inputs.appendChild(
        el("div", { class: "ci ci-q" },
          el("div", { class: "ci-l", text: "Quoted basis · " + (ec.basis.penalty_ref || ec.basis.penalty_clause || "") }),
          el("div", { class: "ci-v", text: "“" + ec.basis.penalty_quote + "”" })
        )
      );
    }
    $("#calc-method").textContent = ec.method + " · as of " + ec.as_of;
  }

  function renderSliderTicks(months) {
    const ticks = $("#slider-ticks");
    clear(ticks);
    ticks.appendChild(el("span", { text: "0" }));
    ticks.appendChild(el("span", { text: String(Math.round(months / 4)) }));
    ticks.appendChild(el("span", { text: String(Math.round(months / 2)) }));
    ticks.appendChild(el("span", { text: String(Math.round((months * 3) / 4)) }));
    ticks.appendChild(el("span", { text: String(months) + " mo" }));
  }

  function renderChart(curve) {
    const chart = $("#calc-chart");
    clear(chart);
    const max = Math.max(1, ...curve.map((c) => Number(c.penalty) || 0));
    const labelStep = Math.max(1, Math.round((curve.length - 1) / 4));
    curve.forEach((c) => {
      const pct = (Number(c.penalty) || 0) / max;
      const showLabel = c.month === 0 || c.month === curve.length - 1 || c.month % labelStep === 0;
      const col = el("div", {
        class: "chart-col" + (c.within_window ? " window" : ""),
        dataset: { month: String(c.month) },
        title: "Month " + c.month + " — " + c.penalty_display,
      },
        el("div", { class: "chart-bar", style: "height:" + Math.max(2, Math.round(pct * 82)) + "%;" }),
        el("span", { class: "chart-x", text: showLabel ? String(c.month) : "" })
      );
      col.addEventListener("click", () => {
        const slider = $("#month-slider");
        slider.value = String(c.month);
        onSliderChange(c.month);
      });
      chart.appendChild(col);
    });
  }

  function bindSlider() {
    const slider = $("#month-slider");
    slider.addEventListener("input", () => {
      const month = parseInt(slider.value, 10) || 0;
      onSliderChange(month);
    });
  }

  async function onSliderChange(month) {
    state.month = month;
    const ec = state.report && state.report.exit_cost;
    if (!ec || !ec.curve) return;
    const highlight = (m) => {
      $$(".chart-col").forEach((col) => col.classList.toggle("active", Number(col.dataset.month) === m));
    };
    // optimistic local update from the precomputed deterministic curve
    const local = ec.curve[month];
    if (local) { updateCalcUI(local, ec); highlight(month); }

    // server-authoritative recomputation (same Python calculator)
    const seq = ++state.calcSeq;
    const payload = state.report.demo_id
      ? { demo_id: state.report.demo_id, month: month }
      : { contract: contractFromReport(ec), month: month };
    try {
      const data = await api("/api/calculate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (seq !== state.calcSeq || state.month !== month) return;
      updateCalcUI(data.result, ec);
    } catch (err) {
      /* keep the local deterministic curve if the endpoint is unreachable */
    }
  }

  function contractFromReport(ec) {
    return {
      monthly_fee: ec.inputs.monthly_fee,
      currency: ec.currency,
      contract_months: ec.inputs.contract_months,
      penalty_rate: ec.inputs.penalty_rate,
      withdrawal_window_days: ec.inputs.withdrawal_window_days,
      elapsed_days: ec.inputs.elapsed_days,
    };
  }

  function updateCalcUI(c, ec) {
    const month = c.month;
    $("#calc-label").textContent = month === 0 ? "Penalty if you cancel today" : "Penalty if you cancel at month " + month;
    $("#calc-value").textContent = c.penalty_display;

    if (c.within_window) {
      $("#calc-sub").textContent = "Day " + c.elapsed_days + " of the " + ec.inputs.withdrawal_window_days + "-day withdrawal window — a lawful withdrawal carries no penalty.";
    } else if (c.remaining_months === 0) {
      $("#calc-sub").textContent = "The " + ec.inputs.contract_months + "-month commitment is complete — nothing left to pay.";
    } else {
      $("#calc-sub").textContent = "Month " + c.months_elapsed + " of " + ec.inputs.contract_months + " · " + c.remaining_months + " month" + (c.remaining_months === 1 ? "" : "s") + " left on the commitment.";
    }

    const pill = $("#calc-window-pill");
    if (c.within_window) {
      pill.textContent = "Within withdrawal window";
      pill.className = "calc-pill";
    } else if (c.basis === "penalty") {
      pill.textContent = "Early-termination fee";
      pill.className = "calc-pill penalty";
    } else {
      pill.textContent = "Commitment complete";
      pill.className = "calc-pill none";
    }

    $("#calc-formula").textContent = c.formula;
    $("#slider-val").textContent = month === 0 ? "Month 0 · today (day " + c.elapsed_days + ")" : "Month " + month;
    $$(".chart-col").forEach((col) => col.classList.toggle("active", Number(col.dataset.month) === month));
  }

  /* ---------------- notice actions ---------------- */

  function bindNoticeActions() {
    $("#copy-notice").addEventListener("click", async () => {
      const text = $("#notice-body").value;
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(text);
        } else {
          const ta = $("#notice-body");
          ta.focus();
          ta.select();
          document.execCommand("copy");
        }
        toast("Notice copied to clipboard");
      } catch (err) {
        const ta = $("#notice-body");
        ta.focus();
        ta.select();
        toast("Selected the draft — press Ctrl/Cmd+C to copy");
      }
    });

    $("#download-notice").addEventListener("click", () => {
      const text = $("#notice-body").value;
      const report = state.report;
      const name = "clause-gap-notice-" + ((report && (report.demo_id || report.scan_id)) || "draft") + ".txt";
      const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast("Downloaded " + name);
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
