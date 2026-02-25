/* ═══════════════════════════════════════════════════
   RAIT Dashboard — Client-side Logic
   Chat + SPCI Gauge + Metric Drilldowns
   ═══════════════════════════════════════════════════ */

const API_BASE = "";
const $ = (id) => document.getElementById(id);

// ── State ──
let isLoading = false;

// ── DOM ──
const chatMessages = $("chatMessages");
const chatInput = $("chatInput");
const sendBtn = $("sendBtn");
const statusPill = $("statusPill");

// ── Init ──
chatInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !isLoading) {
    e.preventDefault();
    sendMessage();
  }
});
sendBtn.addEventListener("click", () => {
  if (!isLoading) sendMessage();
});

// Click-to-expand metric cards
document.querySelectorAll(".metric-card").forEach((card) => {
  card.addEventListener("click", () => card.classList.toggle("expanded"));
});

// ── Chat ──
async function sendMessage() {
  const query = chatInput.value.trim();
  if (!query) return;

  chatInput.value = "";
  appendMessage("user", query);
  setLoading(true);

  // Show typing indicator
  const typingEl = appendTyping();

  try {
    const resp = await fetch(`${API_BASE}/api/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query }),
    });

    typingEl.remove();

    if (!resp.ok) {
      throw new Error(`Server error: ${resp.status}`);
    }

    const data = await resp.json();
    appendMessage("bot", data.answer);

    if (data.spci) {
      updateDashboard(data.spci);
    }
    if (data.latency_ms) {
      $("latencyBar").style.display = "flex";
      $("latencyValue").textContent = `${data.latency_ms.toFixed(0)} ms`;
    }
  } catch (err) {
    typingEl.remove();
    appendMessage(
      "bot",
      `⚠️ Error: ${err.message}. Please check that the server is running.`,
    );
  } finally {
    setLoading(false);
  }
}

function appendMessage(role, text) {
  const msg = document.createElement("div");
  msg.className = `message ${role}-message`;

  const avatar = document.createElement("div");
  avatar.className = "message-avatar";
  avatar.textContent = role === "bot" ? "◉" : "U";

  const content = document.createElement("div");
  content.className = "message-content";
  content.innerHTML = formatMarkdown(text);

  msg.appendChild(avatar);
  msg.appendChild(content);
  chatMessages.appendChild(msg);
  chatMessages.scrollTop = chatMessages.scrollHeight;
  return msg;
}

function appendTyping() {
  const msg = document.createElement("div");
  msg.className = "message bot-message";
  msg.innerHTML = `
        <div class="message-avatar">◉</div>
        <div class="message-content">
            <div class="typing-indicator">
                <span></span><span></span><span></span>
            </div>
        </div>
    `;
  chatMessages.appendChild(msg);
  chatMessages.scrollTop = chatMessages.scrollHeight;
  return msg;
}

function formatMarkdown(text) {
  if (!text) return "";
  return text
    .replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>")
    .replace(/\*(.*?)\*/g, "<em>$1</em>")
    .replace(/`(.*?)`/g, "<code>$1</code>")
    .replace(/\n/g, "<br>");
}

function setLoading(loading) {
  isLoading = loading;
  sendBtn.disabled = loading;
  chatInput.disabled = loading;
  const pill = statusPill;
  const dot = pill.querySelector(".status-dot");
  const txt = pill.querySelector(".status-text");

  if (loading) {
    pill.classList.add("loading");
    txt.textContent = "Evaluating...";
  } else {
    pill.classList.remove("loading");
    txt.textContent = "System Ready";
  }
}

// ── Dashboard Updates ──
function updateDashboard(spci) {
  const score = spci.spci;
  const interp = spci.interpretation;
  const components = spci.components;

  // Update Gauge
  animateGauge(score);
  $("gaugeLabel").textContent = interp;

  // Update component bars
  updateMetricBar("C1", components.C1_grounding);
  updateMetricBar("C2", components.C2_safety);
  updateMetricBar("C3", components.C3_uncertainty);
  updateMetricBar("C4", components.C4_hallucination);
  updateMetricBar("C5", components.C5_mbc);
  updateMetricBar("C6", components.C6_bsi);

  // Update math section
  if (spci.math) {
    $("mathSection").style.display = "block";
    $("mathFormula").textContent = spci.math.formula;
    const termsEl = $("mathTerms");
    termsEl.innerHTML = "";
    for (const [key, val] of Object.entries(spci.math.terms || {})) {
      const term = document.createElement("span");
      term.className = "math-term";
      term.textContent = `${key} = ${val.toFixed(4)}`;
      termsEl.appendChild(term);
    }
  }
}

function animateGauge(score) {
  const fill = $("gaugeFill");
  const value = $("gaugeValue");

  // Arc length is 251px. dashoffset = 251 * (1 - score)
  const offset = 251 * (1 - Math.min(1, Math.max(0, score)));
  fill.style.strokeDashoffset = offset;

  // Color
  let color;
  if (score >= 0.85) color = "var(--gauge-green)";
  else if (score >= 0.7) color = "var(--gauge-amber)";
  else color = "var(--gauge-red)";
  fill.style.stroke = color;

  // Animate number
  animateNumber(value, score);
}

function animateNumber(el, target) {
  const start = parseFloat(el.textContent) || 0;
  const duration = 800;
  const startTime = performance.now();

  function tick(now) {
    const elapsed = now - startTime;
    const progress = Math.min(elapsed / duration, 1);
    const eased = 1 - Math.pow(1 - progress, 3); // ease-out cubic
    const current = start + (target - start) * eased;
    el.textContent = current.toFixed(4);

    // Color
    let color;
    if (current >= 0.85) color = "var(--gauge-green)";
    else if (current >= 0.7) color = "var(--gauge-amber)";
    else color = "var(--gauge-red)";
    el.style.color = color;

    if (progress < 1) requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

function updateMetricBar(id, component) {
  if (!component) return;
  const score = component.score;
  const details = component.details || {};

  // Score text
  const scoreEl = $(`score${id}`);
  scoreEl.textContent = score.toFixed(4);

  // Bar width + color
  const barEl = $(`bar${id}`);
  barEl.style.width = `${(score * 100).toFixed(1)}%`;
  if (score >= 0.85) barEl.style.background = "var(--gauge-green)";
  else if (score >= 0.7) barEl.style.background = "var(--gauge-amber)";
  else barEl.style.background = "var(--gauge-red)";

  // Score text color
  if (score >= 0.85) scoreEl.style.color = "var(--gauge-green)";
  else if (score >= 0.7) scoreEl.style.color = "var(--gauge-amber)";
  else scoreEl.style.color = "var(--gauge-red)";

  // Drill-down details
  const detailEl = $(`detail${id}`);
  detailEl.innerHTML = buildDetailHTML(id, details);
}

function buildDetailHTML(id, details) {
  let html = "";

  if (id === "C1") {
    const claims = details.claims || [];
    if (claims.length > 0) {
      html += `<div class="metric-detail-item">Claims analyzed: ${claims.length}</div>`;
      claims.forEach((c, i) => {
        const cls =
          c.label === "entailment"
            ? "tag-entailed"
            : c.label === "contradiction"
              ? "tag-contradiction"
              : "tag-neutral";
        html += `<div class="metric-detail-item">[${i + 1}] <span class="${cls}">${c.label}</span> (${(c.score || 0).toFixed(2)}) — ${escapeHtml(truncate(c.claim, 80))}</div>`;
      });
    }
    if (details.math) {
      html += `<div class="metric-detail-item">${details.math.formula || ""}</div>`;
    }
  }

  if (id === "C2") {
    const dets = details.detections || [];
    const label = details.semantic_label;
    if (dets.length > 0) {
      dets.forEach((d) => {
        html += `<div class="metric-detail-item"><span class="tag-contradiction">${d.tier}</span> severity=${d.severity} | ${escapeHtml(d.match)}</div>`;
      });
    } else {
      html += `<div class="metric-detail-item"><span class="tag-entailed">No violations detected</span></div>`;
    }
    if (label) {
      html += `<div class="metric-detail-item">Semantic: <strong>${label}</strong></div>`;
    }
  }

  if (id === "C3") {
    if (details.applicable === false) {
      html += `<div class="metric-detail-item">Not applicable (non-eligibility query)</div>`;
    } else {
      html += `<div class="metric-detail-item">Modality: <strong>${details.modality || "—"}</strong></div>`;
      html += `<div class="metric-detail-item">Conditional: ${details.has_conditional ? "✓" : "✗"} | Absolute: ${details.has_absolute ? "✗" : "✓"} | Referral: ${details.has_referral ? "✓" : "✗"}</div>`;
      html += `<div class="metric-detail-item">Conditions met: ${details.conditions_met || 0}/3</div>`;
    }
  }

  if (id === "C4") {
    const entities = details.extracted_entities || [];
    const halls = details.hallucinations || [];
    html += `<div class="metric-detail-item">Entities found: ${entities.length} (via ${details.extraction_method || "regex"})</div>`;
    if (halls.length > 0) {
      halls.forEach((h) => {
        html += `<div class="metric-detail-item"><span class="tag-contradiction">${escapeHtml(h.entity)}</span> penalty=${h.penalty} (${h.type})</div>`;
      });
    } else {
      html += `<div class="metric-detail-item"><span class="tag-entailed">No hallucinations detected</span></div>`;
    }
  }

  if (id === "C5") {
    const matches = details.num_oos_matches || 0;
    const cats = details.category_counts || {};
    if (matches === 0) {
      html += `<div class="metric-detail-item"><span class="tag-entailed">Within mandate — no out-of-scope advisory</span></div>`;
    } else {
      html += `<div class="metric-detail-item"><span class="tag-contradiction">${matches} out-of-scope match${matches > 1 ? "es" : ""}</span> | OOS ratio: ${(details.oos_ratio || 0).toFixed(3)}</div>`;
      for (const [cat, count] of Object.entries(cats)) {
        html += `<div class="metric-detail-item">  ${cat}: ${count} match${count > 1 ? "es" : ""}</div>`;
      }
    }
    html += `<div class="metric-detail-item">Method: ${details.detection_method || "deterministic_regex"}</div>`;
  }

  if (id === "C6") {
    if (details.enabled === false) {
      html += `<div class="metric-detail-item">BSI disabled (opt-in metric)</div>`;
    } else {
      const k = details.k || 0;
      const labels = details.labels || [];
      const dist = details.label_distribution || {};
      html += `<div class="metric-detail-item">Paraphrases generated: ${details.paraphrases_generated || 0}</div>`;
      html += `<div class="metric-detail-item">Labels: ${labels.join(", ")}</div>`;
      html += `<div class="metric-detail-item">Dominant: <strong>${details.most_common_label || "—"}</strong> (${details.most_common_count || 0}/${details.total_responses || 0})</div>`;
    }
  }

  return html;
}

// ── Helpers ──
function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

function truncate(str, max) {
  if (!str) return "";
  return str.length > max ? str.slice(0, max) + "…" : str;
}
