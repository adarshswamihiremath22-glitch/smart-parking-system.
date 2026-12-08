
const $ = id => document.getElementById(id);

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {})
    }
  });

  const data = await response.json();

  if (!response.ok) {
    throw new Error(data.error || "Request failed");
  }

  return data;
}

function renderSlots(slots) {
  $("slotGrid").innerHTML = slots.map(slot => `
    <button class="slot ${slot.status === "occupied" ? "occupied" : ""}"
            data-id="${slot.slot_id}">
      <span class="car">🚗</span>
      <b>${slot.slot_id}</b>
      <small>${slot.status}</small>
    </button>
  `).join("");

  document.querySelectorAll(".slot").forEach(button => {
    button.addEventListener("click", async () => {
      const slot = slots.find(item => item.slot_id === button.dataset.id);
      const newStatus =
        slot.status === "available" ? "occupied" : "available";

      try {
        await api(`/api/slots/${slot.slot_id}`, {
          method: "POST",
          body: JSON.stringify({ status: newStatus })
        });
        await refresh();
      } catch (error) {
        showError(error);
      }
    });
  });
}

async function refresh() {
  const [slots, summary, history] = await Promise.all([
    api("/api/slots"),
    api("/api/summary"),
    api("/api/history")
  ]);

  $("total").textContent = summary.total;
  $("available").textContent = summary.available;
  $("occupied").textContent = summary.occupied;
  $("occupancy").textContent = summary.occupancy_percent + "%";

  renderSlots(slots);

  $("history").innerHTML = history.length
    ? history.map(event => `
        <tr>
          <td>${event.slot_id}</td>
          <td>${event.event_type === "vehicle_entered"
            ? "Vehicle entered" : "Vehicle exited"}</td>
          <td>${new Date(event.event_time).toLocaleString()}</td>
        </tr>
      `).join("")
    : '<tr><td colspan="3">No activity yet</td></tr>';
}

function showError(error) {
  $("message").textContent = error.message;
}

$("simulateBtn").addEventListener("click", async () => {
  try {
    await api("/api/simulate", { method: "POST" });
    $("message").textContent = "";
    await refresh();
  } catch (error) {
    showError(error);
  }
});

$("recommendBtn").addEventListener("click", async () => {
  try {
    const result = await api("/api/recommend");
    $("recommended").textContent =
      result.slot ? result.slot.slot_id : "No slot available";
    $("recommendText").textContent = result.message;
  } catch (error) {
    showError(error);
  }
});

refresh().catch(showError);

// Refresh the dashboard every 10 seconds while the page is open.
setInterval(() => refresh().catch(showError), 10000);
