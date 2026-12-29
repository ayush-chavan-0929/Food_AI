const state = {
  orgs: [],
  map: null,
  mapMarkers: [],
  categoryChart: null,
  forecastChart: null,
};

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 3200);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: options.body instanceof FormData ? {} : { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

function badgeClass(status) {
  if (["eligible", "collected", "verified"].includes(status)) return "badge-ok";
  if (["requires_review", "partially_collected", "pending_review", "scheduled"].includes(status)) return "badge-warn";
  if (["ineligible", "rejected", "expired"].includes(status)) return "badge-danger";
  return "badge-info";
}

// ---- Tabs ----
document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
    if (btn.dataset.tab === "overview" && state.map) {
      setTimeout(() => state.map.invalidateSize(), 120);
    }
  });
});

// ---- Health ----
async function loadHealth() {
  const h = await api("/api/v1/health");
  const badge = document.getElementById("geminiBadge");
  if (h.gemini_configured) {
    badge.textContent = `Gemini Free Tier: ${h.gemini_model}`;
    badge.className = "badge badge-ok";
  } else {
    badge.textContent = "Gemini: Local Fallback";
    badge.className = "badge badge-muted";
  }
}

// ---- Organisations ----
async function loadOrganisations() {
  state.orgs = await api("/api/v1/organisations");
  const donors = state.orgs.filter((o) => o.organisation_type === "donor" || o.organisation_type === "both");

  ["fcDonor", "csvDonor", "donDonor"].forEach((id) => {
    const sel = document.getElementById(id);
    if (!sel) return;
    const prev = sel.value;
    sel.innerHTML = donors.map((d) => `<option value="${d.organisation_id}">${d.name}</option>`).join("");
    if (prev && donors.some((d) => String(d.organisation_id) === prev)) sel.value = prev;
  });

  const tbody = document.querySelector("#orgsTable tbody");
  tbody.innerHTML = state.orgs.map((o) => {
    const cap = o.capabilities
      ? `${(o.capabilities.maximum_capacity_kg - o.capabilities.current_committed_kg).toFixed(1)} / ${o.capabilities.maximum_capacity_kg} kg`
      : "—";
    return `<tr>
      <td><strong>${o.name}</strong></td>
      <td>${o.organisation_type}</td>
      <td>${o.category}</td>
      <td>${o.address}</td>
      <td>${cap}</td>
      <td><span class="badge ${o.is_synthetic ? "badge-warn" : "badge-ok"}">${o.is_synthetic ? "synthetic" : "user"}</span></td>
    </tr>`;
  }).join("");

  renderMap();
}

function renderMap() {
  if (!state.map) {
    state.map = L.map("networkMap").setView([12.94, 77.62], 12);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(state.map);
  }
  state.mapMarkers.forEach((m) => state.map.removeLayer(m));
  state.mapMarkers = [];

  state.orgs.forEach((o) => {
    const color = o.organisation_type === "donor" ? "#1d4ed8" : "#177245";
    const marker = L.circleMarker([o.latitude, o.longitude], {
      radius: 9,
      fillColor: color,
      color: "#fff",
      weight: 2,
      fillOpacity: 0.9,
    }).addTo(state.map);
    const capText = o.capabilities
      ? `<br/>Avail Cap: ${(o.capabilities.maximum_capacity_kg - o.capabilities.current_committed_kg).toFixed(1)} kg`
      : "";
    marker.bindPopup(`<strong>${o.name}</strong><br/>${o.organisation_type} · ${o.category}${capText}`);
    state.mapMarkers.push(marker);
  });
}

// ---- Overview & Impact ----
async function loadOverview() {
  const data = await api("/api/v1/impact/summary");
  document.getElementById("syntheticBanner").classList.toggle("hidden", !data.contains_synthetic_data);
  document.getElementById("kpiVerifiedKg").textContent = `${data.verified_collected_kg.toFixed(1)} kg`;
  document.getElementById("kpiMeals").textContent = `~${Math.round(data.estimated_meals_equivalent)}`;
  document.getElementById("kpiCo2").textContent = `~${data.estimated_co2e_avoided_kg.toFixed(1)} kg`;
  document.getElementById("kpiCompletion").textContent = `${data.completion_rate_pct.toFixed(1)}%`;
  document.getElementById("kpiCounts").textContent =
    `${data.collection_counts.completed} collected · ${data.collection_counts.rejected} rejected · ${data.collection_counts.expired} expired`;
  document.getElementById("impactDisclaimer").textContent = data.estimation_assumptions.note;

  const labels = Object.keys(data.verified_by_category_kg);
  const values = Object.values(data.verified_by_category_kg);
  const ctx = document.getElementById("categoryChart");
  if (state.categoryChart) state.categoryChart.destroy();
  state.categoryChart = new Chart(ctx, {
    type: "bar",
    data: {
      labels: labels.length ? labels : ["No data"],
      datasets: [{
        label: "Verified Collected (kg)",
        data: values.length ? values : [0],
        backgroundColor: "#177245",
        borderRadius: 6,
      }],
    },
    options: { responsive: true, maintainAspectRatio: false },
  });
}

// ---- Forecasting ----
document.getElementById("forecastForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const plannedVal = document.getElementById("fcPlanned").value;
    const payload = {
      donor_id: Number(document.getElementById("fcDonor").value),
      food_category: document.getElementById("fcCategory").value,
      horizon_days: Number(document.getElementById("fcHorizon").value),
      model_name: document.getElementById("fcModel").value,
      planned_quantity: plannedVal ? Number(plannedVal) : null,
    };
    const res = await api("/api/v1/forecasts", { method: "POST", body: JSON.stringify(payload) });

    const notice = document.getElementById("forecastNotice");
    notice.textContent = `Selected model: ${res.selected_model} (${res.model_version}) · Train: ${res.train_rows} days · Test: ${res.test_rows} days. ${res.notice}`;
    notice.classList.remove("hidden");

    document.querySelector("#metricsTable tbody").innerHTML = res.metrics.map((m) =>
      `<tr>
        <td>${m.model_name === res.selected_model ? `<strong>${m.model_name} ★</strong>` : m.model_name}</td>
        <td>${m.mae}</td><td>${m.rmse}</td><td>${m.wape}%</td>
      </tr>`
    ).join("");

    document.querySelector("#predictionsTable tbody").innerHTML = res.forecasts.map((f) =>
      `<tr>
        <td>${f.forecast_date}</td>
        <td><strong>${f.predicted_demand} ${res.unit}</strong></td>
        <td>${f.lower_bound}–${f.upper_bound}</td>
        <td>${f.estimated_surplus !== null ? `${f.estimated_surplus} ${res.unit}` : "—"}</td>
      </tr>`
    ).join("");

    const histLabels = res.history_tail.map((h) => h.date);
    const fcLabels = res.forecasts.map((f) => f.forecast_date);
    const allLabels = [...histLabels, ...fcLabels];
    const histSeries = [...res.history_tail.map((h) => h.quantity_sold), ...Array(fcLabels.length).fill(null)];
    const fcSeries = [...Array(histLabels.length).fill(null), ...res.forecasts.map((f) => f.predicted_demand)];

    const ctx = document.getElementById("forecastChart");
    if (state.forecastChart) state.forecastChart.destroy();
    state.forecastChart = new Chart(ctx, {
      type: "line",
      data: {
        labels: allLabels,
        datasets: [
          { label: "Historical Demand", data: histSeries, borderColor: "#1d4ed8", tension: 0.25 },
          { label: `Forecast (${res.selected_model})`, data: fcSeries, borderColor: "#177245", borderDash: [6, 4], tension: 0.25 },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false },
    });
    showToast(`Forecast generated with ${res.selected_model}`);
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("csvForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const donorId = document.getElementById("csvDonor").value;
  const file = document.getElementById("csvFile").files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await api(`/api/v1/demand/upload-csv?donor_id=${donorId}`, { method: "POST", body: fd });
    showToast(`Uploaded ${res.inserted_rows} demand records.`);
  } catch (err) {
    showToast(err.message);
  }
});

// ---- Donations & Safety ----
function initDefaultTimes() {
  const toLocal = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  const now = new Date();
  document.getElementById("donPrepared").value = toLocal(new Date(now.getTime() - 30 * 60000));
  document.getElementById("donDeadline").value = toLocal(new Date(now.getTime() + 150 * 60000));
}

async function loadDonations() {
  const list = await api("/api/v1/donations");
  const tbody = document.querySelector("#donationsTable tbody");
  tbody.innerHTML = list.map((d) => `
    <tr>
      <td><strong>${d.title}</strong><div class="caption">${(d.safety_reasons || [])[0] || ""}</div></td>
      <td>${d.donor_name}</td>
      <td>${d.food_category}</td>
      <td>${d.quantity_kg.toFixed(1)}</td>
      <td>${d.storage_condition}</td>
      <td><span class="badge ${badgeClass(d.safety_review_status)}">${d.safety_review_status}</span></td>
      <td><span class="badge ${badgeClass(d.donation_status)}">${d.donation_status}</span></td>
      <td><button class="btn btn-secondary btn-sm" onclick="revalidateDonation(${d.donation_id})">Re-check</button></td>
    </tr>
  `).join("");
}

async function revalidateDonation(id) {
  try {
    const res = await api(`/api/v1/donations/${id}/validate`, { method: "POST" });
    showToast(`Safety check: ${res.safety_review_status}`);
    await loadDonations();
  } catch (err) {
    showToast(err.message);
  }
}

document.getElementById("donationForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const payload = {
      donor_id: Number(document.getElementById("donDonor").value),
      title: document.getElementById("donTitle").value,
      food_category: document.getElementById("donCategory").value,
      quantity_available: Number(document.getElementById("donQty").value),
      unit: document.getElementById("donUnit").value,
      storage_condition: document.getElementById("donStorage").value,
      prepared_at: new Date(document.getElementById("donPrepared").value).toISOString(),
      collection_deadline: new Date(document.getElementById("donDeadline").value).toISOString(),
      donor_confirmed_safe: document.getElementById("donConfirm").checked,
    };
    const created = await api("/api/v1/donations", { method: "POST", body: JSON.stringify(payload) });
    showToast(`Donation saved — safety status: ${created.safety_review_status}`);
    e.target.reset();
    initDefaultTimes();
    await loadDonations();
  } catch (err) {
    showToast(err.message);
  }
});

// ---- Optimisation ----
async function runOptimisation(method) {
  try {
    const maxDist = Number(document.getElementById("optMaxDist").value) || 25;
    const res = await api("/api/v1/allocations/optimise", {
      method: "POST",
      body: JSON.stringify({ method, max_distance_km: maxDist, persist: true }),
    });
    document.getElementById("optSummary").classList.remove("hidden");
    document.getElementById("optMethod").textContent = res.method;
    document.getElementById("optSolverStatus").textContent = `Status: ${res.solver_status}`;
    document.getElementById("optAllocated").textContent = `${res.total_allocated_kg.toFixed(1)} kg`;
    document.getElementById("optAllocRate").textContent = `${res.allocation_rate_pct}% of ${res.total_available_kg} kg eligible`;
    document.getElementById("optAvgDist").textContent = `${res.average_distance_km.toFixed(2)} km`;
    document.getElementById("optCost").textContent = res.total_objective_cost.toFixed(1);
    document.getElementById("optUnalloc").textContent = `Unallocated: ${res.unallocated_kg.toFixed(1)} kg`;

    if (res.baseline_comparison) {
      const bc = res.baseline_comparison;
      document.getElementById("optDistDelta").textContent =
        `vs baseline: ${bc.distance_delta_km > 0 ? "+" : ""}${bc.distance_delta_km} km, ${bc.allocated_delta_kg >= 0 ? "+" : ""}${bc.allocated_delta_kg} kg`;
    } else {
      document.getElementById("optDistDelta").textContent = "Greedy baseline run";
    }

    const tbody = document.querySelector("#allocationsTable tbody");
    tbody.innerHTML = res.allocations.length
      ? res.allocations.map((a) => `
        <tr>
          <td><strong>${a.donation_title}</strong></td>
          <td>${a.donor_name}</td>
          <td>${a.recipient_name}</td>
          <td>${a.allocated_kg.toFixed(1)}</td>
          <td>${a.distance_km.toFixed(1)} km</td>
          <td>${a.urgency_hours_remaining} h left</td>
          <td><button class="btn btn-primary btn-sm" onclick="scheduleCollection(${a.donation_id}, ${a.recipient_id}, ${a.allocated_kg})">Schedule</button></td>
        </tr>
      `).join("")
      : `<tr><td colspan="7">No eligible donations matched within ${maxDist} km.</td></tr>`;

    showToast(`${method} complete: ${res.total_allocated_kg} kg allocated`);
  } catch (err) {
    showToast(err.message);
  }
}

async function scheduleCollection(donationId, recipientId, qtyKg) {
  try {
    const scheduledAt = new Date(Date.now() + 45 * 60000).toISOString();
    await api("/api/v1/collections", {
      method: "POST",
      body: JSON.stringify({
        donation_id: donationId,
        recipient_id: recipientId,
        scheduled_at: scheduledAt,
        quantity_scheduled_kg: qtyKg,
        confirmation_notes: "Scheduled from allocation optimiser.",
      }),
    });
    showToast("Collection scheduled!");
    await Promise.all([loadCollections(), loadDonations(), loadOrganisations(), loadOverview()]);
  } catch (err) {
    showToast(err.message);
  }
}

// ---- Collections ----
async function loadCollections() {
  const list = await api("/api/v1/collections");
  const tbody = document.querySelector("#collectionsTable tbody");
  tbody.innerHTML = list.map((c) => `
    <tr>
      <td>${c.donation_title}</td>
      <td>${c.recipient_name}</td>
      <td>${c.quantity_scheduled_kg.toFixed(1)}</td>
      <td>${c.quantity_collected_kg.toFixed(1)}</td>
      <td><span class="badge ${badgeClass(c.collection_status)}">${c.collection_status}</span></td>
      <td>
        ${c.collection_status === "scheduled"
          ? `<button class="btn btn-primary btn-sm" onclick="updateCollection(${c.collection_id}, 'collected', ${c.quantity_scheduled_kg})">Mark Collected</button>
             <button class="btn btn-secondary btn-sm" onclick="updateCollection(${c.collection_id}, 'rejected', 0)">Reject</button>`
          : "Closed"}
      </td>
    </tr>
  `).join("");
}

async function updateCollection(id, status, qty) {
  try {
    await api(`/api/v1/collections/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ collection_status: status, quantity_collected_kg: qty }),
    });
    showToast(`Collection marked as ${status}`);
    await Promise.all([loadCollections(), loadDonations(), loadOrganisations(), loadOverview()]);
  } catch (err) {
    showToast(err.message);
  }
}

document.getElementById("orgForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const type = document.getElementById("orgType").value;
    const payload = {
      name: document.getElementById("orgName").value,
      organisation_type: type,
      category: document.getElementById("orgCat").value,
      address: document.getElementById("orgAddr").value,
      latitude: Number(document.getElementById("orgLat").value),
      longitude: Number(document.getElementById("orgLon").value),
      food_categories_handled: ["prepared_meal", "bakery", "produce", "packaged"],
      capabilities: type === "donor" ? null : {
        accepted_food_categories: ["prepared_meal", "bakery", "produce", "packaged", "dairy"],
        storage_capabilities: ["ambient", "refrigerated", "hot_held"],
        maximum_capacity_kg: Number(document.getElementById("orgCap").value),
        available_collection_windows: ["09:00-21:00"],
        is_accepting: true,
      },
    };
    await api("/api/v1/organisations", { method: "POST", body: JSON.stringify(payload) });
    showToast("Organisation registered!");
    e.target.reset();
    await loadOrganisations();
  } catch (err) {
    showToast(err.message);
  }
});

// ---- Gemini Assistant ----
function appendChat(role, text, meta = "") {
  const log = document.getElementById("chatLog");
  const div = document.createElement("div");
  div.className = `chat-msg ${role}`;
  div.textContent = text;
  if (meta) {
    const m = document.createElement("div");
    m.className = "chat-meta";
    m.textContent = meta;
    div.appendChild(m);
  }
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

async function sendAssistant(prompt, contextType = "general") {
  appendChat("user", prompt);
  try {
    const res = await api("/api/v1/assistant/explain", {
      method: "POST",
      body: JSON.stringify({ prompt, context_type: contextType }),
    });
    appendChat("bot", res.reply, `Provider: ${res.provider} (${res.model}) · ${res.disclaimer}`);
  } catch (err) {
    appendChat("bot", `Error: ${err.message}`);
  }
}

function quickAsk(prompt, contextType) {
  sendAssistant(prompt, contextType);
}

document.getElementById("assistantForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = document.getElementById("assistantInput");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  sendAssistant(text, "general");
});

// ---- Boot ----
(async function init() {
  initDefaultTimes();
  await loadHealth();
  await Promise.all([loadOrganisations(), loadOverview(), loadDonations(), loadCollections()]);
  appendChat(
    "bot",
    "Welcome to FoodBridge AI! Ask me to explain demand forecasts, OR-Tools allocation results, or verified redistribution impact. (Configure GEMINI_API_KEY in .env for Google Gemini free-tier responses.)"
  );
})();
