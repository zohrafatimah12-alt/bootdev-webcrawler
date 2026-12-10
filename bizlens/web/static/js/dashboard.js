// Dashboard behaviour. Crawled and AI-written text is only set with textContent.
(() => {
  "use strict";
  // Without JavaScript the navigation stays fully visible.
  document.documentElement.classList.add("js");
  const toggle = document.querySelector(".nav-toggle");
  const panel = document.getElementById("side-nav");
  if (toggle && panel) {
    const setOpen = (open) => {
      panel.classList.toggle("open", open);
      toggle.setAttribute("aria-expanded", String(open));
    };
    toggle.addEventListener("click", () => setOpen(!panel.classList.contains("open")));
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && panel.classList.contains("open")) {
        setOpen(false);
        toggle.focus();
      }
    });
  }

  // Company switcher: choosing opens it; the button covers keyboard users.
  const switcher = document.querySelector("[data-switch] select");
  if (switcher) switcher.addEventListener("change", () => switcher.form.requestSubmit());

  // Tooltips for anything with data-tip, on hover and keyboard focus.
  const tip = document.querySelector(".tip");
  const showTip = (element) => {
    tip.textContent = element.dataset.tip;
    tip.hidden = false;
    const box = element.getBoundingClientRect();
    const left = Math.min(Math.max(8, box.left), window.innerWidth - tip.offsetWidth - 8);
    const above = box.top - tip.offsetHeight - 8;
    tip.style.left = `${left}px`;
    tip.style.top = `${above > 8 ? above : box.bottom + 8}px`;
  };
  document.querySelectorAll("[data-tip]").forEach((element) => {
    element.addEventListener("mouseenter", () => showTip(element));
    element.addEventListener("focus", () => showTip(element));
    element.addEventListener("mouseleave", () => { tip.hidden = true; });
    element.addEventListener("blur", () => { tip.hidden = true; });
  });
  window.addEventListener("scroll", () => { if (tip) tip.hidden = true; }, { passive: true });

  // Evidence map: select a square to read it; legend keys highlight a state.
  document.querySelectorAll("[data-unit]").forEach((unit) => {
    const detail = unit.querySelector(".unit-detail");
    const keys = [...unit.querySelectorAll("[data-highlight]")];
    unit.querySelectorAll(".sq").forEach((square) => {
      square.addEventListener("click", (event) => {
        event.preventDefault();
        unit.querySelectorAll(".sq").forEach((s) => s.removeAttribute("aria-current"));
        square.setAttribute("aria-current", "true");
        detail.querySelector(".eyebrow").textContent = square.dataset.tip;
        detail.querySelector(".detail-text").textContent = square.dataset.statement;
        detail.querySelector("a").href = square.getAttribute("href");
        detail.hidden = false;
      });
    });
    keys.forEach((key) => key.addEventListener("click", () => {
      const on = key.getAttribute("aria-pressed") !== "true";
      keys.forEach((k) => k.setAttribute("aria-pressed", "false"));
      key.setAttribute("aria-pressed", String(on));
      unit.classList.toggle("is-filtering", on);
      unit.querySelectorAll(".sq").forEach((s) => {
        s.classList.toggle("is-match", on && s.dataset.state === key.dataset.highlight);
      });
    }));
  });

  // Comparison: show one dimension at a time.
  const dimensions = document.querySelector("[data-dimensions]");
  if (dimensions) {
    dimensions.addEventListener("click", (event) => {
      const button = event.target.closest("button");
      if (!button) return;
      dimensions.querySelectorAll("button").forEach((b) => {
        b.classList.toggle("active", b === button);
        b.setAttribute("aria-pressed", String(b === button));
      });
      document.querySelectorAll("[data-row]").forEach((row) => {
        row.hidden = Boolean(button.dataset.dimension) && row.dataset.row !== button.dataset.dimension;
      });
    });
  }

  // Following a link to a hidden or collapsed item reveals it.
  const reveal = () => {
    const target = location.hash && document.getElementById(location.hash.slice(1));
    if (target) target.querySelectorAll(":scope > details").forEach((d) => { d.open = true; });
  };
  window.addEventListener("hashchange", reveal);
  reveal();

  // Charts: data arrives as JSON in the page; Plotly is served locally.
  document.querySelectorAll("[data-chart]").forEach((element) => {
    const data = document.getElementById(element.dataset.chart);
    if (!window.Plotly || !data) {
      element.textContent = "The chart could not load. Open the table below.";
      return;
    }
    const figure = JSON.parse(data.textContent);
    element.textContent = "";
    window.Plotly.newPlot(element, figure.data, figure.layout, { displayModeBar: false, responsive: true });
  });

  // Stop double submissions and show that work has started. The server also
  // allows one job at a time and accepts each send confirmation only once.
  document.querySelectorAll("form[data-once]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.sent) {
        event.preventDefault();
        return;
      }
      form.dataset.sent = "yes";
      const button = event.submitter;
      // aria-busy keeps the button enabled, so its name and value are still sent.
      if (button) button.setAttribute("aria-busy", "true");
    });
  });
  window.addEventListener("pageshow", () => {
    document.querySelectorAll("form[data-once]").forEach((form) => {
      delete form.dataset.sent;
      form.querySelectorAll("[aria-busy]").forEach((b) => b.removeAttribute("aria-busy"));
    });
  });

  // Job progress
  const job = document.querySelector("[data-job]");
  if (!job || job.dataset.status !== "running") return;
  const find = (selector) => job.querySelector(selector);
  const list = (selector, items, build) => {
    find(selector).replaceChildren(...items.map((item) => {
      const li = document.createElement("li");
      build(li, item);
      return li;
    }));
  };
  let failures = 0;

  const update = (state) => {
    find(".job-message").textContent = state.message;
    if (find(".job-pages")) {
      find(".job-pages").textContent = state.pages;
      find(".job-max").textContent = state.max_pages || "…";
    }
    const meter = find(".meter");
    meter.className = `meter is-${state.status}${state.status === "running" ? " is-running" : ""}`;
    meter.firstElementChild.style.width = state.max_pages
      ? `${Math.round((100 * state.pages) / state.max_pages)}%` : "35%";
    list(".job-recent", state.recent_pages, (li, url) => { li.textContent = url; });
    list(".job-errors", state.failures, (li, f) => { li.textContent = `${f.reason} ${f.detail}: ${f.url}`; });
    find(".job-errors-title").hidden = !state.failures.length;
    list(".job-warnings", state.warnings, (li, text) => { li.className = "banner banner-warn"; li.textContent = text; });
    if (state.result_url && state.result_url.startsWith("/c/")) {
      find(".job-result").href = state.result_url;
      find(".job-result").hidden = false;
    }
  };

  const poll = async () => {
    try {
      const response = await fetch(`/jobs/${job.dataset.job}/status`, { cache: "no-store" });
      if (!response.ok) throw new Error(String(response.status));
      const state = await response.json();
      failures = 0;
      update(state);
      if (state.status === "running") setTimeout(poll, 2000);   // 30 a minute at most
    } catch {
      failures += 1;
      if (failures < 5) setTimeout(poll, 2000);
      else find(".job-message").textContent = "Lost contact with the server. Reload this page, or check Saved reports.";
    }
  };
  poll();
})();
