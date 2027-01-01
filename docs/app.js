"use strict";

const dataRoots = ["data/public", "../data/public"];
let latestHistory = [];

async function loadFirst(filename, parse) {
  for (const root of dataRoots) {
    try {
      const response = await fetch(`${root}/${filename}`, { cache: "no-store" });
      if (response.ok) return parse(response);
    } catch (_error) {
      // Try second relative path for local previews.
    }
  }
  throw new Error(`${filename} is not available`);
}

function money(value) {
  if (value === null || value === undefined || value === "") return "—";
  if (!Number.isFinite(Number(value))) return "—";
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  }).format(Number(value));
}

function formatTime(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value || "Unknown time") : date.toLocaleString();
}

function drawEquity(history, hoverIndex = -1) {
  const canvas = document.querySelector("#equity-chart");
  if (!canvas) return false;
  const context = canvas.getContext("2d");
  const bounds = canvas.getBoundingClientRect();
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.round(bounds.width * ratio));
  canvas.height = Math.max(1, Math.round(bounds.height * ratio));
  context.scale(ratio, ratio);

  const width = bounds.width;
  const height = bounds.height;
  const values = history.map((point) => Number(point.equity)).filter(Number.isFinite);
  if (values.length === 0) return false;

  const padLeft = 74;
  const padRight = 22;
  const padTop = 22;
  const padBottom = 28;
  const plotW = Math.max(10, width - padLeft - padRight);
  const plotH = Math.max(10, height - padTop - padBottom);

  const rawMin = Math.min(...values);
  const rawMax = Math.max(...values);
  const padVal = rawMax === rawMin ? Math.max(50, rawMax * 0.005) : (rawMax - rawMin) * 0.15;
  const min = rawMin - padVal;
  const max = rawMax + padVal;
  const span = max - min || 1;

  // Draw 4 horizontal gridlines + Y-axis dollar labels
  context.font = "11px system-ui, -apple-system, sans-serif";
  context.textAlign = "right";
  context.textBaseline = "middle";
  for (let i = 0; i <= 3; i++) {
    const frac = i / 3;
    const y = padTop + frac * plotH;
    const val = max - frac * span;
    context.strokeStyle = i === 3 ? "#cbd5e1" : "#e2e8f0";
    context.setLineDash(i === 3 ? [] : [4, 4]);
    context.lineWidth = 1;
    context.beginPath();
    context.moveTo(padLeft, y);
    context.lineTo(width - padRight, y);
    context.stroke();

    context.fillStyle = "#475569";
    context.fillText(money(val), padLeft - 8, y);
  }
  context.setLineDash([]);

  const coords = values.map((value, index) => {
    const x = padLeft + (index / Math.max(values.length - 1, 1)) * plotW;
    const y = padTop + plotH - ((value - min) / span) * plotH;
    return { x, y, value, point: history[index] };
  });

  // Soft gradient area fill under equity curve
  const grad = context.createLinearGradient(0, padTop, 0, padTop + plotH);
  grad.addColorStop(0, "rgba(23, 105, 170, 0.22)");
  grad.addColorStop(1, "rgba(23, 105, 170, 0.01)");
  context.fillStyle = grad;
  context.beginPath();
  context.moveTo(coords[0].x, padTop + plotH);
  coords.forEach((c) => context.lineTo(c.x, c.y));
  context.lineTo(coords[coords.length - 1].x, padTop + plotH);
  context.closePath();
  context.fill();

  // Equity line
  context.strokeStyle = "#1769aa";
  context.lineWidth = 2.5;
  context.beginPath();
  coords.forEach((c, idx) => {
    if (idx === 0) context.moveTo(c.x, c.y);
    else context.lineTo(c.x, c.y);
  });
  context.stroke();

  // Data point dots
  coords.forEach((c, idx) => {
    const isHover = idx === hoverIndex;
    context.fillStyle = isHover ? "#0f172a" : "#1769aa";
    context.beginPath();
    context.arc(c.x, c.y, isHover ? 5 : 3, 0, Math.PI * 2);
    context.fill();
  });

  // Hover tooltip readout
  if (hoverIndex >= 0 && coords[hoverIndex]) {
    const h = coords[hoverIndex];
    const label = `${money(h.value)} · ${formatTime(h.point.time)}`;
    context.font = "bold 11px system-ui, sans-serif";
    const tw = context.measureText(label).width + 16;
    const bx = Math.min(Math.max(padLeft, h.x - tw / 2), width - padRight - tw);
    const by = Math.max(4, h.y - 28);
    context.fillStyle = "#0f172a";
    context.fillRect(bx, by, tw, 20);
    context.fillStyle = "#ffffff";
    context.textAlign = "center";
    context.fillText(label, bx + tw / 2, by + 10);
  }

  return true;
}

function renderDecisions(rows) {
  const container = document.querySelector("#decisions");
  container.replaceChildren();
  const recent = rows.slice(-20).reverse();
  if (recent.length === 0) {
    container.textContent = "No decisions have been published yet.";
    return;
  }

  for (const row of recent) {
    const item = document.createElement("article");
    item.className = "decision";
    const heading = document.createElement("div");
    heading.className = "decision-head";
    const signal = row.signal?.side?.toUpperCase() || "NO SIGNAL";
    const status = row.order_result?.status || row.risk_result?.reason || "No order";
    const label = document.createElement("strong");
    label.textContent = `${signal} · ${status}`;
    const time = document.createElement("time");
    time.dateTime = String(row.time || "");
    time.textContent = formatTime(row.time);
    heading.append(label, time);

    const details = document.createElement("p");
    const reason = row.ai_verdict?.reason || "No AI verdict";
    details.textContent = `AI: ${reason} · PnL: ${money(row.pnl || 0)}`;
    item.append(heading, details);
    container.append(item);
  }
}

async function startDashboard() {
  const equityStatus = document.querySelector("#equity-status");
  try {
    const state = await loadFirst("state.json", (response) => response.json());
    const position = state.open_position;
    document.querySelector("#open-position").textContent = position
      ? `${String(position.side || "open").toUpperCase()} · ${position.quantity ?? "?"}`
      : "Flat";
    document.querySelector("#daily-pnl").textContent = money(state.daily_pnl || 0);
  } catch (_error) {
    document.querySelector("#open-position").textContent = "Unavailable";
    document.querySelector("#daily-pnl").textContent = "—";
  }

  try {
    const equity = await loadFirst("equity.json", (response) => response.json());
    latestHistory = Array.isArray(equity.history) ? equity.history : [];
    if (!drawEquity(latestHistory)) equityStatus.textContent = "No equity history yet.";
    else equityStatus.textContent = `${latestHistory.length} recorded equity points (hover chart for point values).`;
    document.querySelector("#current-equity").textContent = money(equity.equity);
    document.querySelector("#updated-at").textContent = formatTime(equity.updated_at);
  } catch (_error) {
    equityStatus.textContent = "Public equity data is not available yet.";
  }

  const canvas = document.querySelector("#equity-chart");
  if (canvas) {
    canvas.addEventListener("mousemove", (ev) => {
      if (latestHistory.length === 0) return;
      const rect = canvas.getBoundingClientRect();
      const relX = ev.clientX - rect.left - 74;
      const plotW = Math.max(10, rect.width - 96);
      const idx = Math.round((relX / plotW) * (latestHistory.length - 1));
      const clamped = Math.max(0, Math.min(latestHistory.length - 1, idx));
      drawEquity(latestHistory, clamped);
    });
    canvas.addEventListener("mouseleave", () => drawEquity(latestHistory, -1));
  }

  try {
    const text = await loadFirst("decisions.jsonl", (response) => response.text());
    const rows = text.split(/\r?\n/).filter(Boolean).flatMap((line) => {
      try {
        return [JSON.parse(line)];
      } catch (_error) {
        return [];
      }
    });
    renderDecisions(rows);
  } catch (_error) {
    renderDecisions([]);
  }
}

window.addEventListener("resize", () => drawEquity(latestHistory, -1));
startDashboard();
