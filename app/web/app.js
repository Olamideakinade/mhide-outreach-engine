/* Mhide Client Acquisition Engine — Upgraded SPA with Live % Loader, Global Search & Autopilot */

const RING_CIRCUMFERENCE = 2 * Math.PI * 65; // ~408.4

const state = {
  view: "overview",
  presets: { cities: [], niches: [] },
  campaigns: [],
  selectedCampaignIds: new Set(),
  visibleLeads: [],
  selectedLeadIds: new Set(),
  drafts: [],
  draftActiveStep: {},
  selectedDraftIds: new Set(),
  hitListMap: {},
  selectedCityKeys: new Set(["us_austin"]),
  selectedNicheKeys: new Set(["dentist"]),
  activeCityRegion: "popular",
  leadWhatsappOnly: false,
  leadOpenedOnly: false,
  leadActivePreset: "priority",
  leadQueueLimit: 30,
  leadQueueOffset: 0,
  leadQueueTotal: 0,
  leadQueueHasMore: false,
  overview: null,
  activeJobId: null,
  jobPollTimer: null,
  loaderStartMs: Date.now(),
  loaderMinimized: false,
  elapsedTimer: null,
  searchTimer: null,
  leadFilterTimer: null,
};

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function toast(msg, kind = "info") {
  const box = document.getElementById("toasts");
  const el = document.createElement("div");
  el.className = `toast ${kind === "ok" ? "ok" : kind === "err" ? "err" : ""}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4800);
}

async function copyText(text, label = "Copied to clipboard!") {
  try {
    await navigator.clipboard.writeText(text);
    toast(label, "ok");
  } catch {
    toast("Copy failed — select text manually.", "err");
  }
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      detail = data.detail || JSON.stringify(data);
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

/* ---------- LIVE LOADING PERCENTAGE SCREEN ---------- */
function setRingPercent(pct) {
  const clamped = Math.max(0, Math.min(100, Math.round(pct)));
  const fg = document.getElementById("loader-ring-fg");
  const offset = RING_CIRCUMFERENCE * (1 - clamped / 100);
  fg.style.strokeDasharray = `${RING_CIRCUMFERENCE}`;
  fg.style.strokeDashoffset = `${offset}`;
  document.getElementById("loader-pct").textContent = `${clamped}%`;
  document.getElementById("job-pill-fill").style.width = `${clamped}%`;
  document.getElementById("job-pill-pct").textContent = `${clamped}%`;
}

function renderStagePills(stages = [], activeIdx = 0, isDone = false) {
  const box = document.getElementById("loader-stages");
  box.innerHTML = stages
    .map((label, i) => {
      let cls = "stage-pill";
      if (isDone || i < activeIdx) cls += " done";
      else if (i === activeIdx) cls += " active";
      return `<span class="${cls}">${isDone || i < activeIdx ? "✓ " : ""}${esc(label)}</span>`;
    })
    .join("");
}

function openLoader({ title, stage, detail, percent = 5, stages = [], minimizable = false }) {
  state.loaderStartMs = Date.now();
  state.loaderMinimized = false;
  document.getElementById("loader-title").textContent = title || "Working…";
  document.getElementById("loader-stage").textContent = stage || "Preparing…";
  document.getElementById("loader-detail").textContent = detail || "";
  document.getElementById("btn-loader-minimize").style.display = minimizable ? "inline-flex" : "none";
  document.getElementById("btn-loader-close").style.display = "none";
  document.getElementById("job-pill").classList.remove("open");
  document.getElementById("loader-overlay").classList.add("open");
  renderStagePills(stages, 0, false);
  setRingPercent(percent);

  if (state.elapsedTimer) clearInterval(state.elapsedTimer);
  document.getElementById("loader-elapsed").textContent = "0.0s";
  state.elapsedTimer = setInterval(() => {
    const secs = ((Date.now() - state.loaderStartMs) / 1000).toFixed(1);
    document.getElementById("loader-elapsed").textContent = `${secs}s`;
  }, 100);
}

function updateLoader({ percent, stage, detail, stages, stageIndex = 0, isDone = false, minimizable }) {
  if (percent !== undefined) setRingPercent(percent);
  if (stage !== undefined) {
    document.getElementById("loader-stage").textContent = stage;
    document.getElementById("job-pill-label").textContent = stage;
  }
  if (detail !== undefined) document.getElementById("loader-detail").textContent = detail;
  if (stages) renderStagePills(stages, stageIndex, isDone);
  if (minimizable !== undefined) {
    document.getElementById("btn-loader-minimize").style.display = minimizable ? "inline-flex" : "none";
  }
}

function closeLoader() {
  if (state.elapsedTimer) {
    clearInterval(state.elapsedTimer);
    state.elapsedTimer = null;
  }
  state.loaderMinimized = false;
  document.getElementById("loader-overlay").classList.remove("open");
  document.getElementById("job-pill").classList.remove("open");
}

function minimizeLoader() {
  state.loaderMinimized = true;
  document.getElementById("loader-overlay").classList.remove("open");
  document.getElementById("job-pill").classList.add("open");
}

function restoreLoader() {
  state.loaderMinimized = false;
  document.getElementById("job-pill").classList.remove("open");
  document.getElementById("loader-overlay").classList.add("open");
}

async function trackBackgroundJob(jobId, fallbackTitle, onDone) {
  if (state.jobPollTimer) clearInterval(state.jobPollTimer);
  state.activeJobId = jobId;
  openLoader({
    title: fallbackTitle,
    stage: "Starting job…",
    detail: "Contacting background worker",
    percent: 4,
    minimizable: true,
  });

  const poll = async () => {
    try {
      const job = await api(`/jobs/${jobId}`);
      const isDone = job.status === "done";
      const isFailed = job.status === "failed";
      updateLoader({
        percent: job.percent,
        stage: job.stage_label,
        detail: isFailed ? job.error : job.detail || `${job.elapsed_seconds}s elapsed`,
        stages: job.stages || [],
        stageIndex: job.stage_index || 0,
        isDone,
      });

      if (isDone || isFailed) {
        clearInterval(state.jobPollTimer);
        state.jobPollTimer = null;
        if (state.elapsedTimer) {
          clearInterval(state.elapsedTimer);
          state.elapsedTimer = null;
        }
        document.getElementById("loader-elapsed").textContent = `${job.elapsed_seconds}s`;
        document.getElementById("btn-loader-minimize").style.display = "none";
        document.getElementById("btn-loader-close").style.display = "inline-flex";
        document.getElementById("job-pill-dot").className = `pulse-dot ${isFailed ? "danger" : ""}`;

        if (isFailed) {
          toast(`Job failed: ${job.error}`, "err");
          restoreLoader();
        } else {
          const summaryMsg = formatJobSummary(job);
          updateLoader({ detail: summaryMsg });
          toast(summaryMsg, "ok");
          if (onDone) await onDone(job);
          // Auto-close gently after 1.1s if still visible
          if (!state.loaderMinimized) {
            setTimeout(() => {
              if (state.activeJobId === jobId) closeLoader();
            }, 1100);
          } else {
            document.getElementById("job-pill").classList.remove("open");
          }
        }
      }
    } catch (e) {
      clearInterval(state.jobPollTimer);
      state.jobPollTimer = null;
      closeLoader();
      toast(`Lost job tracking: ${e.message}`, "err");
    }
  };

  await poll();
  if (state.activeJobId === jobId) {
    state.jobPollTimer = setInterval(poll, 450);
  }
}

function formatJobSummary(job) {
  const r = job.result || {};
  if (job.kind === "pipeline" && r.discovery && r.scan && r.emails && r.drafts) {
    return (
      `Done! Found ${r.discovery.inserted} new · ${r.scan.hot} hot · ` +
      `${r.emails.leads_with_valid_email} valid emails · ${r.drafts.sequences_created} drafts.`
    );
  }
  if (job.kind === "discover") return `Discovery done: ${r.inserted ?? 0} new leads (${r.duplicates_skipped ?? 0} dupes skipped).`;
  if (job.kind === "scan") return `Audit done: ${r.scanned ?? 0} scanned (${r.hot ?? 0} hot, ${r.chains_skipped ?? 0} chains skipped).`;
  if (job.kind === "find_emails") return `Emails done: ${r.leads_with_valid_email ?? 0} valid, ${r.leads_routed_to_call_dm ?? 0} Call/DM.`;
  if (job.kind === "enrich_reviews") return `Reviews done: ${r.enriched ?? 0} rated, ${r.boosted ?? 0} boosted (${r.source_used ?? "none"}).`;
  if (job.kind === "generate_drafts") return `Drafts done: ${r.sequences_created ?? 0} created.`;
  return "Completed!";
}

/* ---------- NAVIGATION ---------- */
function switchView(viewName) {
  state.view = viewName;
  document.querySelectorAll("#sidebar-nav button").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });
  document.querySelectorAll(".view").forEach((sec) => {
    sec.classList.toggle("active", sec.id === `view-${viewName}`);
  });
  if (viewName === "overview") loadOverview();
  if (viewName === "campaigns") loadCampaigns();
  if (viewName === "leads") loadLeads();
  if (viewName === "drafts") loadDrafts();
  if (viewName === "inbox") loadInbox();
  if (viewName === "settings") loadSettings();
}

function openLeadsPreset(preset) {
  switchView("leads");
  document.querySelectorAll("#lead-quick-pills button").forEach((b) => {
    b.classList.toggle("active", b.dataset.preset === preset);
  });
  document.getElementById("filter-lead-bucket").value = "";
  document.getElementById("filter-lead-status").value = "";
  document.getElementById("filter-lead-email").value = "";
  state.leadTelemetryFilter = "";
  state.leadTelemetryLabel = "";
  state.leadWhatsappOnly = preset === "whatsapp";
  state.leadOpenedOnly = preset === "opened";
  if (preset === "hot") document.getElementById("filter-lead-bucket").value = "hot";
  if (preset === "warm") document.getElementById("filter-lead-bucket").value = "warm";
  if (preset === "skipped") document.getElementById("filter-lead-bucket").value = "skip";
  if (preset === "has_email") document.getElementById("filter-lead-email").value = "true";
  if (preset === "call_dm") document.getElementById("filter-lead-email").value = "false";
  if (preset === "sent") document.getElementById("filter-lead-status").value = "sent";
  if (preset === "replied") document.getElementById("filter-lead-status").value = "replied";
  if (preset === "won") document.getElementById("filter-lead-status").value = "won";
  loadLeads();
}

function openTelemetryFilter(filterKey, label) {
  state.leadTelemetryFilter = filterKey;
  state.leadTelemetryLabel = label || filterKey;
  state.leadWhatsappOnly = false;
  state.leadOpenedOnly = false;
  switchView("leads");
  document.querySelectorAll("#lead-quick-pills button").forEach((b) => b.classList.remove("active"));
  document.getElementById("filter-lead-bucket").value = "";
  document.getElementById("filter-lead-status").value = "";
  document.getElementById("filter-lead-email").value = "";
  document.getElementById("filter-lead-campaign").value = "";
  document.getElementById("filter-lead-q").value = "";
  loadLeads();
}

function clearTelemetryFilter() {
  state.leadTelemetryFilter = "";
  state.leadTelemetryLabel = "";
  loadLeads();
}

function openDraftsState(draftState) {
  document.getElementById("filter-draft-state").value = draftState;
  document.querySelectorAll("#draft-state-pills button").forEach((b) => {
    b.classList.toggle("active", b.dataset.state === draftState);
  });
  switchView("drafts");
}

/* ---------- GLOBAL INSTANT SEARCH (⌘K) ---------- */
function closeGlobalSearch() {
  document.getElementById("global-search-results").classList.remove("open");
}

async function runGlobalSearch(query) {
  const box = document.getElementById("global-search-results");
  if (!query || !query.trim()) {
    box.classList.remove("open");
    return;
  }
  try {
    const res = await api(`/search?q=${encodeURIComponent(query.trim())}&limit=8`);
    const parts = [];
    if (res.leads.length) {
      parts.push(`<div class="sr-group">Leads (${res.leads.length})</div>`);
      res.leads.forEach((l) => {
        parts.push(
          `<button class="sr-item" onclick="closeGlobalSearch();openLeadDrawer(${l.id})">
            <div><strong>${esc(l.business_name)}</strong> <span class="muted">· ${esc(l.city)}</span>
            ${l.primary_email ? `<div class="mono muted" style="font-size:11px;">${esc(l.primary_email)}</div>` : ""}</div>
            <span class="badge ${esc(l.need_bucket)}">${esc(l.need_bucket.toUpperCase())} ${l.need_score ?? ""}</span>
          </button>`
        );
      });
    }
    if (res.campaigns.length) {
      parts.push(`<div class="sr-group">Campaigns (${res.campaigns.length})</div>`);
      res.campaigns.forEach((c) => {
        parts.push(
          `<button class="sr-item" onclick="closeGlobalSearch();switchView('campaigns')">
            <span><strong>${esc(c.name)}</strong></span>
            <span class="muted">${esc(c.city)}, ${esc(c.country_code)}</span>
          </button>`
        );
      });
    }
    if (res.replies.length) {
      parts.push(`<div class="sr-group">Replies (${res.replies.length})</div>`);
      res.replies.forEach((m) => {
        parts.push(
          `<button class="sr-item" onclick="closeGlobalSearch();switchView('inbox')">
            <span>${esc(m.subject)}</span>
            <span class="badge ${esc(m.sentiment || "info")}">${esc(m.sentiment || "reply")}</span>
          </button>`
        );
      });
    }
    box.innerHTML = parts.length
      ? parts.join("")
      : `<div class="empty" style="padding:18px;">No results for “${esc(query)}”.</div>`;
    box.classList.add("open");
  } catch (e) {
    toast(`Search failed: ${e.message}`, "err");
  }
}

/* ---------- DATA LOADERS ---------- */
const POPULAR_CITY_KEYS = new Set([
  "us_austin", "us_new_york", "us_miami", "us_los_angeles", "us_chicago", "us_dallas",
  "gb_london", "gb_manchester", "gb_edinburgh",
  "ae_dubai", "ae_abudhabi",
  "ca_toronto", "ca_vancouver",
  "au_sydney", "au_melbourne", "au_brisbane",
  "nl_amsterdam", "de_berlin", "de_munich", "ch_zurich", "ie_dublin", "fr_paris", "sg_singapore", "za_cape_town",
]);

const EU_CODES = new Set([
  "NL", "IE", "CH", "DE", "FR", "ES", "IT", "PT", "BE", "AT", "SE", "DK", "NO", "LU",
  "PL", "CZ", "FI", "GR", "HU", "RO", "TR",
]);
const ME_CODES = new Set(["AE", "SA", "QA", "IL"]);
const CAAU_CODES = new Set(["CA", "AU", "NZ"]);

const NICHE_ICONS = {
  dentist: "🦷",
  med_spa: "✨",
  law_firm: "⚖️",
  accountant: "📊",
  roofer_contractor: "🏠",
  plumber: "🔧",
  hvac: "❄️",
  real_estate: "🏢",
  boutique_hotel: "🏨",
  salon_spa: "💇",
  interior_design: "🎨",
  clinic: "🩺",
  restaurant: "🍽️",
  gym_fitness: "💪",
};

function updateCampaignPickerSummary() {
  const cCount = state.selectedCityKeys.size;
  const nCount = state.selectedNicheKeys.size;
  const total = cCount * nCount;
  const sumEl = document.getElementById("camp-selection-summary");
  if (sumEl) sumEl.textContent = `${cCount} cit${cCount === 1 ? "y" : "ies"} · ${nCount} niche${nCount === 1 ? "" : "s"}`;
  const btn = document.getElementById("btn-create-campaigns");
  if (btn) btn.textContent = total > 0 ? `+ Create ${total} Campaign${total === 1 ? "" : "s"}` : "+ Create Campaign(s)";

  const selBox = document.getElementById("camp-selected-cities");
  if (selBox) {
    if (!cCount) {
      selBox.style.display = "none";
      selBox.innerHTML = "";
    } else {
      const byKey = new Map(state.presets.cities.map((c) => [c.key, c]));
      selBox.style.display = "flex";
      selBox.innerHTML = Array.from(state.selectedCityKeys)
        .map((k) => {
          const c = byKey.get(k);
          if (!c) return "";
          return `<button type="button" class="sel-chip" onclick="toggleCityKey('${esc(k)}')" title="Click to remove">${esc(c.city)}, ${esc(c.country_code)} <span>×</span></button>`;
        })
        .join("");
    }
  }
}

function toggleCityKey(key) {
  if (state.selectedCityKeys.has(key)) state.selectedCityKeys.delete(key);
  else state.selectedCityKeys.add(key);
  renderCityOptions(document.getElementById("camp-city-filter")?.value || "");
  updateCampaignPickerSummary();
}

function toggleNicheKey(key) {
  if (state.selectedNicheKeys.has(key)) state.selectedNicheKeys.delete(key);
  else state.selectedNicheKeys.add(key);
  renderNichePicker();
  updateCampaignPickerSummary();
}

function renderCityOptions(filterText = "") {
  const grid = document.getElementById("camp-city-grid");
  if (!grid) return;
  const needle = (filterText || "").trim().toLowerCase();
  const region = state.activeCityRegion || "popular";

  const filtered = state.presets.cities
    .filter((c) => {
      if (needle) {
        const hay = `${c.city} ${c.country_name} ${c.country_code} ${c.region} ${c.timezone}`.toLowerCase();
        return hay.includes(needle);
      }
      if (region === "popular") return POPULAR_CITY_KEYS.has(c.key);
      if (region === "US") return c.country_code === "US";
      if (region === "GB") return c.country_code === "GB";
      if (region === "EU") return EU_CODES.has(c.country_code);
      if (region === "ME") return ME_CODES.has(c.country_code);
      if (region === "CAAU") return CAAU_CODES.has(c.country_code);
      if (region === "GLOBAL") {
        return !["US", "GB"].includes(c.country_code) && !EU_CODES.has(c.country_code) && !ME_CODES.has(c.country_code) && !CAAU_CODES.has(c.country_code);
      }
      return true;
    })
    .sort((a, b) => a.city.localeCompare(b.city));

  if (!filtered.length) {
    grid.innerHTML = `<div class="empty" style="grid-column:1/-1;padding:16px;">No matching cities found.</div>`;
    return;
  }

  grid.innerHTML = filtered
    .map((c) => {
      const active = state.selectedCityKeys.has(c.key);
      return `<button type="button" class="pick-chip ${active ? "active" : ""}" onclick="toggleCityKey('${esc(c.key)}')">
        <span><strong>${esc(c.city)}</strong><div class="chip-sub">${esc(c.country_name)}</div></span>
        <span class="chip-sub">${active ? "✓" : esc(c.country_code)}</span>
      </button>`;
    })
    .join("");
}

function renderNichePicker() {
  const grid = document.getElementById("camp-niche-grid");
  if (!grid) return;
  grid.innerHTML = state.presets.niches
    .map((n) => {
      const active = state.selectedNicheKeys.has(n.key);
      const ico = NICHE_ICONS[n.key] || "◎";
      return `<button type="button" class="pick-chip ${active ? "active" : ""}" onclick="toggleNicheKey('${esc(n.key)}')">
        <span>${ico} ${esc(n.label)}</span>
        <span class="chip-sub">${active ? "✓" : "+"}</span>
      </button>`;
    })
    .join("");
}

async function loadPresets() {
  try {
    state.presets = await api("/presets");
    renderCityOptions("");
    renderNichePicker();
    updateCampaignPickerSummary();
  } catch (e) {
    toast(`Failed loading presets: ${e.message}`, "err");
  }
}

function renderSidebarStatus(st) {
  document.getElementById("sidebar-sender").textContent = st.sender_email || "—";
  document.getElementById("settings-sender-head").textContent = st.sender_email || "—";
  const pulse = document.getElementById("sidebar-pulse");
  pulse.className = `pulse-dot ${st.global_pause || st.circuit_breaker_tripped ? "danger" : ""}`;

  const badges = [];
  badges.push(st.dry_run ? `<span class="badge warn">DRY RUN</span>` : `<span class="badge ok">LIVE</span>`);
  badges.push(st.review_mode ? `<span class="badge info">Review ON</span>` : `<span class="badge warn">Auto-Approve</span>`);
  if (st.global_pause || st.circuit_breaker_tripped) {
    badges.push(`<span class="badge danger">PAUSED</span>`);
  }
  document.getElementById("sidebar-badges").innerHTML = badges.join("");
  const dbBadge = document.getElementById("bar-db-badge");
  if (dbBadge) {
    dbBadge.style.display = st.shared_postgres_active ? "inline-flex" : "none";
  }
}

function formatActivityLog(log) {
  const type = String(log.event_type || "event").toLowerCase();
  const raw = String(log.detail || "");

  // Translate legacy raw scan strings into friendly plain English!
  const legacy = raw.match(/sources=\[([^\]]*)\]\s+fetched=(\d+)\s+inserted=(\d+)\s+dup=(\d+)(?:\s+suppressed=(\d+))?/);
  if (legacy) {
    const usedFallback = legacy[1].includes("nominatim");
    const srcLabel = usedFallback ? "Overpass + Nominatim backup" : "Overpass";
    const fetched = Number(legacy[2]);
    const inserted = Number(legacy[3]);
    const dup = Number(legacy[4]);
    if (inserted === 0 && fetched > 0) {
      return {
        label: "Already Up To Date",
        badge: "warn",
        text: `Checked ${fetched} businesses (${srcLabel}) — all ${dup} were already saved in your list. Click Run Full Pipeline again to dig deeper for fresh ones.`,
      };
    }
    return {
      label: "Leads Found",
      badge: "ok",
      text: `Added ${inserted} new businesses (${srcLabel})${dup > 0 ? ` · skipped ${dup} duplicates` : ""}.`,
    };
  }

  if (type === "scan") {
    const isZero = raw.includes("all ") && raw.includes("already in your database");
    return { label: isZero ? "Already Saved" : "Discovery", badge: isZero ? "warn" : "ok", text: raw };
  }
  if (type === "dry_run_sent") return { label: "Test Send", badge: "info", text: raw };
  if (type === "sent") return { label: "Email Sent", badge: "ok", text: raw };
  if (type === "reply") return { label: "Client Reply", badge: "ok", text: raw };
  if (type === "email_open") return { label: "📖 Email Opened!", badge: "ok", text: raw };
  if (type === "hard_bounce" || type === "circuit_breaker" || type === "send_failed") {
    return { label: type.replaceAll("_", " "), badge: "danger", text: raw };
  }
  if (type === "autopilot") return { label: "Autopilot", badge: "info", text: raw };
  return { label: type.replaceAll("_", " "), badge: "info", text: raw };
}

async function copyDmAndOpenSocial(leadId, socialUrl) {
  const item = state.hitListMap[leadId];
  if (item && item.dm_script) {
    try {
      await navigator.clipboard.writeText(item.dm_script);
      toast("Custom DM copied! Paste it into their DM.", "ok");
    } catch {}
  }
  if (socialUrl) window.open(socialUrl, "_blank", "noopener");
}

async function copyHitListDm(leadId) {
  const item = state.hitListMap[leadId];
  if (item && item.dm_script) {
    await copyText(item.dm_script, "Custom DM script copied!");
  }
}

function renderCampaignLearning(analytics) {
  const summaryEl = document.getElementById("campaign-learning-summary");
  const insightsEl = document.getElementById("campaign-learning-insights");
  if (!summaryEl || !insightsEl) return;

  const learning = analytics && analytics.campaign_learning;
  if (!learning) {
    summaryEl.textContent = "Campaign-learning insights are temporarily unavailable.";
    insightsEl.innerHTML = `<div class="muted">Refresh the dashboard to try again.</div>`;
    return;
  }

  const uniqueContacted = Number(learning.unique_contacted || 0);
  summaryEl.textContent = `${learning.summary || "Insights use recorded outreach outcomes only."} ${uniqueContacted} distinct businesses have confirmed live outreach.`;
  const leaders = Array.isArray(learning.leaders) ? learning.leaders : [];
  if (!leaders.length) {
    insightsEl.innerHTML = `<div class="muted">No segment has reached the minimum of ${esc(learning.minimum_sample_size || 10)} distinct contacted businesses yet. Small samples are not ranked.</div>`;
    return;
  }

  const labels = {
    niche: "Niche",
    country: "Country",
    website_condition: "Website condition",
    channel: "Channel",
  };
  insightsEl.innerHTML = leaders.map((item) => {
    const dimension = labels[item.dimension] || item.dimension;
    return `<div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding:9px 11px;border:1px solid var(--border);border-radius:10px;">
      <div>
        <strong>${esc(dimension)}: ${esc(item.segment)}</strong>
        <div class="muted" style="font-size:11px;">${esc(item.contacted)} distinct contacted · ${esc(item.replies)} replies (${esc(item.positive_replies)} positive) · ${esc(item.wins)} won</div>
      </div>
      <span class="badge ${item.reply_rate_pct > 0 ? "ok" : "info"}">${Number(item.reply_rate_pct).toFixed(1)}% reply rate</span>
    </div>`;
  }).join("");
}

async function loadOverview() {
  try {
    const [data, jobs, hitList, perf, conversion] = await Promise.all([
      api("/overview"),
      api("/jobs?limit=8"),
      api("/assistant/hit-list?limit=10").catch(() => []),
      api("/analytics/performance").catch(() => ({ campaigns: [], ab_tracking: {} })),
      api("/analytics/conversion").catch(() => null),
    ]);
    state.overview = data;
    const st = data.status;
    const ap = data.autopilot || {};
    const wu = data.warmup || {};
    const f = data.funnel;

    renderSidebarStatus(st);
    document.getElementById("nav-campaigns-count").textContent = f.campaigns;
    document.getElementById("nav-leads-count").textContent = f.found;
    document.getElementById("nav-drafts-count").textContent = f.drafts_waiting;
    document.getElementById("nav-inbox-count").textContent = f.replied;

    const banner = document.getElementById("overview-banner");
    if (st.circuit_breaker_tripped) {
      banner.style.display = "flex";
      banner.className = "banner danger";
      banner.innerHTML = `<span><strong>Circuit Breaker Tripped:</strong> ${esc(st.circuit_breaker_reason)}</span><button class="btn btn-sm" onclick="switchView('settings')">Review Safety</button>`;
    } else if (st.global_pause) {
      banner.style.display = "flex";
      banner.className = "banner warn";
      banner.innerHTML = `<span><strong>Global Pause is ON.</strong> No emails will be dispatched.</span>`;
    } else if (!st.smtp_configured) {
      banner.style.display = "flex";
      banner.className = "banner warn";
      banner.innerHTML = `<span><strong>Step 1: Connect ${esc(st.sender_email)}</strong> to send real emails and auto-watch client replies (takes ~2 minutes with a Google App Password).</span><button class="btn btn-primary btn-sm" onclick="switchView('settings')">Connect Gmail</button>`;
    } else if (st.dry_run) {
      banner.style.display = "flex";
      banner.className = "banner warn";
      banner.innerHTML = `<span><strong>Simulation Mode (DRY_RUN) is ON.</strong> Test &amp; campaign emails are simulated — nothing leaves Gmail yet.</span><div style="display:flex;gap:8px;flex-wrap:wrap;"><button class="btn btn-sm" onclick="switchView('drafts')">Review Drafts</button><button class="btn btn-primary btn-sm" onclick="goLiveNow()">Go Live (Stop Simulating)</button></div>`;
    } else {
      banner.style.display = "flex";
      banner.className = "banner ok";
      banner.innerHTML = `<span><strong>LIVE Mode Active.</strong> Approved emails send for real from <strong>${esc(st.sender_email)}</strong> (cap: ${st.daily_cap}/day, timezone-paced).</span><button class="btn btn-sm" onclick="setDryRun(true)">Pause to Simulation</button>`;
    }

    const pauseBtn = document.getElementById("btn-toggle-pause");
    pauseBtn.textContent = st.global_pause ? "Resume Sending" : "Pause All";
    pauseBtn.className = st.global_pause ? "btn btn-ok" : "btn btn-danger";

    const pct = st.daily_cap > 0 ? Math.min(100, Math.round((st.sent_today / st.daily_cap) * 100)) : 0;
    document.getElementById("meter-text").textContent = `${st.sent_today} / ${st.daily_cap} sent today`;
    document.getElementById("meter-sub").textContent =
      `Bounce rate: ${(st.bounce_rate * 100).toFixed(1)}% · Ceiling: ${st.hard_daily_ceiling}/day` +
      (st.is_gmail_address ? " (@gmail.com)" : " (custom domain)");
    document.getElementById("meter-bar").style.width = `${pct}%`;
    document.getElementById("warmup-stage-badge").textContent = wu.stage || "Warm-up";
    document.getElementById("warmup-tip").textContent = wu.tip || "";

    // Autopilot card
    document.getElementById("ap-toggle").checked = !!ap.enabled;
    const apAutoCreateEl = document.getElementById("ap-auto-create");
    if (apAutoCreateEl) apAutoCreateEl.checked = ap.auto_create_campaigns !== false;
    const apAutoEl = document.getElementById("ap-auto-approve");
    if (apAutoEl) apAutoEl.checked = !!ap.auto_approve_clean;
    document.getElementById("ap-interval").value = String(ap.interval_minutes || 10);
    document.getElementById("ap-pulse").className = `pulse-dot ${ap.enabled && !ap.global_pause && !ap.circuit_breaker_tripped ? "" : "off"}`;
    document.getElementById("ap-headline").textContent = ap.enabled
      ? `Active · Every ${ap.interval_minutes} min`
      : "Standby (Manual Mode)";
    document.getElementById("ap-sub").textContent = ap.last_run_at
      ? `Last cycle: ${ap.last_run_at.replace("T", " ").slice(0, 19)} UTC · ${(ap.last_summary && ap.last_summary.scheduler_note) || ""}`
      : "Polls replies, replenishes low campaigns & dispatches paced timezone emails automatically.";
    const barBadge = document.getElementById("bar-autopilot-badge");
    barBadge.textContent = ap.enabled ? `Autopilot ON (${ap.interval_minutes}m)` : "Autopilot OFF";
    barBadge.className = `badge ${ap.enabled ? "ok" : "info"}`;
    if (st.phone_url) {
      let phoneBtn = document.getElementById("bar-phone-btn");
      if (!phoneBtn) {
        phoneBtn = document.createElement("button");
        phoneBtn.id = "bar-phone-btn";
        phoneBtn.className = "btn btn-sm";
        phoneBtn.title = "Open on your phone (same Wi-Fi)";
        barBadge.insertAdjacentElement("afterend", phoneBtn);
      }
      phoneBtn.textContent = `📱 ${st.phone_url.replace("http://", "")}`;
      phoneBtn.onclick = () => copyText(st.phone_url, `Phone URL copied: ${st.phone_url}`);
    }

    const cards = [
      ["Leads Found", f.found, `${f.campaigns} campaign(s)${f.skipped ? ` · ${f.skipped} skipped` : ""}`, "openLeadsPreset('all')"],
      ["Hot Opportunities", f.hot, `${f.warm} warm leads`, "openLeadsPreset('hot')"],
      ["Verified Emails", f.verified_emails, `${f.call_dm_only} WhatsApp/IG DM`, "openLeadsPreset('has_email')"],
      ["Drafts Waiting", f.drafts_waiting, `${f.approved_active} approved/active`, "openDraftsState('draft')"],
      ["Emails Sent", f.sent_total, `📖 ${f.opened_leads ?? 0} opened · ${f.bounced} bounced`, "openLeadsPreset('opened')"],
      ["Replies", f.replied, `${f.won} won deal(s)`, "switchView('inbox')"],
      ["Suppressed", f.suppressed, "Protected forever", "switchView('settings')"],
      ["Enrichment", st.search_api_configured ? "SEARCH ON" : "OSM FREE", `${st.llm_provider.toUpperCase()} copy`, "switchView('settings')"],
    ];
    document.getElementById("funnel-cards").innerHTML = cards
      .map(
        ([label, val, sub, action]) =>
          `<div class="card stat-card clickable" onclick="${action}" title="Click to open">
            <div class="stat-label">${esc(label)}</div>
            <div class="stat-value">${esc(val)}</div>
            <div class="stat-sub">${esc(sub)}</div>
          </div>`
      )
      .join("");

    const acc = data.accuracy_metrics || {};
    const accGrid = document.getElementById("accuracy-telemetry-grid");
    if (accGrid) {
      const accItems = [
        ["Verified Businesses", acc.verified_businesses ?? 0, "ok", "verified_businesses"],
        ["Working Sites", acc.sites_working ?? 0, "ok", "sites_working"],
        ["Temp Unavailable / Timeout", acc.sites_temp_unavailable ?? 0, "warn", "sites_temp_unavailable"],
        ["Confirmed Offline", acc.sites_confirmed_offline ?? 0, "danger", "sites_confirmed_offline"],
        ["No Website Found", acc.sites_no_website ?? 0, "info", "sites_no_website"],
        ["Verified Public Emails", acc.verified_public_emails ?? 0, "ok", "verified_public_emails"],
        ["MX / Unverified Emails", acc.unverified_emails ?? 0, "warn", "unverified_emails"],
        ["HOT Leads", acc.qual_hot ?? 0, "hot", "qual_hot"],
        ["WARM Leads", acc.qual_warm ?? 0, "warm", "qual_warm"],
        ["COLD Leads", acc.qual_cold ?? 0, "info", "qual_cold"],
        ["REJECTED", acc.qual_rejected ?? 0, "danger", "qual_rejected"],
        ["NEEDS REVIEW", acc.qual_needs_review ?? 0, "warn", "qual_needs_review"],
      ];
      accGrid.innerHTML = accItems
        .map(
          ([lbl, val, tone, key]) =>
            `<div class="stat-card clickable" role="button" tabindex="0" onclick="openTelemetryFilter('${key}', '${lbl.replace(/'/g, "\\'")}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();openTelemetryFilter('${key}', '${lbl.replace(/'/g, "\\'")}');}" title="Click to view ${esc(lbl)} in Leads Explorer" style="padding:10px 12px;border-radius:10px;background:rgba(20,29,49,0.72);border:1px solid var(--border);cursor:pointer;">
              <div class="muted" style="font-size:11px;">${esc(lbl)}</div>
              <div style="margin-top:4px;font-size:20px;font-weight:750;"><span class="badge ${esc(tone)}" style="font-size:13px;">${esc(val)}</span></div>
            </div>`
        )
        .join("");
    }

    const hitBody = document.getElementById("hit-list-body");
    if (hitBody) {
      state.hitListMap = {};
      if (!hitList || !hitList.length) {
        hitBody.innerHTML = `<tr><td colspan="4" class="empty">Run a campaign pipeline to populate your multi-channel Fast-Close Hit List.</td></tr>`;
      } else {
        hitList.forEach((item) => {
          state.hitListMap[item.lead_id] = item;
        });
        hitBody.innerHTML = hitList
          .map((h) => {
            const canSendEmail =
              h.sequence_id && (h.sequence_state === "draft" || h.sequence_state === "approved");
            return `<tr>
              <td>
                <strong class="clickable" onclick="openLeadDrawer(${h.lead_id})">${esc(h.business_name)}</strong>
                ${h.decision_maker_name ? `<span class="badge info" style="margin-left:5px;">👤 ${esc(h.decision_maker_name)}</span>` : ""}
                <div class="muted" style="font-size:11.5px;">
                  ${h.primary_email ? `<span class="mono">${esc(h.primary_email)}</span>` : "DM / Social Channel"}
                </div>
              </td>
              <td>
                ${esc(h.city)}, ${esc(h.country_code)}
                <div style="margin-top:3px;">
                  <span class="badge ${esc(h.need_bucket)}">${esc(h.need_bucket.toUpperCase())} ${h.need_score ?? ""}</span>
                  ${h.google_rating ? `<span class="badge rating-gold">★ ${esc(h.google_rating)} (${esc(h.google_review_count ?? 0)})</span>` : ""}
                </div>
              </td>
              <td>
                ${h.hot_opener ? `<div style="margin-bottom:4px;"><span class="badge danger">🔥 Hot Opener (${h.email_opens}× · Follow-Up Escalated)</span></div>` : (h.email_opens > 0 ? `<div style="margin-bottom:4px;"><span class="badge ok">📖 Opened ${h.email_opens}×${h.last_open_client ? ` (${esc(h.last_open_client)})` : ""}</span></div>` : "")}
                <span class="badge sit-${esc(h.situation_code || "no_website")}">${esc(h.situation_label || "Opportunity")}</span>
              </td>
              <td>
                <div style="display:flex;gap:6px;flex-wrap:wrap;">
                  ${h.whatsapp_capable && h.whatsapp_send_url ? `<a class="btn btn-ok btn-sm" href="${esc(h.whatsapp_send_url)}" target="_blank" rel="noopener">💬 WhatsApp</a>` : ""}
                  ${h.social_url ? `<button class="btn btn-primary btn-sm" type="button" onclick="copyDmAndOpenSocial(${h.lead_id}, '${esc(h.social_url)}')">📸 Copy DM &amp; Open Social</button>` : `<button class="btn btn-sm" type="button" onclick="copyHitListDm(${h.lead_id})">📋 Copy DM</button>`}
                  ${canSendEmail ? `<button class="btn btn-primary btn-sm" type="button" onclick="sendSeqNow(${h.sequence_id}, '${esc(h.primary_email || "")}', ${h.sequence_state === "draft" ? "true" : "false"})">➤ Email Now</button>` : (h.lead_status === "sent" ? `<span class="badge ok">✉ Email Sent</span>` : "")}
                </div>
              </td>
            </tr>`;
          })
          .join("");
      }
    }

    const perfBody = document.getElementById("perf-leaderboard-body");
    const abBadge = document.getElementById("ab-tracking-summary");
    if (abBadge && perf && perf.ab_tracking) {
      const ab = perf.ab_tracking;
      abBadge.textContent =
        ab.mode === "ab_50"
          ? `A/B 50/50 · Pixel: ${ab.pixel_arm_replies}/${ab.pixel_arm_sent} replies · Plain: ${ab.plain_arm_replies}/${ab.plain_arm_sent} replies`
          : `Open Tracking: ${(ab.mode || "all").toUpperCase()}`;
    }
    if (perfBody) {
      const rows = (perf && perf.campaigns) || [];
      if (!rows.length) {
        perfBody.innerHTML = `<tr><td colspan="5" class="empty">No campaigns tracked yet.</td></tr>`;
      } else {
        perfBody.innerHTML = rows
          .map(
            (r) => `<tr>
              <td><strong>${esc(r.name)}</strong></td>
              <td>${esc(r.city)}, ${esc(r.country_code)}</td>
              <td class="mono">${r.leads_emailed}</td>
              <td><span class="badge ${r.leads_opened > 0 ? "ok" : "info"}">${r.leads_opened} (${(r.open_rate * 100).toFixed(0)}%)</span></td>
              <td><span class="badge ${r.replies > 0 ? "ok" : "info"}">${r.replies} (${(r.reply_rate * 100).toFixed(0)}%)</span></td>
            </tr>`
          )
          .join("");
      }
    }
    renderCampaignLearning(conversion);

    const logsBody = document.getElementById("recent-logs-body");
    if (!data.recent_logs.length) {
      logsBody.innerHTML = `<tr><td colspan="3" class="empty">No activity yet. Create a campaign to start discovering clients.</td></tr>`;
    } else {
      logsBody.innerHTML = data.recent_logs
        .map((l) => {
          const pretty = formatActivityLog(l);
          return `<tr>
            <td><span class="badge ${esc(pretty.badge)}">${esc(pretty.label)}</span></td>
            <td style="max-width:500px;line-height:1.45;">${esc(pretty.text)}</td>
            <td class="muted mono" style="white-space:nowrap;">${esc((l.created_at || "").replace("T", " ").slice(0, 16))}</td>
          </tr>`;
        })
        .join("");
    }

    const jobsBody = document.getElementById("recent-jobs-body");
    if (!jobs.length) {
      jobsBody.innerHTML = `<tr><td colspan="3" class="empty">No background jobs run yet.</td></tr>`;
    } else {
      jobsBody.innerHTML = jobs
        .map(
          (j) => `<tr>
            <td><strong>${esc(j.title)}</strong><div class="muted" style="font-size:11.5px;">${esc(j.stage_label)} · ${j.elapsed_seconds}s</div></td>
            <td class="mono">${j.percent}%</td>
            <td><span class="badge ${j.status === "done" ? "ok" : j.status === "failed" ? "danger" : "info"}">${esc(j.status)}</span></td>
          </tr>`
        )
        .join("");
    }
  } catch (e) {
    toast(`Overview failed: ${e.message}`, "err");
  }
}

function updateCampaignBulkUI() {
  const count = state.selectedCampaignIds.size;
  const cntEl = document.getElementById("camp-selected-count");
  const clearBtn = document.getElementById("btn-camp-clear-selected");
  const delBtn = document.getElementById("btn-camp-delete-selected");
  const selAll = document.getElementById("camp-select-all");
  if (cntEl) cntEl.textContent = `${count} selected`;
  if (clearBtn) clearBtn.disabled = count === 0;
  if (delBtn) delBtn.disabled = count === 0;
  if (selAll) {
    selAll.checked =
      state.campaigns.length > 0 &&
      state.campaigns.every((c) => state.selectedCampaignIds.has(c.id));
    selAll.indeterminate =
      count > 0 &&
      state.campaigns.some((c) => state.selectedCampaignIds.has(c.id)) &&
      !selAll.checked;
  }
}

function toggleCampaignSelect(campaignId, checked) {
  if (checked) state.selectedCampaignIds.add(campaignId);
  else state.selectedCampaignIds.delete(campaignId);
  const row = document.getElementById(`camp-row-${campaignId}`);
  if (row) row.classList.toggle("row-selected", checked);
  updateCampaignBulkUI();
}

async function loadCampaigns() {
  try {
    state.campaigns = await api("/campaigns");
    const validIds = new Set(state.campaigns.map((c) => c.id));
    for (const id of Array.from(state.selectedCampaignIds)) {
      if (!validIds.has(id)) state.selectedCampaignIds.delete(id);
    }
    document.getElementById("nav-campaigns-count").textContent = state.campaigns.length;
    const filterSel = document.getElementById("filter-lead-campaign");
    const prev = filterSel.value;
    filterSel.innerHTML =
      `<option value="">All Campaigns</option>` +
      state.campaigns.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
    filterSel.value = prev;

    const body = document.getElementById("campaigns-body");
    if (!state.campaigns.length) {
      body.innerHTML = `<tr><td colspan="6" class="empty">No campaigns yet. Use the form above to target your first international city &amp; niche.</td></tr>`;
      updateCampaignBulkUI();
      return;
    }
    body.innerHTML = state.campaigns
      .map((c) => {
        const isSel = state.selectedCampaignIds.has(c.id);
        const prot = Number(c.protected_count || 0);
        const unapp = Number(c.unapproved_count ?? Math.max(0, (c.lead_count || 0) - prot));
        return `<tr id="camp-row-${c.id}" class="${isSel ? "row-selected" : ""}">
          <td>
            <input type="checkbox" class="checkbox" ${isSel ? "checked" : ""} onchange="toggleCampaignSelect(${c.id}, this.checked)" />
          </td>
          <td>
            <strong>${esc(c.name)}</strong>
            <div class="muted" style="font-size:11.5px;">Last scan: ${c.last_scan_at ? esc(c.last_scan_at.replace("T", " ").slice(0, 16)) : "ready for fresh scan"}</div>
          </td>
          <td>${esc(c.city)}, ${esc(c.country_code)}<div class="muted mono">${esc(c.timezone)}</div></td>
          <td>
            <div><strong>${c.lead_count}</strong> total</div>
            <div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:4px;">
              ${prot > 0 ? `<span class="badge ok" title="Approved, active, replied or sent outreach — automatically protected">🔒 ${prot} protected</span>` : ""}
              ${unapp > 0 ? `<span class="badge warn">${unapp} unapproved</span>` : ""}
            </div>
          </td>
          <td>${c.daily_cap}/day · <span class="badge ${c.review_mode ? "info" : "warn"}">${c.review_mode ? "Review" : "Auto"}</span></td>
          <td>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
              <button class="btn btn-primary btn-sm" onclick="startPipelineJob(${c.id}, '${esc(c.name)}')">▶ Run Full Pipeline</button>
              <button class="btn btn-sm" onclick="startStepJob(${c.id}, 'discover', 'Discovering businesses')">Discover</button>
              <button class="btn btn-sm" onclick="startStepJob(${c.id}, 'scan', 'Auditing websites')">Scan</button>
              <button class="btn btn-sm" onclick="startStepJob(${c.id}, 'find-emails', 'Verifying emails')">Emails</button>
              <button class="btn btn-sm" onclick="startStepJob(${c.id}, 'enrich-reviews', 'Fetching Google reviews')">★ Reviews</button>
              <button class="btn btn-sm" onclick="startStepJob(${c.id}, 'generate-drafts', 'Generating drafts')">Drafts</button>
              ${unapp > 0 ? `<button class="btn btn-sm" onclick="clearSingleCampaignUnapproved(${c.id}, '${esc(c.name)}', ${unapp})" title="Clear unapproved leads/drafts while keeping approved &amp; sent outreach">🧹 Clear (${unapp})</button>` : ""}
              <button class="btn btn-danger btn-sm" onclick="deleteCampaign(${c.id}, '${esc(c.name)}', ${prot})">Delete</button>
            </div>
          </td>
        </tr>`;
      })
      .join("");
    updateCampaignBulkUI();
  } catch (e) {
    toast(`Campaigns failed: ${e.message}`, "err");
  }
}

async function startPipelineJob(campaignId, name) {
  try {
    const res = await api(`/campaigns/${campaignId}/pipeline-jobs`, {
      method: "POST",
      body: JSON.stringify({ discover_limit: 20, use_pagespeed: false, use_cache: true }),
    });
    await trackBackgroundJob(res.job_id, `Pipeline · ${name}`, async () => {
      await loadCampaigns();
      await loadOverview();
    });
  } catch (e) {
    toast(`Could not start pipeline: ${e.message}`, "err");
  }
}

async function startStepJob(campaignId, step, label) {
  try {
    const res = await api(`/campaigns/${campaignId}/jobs/${step}`, { method: "POST" });
    await trackBackgroundJob(res.job_id, label, async () => {
      await loadCampaigns();
      await loadOverview();
    });
  } catch (e) {
    toast(`${step} failed: ${e.message}`, "err");
  }
}

async function clearSingleCampaignUnapproved(campaignId, name, unapprovedCount) {
  if (!confirm(`Clear ${unapprovedCount} unapproved lead(s)/draft(s) from "${name}" so you can search fresh?\n\nAll approved, active, replied, and sent outreach sequences will stay 100% untouched.`)) return;
  try {
    const res = await api("/campaigns/bulk-action", {
      method: "POST",
      body: JSON.stringify({ action: "clear_unapproved", campaign_ids: [campaignId] }),
    });
    toast(
      `Cleared ${res.unapproved_leads_cleared} unapproved lead(s) from "${name}" (${res.protected_leads_kept} approved/sent kept safe).`,
      "ok"
    );
    loadCampaigns();
    loadOverview();
  } catch (e) {
    toast(`Clear failed: ${e.message}`, "err");
  }
}

async function deleteCampaign(campaignId, name, protectedCount = 0) {
  if (protectedCount > 0) {
    if (
      !confirm(
        `"${name}" has ${protectedCount} approved/sent outreach sequence(s).\n\nClick OK to safely clear ONLY its unapproved leads while keeping "${name}" and its ${protectedCount} approved/sent sequence(s) running!`
      )
    ) {
      return;
    }
    try {
      const res = await api(`/campaigns/${campaignId}?protect_approved=true`, { method: "DELETE" });
      toast(
        `Cleared ${res.unapproved_leads_cleared} unapproved lead(s) — kept ${res.protected_leads_kept} approved/sent sequence(s) safe!`,
        "ok"
      );
      loadCampaigns();
      loadOverview();
    } catch (e) {
      toast(`Safe delete failed: ${e.message}`, "err");
    }
    return;
  }
  if (!confirm(`Delete campaign "${name}" and its unapproved leads?`)) return;
  try {
    await api(`/campaigns/${campaignId}?protect_approved=true`, { method: "DELETE" });
    state.selectedCampaignIds.delete(campaignId);
    toast(`Deleted ${name}.`, "info");
    loadCampaigns();
    loadOverview();
  } catch (e) {
    toast(`Delete failed: ${e.message}`, "err");
  }
}

function updateLeadBulkUI() {
  const count = state.selectedLeadIds.size;
  const cntEl = document.getElementById("lead-selected-count");
  const clearBtn = document.getElementById("btn-lead-clear-selected");
  const delBtn = document.getElementById("btn-lead-delete-selected");
  const selAll = document.getElementById("lead-select-all");
  if (cntEl) cntEl.textContent = `${count} selected`;
  if (clearBtn) clearBtn.disabled = count === 0;
  if (delBtn) delBtn.disabled = count === 0;
  if (selAll) {
    const selectable = (state.visibleLeads || []).filter((l) => !l.is_protected);
    selAll.checked =
      selectable.length > 0 && selectable.every((l) => state.selectedLeadIds.has(l.id));
    selAll.indeterminate =
      count > 0 &&
      selectable.some((l) => state.selectedLeadIds.has(l.id)) &&
      !selAll.checked;
  }
}

function toggleLeadSelect(leadId, checked) {
  if (checked) state.selectedLeadIds.add(leadId);
  else state.selectedLeadIds.delete(leadId);
  const row = document.getElementById(`lead-row-${leadId}`);
  if (row) row.classList.toggle("row-selected", checked);
  updateLeadBulkUI();
}

function updateOpportunityPillCounts(counts) {
  if (!counts) return;
  const map = {
    "opp-cnt-priority": counts.PRIORITY,
    "opp-cnt-hot": counts.HOT,
    "opp-cnt-warm": counts.WARM,
    "opp-cnt-needs_review": counts.NEEDS_REVIEW,
    "opp-cnt-unreachable": counts.UNREACHABLE,
    "opp-cnt-whatsapp": counts.WHATSAPP_VERIFIED,
    "opp-cnt-sent": counts.SENT,
  };
  for (const [id, val] of Object.entries(map)) {
    const el = document.getElementById(id);
    if (el && val != null) el.textContent = String(val);
  }
}

function updateLeadsPaginationBar(visibleCount, total, hasMore, showBar) {
  const bar = document.getElementById("leads-pagination-bar");
  const info = document.getElementById("leads-pagination-info");
  const btn = document.getElementById("btn-leads-load-more");
  if (!bar || !info || !btn) return;
  if (!showBar) {
    bar.style.display = "none";
    return;
  }
  bar.style.display = "flex";
  info.textContent = `Showing ${visibleCount} of ${total} ranked opportunities (SKIP excluded)`;
  btn.style.display = hasMore ? "" : "none";
  btn.disabled = false;
  btn.textContent = hasMore ? `Load More (${visibleCount} of ${total})` : "All loaded";
}

function renderOpportunityRowHtml(l) {
  const isSel = state.selectedLeadIds.has(l.id);
  const label = String(l.qualification_label || l.need_bucket || "NEEDS_REVIEW").toUpperCase();
  const badgeClass = label === "HOT" ? "hot" : (label === "WARM" ? "warm" : (label === "SKIP" ? "skip" : "warn"));
  const isClientFit = state.leadActivePreset === "client_fit";
  const displayedScore = isClientFit ? l.client_fit_score : l.overall_score;
  const emailVerified = Boolean(l.primary_email_verified);
  const waVerified = Boolean(l.whatsapp_verified);
  let contactHtml = `<span class="badge warn">⌕ No verified contact</span>`;
  if (l.primary_email) {
    const emailLabel = l.primary_email_label || (emailVerified ? "Verified Public" : "Unverified");
    contactHtml = `<div>${esc(l.primary_email)} <span class="badge ${emailVerified ? "ok" : "warn"}">${esc(emailLabel)}</span></div>`;
    if (waVerified) {
      contactHtml += `<div style="margin-top:3px;"><span class="badge ok">💬 WA Verified</span></div>`;
    } else if (l.whatsapp_capable) {
      contactHtml += `<div style="margin-top:3px;"><span class="badge warn">💬 WA Unverified</span></div>`;
    }
  } else if (waVerified) {
    contactHtml = `<span class="badge ok">💬 WA Verified</span>`;
  } else if (l.whatsapp_capable) {
    contactHtml = `<span class="badge warn">💬 WA Unverified</span>`;
  } else if (l.phone) {
    contactHtml = `<span class="badge info">☎ ${esc(l.phone)}</span>`;
  } else if (l.social_url) {
    contactHtml = `<span class="badge info">📸 IG / Social</span>`;
  }
  const clientFitDetails = isClientFit
    ? `<div class="muted" style="font-size:10.5px;margin-top:4px;">
        <div><strong>Source:</strong> ${esc(l.source_label || l.source || "Unknown")}${l.source_reference ? ` · ${esc(l.source_reference)}` : ""}</div>
        <div><strong>Why fit:</strong> ${esc((l.client_fit_reasons || []).join(" · "))}</div>
        <div><strong>Factor scores:</strong> ${Object.entries(l.client_fit_score_factors || {}).map(([key, value]) => `${esc(key.replaceAll("_", " "))} ${esc(value)}`).join(" · ")}</div>
      </div>`
    : "";
  return `<tr id="lead-row-${l.id}" class="clickable ${isSel ? "row-selected" : ""}" onclick="openLeadDrawer(${l.id})">
    <td onclick="event.stopPropagation()">
      <input type="checkbox" class="checkbox" ${isSel ? "checked" : ""} onchange="toggleLeadSelect(${l.id}, this.checked)" />
    </td>
    <td>
      <strong>${esc(l.business_name)}</strong>${l.has_cached_dossier ? ' <span title="Cached AI Intelligence Card">✦</span>' : ""}
      <div class="muted" style="font-size:11.5px;">${esc((l.niche_key || "").replaceAll("_", " "))}</div>
    </td>
    <td>${esc(l.city)}, ${esc(l.country_code)}</td>
    <td>
      <span class="badge ${esc(badgeClass)}">${isClientFit ? "FIT" : esc(label)} ${displayedScore ?? "—"}</span>
      ${l.google_rating ? `<span class="badge rating-gold">★ ${esc(l.google_rating)} (${esc(l.google_review_count ?? 0)})</span>` : ""}
      ${l.recommended_service ? `<div style="font-size:11.5px;font-weight:600;margin-top:4px;">${esc(l.recommended_service)}</div>` : ""}
      ${l.evidence_summary ? `<div class="muted" style="font-size:11px;margin-top:2px;max-width:300px;">${esc(l.evidence_summary)}</div>` : ""}
      ${clientFitDetails}
    </td>
    <td class="mono">${l.website_url ? esc(l.root_domain || l.website_url) : (l.social_url ? "Social only" : "None")}</td>
    <td class="mono">${contactHtml}</td>
    <td>
      <span class="badge ${esc(l.status)}">${esc(l.status)}</span>
      ${l.identity_status === "VERIFIED" ? `<div style="margin-top:4px;"><span class="badge ok">ID Verified</span></div>` : ""}
    </td>
  </tr>`;
}

async function loadLeads(opts = {}) {
  const append = Boolean(opts && opts.append);
  if (!state.campaigns.length) await loadCampaigns();
  const q = document.getElementById("filter-lead-q").value.trim();
  const cid = document.getElementById("filter-lead-campaign").value;
  const bucket = document.getElementById("filter-lead-bucket").value;
  const status = document.getElementById("filter-lead-status").value;
  const hasEmail = document.getElementById("filter-lead-email").value;

  const pillsBar = document.getElementById("lead-quick-pills");
  if (pillsBar) {
    const oldChip = document.getElementById("active-telemetry-chip");
    if (oldChip) oldChip.remove();
    if (state.leadTelemetryFilter) {
      const chip = document.createElement("button");
      chip.id = "active-telemetry-chip";
      chip.type = "button";
      chip.className = "btn btn-sm btn-primary";
      chip.textContent = `Filter: ${state.leadTelemetryLabel || state.leadTelemetryFilter} ✕`;
      chip.onclick = clearTelemetryFilter;
      pillsBar.appendChild(chip);
    }
  }

  const queuePresets = new Set(["client_fit", "priority", "hot", "warm", "needs_review", "unreachable", "whatsapp"]);
  const useOpportunityQueue =
    !status &&
    !hasEmail &&
    !state.leadOpenedOnly &&
    !state.leadTelemetryFilter &&
    bucket !== "skip" &&
    bucket !== "unscored" &&
    (queuePresets.has(state.leadActivePreset) || ["hot", "warm", "needs_review", "unreachable"].includes(bucket));

  const body = document.getElementById("leads-body");
  if (useOpportunityQueue) {
    const targetBucket =
      bucket === "hot" ? "HOT" :
      bucket === "warm" ? "WARM" :
      bucket === "needs_review" ? "NEEDS_REVIEW" :
      bucket === "unreachable" ? "UNREACHABLE" :
      state.leadActivePreset === "client_fit" ? "CLIENT_FIT" :
      state.leadActivePreset === "hot" ? "HOT" :
      state.leadActivePreset === "warm" ? "WARM" :
      state.leadActivePreset === "needs_review" ? "NEEDS_REVIEW" :
      state.leadActivePreset === "unreachable" ? "UNREACHABLE" :
      state.leadActivePreset === "whatsapp" ? "ALL" :
      "priority";
    const offset = append ? state.visibleLeads.length : 0;
    const qp = new URLSearchParams({
      bucket: targetBucket,
      limit: String(state.leadQueueLimit),
      offset: String(offset),
    });
    if (q) qp.set("q", q);
    if (cid) qp.set("campaign_id", cid);
    if (state.leadWhatsappOnly || state.leadActivePreset === "whatsapp") {
      qp.set("whatsapp_only", "true");
    }
    if (!append && body && !state.visibleLeads.length) {
      body.innerHTML = `<tr><td colspan="7" class="empty">Loading ranked opportunities…</td></tr>`;
    }
    try {
      const page = await api(`/opportunities/queue?${qp.toString()}`);
      updateOpportunityPillCounts(page.bucket_counts);
      const incoming = Array.isArray(page.items) ? page.items : [];
      if (append) {
        const seen = new Set(state.visibleLeads.map((x) => x.id));
        state.visibleLeads = state.visibleLeads.concat(incoming.filter((x) => !seen.has(x.id)));
      } else {
        state.visibleLeads = incoming;
      }
      state.leadQueueOffset = offset + incoming.length;
      state.leadQueueTotal = Number(page.total || 0);
      state.leadQueueHasMore = Boolean(page.has_more);
      const validIds = new Set(state.visibleLeads.map((l) => l.id));
      for (const id of Array.from(state.selectedLeadIds)) {
        if (!validIds.has(id)) state.selectedLeadIds.delete(id);
      }
      if (!state.visibleLeads.length) {
        body.innerHTML = `<tr><td colspan="7" class="empty">No matching opportunities in this bucket.</td></tr>`;
        updateLeadsPaginationBar(0, 0, false, false);
        updateLeadBulkUI();
        return;
      }
      body.innerHTML = state.visibleLeads.map(renderOpportunityRowHtml).join("");
      updateLeadsPaginationBar(state.visibleLeads.length, state.leadQueueTotal, state.leadQueueHasMore, true);
      updateLeadBulkUI();
    } catch (e) {
      if (!append) {
        body.innerHTML = `<tr><td colspan="7" class="empty">Couldn't load opportunity queue: ${esc(e.message)} <button class="btn btn-sm" style="margin-left:8px;" onclick="loadLeads()">Retry</button></td></tr>`;
        updateLeadsPaginationBar(0, 0, false, false);
      }
      toast(`Opportunity queue failed: ${e.message}`, "err");
    }
    return;
  }

  updateLeadsPaginationBar(0, 0, false, false);
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (cid) params.set("campaign_id", cid);
  if (bucket) params.set("need_bucket", bucket);
  if (status) params.set("status", status);
  if (hasEmail) params.set("has_email", hasEmail);
  if (state.leadWhatsappOnly) params.set("whatsapp_only", "true");
  if (state.leadOpenedOnly) params.set("opened_only", "true");
  if (state.leadTelemetryFilter) {
    params.set("telemetry_filter", state.leadTelemetryFilter);
    params.set("limit", "300");
  }
  if (!status && !state.leadOpenedOnly && !state.leadTelemetryFilter && bucket !== "skip") params.set("hide_contacted", "true");

  try {
    const leads = await api(`/leads?${params.toString()}`);
    state.visibleLeads = leads;
    const validIds = new Set(leads.map((l) => l.id));
    for (const id of Array.from(state.selectedLeadIds)) {
      if (!validIds.has(id)) state.selectedLeadIds.delete(id);
    }
    if (!leads.length) {
      body.innerHTML = `<tr><td colspan="7" class="empty">No leads match your filters yet.</td></tr>`;
      updateLeadBulkUI();
      return;
    }
    body.innerHTML = leads
      .map(
        (l) => {
          const isSel = state.selectedLeadIds.has(l.id);
          const flagsHtml = (l.quality_flags || [])
            .filter((fl) => fl.level === "danger")
            .map((fl) => `<span class="badge danger" style="margin-top:3px;">⚠ ${esc(fl.label)}</span>`)
            .join(" ");
          const tierBadge = l.verification_label
            ? `<div style="margin-top:3px;"><span class="badge ${l.verification_tier && l.verification_tier.startsWith("onsite") ? "ok" : (l.verification_tier === "risky" || l.verification_tier === "invalid" ? "danger" : "info")}" style="font-size:10px;">${esc(l.verification_label)}</span></div>`
            : "";
          return `<tr id="lead-row-${l.id}" class="clickable ${l.real_email_sent ? "lead-sent" : ""} ${isSel ? "row-selected" : ""}" onclick="openLeadDrawer(${l.id})">
            <td onclick="event.stopPropagation()">
              <input type="checkbox" class="checkbox" ${isSel ? "checked" : ""} ${l.is_protected ? 'disabled title="Protected: approved, active, or sent sequence"' : ""} onchange="toggleLeadSelect(${l.id}, this.checked)" />
            </td>
            <td><strong>${esc(l.business_name)}</strong><div class="muted" style="font-size:11.5px;">${esc(l.niche_key.replaceAll("_", " "))}</div>${flagsHtml ? `<div>${flagsHtml}</div>` : ""}</td>
            <td>${esc(l.city)}, ${esc(l.country_code)}</td>
            <td>
              <span class="badge ${esc(l.need_bucket)}">${esc(l.need_bucket.toUpperCase())} ${l.need_score ?? "—"}</span>
              ${l.google_rating ? `<span class="badge rating-gold">★ ${esc(l.google_rating)} (${esc(l.google_review_count ?? 0)})</span>` : ""}
              ${l.situation_label ? `<div style="margin-top:4px;"><span class="badge sit-${esc(l.situation_code || "existing_site")}">${esc(l.situation_label)}</span></div>` : ""}
            </td>
            <td class="mono">${l.website_url ? esc(l.root_domain || l.website_url) : (l.social_url ? "Social only" : "None")}</td>
            <td class="mono">${l.primary_email ? `<div>${esc(l.primary_email)} <span class="badge ${esc(l.verification_status || "")}">${esc(l.verification_status || "")}</span></div>${tierBadge}` : (l.whatsapp_capable ? `<span class="badge ok">💬 WhatsApp</span>` : (l.social_url ? `<span class="badge info">📸 IG / Social</span>` : `<span class="badge warn">⌕ Lookup</span>`))}</td>
            <td>
              <span class="badge ${esc(l.status)}">${esc(l.status)}</span>
              ${l.is_protected ? `<div style="margin-top:4px;"><span class="badge ok">🔒 Protected</span></div>` : ""}
              ${l.real_email_sent ? `<div style="margin-top:4px;"><span class="badge verify-sent">✉ EMAIL SENT — VERIFY</span></div>` : ""}
              ${l.email_opens > 0 ? `<div style="margin-top:4px;"><span class="badge ok">📖 Opened ${l.email_opens}×${l.last_open_client ? ` · ${esc(l.last_open_client)}` : ""}</span></div>` : ""}
            </td>
          </tr>`;
        }
      )
      .join("");
    updateLeadBulkUI();
  } catch (e) {
    toast(`Leads load failed: ${e.message}`, "err");
  }
}

async function openLeadDrawer(leadId) {
  const backdrop = document.getElementById("lead-drawer-backdrop");
  const content = document.getElementById("drawer-content");
  backdrop.classList.add("open");
  content.innerHTML = `<p class="muted">Loading audit &amp; outreach assistant…</p>`;
  try {
    const [d, dm] = await Promise.all([
      api(`/leads/${leadId}`),
      api(`/assistant/leads/${leadId}/dm-script`),
    ]);
    document.getElementById("drawer-title").textContent = d.business_name;
    const a = d.audit;
    const reasons = a && a.reasons && a.reasons.length
      ? `<ul class="reasons-list">${a.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>`
      : `<p class="muted">No flaws recorded yet (run Scan first).</p>`;

    const contactsHtml = d.contacts.length
      ? d.contacts
          .map(
            (c) => {
              const mxLabel = c.mx_status_label || (c.mx_valid === true ? "Passed" : (c.mx_valid === false ? "Failed" : "Not checked"));
              const verLabel = c.email_verification_label || (c.verification_status || "Unverified");
              const verTone = c.email_verification_tone || (c.is_verified_business_email ? "ok" : (c.verification_status === "invalid" || c.verification_status === "bounced" ? "danger" : "warn"));
              const metaParts = [
                c.source ? `Source: ${esc(c.source)}` : "",
                c.contact_type && c.contact_type !== "unknown" ? `Type: ${esc(c.contact_type)}` : "",
                `Rank: ${c.rank_score ?? 0}`,
                `Domain MX: ${esc(mxLabel)}`,
                c.ownership_confidence != null ? `Ownership: ${Math.round(c.ownership_confidence * 100)}%` : "",
              ].filter(Boolean);
              return `<div style="padding:8px 0;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;gap:8px;align-items:flex-start;">
                <div>
                  <div class="mono">${esc(c.email)} ${c.is_primary ? '<span class="badge info">Primary</span>' : ""}</div>
                  <div class="muted" style="font-size:11.5px;">${metaParts.join(" · ")}</div>
                  ${c.email_status ? `<div style="margin-top:3px;"><span class="badge ${esc(verTone)}" style="font-size:10px;">${esc(c.email_status)}</span></div>` : ""}
                  ${c.source_url ? `<div class="muted mono" style="font-size:10.5px;margin-top:2px;word-break:break-all;">Evidence URL: ${esc(c.source_url)}</div>` : ""}
                  ${c.evidence_note ? `<div class="muted" style="font-size:11px;margin-top:2px;">${esc(c.evidence_note)}</div>` : ""}
                </div>
                <span class="badge ${esc(verTone)}">${esc(verLabel)}</span>
              </div>`;
            }
          )
          .join("")
      : `<p class="muted">No email found yet — add one below or use the Call / IG DM script.</p>`;
    const qual = d.qualification || {};
    const idEvidence = (d.identity_evidence || []).length
      ? `<ul class="reasons-list" style="margin-top:4px;">${d.identity_evidence.map((ev) => `<li>✓ ${esc(ev)}</li>`).join("")}</ul>`
      : "";
    const idConflicts = (d.identity_conflicts || []).length
      ? `<ul class="reasons-list" style="margin-top:4px;color:#fca5a5;">${d.identity_conflicts.map((cf) => `<li>⚠ ${esc(cf)}</li>`).join("")}</ul>`
      : "";

    content.innerHTML = `
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px;">
        <span class="badge ${esc(d.need_bucket)}">${esc(d.need_bucket.toUpperCase())} ${d.need_score ?? "—"}</span>
        ${d.google_rating ? `<span class="badge rating-gold">★ ${esc(d.google_rating)} (${esc(d.google_review_count ?? 0)} reviews)</span>` : ""}
        <span class="badge ${esc(d.status)}">${esc(d.status)}</span>
        ${dm.whatsapp_capable ? `<span class="badge ok">💬 WhatsApp Ready (+${esc(dm.whatsapp_e164 || "")})</span>` : ""}
        ${d.email_opens > 0 ? `<span class="badge ok">📖 Opened ${d.email_opens}×${d.last_open_client ? ` (${esc(d.last_open_client)})` : ""}</span>` : ""}
        ${d.google_maps_url ? `<a class="btn btn-sm" href="${esc(d.google_maps_url)}" target="_blank" rel="noopener">📍 Google Maps</a>` : ""}
        <a class="btn btn-sm" href="${esc(dm.search_url)}" target="_blank" rel="noopener">⌕ Google Lookup</a>
      </div>

      <div class="card" style="padding:14px;">
        <div class="muted" style="font-size:11px;margin-bottom:6px;">PROFILE (EDITABLE — AUTO RE-AUDIT)</div>
        <div style="display:grid;gap:8px;">
          <input id="edit-lead-site" placeholder="Website URL (https://…)" value="${esc(d.website_url || "")}" />
          <input id="edit-lead-phone" placeholder="Phone number" value="${esc(d.phone || "")}" />
          <div style="display:flex;gap:8px;">
            <button class="btn btn-primary btn-sm" onclick="saveLeadFields(${d.id})">Save &amp; Re-Audit</button>
            ${d.social_url ? `<a class="btn btn-sm" href="${esc(d.social_url)}" target="_blank" rel="noopener">Open Social</a>` : ""}
          </div>
        </div>
      </div>

      <div class="card" style="padding:14px;">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;">
          <div class="muted" style="font-size:11px;">EVIDENCE, WEBSITE STATUS &amp; IDENTITY VERIFICATION</div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button class="btn btn-sm btn-primary" type="button" onclick="researchLeadWebsite(${d.id}, this)">🔍 Research Website Again</button>
            <button class="btn btn-sm" type="button" onclick="toggleDiscoveryEvidence(${d.id}, this)">🧾 View Discovery Evidence</button>
          </div>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin:8px 0;">
          <span class="badge info">Existence: ${esc(d.existence_status || d.website_status || "UNKNOWN")}</span>
          <span class="badge info">Availability: ${esc(d.availability_status || "UNKNOWN")}</span>
          ${d.opportunity_type ? `<span class="badge ${d.opportunity_type === "WELL_BUILT_WEBSITE" || d.opportunity_type === "ENTERPRISE_OR_CHAIN" ? "warn" : "ok"}">Opp: ${esc(d.opportunity_type)}</span>` : ""}
          ${d.detected_language ? `<span class="badge info">Lang: ${esc((d.detected_language_name || d.detected_language).toUpperCase())}</span>` : ""}
          <span class="badge ${d.identity_status === "VERIFIED" ? "ok" : (d.identity_status === "IDENTITY_MISMATCH" || d.identity_status === "REJECTED" ? "danger" : "warn")}">Identity: ${esc(d.identity_status || "UNVERIFIED")}${d.identity_confidence != null ? ` (${Math.round(d.identity_confidence * 100)}%)` : ""}</span>
          <span class="badge ${d.qualification_label === "HOT" ? "hot" : (d.qualification_label === "WARM" ? "warm" : (d.qualification_label === "REJECTED" ? "danger" : "info"))}">Class: ${esc(d.qualification_label || "NEEDS_REVIEW")}</span>
        </div>
        ${(d.services_found || []).length ? `<div class="muted" style="font-size:11.5px;margin-bottom:4px;"><strong>Services:</strong> ${esc(d.services_found.slice(0, 5).join(" · "))}</div>` : ""}
        ${(d.pages_inspected || []).length ? `<div class="muted" style="font-size:11.5px;margin-bottom:4px;"><strong>Pages inspected:</strong> ${d.pages_inspected.length}</div>` : ""}
        ${reasons}
        ${idEvidence}
        ${idConflicts}
        <div id="discovery-evidence-box-${d.id}" style="display:none;margin-top:10px;padding:10px;border:1px solid rgba(148,163,184,.2);border-radius:8px;font-size:11.5px;"></div>
        <div class="muted" style="margin-top:8px;font-size:12px;">
          Contact Tier: <strong>${esc((qual.contact_reliability || "—").replaceAll("_", " "))}</strong>
          ${a && a.dns_status ? ` · DNS: <strong>${esc(a.dns_status)}</strong>` : ""}
          ${qual.failure_type && qual.failure_type !== "none" ? ` · Classification: <strong>${esc(qual.failure_type.replaceAll("_", " "))}</strong>` : ""}
        </div>
        ${a ? `<div class="muted" style="margin-top:6px;font-size:12px;">
          HTTP: ${esc(a.http_status ?? "—")} · HTTPS: ${esc(String(a.has_https))} · Viewport: ${esc(String(a.has_mobile_viewport ?? "—"))} · PageSpeed: ${esc(a.mobile_pagespeed_score ?? "—")} · Tech: ${esc(a.detected_tech ?? "—")} · Copyright: ${esc(a.copyright_year ?? "—")}
        </div>` : ""}
      </div>

      <div class="card" style="padding:14px;">
        <div class="muted" style="font-size:11px;margin-bottom:4px;">CONTACTS &amp; MX VERIFICATION</div>
        ${contactsHtml}
        <form onsubmit="addManualEmail(event, ${d.id})" style="display:flex;gap:8px;margin-top:10px;">
          <input id="manual-email-${d.id}" type="email" placeholder="owner@brand.com (instant MX check)" required />
          <button type="submit" class="btn btn-ok btn-sm" style="white-space:nowrap;">+ Add &amp; Verify</button>
        </form>
      </div>

      <div class="card" style="padding:14px;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;flex-wrap:wrap;gap:6px;">
          <div class="muted" style="font-size:11px;">FREE WHATSAPP / INSTAGRAM DM SCRIPT</div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            ${dm.whatsapp_capable && dm.whatsapp_e164 ? `<button class="btn btn-ok btn-sm" type="button" onclick="openWhatsAppWithScript('${esc(dm.whatsapp_e164)}')">💬 Send on WhatsApp</button>` : ""}
            ${(d.phone || dm.whatsapp_e164) ? `<button class="btn btn-sm" type="button" onclick="verifyLeadWhatsApp(${d.id}, this)">🔍 Verify wa.me Link</button>` : ""}
            <button class="btn btn-sm" type="button" onclick="copyText(document.getElementById('dm-script-text').value, 'DM script copied!')">Copy Script</button>
          </div>
        </div>
        ${dm.whatsapp_reason ? `<div class="muted" id="wa-verify-reason-${d.id}" style="font-size:11.5px;margin-bottom:6px;">${esc(dm.whatsapp_reason)}</div>` : `<div class="muted" id="wa-verify-reason-${d.id}" style="font-size:11.5px;margin-bottom:6px;"></div>`}
        <textarea id="dm-script-text" style="min-height:92px;">${esc(dm.script)}</textarea>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;">
          <button class="btn btn-sm btn-ok" onclick="confirmManualDMSent(${d.id}, 'whatsapp')">✓ I Sent This on WhatsApp</button>
          <button class="btn btn-sm" onclick="confirmManualDMSent(${d.id}, 'instagram')">✓ Sent on IG</button>
          <button class="btn btn-sm" onclick="confirmManualDMSent(${d.id}, 'facebook')">✓ Sent on FB</button>
        </div>
        <div class="muted" style="font-size:11px;margin-top:4px;">Copying or opening WhatsApp never marks a message as sent. Click above only after sending.</div>
      </div>

      <div class="card" style="padding:14px;" id="drawer-timeline-card-${d.id}">
        <div class="muted" style="font-size:11px;">Loading unified outreach timeline &amp; follow-ups…</div>
      </div>

      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button class="btn btn-sm btn-danger" onclick="deleteLead(${d.id}, ${d.real_email_sent})">Delete Lead</button>
      </div>
    `;
    loadLeadTimelineCard(d.id);
  } catch (e) {
    content.innerHTML = `<p class="muted">Error: ${esc(e.message)}</p>`;
  }
}

async function loadLeadTimelineCard(leadId) {
  const box = document.getElementById(`drawer-timeline-card-${leadId}`);
  if (!box) return;
  try {
    const tl = await api(`/leads/${leadId}/timeline?limit=30&offset=0`);
    const openFus = (tl.followups || []).filter((f) => f.status === "scheduled");
    const sug = tl.suggested_followup || {};
    const fuHtml = openFus.length
      ? openFus.map((f) => `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:6px 0;border-bottom:1px solid var(--border);">
          <div>
            <strong>${esc(f.channel.toUpperCase())}</strong> · <span class="${f.is_overdue ? "badge danger" : "badge warn"}">${esc(f.due_local_label)}</span>
            <div class="muted" style="font-size:11px;">${esc(f.note)}</div>
          </div>
          <div style="display:flex;gap:4px;">
            <button class="btn btn-sm btn-ok" onclick="actLeadFollowup(${leadId}, '${esc(f.id)}', 'complete')">Done</button>
            <button class="btn btn-sm" onclick="actLeadFollowup(${leadId}, '${esc(f.id)}', 'cancel')">Cancel</button>
          </div>
        </div>`).join("")
      : `<div class="muted" style="font-size:11.5px;">No scheduled follow-ups yet.</div>`;
    const itemsHtml = (tl.items || []).length
      ? tl.items.slice(0, 12).map((ev) => `<div style="padding:6px 0;border-bottom:1px solid var(--border);">
          <div style="display:flex;justify-content:space-between;gap:8px;">
            <strong style="font-size:12px;">[${esc(ev.channel.toUpperCase())}] ${esc(ev.title)}</strong>
            <span class="badge ${ev.status === "bounced" || ev.status === "failed" || ev.status === "overdue" ? "danger" : (ev.status === "won" || ev.status === "replied" || ev.status === "sent" ? "ok" : "info")}" style="font-size:10px;">${esc(ev.status)}</span>
          </div>
          ${ev.body ? `<div class="muted" style="font-size:11.5px;margin-top:2px;">${esc(ev.body.slice(0, 180))}</div>` : ""}
          ${ev.error_message ? `<div style="color:#fca5a5;font-size:11px;margin-top:2px;">${esc(ev.error_message)}</div>` : ""}
        </div>`).join("")
      : `<div class="muted" style="font-size:11.5px;">No outreach activity logged yet.</div>`;
    const outcomeLabels = {
      replied: "Mark Replied",
      interested: "Interested",
      meeting: "Meeting Held",
      proposal: "Proposal Sent",
      won: "Mark Won",
      lost: "Mark Lost",
      not_interested: "Not Interested",
    };
    const outcomeHtml = (tl.allowed_next_outcomes || [])
      .filter((outcome) => Object.prototype.hasOwnProperty.call(outcomeLabels, outcome))
      .map((outcome) => `<button class="btn btn-sm ${outcome === "won" ? "btn-ok" : ""}" onclick="applyLeadOutcome(${leadId}, '${outcome}')">${outcomeLabels[outcome]}</button>`)
      .join("");
    box.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px;">
        <div class="muted" style="font-size:11px;font-weight:700;">UNIFIED OUTREACH TIMELINE &amp; FOLLOW-UPS</div>
        <span class="badge info">${esc((tl.canonical_stage || "new").toUpperCase())}</span>
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px;">
        <button class="btn btn-sm" onclick="scheduleLeadFollowup(${leadId}, '${esc(sug.due_at || "")}', 'whatsapp')">+ Schedule Follow-Up (${esc(sug.due_local_label || "+3 biz days")})</button>
      </div>
      ${tl.loss_reason ? `<div style="font-size:11.5px;margin-bottom:8px;"><strong>Lost reason:</strong> ${esc(tl.loss_reason)}</div>` : ""}
      ${outcomeHtml ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px;">${outcomeHtml}</div>` : ""}
      <div style="margin-bottom:8px;">${fuHtml}</div>
      <div>${itemsHtml}</div>
    `;
  } catch (e) {
    box.innerHTML = `<div class="muted" style="font-size:11.5px;">Could not load timeline: ${esc(e.message)}</div>`;
  }
}

async function confirmManualDMSent(leadId, channel) {
  const ta = document.getElementById("dm-script-text");
  const body = (ta ? ta.value : "").trim();
  if (!body) { toast("Enter or generate a message before confirming sent.", "err"); return; }
  try {
    const res = await api(`/leads/${leadId}/outreach/confirm-sent`, {
      method: "POST",
      body: JSON.stringify({ channel, body }),
    });
    toast(res.duplicate_prevented ? `Already logged as sent (${channel}).` : `Marked ${channel.toUpperCase()} sent! Suggested follow-up: ${res.suggested_followup.due_local_label}`, "ok");
    loadLeadTimelineCard(leadId);
    loadLeads();
  } catch (e) {
    toast(`Confirm failed: ${e.message}`, "err");
  }
}

async function applyLeadOutcome(leadId, outcome) {
  const stageActions = {
    interested: "Follow up with interested lead",
    meeting: "Prepare for or follow up after meeting",
    proposal: "Follow up on proposal",
  };
  const payload = { outcome };
  if (outcome === "lost") {
    const reason = window.prompt("Why was this lead lost? A reason is required.");
    if (reason === null) return;
    if (!reason.trim()) {
      toast("Enter a reason before marking this lead lost.", "err");
      return;
    }
    payload.loss_reason = reason.trim();
  }
  if (Object.prototype.hasOwnProperty.call(stageActions, outcome)) {
    const nextAction = window.prompt("What should happen next?", stageActions[outcome]);
    if (nextAction === null) return;
    if (!nextAction.trim()) {
      toast("Enter a next action to move this lead forward.", "err");
      return;
    }
    payload.next_action = nextAction.trim();
  }
  try {
    const res = await api(`/leads/${leadId}/outreach/outcome`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    const reminder = res.next_action_reminder;
    toast(
      `Outcome updated: ${res.previous_stage} → ${res.canonical_stage}${reminder ? ` · reminder ${reminder.due_local_label}` : ""}`,
      "ok"
    );
    await openLeadDrawer(leadId);
    loadLeads();
  } catch (e) {
    toast(`Outcome failed: ${e.message}`, "err");
  }
}

async function refreshFollowupBadgeCount() {
  try {
    const res = await api("/followups?scope=active&limit=1&offset=0");
    const overdue = Number((res.counts || {}).overdue || 0);
    const active = Number((res.counts || {}).active || 0);
    const cntEl = document.getElementById("fu-cnt-overdue");
    if (cntEl) cntEl.textContent = String(overdue > 0 ? overdue : active);
  } catch {
    // Non-blocking badge refresh
  }
}

async function scheduleLeadFollowup(leadId, dueAt, channel) {
  try {
    const res = await api(`/leads/${leadId}/followups`, {
      method: "POST",
      body: JSON.stringify({ channel, due_at: dueAt || null, note: `Follow up via ${channel}` }),
    });
    toast(res.duplicate_prevented ? "Follow-up already scheduled near that time." : `Scheduled for ${res.followup.due_local_label}`, "ok");
    loadLeadTimelineCard(leadId);
    refreshFollowupBadgeCount();
    if (document.getElementById("followups-container")?.style.display !== "none") loadFollowupsWorkspace();
  } catch (e) {
    toast(`Follow-up failed: ${e.message}`, "err");
  }
}

async function actLeadFollowup(leadId, followupId, action, dueAt = null) {
  try {
    await api(`/leads/${leadId}/followups/${followupId}`, {
      method: "PATCH",
      body: JSON.stringify({ action, due_at: dueAt }),
    });
    toast(`Follow-up ${action === "complete" ? "completed" : action === "cancel" ? "cancelled" : "rescheduled"}.`, "ok");
    loadLeadTimelineCard(leadId);
    refreshFollowupBadgeCount();
    if (document.getElementById("followups-container")?.style.display !== "none") loadFollowupsWorkspace();
  } catch (e) {
    toast(`Follow-up update failed: ${e.message}`, "err");
  }
}

async function loadFollowupsWorkspace(scope = "active") {
  const box = document.getElementById("followups-container");
  if (!box) return;
  box.innerHTML = `<div class="card"><p class="muted">Loading follow-ups…</p></div>`;
  try {
    const res = await api(`/followups?scope=${encodeURIComponent(scope)}&limit=50&offset=0`);
    const cntEl = document.getElementById("fu-cnt-overdue");
    if (cntEl) cntEl.textContent = String((res.counts || {}).overdue || 0);
    const tabs = ["active", "overdue", "due_today", "upcoming", "completed"];
    const pills = tabs.map((t) => `<button type="button" class="${t === scope ? "active" : ""}" onclick="loadFollowupsWorkspace('${t}')">${t.replaceAll("_", " ").toUpperCase()} (${(res.counts || {})[t] || 0})</button>`).join("");
    const rows = (res.items || []).length
      ? res.items.map((f) => `<div class="card" style="padding:12px 14px;margin-bottom:8px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
          <div>
            <div><span class="badge info">${esc(f.channel.toUpperCase())}</span> <strong class="clickable" onclick="openLeadDrawer(${f.lead_id})">${esc(f.business_name)}</strong> ${f.is_overdue ? '<span class="badge danger">OVERDUE</span>' : (f.is_due_today ? '<span class="badge warn">DUE TODAY</span>' : "")}</div>
            <div class="muted" style="font-size:12px;margin-top:3px;">${esc(f.city)}, ${esc(f.country_code)} · ${esc(f.due_local_label)} — ${esc(f.note)}</div>
          </div>
          ${f.status === "scheduled" ? `<div style="display:flex;gap:6px;">
            <button class="btn btn-sm btn-ok" onclick="actLeadFollowup(${f.lead_id}, '${esc(f.id)}', 'complete')">Done</button>
            <button class="btn btn-sm" onclick="actLeadFollowup(${f.lead_id}, '${esc(f.id)}', 'reschedule', new Date(Date.now()+2*86400000).toISOString())">+2d</button>
            <button class="btn btn-sm" onclick="actLeadFollowup(${f.lead_id}, '${esc(f.id)}', 'cancel')">Cancel</button>
          </div>` : `<span class="badge">${esc(f.status)}</span>`}
        </div>`).join("")
      : `<div class="card"><p class="muted">No follow-ups in this bucket yet.</p></div>`;
    box.innerHTML = `<div class="pill-tabs" style="margin-bottom:10px;">${pills}</div>${rows}`;
  } catch (e) {
    box.innerHTML = `<div class="card"><p class="muted">Follow-ups failed: ${esc(e.message)}</p></div>`;
  }
}

document.querySelectorAll("#inbox-workspace-tabs button").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#inbox-workspace-tabs button").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const tab = btn.dataset.itab;
    const inboxBox = document.getElementById("inbox-container");
    const fuBox = document.getElementById("followups-container");
    if (tab === "followups") {
      if (inboxBox) inboxBox.style.display = "none";
      if (fuBox) fuBox.style.display = "block";
      loadFollowupsWorkspace("active");
    } else {
      if (inboxBox) inboxBox.style.display = "block";
      if (fuBox) fuBox.style.display = "none";
    }
  });
});

async function researchLeadWebsite(leadId, btn) {
  const prev = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Researching…";
  }
  try {
    const res = await api(`/leads/${leadId}/research-website`, { method: "POST" });
    toast(`Research done: ${res.existence_status} / ${res.availability_status} (${res.qualification_label})`);
    await openLeadDrawer(leadId);
  } catch (e) {
    toast(`Research failed: ${e.message}`, true);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = prev || "🔍 Research Website Again";
    }
  }
}

async function toggleDiscoveryEvidence(leadId, btn) {
  const box = document.getElementById(`discovery-evidence-box-${leadId}`);
  if (!box) return;
  if (box.style.display === "block") {
    box.style.display = "none";
    return;
  }
  box.style.display = "block";
  box.innerHTML = `<span class="muted">Loading discovery evidence…</span>`;
  try {
    const ev = await api(`/leads/${leadId}/discovery-evidence`);
    const dr = ev.website_discovery || {};
    const queries = (dr.queries_performed || []).map((q) => `<li><code>${esc(q)}</code></li>`).join("") || "<li class='muted'>None yet</li>";
    const provs = Object.entries(dr.provider_statuses || {}).map(([k, v]) => `<span class="badge ${v === "ok" ? "ok" : "warn"}">${esc(k)}: ${esc(v)}</span>`).join(" ") || "<span class='muted'>No search queries run</span>";
    const rej = (dr.rejected_candidates || []).slice(0, 6).map((c) => `<li><strong>${esc(c.root_domain || c.url)}</strong> (${esc(c.category)}): ${esc((c.reasons || []).slice(0, 1).join(" "))}</li>`).join("") || "<li class='muted'>None</li>";
    const pages = ((ev.website_audit || {}).pages_inspected || []).map((u) => `<li>${esc(u)}</li>`).join("") || "<li class='muted'>None</li>";
    box.innerHTML = `
      <div><strong>Summary:</strong> ${esc(dr.summary || "—")}</div>
      <div style="margin-top:6px;"><strong>Providers:</strong> ${provs}</div>
      <div style="margin-top:6px;"><strong>Queries Performed (${(dr.queries_performed || []).length}):</strong><ul class="reasons-list">${queries}</ul></div>
      <div style="margin-top:6px;"><strong>Rejected / Non-Official Candidates (${(dr.rejected_candidates || []).length}):</strong><ul class="reasons-list">${rej}</ul></div>
      <div style="margin-top:6px;"><strong>Pages Inspected:</strong><ul class="reasons-list">${pages}</ul></div>
    `;
  } catch (e) {
    box.innerHTML = `<span class="muted">Could not load evidence: ${esc(e.message)}</span>`;
  }
}

async function verifyLeadWhatsApp(leadId, btn) {
  const prev = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Probing wa.me…";
  }
  try {
    const res = await api(`/leads/${leadId}/verify-whatsapp`, { method: "POST" });
    const noteEl = document.getElementById(`wa-verify-reason-${leadId}`);
    if (noteEl) {
      noteEl.textContent = `[${res.probe_status || res.whatsapp_status}] ${res.whatsapp_reason || ""}`;
    }
    toast(res.whatsapp_reason || `WhatsApp check: ${res.whatsapp_status}`);
    await openLeadDrawer(leadId);
  } catch (e) {
    toast(`WhatsApp check failed: ${e.message}`, true);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = prev || "🔍 Verify wa.me Link";
    }
  }
}

async function deleteLead(leadId, wasSent) {
  const sentWarning = wasSent
    ? " This lead has a real sent email; review or copy anything you need first."
    : "";
  if (!confirm(`Permanently delete lead #${leadId} and its related data, including contacts, audit, and email history?${sentWarning}`)) return;
  // Optimistic instant UI removal (0ms perceived latency)
  document.getElementById("lead-drawer-backdrop").classList.remove("open");
  const row = document.getElementById(`lead-row-${leadId}`);
  if (row) row.remove();
  state.selectedLeadIds.delete(leadId);
  state.visibleLeads = (state.visibleLeads || []).filter((l) => l.id !== leadId);
  updateLeadBulkUI();
  const navLeads = document.getElementById("nav-leads-count");
  if (navLeads) navLeads.textContent = String(Math.max(0, (Number(navLeads.textContent) || 1) - 1));
  try {
    await api(`/leads/${leadId}/delete`, { method: "POST" });
    toast(`Deleted lead #${leadId} permanently.`, "info");
    loadOverview();
  } catch (e) {
    toast(`Delete failed: ${e.message}`, "err");
    loadLeads();
    loadOverview();
  }
}

function openWhatsAppWithScript(e164Digits) {
  const txt = (document.getElementById("dm-script-text")?.value || "").trim();
  const url = `https://wa.me/${e164Digits}${txt ? `?text=${encodeURIComponent(txt)}` : ""}`;
  window.open(url, "_blank", "noopener");
}

async function saveLeadFields(leadId) {
  openLoader({ title: "Re-auditing Website…", stage: "Fetching updated site", detail: "Running HTTPS, SEO & conversion checks", percent: 45 });
  try {
    await api(`/leads/${leadId}`, {
      method: "PATCH",
      body: JSON.stringify({
        website_url: document.getElementById("edit-lead-site").value.trim(),
        phone: document.getElementById("edit-lead-phone").value.trim(),
        reaudit: true,
      }),
    });
    updateLoader({ percent: 100, stage: "Done", detail: "Lead updated and re-audited." });
    toast("Lead updated & re-audited!", "ok");
    setTimeout(closeLoader, 350);
    await openLeadDrawer(leadId);
    loadLeads();
  } catch (e) {
    closeLoader();
    toast(`Update failed: ${e.message}`, "err");
  }
}

async function addManualEmail(e, leadId) {
  e.preventDefault();
  const input = document.getElementById(`manual-email-${leadId}`);
  const email = input.value.trim();
  if (!email) return;
  openLoader({ title: "Verifying Email…", stage: "Running syntax, disposable & MX check", detail: email, percent: 55 });
  try {
    const res = await api(`/leads/${leadId}/contacts`, {
      method: "POST",
      body: JSON.stringify({ email, set_primary: true }),
    });
    setRingPercent(100);
    toast(`Added ${res.email} — status: ${res.verification_status}`, res.verification_status === "valid" ? "ok" : "info");
    setTimeout(closeLoader, 300);
    await openLeadDrawer(leadId);
    loadLeads();
    loadOverview();
  } catch (err) {
    closeLoader();
    toast(`Add failed: ${err.message}`, "err");
  }
}

async function setLeadStatus(leadId, status) {
  try {
    await api(`/leads/${leadId}/status`, { method: "PATCH", body: JSON.stringify({ status }) });
    toast(`Lead marked ${status}`, "ok");
    document.getElementById("lead-drawer-backdrop").classList.remove("open");
    loadLeads();
    loadOverview();
  } catch (e) {
    toast(`Status update failed: ${e.message}`, "err");
  }
}

function getVisibleDrafts() {
  const q = (document.getElementById("filter-draft-q")?.value || "").trim().toLowerCase();
  const sitFilter = document.getElementById("filter-draft-situation")?.value || "";
  return state.drafts.filter((seq) => {
    if (sitFilter && seq.situation_code !== sitFilter) return false;
    if (q) {
      const hay = `${seq.business_name} ${seq.city} ${seq.country_code} ${seq.recipient_email || ""} ${seq.situation_label || ""} ${seq.niche_key || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function updateBulkSelectionUI() {
  const count = state.selectedDraftIds.size;
  const cntEl = document.getElementById("draft-selected-count");
  const approveBtn = document.getElementById("btn-bulk-approve");
  const suppressBtn = document.getElementById("btn-bulk-suppress");
  const deleteBtn = document.getElementById("btn-bulk-delete");
  const selectAllEl = document.getElementById("draft-select-all");
  if (cntEl) cntEl.textContent = `${count} selected`;
  if (approveBtn) approveBtn.disabled = count === 0;
  if (suppressBtn) suppressBtn.disabled = count === 0;
  if (deleteBtn) deleteBtn.disabled = count === 0;
  if (selectAllEl) {
    const visible = getVisibleDrafts();
    selectAllEl.checked = visible.length > 0 && visible.every((s) => state.selectedDraftIds.has(s.id));
    selectAllEl.indeterminate =
      count > 0 && visible.some((s) => state.selectedDraftIds.has(s.id)) && !selectAllEl.checked;
  }
}

function toggleDraftSelect(seqId, checked) {
  if (checked) state.selectedDraftIds.add(seqId);
  else state.selectedDraftIds.delete(seqId);
  const card = document.getElementById(`seq-card-${seqId}`);
  if (card) card.classList.toggle("selected", checked);
  updateBulkSelectionUI();
}

async function loadDrafts() {
  const filterState = document.getElementById("filter-draft-state").value || "all_open";
  try {
    const [items, counts] = await Promise.all([
      api(`/drafts?state=${encodeURIComponent(filterState)}`),
      api("/drafts/counts"),
    ]);
    state.drafts = items;
    const validIds = new Set(items.map((s) => s.id));
    for (const id of Array.from(state.selectedDraftIds)) {
      if (!validIds.has(id)) state.selectedDraftIds.delete(id);
    }
    ["all_open", "draft", "approved", "active", "replied", "stopped"].forEach((k) => {
      const el = document.getElementById(`cnt-${k}`);
      if (el) el.textContent = counts[k] ?? 0;
    });
    renderDrafts();
  } catch (e) {
    toast(`Drafts failed: ${e.message}`, "err");
  }
}

function renderDrafts() {
  const box = document.getElementById("drafts-container");
  const filtered = getVisibleDrafts();

  if (!filtered.length) {
    box.innerHTML = `<div class="card empty">No sequences match this tab/filter. Switch tabs above or run a campaign pipeline from Campaigns.</div>`;
    updateBulkSelectionUI();
    return;
  }
  box.innerHTML = filtered
    .map((seq) => {
      const activeStep = state.draftActiveStep[seq.id] || seq.current_step || 1;
      const msg = seq.messages.find((m) => m.step === activeStep) || seq.messages[0];
      const lint = msg && msg.lint ? msg.lint : { passed: true, issues: [], word_count: 0 };
      const flags = seq.quality_flags || [];
      const hasDanger = flags.some((fl) => fl.level === "danger");
      const isSelected = state.selectedDraftIds.has(seq.id);
      const stateLabelMap = {
        draft: "🟡 DRAFT",
        approved: "🟢 APPROVED",
        active: "🔵 ACTIVE",
        replied: "🟣 REPLIED",
        stopped: "⚪ STOPPED",
        completed: "✓ COMPLETED",
      };
      const reasons = (seq.audit_reasons || []).length
        ? `<ul class="reasons-list">${seq.audit_reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>`
        : `<p class="muted" style="font-size:12px;margin:4px 0 0;">No specific audit reasons recorded.</p>`;

      return `<div class="card draft-card state-${esc(seq.state)} ${hasDanger ? "has-danger-flag" : ""} ${isSelected ? "selected" : ""}" id="seq-card-${seq.id}">
        <div class="draft-card-head">
          <div class="draft-card-head-left">
            <label class="draft-check-wrap" title="Select sequence">
              <input type="checkbox" class="checkbox" ${isSelected ? "checked" : ""} onchange="toggleDraftSelect(${seq.id}, this.checked)" />
            </label>
            <div style="min-width:0;">
              <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:6px;">
                <h2 style="margin:0;font-size:17px;">${esc(seq.business_name)}</h2>
                ${seq.decision_maker_name ? `<span class="badge info">👤 ${esc(seq.decision_maker_name)}</span>` : ""}
                <span class="muted" style="font-size:12px;">${esc((seq.niche_key || "").replaceAll("_", " "))} · ${esc(seq.city)}, ${esc(seq.country_code)}</span>
              </div>
              <div style="display:flex;gap:6px;flex-wrap:wrap;">
                <span class="badge ${esc(seq.state)}">${esc(stateLabelMap[seq.state] || seq.state.toUpperCase())}</span>
                ${seq.outreach_brief && seq.outreach_brief.recommendation ? `<span class="badge ${seq.outreach_brief.recommendation === "SKIP" ? "danger" : "ok"}">${seq.outreach_brief.recommendation === "SKIP" ? "⚠ SKIP RECOMMENDED" : "✓ CONTACT"}</span>` : ""}
                <span class="badge sit-${esc(seq.situation_code || "existing_site")}">${esc(seq.situation_label || "Website")}</span>
                <span class="badge ${esc(seq.need_bucket)}">${esc(seq.need_bucket.toUpperCase())} ${seq.need_score ?? "—"}</span>
                ${seq.google_rating ? `<span class="badge rating-gold">★ ${esc(seq.google_rating)} (${esc(seq.google_review_count ?? 0)})</span>` : ""}
                ${flags.map((fl) => `<span class="badge ${esc(fl.level)}">${fl.level === "danger" ? "⚠ " : ""}${esc(fl.label)}</span>`).join("")}
              </div>
            </div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
            ${seq.email_opens > 0 ? `<span class="badge ok">📖 Opened ${seq.email_opens}×${seq.last_open_client ? ` · ${esc(seq.last_open_client)}` : ""}</span>` : ""}
            ${seq.website_url ? `<a class="btn btn-sm" href="${esc(seq.website_url)}" target="_blank" rel="noopener">↗ Visit Website</a>` : ""}
            ${seq.social_url ? `<a class="btn btn-sm" href="${esc(seq.social_url)}" target="_blank" rel="noopener">Social</a>` : ""}
            ${seq.google_search_url ? `<a class="btn btn-sm" href="${esc(seq.google_search_url)}" target="_blank" rel="noopener">⌕ Google Search</a>` : ""}
          </div>
        </div>

        <div class="draft-card-body">
          <div>
            <div class="seq-meta-grid" style="margin-top:0;">
              <div class="seq-meta-row"><span class="muted">Email</span><span class="mono" style="word-break:break-all;text-align:right;">${esc(seq.recipient_email || "—")}</span></div>
              <div class="seq-meta-row"><span class="muted">Timezone</span><span class="mono">${esc(seq.timezone)}</span></div>
              ${seq.website_url ? `<div class="seq-meta-row"><span class="muted">Domain</span><span class="mono" style="word-break:break-all;text-align:right;">${esc(seq.website_url.replace(/^https?:\/\//, ""))}</span></div>` : `<div class="seq-meta-row"><span class="muted">Domain</span><span class="badge warn">None verified</span></div>`}
            </div>
            ${seq.outreach_brief ? `<div class="strategy-box" style="margin-top:10px;">
              <div class="muted" style="font-size:10.5px;font-weight:700;margin-bottom:5px;letter-spacing:0.04em;">OUTREACH STRATEGY</div>
              ${seq.outreach_brief.business_understanding ? `<div style="margin-bottom:4px;"><strong>Business:</strong> ${esc(seq.outreach_brief.business_understanding)}</div>` : ""}
              ${seq.outreach_brief.research_findings ? `<div style="margin-bottom:4px;"><strong>Verified:</strong> ${esc(seq.outreach_brief.research_findings)}</div>` : ""}
              ${seq.outreach_brief.opportunity ? `<div style="margin-bottom:4px;"><strong>Opportunity:</strong> ${esc(seq.outreach_brief.opportunity)}</div>` : ""}
              ${seq.outreach_brief.recommendation_reason ? `<div class="muted"><strong>Reason:</strong> ${esc(seq.outreach_brief.recommendation_reason)}</div>` : ""}
            </div>` : ""}
            <div style="margin-top:10px;">
              <div class="muted" style="font-size:11px;font-weight:600;">AUDIT FINDINGS</div>
              ${reasons}
            </div>
            <div style="margin-top:12px;display:flex;gap:6px;flex-wrap:wrap;">
              ${seq.state === "draft" ? `<button class="btn btn-ok btn-sm" onclick="approveSeq(${seq.id})">✓ Approve</button>` : ""}
              ${seq.state === "draft" ? `<button class="btn btn-primary btn-sm" onclick="sendSeqNow(${seq.id}, '${esc(seq.recipient_email || "")}', true)">➤ Approve &amp; Send</button>` : ""}
              ${seq.state === "approved" || seq.state === "active" ? `<button class="btn btn-primary btn-sm" onclick="sendSeqNow(${seq.id}, '${esc(seq.recipient_email || "")}', false)">➤ Send Now</button>` : ""}
              <button class="btn btn-sm" onclick="regenSeq(${seq.lead_id})">↻ Regenerate</button>
              ${seq.state !== "completed" && seq.state !== "replied" ? `<button class="btn btn-danger btn-sm" onclick="deleteSeqOne(${seq.id}, '${esc(seq.business_name)}')">🗑 Delete</button>` : ""}
            </div>
            ${seq.state === "approved" || seq.state === "active" ? `<div class="muted" style="font-size:11px;margin-top:7px;">Auto-sends 8:30–11:30 AM local (${esc(seq.timezone)}), or click <strong>Send Now</strong>.</div>` : ""}
          </div>
          <div>
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
              <div class="step-tabs" style="margin:0;">
                ${seq.messages
                  .map(
                    (m) => {
                      const mOpens = (seq.msg_opens && seq.msg_opens[String(m.id)]) || 0;
                      return `<button class="${m.step === activeStep ? "active" : ""}" onclick="selectDraftStep(${seq.id}, ${m.step})">Email ${m.step}${m.step === 1 ? " (Day 0)" : m.step === 2 ? " (Day 4)" : " (Day 9)"}${m.status === "sent" ? " ✓" : ""}${mOpens > 0 ? ` 📖${mOpens}` : ""}</button>`;
                    }
                  )
                  .join("")}
              </div>
              <span class="badge ${lint.passed ? "ok" : "danger"}">${lint.passed ? `LINT PASS · ${lint.word_count}w` : `LINT WARN: ${lint.issues.length}`}</span>
            </div>
            ${!lint.passed ? `<div class="banner danger" style="padding:8px 12px;margin-bottom:10px;font-size:12px;">${esc(lint.issues.join(" · "))}</div>` : ""}
            ${msg ? `
              <label class="field" style="margin-bottom:10px;">
                Subject
                <input id="subj-${msg.id}" value="${esc(msg.subject)}" />
              </label>
              <label class="field" style="margin-bottom:10px;">
                Body (Plain Text)
                <textarea id="body-${msg.id}" style="min-height:175px;">${esc(msg.body)}</textarea>
              </label>
              <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
                ${["draft", "approved"].includes(msg.status) ? `<button class="btn btn-sm" onclick="saveMessage(${msg.id})">Save Changes</button>` : `<span class="badge info">Status: ${esc(msg.status)}</span>`}
                ${["draft", "approved"].includes(msg.status) && seq.state !== "stopped" ? `<button class="btn btn-primary btn-sm" onclick="sendSeqNow(${seq.id}, '${esc(seq.recipient_email || "")}', ${seq.state === "draft" ? "true" : "false"})">➤ Send Email Now</button>` : ""}
              </div>
            ` : `<p class="muted">No message for this step.</p>`}
          </div>
        </div>
      </div>`;
    })
    .join("");
  updateBulkSelectionUI();
}

async function deleteSeqOne(seqId, name) {
  if (!confirm(`Delete sequence for "${name}" and block this lead from reappearing?`)) return;
  // Optimistic instant card removal
  const card = document.getElementById(`seq-card-${seqId}`);
  if (card) card.remove();
  state.selectedDraftIds.delete(seqId);
  state.drafts = state.drafts.filter((s) => s.id !== seqId);
  updateBulkSelectionUI();
  try {
    await api("/sequences/bulk-discard", {
      method: "POST",
      body: JSON.stringify({ sequence_ids: [seqId], delete_permanently: true }),
    });
    toast(`Deleted "${name}" permanently.`, "info");
    loadDrafts();
    loadOverview();
  } catch (e) {
    toast(`Delete failed: ${e.message}`, "err");
    loadDrafts();
    loadOverview();
  }
}

function selectDraftStep(seqId, step) { state.draftActiveStep[seqId] = step; renderDrafts(); }

async function saveMessage(msgId) {
  const subject = document.getElementById(`subj-${msgId}`).value;
  const body = document.getElementById(`body-${msgId}`).value;
  try {
    const res = await api(`/messages/${msgId}`, { method: "PATCH", body: JSON.stringify({ subject, body }) });
    toast(res.lint.passed ? "Saved — lint passed!" : `Saved with warnings: ${res.lint.issues.join("; ")}`, res.lint.passed ? "ok" : "err");
    loadDrafts();
  } catch (e) {
    toast(`Save failed: ${e.message}`, "err");
  }
}

async function approveSeq(seqId) {
  // Optimistic instant feedback
  const card = document.getElementById(`seq-card-${seqId}`);
  const activeState = document.getElementById("filter-draft-state")?.value;
  if (card && activeState === "draft") card.remove();
  try {
    await api(`/sequences/${seqId}/approve`, { method: "POST" });
    toast("Sequence approved! Autopilot will send it in local business hours.", "ok");
    loadDrafts();
  } catch (e) {
    toast(`Approve blocked: ${e.message}`, "err");
    loadDrafts();
  }
}

async function sendSeqNow(seqId, recipientEmail, autoApprove = false) {
  const isLive = state.overview && state.overview.status && !state.overview.status.dry_run;
  if (isLive && !confirm(`Send this email FOR REAL right now to ${recipientEmail}?`)) {
    return;
  }
  openLoader({
    title: isLive ? "Sending Real Email…" : "Simulating Send…",
    stage: `Dispatching to ${recipientEmail}`,
    detail: "Sending via configured mailbox",
    percent: 55,
  });
  try {
    const url = autoApprove ? `/sequences/${seqId}/send-now?auto_approve=true` : `/sequences/${seqId}/send-now`;
    const res = await api(url, { method: "POST" });
    setRingPercent(100);
    toast(
      res.dry_run
        ? `Simulated send to ${res.to} (DRY_RUN is ON).`
        : `REAL email sent to ${res.to}! (Follow-ups auto-scheduled.)`,
      "ok"
    );
    setTimeout(closeLoader, 450);
    await loadDrafts();
    await loadOverview();
  } catch (e) {
    closeLoader();
    toast(`Send failed: ${e.message}`, "err");
  }
}

async function discardSeq(seqId) {
  try {
    await api(`/sequences/${seqId}/discard`, { method: "POST" });
    toast("Sequence discarded.", "info");
    loadDrafts();
    loadOverview();
  } catch (e) {
    toast(`Discard failed: ${e.message}`, "err");
  }
}

async function regenSeq(leadId) {
  try {
    await api(`/leads/${leadId}/regenerate-drafts`, { method: "POST" });
    toast("Drafts regenerated cleanly.", "ok");
    loadDrafts();
  } catch (e) {
    toast(`Regenerate failed: ${e.message}`, "err");
  }
}

async function loadInbox() {
  const sentiment = document.getElementById("filter-inbox-sentiment").value;
  refreshFollowupBadgeCount();
  try {
    const items = await api(`/inbox${sentiment ? `?sentiment=${encodeURIComponent(sentiment)}` : ""}`);
    const box = document.getElementById("inbox-container");
    if (!items.length) {
      box.innerHTML = `<div class="card empty">No replies yet. Once real emails send, replies and bounces appear here automatically and stop follow-ups instantly.</div>`;
      return;
    }
    box.innerHTML = items
      .map((m) => {
        const sug = m.reply_suggestion || {};
        const needsReview = m.status === "received" && (!m.sentiment || m.sentiment === "unknown");
        const isBounce = m.status === "bounced";
        return `<div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
            <div><strong>${esc(m.business_name || "Unknown")}</strong> <span class="muted">· ${esc(m.from_email || "")}</span></div>
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
              <span class="badge ${esc(m.sentiment || "unknown")}">${esc(m.sentiment || m.status)}</span>
              ${(m.original_sent_at || m.sent_at) ? `<span class="muted mono" style="font-size:11px;">Sent ${esc((m.original_sent_at || m.sent_at).replace("T", " ").slice(0, 16))}</span>` : ""}
              <span class="muted mono" style="font-size:11.5px;">${m.received_at ? `Reply ${esc(m.received_at.replace("T", " ").slice(0, 16))}` : ""}</span>
            </div>
          </div>
          <div style="font-weight:600;margin-bottom:6px;">${esc(m.subject)}</div>
          <pre style="white-space:pre-wrap;font-family:var(--font);margin:0 0 10px;color:#d6e0f2;background:rgba(20,29,49,0.9);padding:12px;border-radius:9px;border:1px solid var(--border);">${esc(m.body)}</pre>
          ${isBounce ? `<div class="muted" style="margin-bottom:10px;">Delivery failed. Replies are disabled for bounce notices.</div>` : ""}
          ${sug.body ? `<div class="suggest-box">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap;">
              <span class="badge info">Smart Reply · ${esc(sug.label || "")}</span>
              <div style="display:flex;gap:6px;flex-wrap:wrap;">
                <button class="btn btn-sm" onclick="copyText(document.getElementById('sug-${m.id}').value, 'Suggested reply copied!')">Copy Reply</button>
                ${sug.subject ? `<button class="btn btn-primary btn-sm" onclick="sendInboxReply(${m.id}, '${esc(m.from_email || "")}')">➤ Send Reply Now</button>` : ""}
              </div>
            </div>
            ${sug.subject ? `<input id="sug-subj-${m.id}" value="${esc(sug.subject)}" style="margin-bottom:8px;" placeholder="Reply subject" />` : ""}
            <textarea id="sug-${m.id}" style="min-height:115px;">${esc(sug.body)}</textarea>
          </div>` : ""}
          <div style="display:flex;gap:8px;margin-top:12px;">
            ${needsReview ? `<button class="btn btn-sm" onclick="reclassifyInboxReply(${m.id}, this)" title="No response is sent; detected opt-outs are suppressed.">Recheck Reply Type</button>` : ""}
            ${m.status === "received" ? `<button class="btn btn-ok btn-sm" onclick="setLeadStatus(${m.lead_id}, 'won')">Mark Won</button>` : ""}
            <button class="btn btn-danger btn-sm" onclick="suppressFromInbox('${esc(m.from_email || "")}')">Suppress Email</button>
          </div>
        </div>`;
      })
      .join("");
  } catch (e) {
    toast(`Inbox failed: ${e.message}`, "err");
  }
}

async function reclassifyInboxReply(messageId, button) {
  if (button) button.disabled = true;
  try {
    const result = await api(`/inbox/${messageId}/classify`, { method: "POST" });
    if (result.changed) {
    toast(`Reply classified as ${result.sentiment.replaceAll("_", " ")}. No reply was sent.`, "ok");
    await loadInbox();
    loadOverview();
    } else {
    toast("No clear reply type found. Left for manual review; no reply was sent.", "ok");
    }
  } catch (e) {
    toast(`Reply classification failed: ${e.message}`, "err");
  } finally {
    if (button) button.disabled = false;
  }
}

async function sendInboxReply(msgId, toEmail) {
  const subjEl = document.getElementById(`sug-subj-${msgId}`);
  const bodyEl = document.getElementById(`sug-${msgId}`);
  const subject = subjEl ? subjEl.value.trim() : "Re: Follow up";
  const body = bodyEl ? bodyEl.value.trim() : "";
  if (!body) {
    toast("Reply body cannot be empty.", "err");
    return;
  }
  const isLive = state.overview && state.overview.status && !state.overview.status.dry_run;
  if (isLive && !confirm(`Send this reply FOR REAL to ${toEmail}?`)) {
    return;
  }
  openLoader({
    title: isLive ? "Sending Reply…" : "Simulating Reply…",
    stage: `Replying to ${toEmail}`,
    detail: "Preserving email thread via Gmail SMTP",
    percent: 55,
  });
  try {
    const res = await api(`/inbox/${msgId}/reply`, {
      method: "POST",
      body: JSON.stringify({ subject, body }),
    });
    setRingPercent(100);
    toast(
      res.dry_run
        ? `Simulated reply to ${res.to} (DRY_RUN is ON).`
        : `REAL reply sent to ${res.to}!`,
      "ok"
    );
    setTimeout(closeLoader, 400);
    loadOverview();
  } catch (e) {
    closeLoader();
    toast(`Reply failed: ${e.message}`, "err");
  }
}

async function suppressFromInbox(emailAddr) {
  if (!emailAddr) return;
  try {
    await api("/suppression", { method: "POST", body: JSON.stringify({ value: emailAddr, entry_type: "email", reason: "manual" }) });
    toast(`Suppressed ${emailAddr}`, "ok");
    loadSettings();
  } catch (e) {
    toast(`Suppress failed: ${e.message}`, "err");
  }
}

async function loadSettings() {
  try {
    const st = await api("/outreach/status");
    renderSidebarStatus(st);
    document.getElementById("set-dry-run").checked = st.dry_run;
    document.getElementById("set-review-mode").checked = st.review_mode;
    document.getElementById("set-global-pause").checked = st.global_pause;
    const openModeEl = document.getElementById("set-open-tracking-mode");
    if (openModeEl) openModeEl.value = st.open_tracking_mode || (st.open_tracking_enabled === true ? "all" : "off");
    const offerEl = document.getElementById("set-offer-summary");
    if (offerEl && st.offer_summary !== undefined) offerEl.value = st.offer_summary;
    document.getElementById("set-daily-cap").value = st.daily_cap;
    document.getElementById("set-daily-cap").max = st.hard_daily_ceiling;
    document.getElementById("set-cap-hint").textContent = `Max safe ceiling for ${st.sender_email}: ${st.hard_daily_ceiling}/day.`;
    document.getElementById("diag-sender").textContent = st.sender_email;
    const mcPort = document.getElementById("mc-portfolio");
    if (mcPort && st.sender_portfolio_url && !mcPort.value) mcPort.value = st.sender_portfolio_url;
    document.getElementById("btn-reset-cb").style.display = st.circuit_breaker_tripped ? "inline-flex" : "none";

    // Sync Gemini & Google Places status boxes
    const llmProvSel = document.getElementById("llm-provider");
    const llmModSel = document.getElementById("llm-model");
    const llmOut = document.getElementById("llm-status-out");
    if (llmProvSel && st.llm_provider) llmProvSel.value = st.llm_provider;
    if (llmModSel && st.llm_model) llmModSel.value = st.llm_model;
    if (llmOut) {
      llmOut.textContent =
        st.llm_provider === "gemini" && st.gemini_configured
          ? `✅ Gemini selected (${st.llm_model || "gemini-3-flash-preview"}). Drafts use Gemini when available; failed or unsafe output falls back to a grounded template.`
          : `Current engine: ${(st.llm_provider || "template").toUpperCase()}. Paste your Google AI Studio API key above to activate Gemini.`;
    }
    const placesOut = document.getElementById("places-status-out");
    if (placesOut) {
      placesOut.textContent = st.places_api_configured
        ? "✅ Google Places API (New) connected — star ratings & review counts enabled."
        : "No Places key saved yet (Brave Search snippet fallback active if Brave is connected).";
    }

    const tgOut = document.getElementById("tg-status-out");
    if (tgOut) {
      if (st.telegram_configured && st.telegram_chat_linked) {
        tgOut.textContent = "✅ Telegram Live Alerts ACTIVE! You'll get instant phone pings for email opens, replies & sends.";
      } else if (st.telegram_configured) {
        tgOut.textContent = "⏳ Bot token saved — tap /start in @client_finder101_bot on Telegram, then click 'Detect Chat & Send Test' above.";
      } else {
        tgOut.textContent = "Paste your Telegram bot token above, tap /start on the bot, and click Detect Chat & Send Test.";
      }
    }

    const syncUrlEl = document.getElementById("sync-cloud-url");
    const syncAutoEl = document.getElementById("sync-auto-enabled");
    const syncOut = document.getElementById("sync-status-out");
    if (syncUrlEl && st.cloud_sync_url) syncUrlEl.value = st.cloud_sync_url;
    if (syncAutoEl && st.autopilot_auto_sync !== undefined) syncAutoEl.checked = !!st.autopilot_auto_sync;
    if (syncOut) {
      if (st.shared_postgres_active) {
        syncOut.textContent =
          "⚡ LIVE SHARED NEON POSTGRES ACTIVE!\n" +
          "Your Mac and Render Cloud (https://mhide-outreach-engine.onrender.com) now share ONE live Postgres database in real time (0-second sync, survives PC shutdown & Render restarts). Manual Push/Pull is no longer needed!";
      } else if (st.cloud_sync_configured) {
        syncOut.textContent = st.autopilot_auto_sync
          ? `✅ Auto-Sync ACTIVE with ${st.cloud_sync_url} (syncs every 60s + pulls automatically on PC boot).`
          : `Cloud URL saved (${st.cloud_sync_url}), Auto-Sync paused. Use Push/Pull buttons above anytime.`;
      }
    }

    const sup = await api("/suppression");
    const body = document.getElementById("suppression-body");
    body.innerHTML = !sup.length
      ? `<tr><td colspan="4" class="empty">Suppression list is empty.</td></tr>`
      : sup
          .map(
            (r) => `<tr>
              <td class="mono">${esc(r.value)}</td>
              <td><span class="badge">${esc(r.entry_type)}</span></td>
              <td><span class="badge danger">${esc(r.reason)}</span></td>
              <td class="muted mono">${esc((r.created_at || "").replace("T", " ").slice(0, 16))}</td>
            </tr>`
          )
          .join("");
  } catch (e) {
    toast(`Settings load failed: ${e.message}`, "err");
  }
}

/* ---------- EVENT BINDINGS ---------- */
document.querySelectorAll("#sidebar-nav button").forEach((btn) => {
  btn.addEventListener("click", () => switchView(btn.dataset.view));
});

document.getElementById("btn-bar-refresh").addEventListener("click", () => switchView(state.view));
document.getElementById("btn-loader-minimize").addEventListener("click", minimizeLoader);
document.getElementById("btn-loader-close").addEventListener("click", closeLoader);
document.getElementById("job-pill").addEventListener("click", restoreLoader);

// Global search input + ⌘K / Ctrl+K shortcut
const gInput = document.getElementById("global-search-input");
gInput.addEventListener("input", () => {
  if (state.searchTimer) clearTimeout(state.searchTimer);
  state.searchTimer = setTimeout(() => runGlobalSearch(gInput.value), 180);
});
gInput.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { closeGlobalSearch(); gInput.blur(); }
  if (e.key === "Enter") {
    e.preventDefault();
    const val = gInput.value.trim();
    if (val) {
      closeGlobalSearch();
      document.getElementById("filter-lead-q").value = val;
      switchView("leads");
    }
  }
});
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    gInput.focus();
  }
});
document.addEventListener("click", (e) => {
  if (!e.target.closest(".search-wrap")) closeGlobalSearch();
});

async function setDryRun(enabled) {
  try {
    await api("/settings/runtime", {
      method: "PATCH",
      body: JSON.stringify({ dry_run: enabled }),
    });
    toast(
      enabled
        ? "Switched to DRY_RUN (Simulation Mode). No real emails will send."
        : "LIVE Mode enabled! Approved emails will now send for real via Gmail.",
      enabled ? "info" : "ok"
    );
    await loadOverview();
    if (state.view === "settings") await loadSettings();
  } catch (e) {
    toast(`Could not switch mode: ${e.message}`, "err");
  }
}

async function goLiveNow() {
  if (!confirm("Turn OFF Simulation Mode (DRY_RUN) and switch to LIVE sending from mhide.dev@gmail.com?\n\nYour safe daily cap (15/day), review mode, timezone windows, and 5% bounce circuit breaker stay ON.")) {
    return;
  }
  await setDryRun(false);
}

// Autopilot controls
document.getElementById("ap-toggle").addEventListener("change", async (e) => {
  const checked = e.target.checked;
  const intervalMin = Number(document.getElementById("ap-interval").value) || 10;
  try {
    await api("/outreach/autopilot", {
      method: "PATCH",
      body: JSON.stringify({ enabled: checked, interval_minutes: intervalMin }),
    });
    toast(
      checked
        ? `Autopilot ON! Running every ${intervalMin} min (keeps running while this server is open).`
        : "Autopilot paused.",
      checked ? "ok" : "info"
    );
    await loadOverview();
  } catch (err) {
    e.target.checked = !checked;
    toast(`Autopilot toggle failed: ${err.message}`, "err");
  }
});
document.getElementById("ap-interval").addEventListener("change", async (e) => {
  try {
    await api("/outreach/autopilot", { method: "PATCH", body: JSON.stringify({ interval_minutes: Number(e.target.value) }) });
    toast(`Autopilot interval set to every ${e.target.value} min.`, "ok");
    loadOverview();
  } catch (err) {
    toast(err.message, "err");
  }
});
const apAutoCreateInput = document.getElementById("ap-auto-create");
if (apAutoCreateInput) {
  apAutoCreateInput.addEventListener("change", async (e) => {
    const checked = e.target.checked;
    try {
      await api("/outreach/autopilot", {
        method: "PATCH",
        body: JSON.stringify({ auto_create_campaigns: checked }),
      });
      toast(
        checked
          ? "Autonomous campaign creation ON: engine will auto-launch new international markets & push drafts to your Telegram HUD."
          : "Autonomous campaign creation paused.",
        checked ? "ok" : "info"
      );
      loadOverview();
    } catch (err) {
      e.target.checked = !checked;
      toast(err.message, "err");
    }
  });
}
const apAutoApproveEl = document.getElementById("ap-auto-approve");
if (apAutoApproveEl) {
  apAutoApproveEl.addEventListener("change", async (e) => {
    const checked = e.target.checked;
    try {
      await api("/outreach/autopilot", {
        method: "PATCH",
        body: JSON.stringify({ auto_approve_clean: checked }),
      });
      toast(
        checked
          ? "Hands-free ON: clean verified CONTACT drafts will auto-approve and send in local morning windows."
          : "Auto-approve OFF: drafts wait for manual approval.",
        checked ? "ok" : "info"
      );
      loadOverview();
    } catch (err) {
      e.target.checked = !checked;
      toast(err.message, "err");
    }
  });
}
document.getElementById("btn-ap-run-now").addEventListener("click", async () => {
  openLoader({
    title: "Running Autonomous Cycle",
    stage: "Polling inbox, replenishing & dispatching",
    detail: "Checking replies, low campaigns & timezone windows",
    stages: ["Poll Inbox", "Replenish", "Dispatch Due"],
    percent: 25,
  });
  try {
    const res = await api("/outreach/autopilot/run-now", { method: "POST" });
    updateLoader({ percent: 100, isDone: true, stage: "Cycle Complete", detail: res.scheduler_note || "All done." });
    toast(`Autopilot cycle complete! Replenished ${res.campaigns_replenished}, sent ${res.scheduler_sent}.`, "ok");
    await loadOverview();
    setTimeout(closeLoader, 800);
  } catch (e) {
    closeLoader();
    toast(`Autopilot cycle failed: ${e.message}`, "err");
  }
});

// Leads quick pills
document.querySelectorAll("#lead-quick-pills button").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#lead-quick-pills button").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const p = btn.dataset.preset;
    state.leadActivePreset = p;
    state.leadTelemetryFilter = "";
    state.leadTelemetryLabel = "";
    document.getElementById("filter-lead-bucket").value = "";
    document.getElementById("filter-lead-status").value = "";
    document.getElementById("filter-lead-email").value = "";
    state.leadWhatsappOnly = p === "whatsapp";
    state.leadOpenedOnly = p === "opened";
    if (p === "hot") document.getElementById("filter-lead-bucket").value = "hot";
    if (p === "warm") document.getElementById("filter-lead-bucket").value = "warm";
    if (p === "needs_review") document.getElementById("filter-lead-bucket").value = "needs_review";
    if (p === "unreachable") document.getElementById("filter-lead-bucket").value = "unreachable";
    if (p === "skipped") document.getElementById("filter-lead-bucket").value = "skip";
    if (p === "has_email") document.getElementById("filter-lead-email").value = "true";
    if (p === "call_dm") document.getElementById("filter-lead-email").value = "false";
    if (p === "sent") document.getElementById("filter-lead-status").value = "sent";
    if (p === "replied") document.getElementById("filter-lead-status").value = "replied";
    if (p === "won") document.getElementById("filter-lead-status").value = "won";
    loadLeads();
  });
});
const btnLeadsLoadMore = document.getElementById("btn-leads-load-more");
if (btnLeadsLoadMore) {
  btnLeadsLoadMore.addEventListener("click", () => {
    btnLeadsLoadMore.disabled = true;
    btnLeadsLoadMore.textContent = "Loading…";
    loadLeads({ append: true });
  });
}
document.getElementById("filter-lead-q").addEventListener("input", () => {
  if (state.leadFilterTimer) clearTimeout(state.leadFilterTimer);
  state.leadFilterTimer = setTimeout(() => loadLeads(), 220);
});

document.getElementById("create-campaign-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const selectedCities = Array.from(state.selectedCityKeys);
  const selectedNiches = Array.from(state.selectedNicheKeys);
  if (!selectedCities.length || !selectedNiches.length) {
    toast("Tap at least one city and one niche first.", "err");
    return;
  }
  const dailyCap = Number(document.getElementById("camp-cap").value) || 15;
  const reviewMode = document.getElementById("camp-review").value === "true";

  try {
    let created = 0;
    for (const cityKey of selectedCities) {
      for (const nicheKey of selectedNiches) {
        await api("/campaigns", {
          method: "POST",
          body: JSON.stringify({
            city_preset_key: cityKey,
            niche_key: nicheKey,
            daily_cap: dailyCap,
            review_mode: reviewMode,
          }),
        });
        created += 1;
      }
    }
    toast(`Created ${created} campaign(s)!`, "ok");
    loadCampaigns();
    loadOverview();
  } catch (err) {
    toast(`Create failed: ${err.message}`, "err");
  }
});

document.querySelectorAll("#camp-region-pills button").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#camp-region-pills button").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.activeCityRegion = btn.dataset.region;
    document.getElementById("camp-city-filter").value = "";
    renderCityOptions("");
  });
});
const btnClearCities = document.getElementById("btn-clear-cities");
if (btnClearCities) {
  btnClearCities.addEventListener("click", () => {
    state.selectedCityKeys.clear();
    renderCityOptions(document.getElementById("camp-city-filter")?.value || "");
    updateCampaignPickerSummary();
  });
}
const btnClearNiches = document.getElementById("btn-clear-niches");
if (btnClearNiches) {
  btnClearNiches.addEventListener("click", () => {
    state.selectedNicheKeys.clear();
    renderNichePicker();
    updateCampaignPickerSummary();
  });
}

document.getElementById("btn-refresh-campaigns").addEventListener("click", loadCampaigns);
document.getElementById("btn-refresh-leads").addEventListener("click", loadLeads);

// Campaign Bulk Selection & Clear-Unapproved Controls
const campSelectAllEl = document.getElementById("camp-select-all");
if (campSelectAllEl) {
  campSelectAllEl.addEventListener("change", (e) => {
    const checked = e.target.checked;
    for (const c of state.campaigns) {
      if (checked) state.selectedCampaignIds.add(c.id);
      else state.selectedCampaignIds.delete(c.id);
      const row = document.getElementById(`camp-row-${c.id}`);
      if (row) {
        row.classList.toggle("row-selected", checked);
        const cb = row.querySelector('input[type="checkbox"]');
        if (cb) cb.checked = checked;
      }
    }
    updateCampaignBulkUI();
  });
}
const btnCampClearSel = document.getElementById("btn-camp-clear-selected");
if (btnCampClearSel) {
  btnCampClearSel.addEventListener("click", async () => {
    const ids = Array.from(state.selectedCampaignIds);
    if (!ids.length) return;
    if (!confirm(`Clear all UNAPPROVED leads & drafts in ${ids.length} selected campaign(s) so you can search fresh?\n\nEvery approved, active, replied, and sent outreach sequence will remain 100% protected.`)) return;
    try {
      const res = await api("/campaigns/bulk-action", {
        method: "POST",
        body: JSON.stringify({ action: "clear_unapproved", campaign_ids: ids }),
      });
      state.selectedCampaignIds.clear();
      toast(
        `Cleared ${res.unapproved_leads_cleared} unapproved lead(s) (${res.protected_leads_kept} approved/sent kept safe).`,
        "ok"
      );
      loadCampaigns();
      loadOverview();
    } catch (e) {
      toast(`Bulk clear failed: ${e.message}`, "err");
    }
  });
}
const btnCampDelSel = document.getElementById("btn-camp-delete-selected");
if (btnCampDelSel) {
  btnCampDelSel.addEventListener("click", async () => {
    const ids = Array.from(state.selectedCampaignIds);
    if (!ids.length) return;
    if (!confirm(`Delete ${ids.length} selected campaign(s)?\n\nAny campaign that has approved, active, or sent outreach sequences will automatically stay alive (only its unapproved leads will be cleared).`)) return;
    try {
      const res = await api("/campaigns/bulk-action", {
        method: "POST",
        body: JSON.stringify({ action: "delete_selected_safe", campaign_ids: ids }),
      });
      state.selectedCampaignIds.clear();
      toast(
        `Deleted ${res.campaigns_deleted} unapproved campaign(s), cleared ${res.unapproved_leads_cleared} unapproved lead(s)` +
          (res.campaigns_preserved_with_approved ? ` · preserved ${res.campaigns_preserved_with_approved} campaign(s) with approved/sent outreach!` : "!"),
        "ok"
      );
      loadCampaigns();
      loadOverview();
    } catch (e) {
      toast(`Bulk delete failed: ${e.message}`, "err");
    }
  });
}
const btnArchiveReset = document.getElementById("btn-archive-reset-campaigns");
if (btnArchiveReset) {
  btnArchiveReset.addEventListener("click", async () => {
    if (
      !confirm(
        "Create a FULL recoverable backup (JSON file + database archive), clear all stale active/queued campaigns, and pause sending so you can start completely fresh?\n\nALL sent emails, replies, outreach history, suppression list, API keys, and settings are preserved safely."
      )
    ) {
      return;
    }
    try {
      const res = await api("/campaigns/archive-and-reset?pause_sending=true", {
        method: "POST",
      });
      state.selectedCampaignIds.clear();
      toast(
        `Archive #${res.archive_id} saved! Cleared ${res.stale_leads_cleared} stale lead(s), preserved ${res.historical_leads_preserved} contacted lead(s) & paused sending.`,
        "ok"
      );
      await Promise.all([loadCampaigns(), loadOverview()]);
    } catch (e) {
      toast(`Archive & reset failed: ${e.message}`, "err");
    }
  });
}
const btnClearAllUnapprovedCamps = document.getElementById("btn-clear-all-unapproved-campaigns");
if (btnClearAllUnapprovedCamps) {
  btnClearAllUnapprovedCamps.addEventListener("click", async () => {
    if (!confirm("Clear ALL unapproved leads, drafts, and empty unapproved campaigns across the engine so you can run fresh searches?\n\nAll approved, active, replied, and already-sent sequences stay 100% protected and continue sending on schedule.")) return;
    try {
      const res = await api("/campaigns/bulk-action", {
        method: "POST",
        body: JSON.stringify({ action: "delete_unapproved_campaigns" }),
      });
      state.selectedCampaignIds.clear();
      toast(
        `Cleaned up ${res.unapproved_leads_cleared} unapproved lead(s) & ${res.campaigns_deleted} unapproved campaign(s) · ${res.protected_leads_kept} approved/sent outreach sequence(s) untouched!`,
        "ok"
      );
      loadCampaigns();
      loadOverview();
    } catch (e) {
      toast(`Clear all failed: ${e.message}`, "err");
    }
  });
}

// Lead Explorer Bulk Selection & Clear / Delete Controls
const leadSelectAllEl = document.getElementById("lead-select-all");
if (leadSelectAllEl) {
  leadSelectAllEl.addEventListener("change", (e) => {
    const checked = e.target.checked;
    for (const l of state.visibleLeads || []) {
      if (l.is_protected) continue;
      if (checked) state.selectedLeadIds.add(l.id);
      else state.selectedLeadIds.delete(l.id);
      const row = document.getElementById(`lead-row-${l.id}`);
      if (row) {
        row.classList.toggle("row-selected", checked);
        const cb = row.querySelector('input[type="checkbox"]');
        if (cb && !cb.disabled) cb.checked = checked;
      }
    }
    updateLeadBulkUI();
  });
}
const btnLeadClearSel = document.getElementById("btn-lead-clear-selected");
if (btnLeadClearSel) {
  btnLeadClearSel.addEventListener("click", async () => {
    const ids = Array.from(state.selectedLeadIds);
    if (!ids.length) return;
    if (!confirm(`Clear ${ids.length} selected unapproved lead(s) without blocking them (so future searches can re-fetch them fresh)?`)) return;
    btnLeadClearSel.disabled = true;
    try {
      const res = await api("/leads/bulk-action", {
        method: "POST",
        body: JSON.stringify({
          lead_ids: ids,
          action: "clear_allow_research",
          protect_approved_and_sent: true,
        }),
      });
      state.selectedLeadIds.clear();
      const navLeads = document.getElementById("nav-leads-count");
      if (navLeads && res.deleted) {
        navLeads.textContent = String(Math.max(0, (Number(navLeads.textContent) || 0) - res.deleted));
      }
      toast(
        `Cleared ${res.deleted} lead(s) for fresh re-search` +
          (res.protected_skipped ? ` (${res.protected_skipped} approved/sent protected)` : ""),
        "ok"
      );
      await Promise.all([loadLeads(), loadCampaigns(), loadOverview()]);
    } catch (e) {
      toast(`Bulk clear failed: ${e.message}`, "err");
      updateLeadBulkUI();
    }
  });
}
const btnLeadDelSel = document.getElementById("btn-lead-delete-selected");
if (btnLeadDelSel) {
  btnLeadDelSel.addEventListener("click", async () => {
    const ids = Array.from(state.selectedLeadIds);
    if (!ids.length) return;
    if (!confirm(`Permanently delete & block ${ids.length} selected unapproved lead(s) so they never appear again?`)) return;
    btnLeadDelSel.disabled = true;
    try {
      const res = await api("/leads/bulk-action", {
        method: "POST",
        body: JSON.stringify({
          lead_ids: ids,
          action: "delete_and_block",
          protect_approved_and_sent: true,
        }),
      });
      state.selectedLeadIds.clear();
      const navLeads = document.getElementById("nav-leads-count");
      if (navLeads && res.deleted) {
        navLeads.textContent = String(Math.max(0, (Number(navLeads.textContent) || 0) - res.deleted));
      }
      toast(
        `Deleted & permanently blocked ${res.deleted} lead(s)` +
          (res.protected_skipped ? ` (${res.protected_skipped} approved/sent protected)` : ""),
        "ok"
      );
      await Promise.all([loadLeads(), loadCampaigns(), loadOverview()]);
    } catch (e) {
      toast(`Bulk delete failed: ${e.message}`, "err");
      updateLeadBulkUI();
    }
  });
}
document.getElementById("btn-refresh-drafts").addEventListener("click", loadDrafts);
document.getElementById("filter-draft-state").addEventListener("change", loadDrafts);
document.getElementById("filter-draft-q").addEventListener("input", renderDrafts);
document.getElementById("filter-draft-situation").addEventListener("change", renderDrafts);
document.getElementById("camp-city-filter").addEventListener("input", (e) => renderCityOptions(e.target.value));
document.querySelectorAll("#draft-state-pills button").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#draft-state-pills button").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById("filter-draft-state").value = btn.dataset.state;
    loadDrafts();
  });
});
const btnPushTgDrafts = document.getElementById("btn-push-telegram-drafts");
if (btnPushTgDrafts) {
  btnPushTgDrafts.addEventListener("click", async () => {
    btnPushTgDrafts.disabled = true;
    try {
      const res = await api("/telegram/push-drafts?force_resend=true", { method: "POST" });
      toast(
        res.pushed > 0
          ? `📲 Sent ${res.pushed} draft(s) to your Telegram HUD! Tap Approve, Edit, or Send Now on your phone.`
          : "No waiting unapproved drafts to send right now.",
        res.pushed > 0 ? "ok" : "info"
      );
    } catch (e) {
      toast(`Telegram push failed: ${e.message}`, "err");
    } finally {
      btnPushTgDrafts.disabled = false;
    }
  });
}
document.getElementById("btn-approve-all-drafts").addEventListener("click", async () => {
  if (!confirm("Approve all clean Draft sequences (passes lint, no risk warnings)?")) return;
  try {
    const res = await api("/sequences/approve-all-drafts", { method: "POST" });
    toast(
      `Approved ${res.approved} clean draft(s)` +
        (res.skipped_flagged ? ` · skipped ${res.skipped_flagged} flagged` : "") +
        (res.skipped_lint ? ` · skipped ${res.skipped_lint} lint warnings` : ""),
      res.approved > 0 ? "ok" : "info"
    );
    loadDrafts();
    loadOverview();
  } catch (e) {
    toast(`Bulk approve failed: ${e.message}`, "err");
  }
});
document.getElementById("draft-select-all").addEventListener("change", (e) => {
  const visible = getVisibleDrafts();
  for (const seq of visible) {
    if (e.target.checked) state.selectedDraftIds.add(seq.id);
    else state.selectedDraftIds.delete(seq.id);
  }
  renderDrafts();
});
document.getElementById("btn-select-flagged").addEventListener("click", () => {
  const visible = getVisibleDrafts();
  let matched = 0;
  for (const seq of visible) {
    const isFlagged = (seq.quality_flags || []).some((fl) => fl.level === "danger");
    const isSkip = seq.outreach_brief && seq.outreach_brief.recommendation === "SKIP";
    if (isFlagged || isSkip) {
      state.selectedDraftIds.add(seq.id);
      matched += 1;
    }
  }
  renderDrafts();
  toast(matched ? `Selected ${matched} flagged / SKIP sequence(s).` : "No flagged or SKIP sequences in view.", matched ? "info" : "ok");
});
document.getElementById("btn-bulk-approve").addEventListener("click", async () => {
  const ids = Array.from(state.selectedDraftIds);
  if (!ids.length) return;
  try {
    const res = await api("/sequences/bulk-approve", {
      method: "POST",
      body: JSON.stringify({ sequence_ids: ids }),
    });
    state.selectedDraftIds.clear();
    toast(
      `Approved ${res.approved} sequence(s)` + (res.skipped ? ` · skipped ${res.skipped}` : ""),
      res.approved > 0 ? "ok" : "info"
    );
    loadDrafts();
    loadOverview();
  } catch (e) {
    toast(`Bulk approve failed: ${e.message}`, "err");
  }
});
const btnBulkSuppress = document.getElementById("btn-bulk-suppress");
if (btnBulkSuppress) {
  btnBulkSuppress.addEventListener("click", async () => {
    const ids = Array.from(state.selectedDraftIds);
    if (!ids.length) return;
    if (!confirm(`Suppress & permanently block ${ids.length} checked prospect(s) so they are never emailed again?`)) return;
    try {
      const res = await api("/sequences/bulk-suppress", {
        method: "POST",
        body: JSON.stringify({ sequence_ids: ids }),
      });
      state.selectedDraftIds.clear();
      toast(`Suppressed ${res.suppressed} contact/domain(s) and closed ${res.discarded} sequence(s).`, "ok");
      loadDrafts();
      loadSuppression();
      loadOverview();
    } catch (e) {
      toast(`Bulk suppress failed: ${e.message}`, "err");
    }
  });
}
document.getElementById("btn-bulk-delete").addEventListener("click", async () => {
  const ids = Array.from(state.selectedDraftIds);
  if (!ids.length) return;
  if (!confirm(`Permanently DELETE ${ids.length} selected sequence(s) and mark their leads skipped?`)) return;
  try {
    const res = await api("/sequences/bulk-discard", {
      method: "POST",
      body: JSON.stringify({ sequence_ids: ids, delete_permanently: true }),
    });
    state.selectedDraftIds.clear();
    toast(`Deleted ${res.deleted} irrelevant sequence(s) and marked leads skipped.`, "ok");
    loadDrafts();
    loadOverview();
  } catch (e) {
    toast(`Bulk delete failed: ${e.message}`, "err");
  }
});
document.getElementById("filter-inbox-sentiment").addEventListener("change", loadInbox);

["filter-lead-campaign", "filter-lead-bucket", "filter-lead-status", "filter-lead-email"].forEach((id) => {
  document.getElementById(id).addEventListener("change", loadLeads);
});

document.getElementById("btn-close-drawer").addEventListener("click", () => {
  document.getElementById("lead-drawer-backdrop").classList.remove("open");
});
document.getElementById("lead-drawer-backdrop").addEventListener("click", (e) => {
  if (e.target.id === "lead-drawer-backdrop") e.currentTarget.classList.remove("open");
});

document.getElementById("btn-toggle-pause").addEventListener("click", async () => {
  const paused = !(state.overview && state.overview.status.global_pause);
  try {
    await api("/settings/runtime", { method: "PATCH", body: JSON.stringify({ global_pause: paused }) });
    toast(paused ? "Global pause enabled." : "Sending resumed.", paused ? "info" : "ok");
    loadOverview();
  } catch (e) {
    toast(e.message, "err");
  }
});

document.getElementById("btn-run-tick").addEventListener("click", async () => {
  openLoader({ title: "Running Scheduler Tick", stage: "Checking timezone windows & caps", detail: "Claiming due sequences safely", percent: 45 });
  try {
    const res = await api("/outreach/tick", { method: "POST", body: JSON.stringify({ max_to_send: 1, ignore_time_window: false }) });
    const msg = res.paused
      ? `Scheduler paused: ${res.pause_reason}`
      : res.sent > 0
        ? `Sent ${res.sent} email! (${res.sent_today}/${res.daily_cap} today)`
        : res.skipped_window > 0
          ? `${res.skipped_window} approved email(s) are waiting for their morning window (8:30–11:30 AM local). Open Approval Queue → Approved to send now.`
          : `Nothing due right now (${res.sent_today}/${res.daily_cap} today).`;
    updateLoader({ percent: 100, stage: "Done", detail: msg });
    toast(msg, res.sent > 0 ? "ok" : "info");
    await loadOverview();
    setTimeout(closeLoader, 600);
  } catch (e) {
    closeLoader();
    toast(`Tick failed: ${e.message}`, "err");
  }
});

async function pollInboxBtn() {
  openLoader({ title: "Polling Mailbox", stage: "Checking replies, opt-outs & bounces", detail: "Connecting via IMAP", percent: 45 });
  try {
    const res = await api("/outreach/poll-inbox", { method: "POST" });
    updateLoader({ percent: 100, stage: "Done", detail: `${res.replies_matched} replies · ${res.bounces_processed} bounces` });
    toast(`Inbox polled: fetched=${res.fetched}, replies=${res.replies_matched}, bounces=${res.bounces_processed}`, "ok");
    await loadOverview();
    if (state.view === "inbox") await loadInbox();
    setTimeout(closeLoader, 450);
  } catch (e) {
    closeLoader();
    toast(`Poll failed: ${e.message}`, "err");
  }
}
document.getElementById("btn-poll-inbox").addEventListener("click", pollInboxBtn);
document.getElementById("btn-inbox-poll-now").addEventListener("click", pollInboxBtn);

document.getElementById("btn-save-settings").addEventListener("click", async () => {
  try {
    await api("/settings/runtime", {
      method: "PATCH",
      body: JSON.stringify({
        dry_run: document.getElementById("set-dry-run").checked,
        review_mode: document.getElementById("set-review-mode").checked,
        global_pause: document.getElementById("set-global-pause").checked,
        open_tracking_mode: document.getElementById("set-open-tracking-mode")?.value || "off",
        offer_summary: document.getElementById("set-offer-summary")?.value.trim() || "",
        daily_cap: Number(document.getElementById("set-daily-cap").value) || 15,
      }),
    });
    toast("Safety controls saved.", "ok");
    loadSettings();
    loadOverview();
  } catch (e) {
    toast(`Save failed: ${e.message}`, "err");
  }
});

document.getElementById("btn-reset-cb").addEventListener("click", async () => {
  try {
    await api("/settings/runtime", { method: "PATCH", body: JSON.stringify({ reset_circuit_breaker: true }) });
    toast("Circuit breaker reset.", "ok");
    loadSettings();
    loadOverview();
  } catch (e) {
    toast(e.message, "err");
  }
});

document.getElementById("btn-test-conn").addEventListener("click", async () => {
  const out = document.getElementById("diag-output");
  openLoader({ title: "Testing Gmail Connection", stage: "Checking SMTP & IMAP login", detail: "Verifying App Password auth", percent: 50 });
  try {
    const res = await api("/mail/test-connection", { method: "POST" });
    out.textContent = JSON.stringify(res, null, 2);
    setRingPercent(100);
    setTimeout(closeLoader, 300);
    toast(res.ok ? "Gmail connection OK!" : "Connection failed — check output.", res.ok ? "ok" : "err");
  } catch (e) {
    closeLoader();
    out.textContent = e.message;
  }
});

document.getElementById("btn-send-test").addEventListener("click", async () => {
  const out = document.getElementById("diag-output");
  openLoader({ title: "Running Mail Self-Test", stage: "Dispatching test email to yourself", detail: "Respecting DRY_RUN safety", percent: 55 });
  try {
    const res = await api("/mail/send-test", { method: "POST" });
    out.textContent = JSON.stringify(res, null, 2);
    setRingPercent(100);
    setTimeout(closeLoader, 300);
    toast(res.success ? (res.dry_run ? "Dry-run self-test passed!" : "Real test email sent to your inbox!") : "Self-test failed.", res.success ? "ok" : "err");
  } catch (e) {
    closeLoader();
    out.textContent = e.message;
  }
});

const seedForm = document.getElementById("seed-test-form");
if (seedForm) {
  seedForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const out = document.getElementById("diag-output");
    const seedEmail = document.getElementById("seed-test-email").value.trim();
    const withPixel = document.getElementById("seed-test-pixel").checked;
    openLoader({
      title: "Sending Inbox Placement Seed Check…",
      stage: `Sending realistic sample email to ${seedEmail}`,
      detail: withPixel ? "With 1x1 open-tracking pixel" : "100% pure plain text",
      percent: 55,
    });
    try {
      const res = await api("/mail/deliverability-check", {
        method: "POST",
        body: JSON.stringify({ seed_email: seedEmail, include_open_pixel: withPixel }),
      });
      setRingPercent(100);
      setTimeout(closeLoader, 350);
      out.textContent = JSON.stringify(res, null, 2);
      toast(
        res.success
          ? `Seed email sent to ${res.to}! Open that inbox and confirm it landed in Primary.`
          : `Seed check failed: ${res.error}`,
        res.success ? "ok" : "err"
      );
    } catch (err) {
      closeLoader();
      out.textContent = err.message;
      toast(`Seed test failed: ${err.message}`, "err");
    }
  });
}

document.getElementById("suppression-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/suppression", {
      method: "POST",
      body: JSON.stringify({
        value: document.getElementById("sup-value").value,
        entry_type: document.getElementById("sup-type").value,
        reason: "manual",
      }),
    });
    document.getElementById("sup-value").value = "";
    toast("Added to global suppression list.", "ok");
    loadSettings();
  } catch (err) {
    toast(`Add failed: ${err.message}`, "err");
  }
});

document.getElementById("mail-creds-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const out = document.getElementById("diag-output");
  openLoader({
    title: "Connecting Gmail…",
    stage: "Saving encrypted credentials & verifying SMTP/IMAP",
    detail: "Testing login to smtp.gmail.com and imap.gmail.com",
    percent: 45,
  });
  try {
    const res = await api("/settings/mail-credentials", {
      method: "POST",
      body: JSON.stringify({
        sender_email: document.getElementById("mc-email").value.trim(),
        sender_name: document.getElementById("mc-name").value.trim(),
        sender_title: document.getElementById("mc-title").value.trim(),
        sender_portfolio_url: document.getElementById("mc-portfolio").value.trim(),
        smtp_password: document.getElementById("mc-password").value.trim(),
        test_connection: true,
      }),
    });
    setRingPercent(100);
    setTimeout(closeLoader, 350);
    document.getElementById("mc-password").value = "";
    const ok = res.connection && res.connection.ok;
    out.textContent = ok
      ? `✅ Connected ${res.sender_email}! SMTP & IMAP verified cleanly.\nSafe ceiling: ${res.hard_daily_ceiling}/day.`
      : `Saved ${res.sender_email}, but login test failed:\n${(res.connection && res.connection.error) || "Unknown error"}`;
    toast(ok ? "Gmail connected & verified!" : "Saved, but Gmail rejected login — check your App Password.", ok ? "ok" : "err");
    loadSettings();
    loadOverview();
  } catch (err) {
    closeLoader();
    out.textContent = err.message;
    toast(`Connect failed: ${err.message}`, "err");
  }
});

document.getElementById("search-api-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const res = await api("/settings/search-api", {
      method: "POST",
      body: JSON.stringify({
        provider: document.getElementById("sa-provider").value,
        api_key: document.getElementById("sa-key").value.trim(),
        search_engine_id: document.getElementById("sa-cx").value.trim(),
      }),
    });
    document.getElementById("sa-key").value = "";
    toast(
      res.configured ? `Automatic ${res.provider} search enrichment enabled!` : "Search API updated.",
      "ok"
    );
    loadOverview();
  } catch (err) {
    toast(`Search API save failed: ${err.message}`, "err");
  }
});

const tgForm = document.getElementById("telegram-config-form");
if (tgForm) {
  tgForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const out = document.getElementById("tg-status-out");
    const token = document.getElementById("tg-bot-token").value.trim();
    openLoader({
      title: "Connecting Telegram Bot…",
      stage: "Detecting your private chat ID",
      detail: "Checking @client_finder101_bot updates & sending test alert",
      percent: 55,
    });
    try {
      const res = await api("/settings/telegram", {
        method: "POST",
        body: JSON.stringify({ bot_token: token, auto_detect: true, send_test: true }),
      });
      setRingPercent(100);
      setTimeout(closeLoader, 350);
      document.getElementById("tg-bot-token").value = "";
      if (res.test_sent) {
        out.textContent = `✅ Connected to @${res.bot_username || "client_finder101_bot"} (chat_id: ${res.chat_id}) — test alert sent to your phone!`;
        toast("Telegram connected — check your phone!", "ok");
      } else if (res.chat_id) {
        out.textContent = `✅ Chat linked (${res.chat_id}), test alert skipped or failed.`;
        toast("Telegram chat linked!", "ok");
      } else {
        out.textContent = `⏳ ${res.error || "Open @client_finder101_bot on Telegram, tap Start, then click Detect again."}`;
        toast("Tap /start on @client_finder101_bot first, then retry!", "info");
      }
      loadSettings();
    } catch (err) {
      closeLoader();
      out.textContent = `❌ Telegram error: ${err.message}`;
      toast(`Telegram error: ${err.message}`, "err");
    }
  });
}

const btnSyncSave = document.getElementById("btn-sync-save");
if (btnSyncSave) {
  btnSyncSave.addEventListener("click", async () => {
    const cloudUrl = document.getElementById("sync-cloud-url").value.trim();
    const password = document.getElementById("sync-cloud-pw").value.trim();
    const autoEnabled = document.getElementById("sync-auto-enabled").checked;
    const out = document.getElementById("sync-status-out");
    try {
      const res = await api("/settings/cloud-sync", {
        method: "POST",
        body: JSON.stringify({
          cloud_url: cloudUrl,
          password,
          auto_sync_enabled: autoEnabled,
        }),
      });
      out.textContent = res.autopilot_auto_sync && res.cloud_sync_configured
        ? `✅ Auto-Sync SAVED & ACTIVE with ${res.cloud_sync_url} (60s background sync + PC startup pull)!`
        : "Auto-Sync settings saved.";
      toast("Auto-Sync configuration saved!", "ok");
      loadSettings();
    } catch (err) {
      out.textContent = `❌ Save failed: ${err.message}`;
      toast(`Save failed: ${err.message}`, "err");
    }
  });
}

const btnSyncPush = document.getElementById("btn-sync-push");
if (btnSyncPush) {
  btnSyncPush.addEventListener("click", async () => {
    const cloudUrl = document.getElementById("sync-cloud-url").value.trim();
    const password = document.getElementById("sync-cloud-pw").value.trim();
    const pauseLocal = document.getElementById("sync-pause-local").checked;
    const out = document.getElementById("sync-status-out");
    if (!cloudUrl) {
      toast("Enter your Render cloud URL first.", "err");
      return;
    }
    openLoader({
      title: "Syncing PC Data to Cloud…",
      stage: "Exporting & uploading campaigns, leads, and sequences",
      detail: cloudUrl,
      percent: 45,
    });
    try {
      const res = await api("/sync/push-to-cloud", {
        method: "POST",
        body: JSON.stringify({
          cloud_url: cloudUrl,
          password,
          sync_settings: true,
          pause_local_after_push: pauseLocal,
        }),
      });
      setRingPercent(100);
      setTimeout(closeLoader, 400);
      const st = (res.remote_result && res.remote_result.stats) || {};
      out.textContent =
        `✅ Pushed to ${res.cloud_url}!\n` +
        `Sent ${res.pushed_campaigns} campaigns & ${res.pushed_leads} leads.\n` +
        `Cloud added: ${st.campaigns_added ?? 0} campaigns, ${st.leads_added ?? 0} leads, ` +
        `${st.contacts_added ?? 0} contacts, ${st.sequences_synced ?? 0} sequences.` +
        (pauseLocal ? "\nLocal Mac Autopilot paused so Cloud handles sending cleanly." : "");
      toast("All PC data synced to Cloud!", "ok");
      loadOverview();
    } catch (err) {
      closeLoader();
      out.textContent = `❌ Push failed: ${err.message}`;
      toast(`Push failed: ${err.message}`, "err");
    }
  });
}

const btnSyncPull = document.getElementById("btn-sync-pull");
if (btnSyncPull) {
  btnSyncPull.addEventListener("click", async () => {
    const cloudUrl = document.getElementById("sync-cloud-url").value.trim();
    const password = document.getElementById("sync-cloud-pw").value.trim();
    const out = document.getElementById("sync-status-out");
    if (!cloudUrl) {
      toast("Enter your Render cloud URL first.", "err");
      return;
    }
    openLoader({
      title: "Pulling Cloud Data to PC…",
      stage: "Downloading remote leads, replies & sent emails",
      detail: cloudUrl,
      percent: 45,
    });
    try {
      const res = await api("/sync/pull-from-cloud", {
        method: "POST",
        body: JSON.stringify({ cloud_url: cloudUrl, password }),
      });
      setRingPercent(100);
      setTimeout(closeLoader, 400);
      const st = res.local_result || {};
      out.textContent =
        `✅ Pulled from ${res.cloud_url}!\n` +
        `Merged: +${st.campaigns_added ?? 0} campaigns, +${st.leads_added ?? 0} leads, ` +
        `${st.leads_updated ?? 0} updated, ${st.sequences_synced ?? 0} sequences synced.`;
      toast("Pulled latest cloud data to PC!", "ok");
      loadOverview();
    } catch (err) {
      closeLoader();
      out.textContent = `❌ Pull failed: ${err.message}`;
      toast(`Pull failed: ${err.message}`, "err");
    }
  });
}

document.getElementById("llm-config-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const out = document.getElementById("llm-status-out");
  const provider = document.getElementById("llm-provider").value;
  const model = document.getElementById("llm-model").value;
  const apiKey = document.getElementById("llm-api-key").value.trim();
  openLoader({
    title: "Connecting Google Gemini…",
    stage: `Testing ${model}`,
    detail: "Saving key securely into local .env & running live check",
    percent: 55,
  });
  try {
    const res = await api("/settings/llm", {
      method: "POST",
      body: JSON.stringify({ provider, api_key: apiKey, model, test_connection: true }),
    });
    setRingPercent(100);
    setTimeout(closeLoader, 350);
    document.getElementById("llm-api-key").value = "";
    const ok = res.test && res.test.ok;
    out.textContent = ok
      ? `✅ ${provider.toUpperCase()} connected (${res.model})! Reply: ${res.test.reply || "OK"}`
      : `Saved ${provider}, but verification failed:\n${(res.test && res.test.error) || "Check API key"}`;
    toast(ok ? `Gemini (${res.model}) connected & verified!` : "Gemini key test failed — see status box.", ok ? "ok" : "err");
    loadOverview();
    loadSettings();
  } catch (err) {
    closeLoader();
    out.textContent = err.message;
    toast(`Gemini save failed: ${err.message}`, "err");
  }
});

document.getElementById("btn-regen-all-gemini").addEventListener("click", async () => {
  if (!confirm("Regenerate all open Draft & Approved sequences using your active copywriter (Gemini)?")) return;
  openLoader({
    title: "Rewriting Open Drafts…",
    stage: "Generating bespoke human emails",
    detail: "Running linter & updating unsent sequences",
    percent: 40,
  });
  try {
    const res = await api("/drafts/regenerate-all-open", { method: "POST" });
    setRingPercent(100);
    setTimeout(closeLoader, 450);
    toast(
      `Rewrote ${res.regenerated} sequence(s) via ${res.llm_provider.toUpperCase()}` +
        (res.used_fallback ? ` (${res.used_fallback} fell back to template)` : "") +
        "!",
      "ok"
    );
    loadOverview();
  } catch (err) {
    closeLoader();
    toast(`Regenerate failed: ${err.message}`, "err");
  }
});

document.getElementById("places-config-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const out = document.getElementById("places-status-out");
  const apiKey = document.getElementById("places-api-key").value.trim();
  openLoader({
    title: "Testing Google Places API…",
    stage: "Verifying Places Text Search",
    detail: "Saving key into local .env",
    percent: 55,
  });
  try {
    const res = await api("/settings/google-places", {
      method: "POST",
      body: JSON.stringify({ api_key: apiKey, test_connection: true }),
    });
    setRingPercent(100);
    setTimeout(closeLoader, 350);
    document.getElementById("places-api-key").value = "";
    const ok = res.test && res.test.ok;
    out.textContent = !res.configured
      ? "Google Places key cleared (Brave Search snippet fallback active if configured)."
      : ok
        ? "✅ Google Places API (New) verified! Click ★ Reviews on any campaign to enrich ratings."
        : `Saved key, but Places test failed:\n${(res.test && res.test.error) || "Check Places API (New) is enabled in Google Cloud."}`;
    toast(ok ? "Google Places API verified!" : "Places API check failed — see status box.", ok ? "ok" : "err");
    loadOverview();
    loadSettings();
  } catch (err) {
    closeLoader();
    out.textContent = err.message;
    toast(`Places save failed: ${err.message}`, "err");
  }
});

/* ---------- ALWAYS-ON SILENT LIVE SYNC (12s HEARTBEAT) ---------- */
let liveSyncBusy = false;
function isUserActivelyEditingOrSelecting() {
  const el = document.activeElement;
  if (el && ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName)) return true;
  if (document.getElementById("loader-overlay")?.classList.contains("open")) return true;
  if (document.getElementById("lead-drawer-backdrop")?.classList.contains("open")) return true;
  if (
    state.selectedCampaignIds.size > 0 ||
    state.selectedLeadIds.size > 0 ||
    state.selectedDraftIds.size > 0
  ) {
    return true;
  }
  return false;
}

function startLiveDashboardSync() {
  setInterval(async () => {
    if (document.visibilityState !== "visible" || liveSyncBusy) return;
    if (isUserActivelyEditingOrSelecting()) return;
    liveSyncBusy = true;
    try {
      await loadOverview();
      if (state.view === "campaigns") await loadCampaigns();
      else if (state.view === "leads") await loadLeads();
      else if (state.view === "drafts") await loadDrafts();
      else if (state.view === "inbox") await loadInbox();
    } catch {
      // Silent background refresh — never interrupt user with transient toasts
    } finally {
      liveSyncBusy = false;
    }
  }, 12000);
}

/* ---------- BOOT WITH LIVE 0% -> 100% SPLASH ---------- */
(async function init() {
  openLoader({
    title: "Starting Mhide Outreach…",
    stage: "Loading international presets",
    detail: "95 cities across 46 countries & 14 niches",
    stages: ["Presets", "Database", "Dashboard"],
    percent: 18,
  });
  await loadPresets();
  updateLoader({ percent: 58, stage: "Syncing live pipeline metrics", detail: "Fetching funnel, warm-up & Autopilot status", stageIndex: 1 });
  await loadOverview();
  updateLoader({ percent: 88, stage: "Preparing campaigns", detail: "Ready for international client acquisition", stageIndex: 2 });
  await loadCampaigns();
  updateLoader({ percent: 100, stage: "Ready", detail: "All systems online", stageIndex: 2, isDone: true });
  setTimeout(closeLoader, 420);
  startLiveDashboardSync();
})();
