(() => {
  "use strict";

  // Mobile menu
  const menuButton = document.querySelector(".menu-btn");
  const menu = document.getElementById("menu");
  const dropdown = document.querySelector(".dropdown");

  const setMenu = (open) => {
    menu.classList.toggle("open", open);
    menuButton.setAttribute("aria-expanded", String(open));
    menuButton.setAttribute("aria-label", open ? "Close menu" : "Open menu");
  };
  menuButton.addEventListener("click", () => setMenu(!menu.classList.contains("open")));
  menu.addEventListener("click", (event) => {
    if (event.target.closest("a")) {
      setMenu(false);
      dropdown.open = false;
    }
  });
  document.addEventListener("click", (event) => {
    if (!dropdown.contains(event.target)) dropdown.open = false;
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      setMenu(false);
      dropdown.open = false;
    }
  });

  // Company URL input. Phase 1 only validates: nothing is sent or crawled.
  const form = document.getElementById("analyze");
  const input = document.getElementById("company-url");
  const status = document.getElementById("form-status");

  const parseCompanyUrl = (value) => {
    const raw = value.trim();
    if (!raw || /\s/.test(raw)) return null;
    try {
      const url = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(raw) ? raw : `https://${raw}`);
      const isWeb = url.protocol === "http:" || url.protocol === "https:";
      const isPublicName = /\.[a-z]{2,}$/i.test(url.hostname) && !/\.(local|localhost|internal)$/i.test(url.hostname);
      return isWeb && isPublicName && !url.username && !url.password ? url : null;
    } catch {
      return null;
    }
  };

  const showStatus = (message, kind) => {
    status.textContent = message;
    status.className = `form-status ${kind}`;
    input.setAttribute("aria-invalid", String(kind === "error"));
  };

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const url = parseCompanyUrl(input.value);
    if (!url) {
      showStatus("Enter a public website address, such as https://example.com", "error");
      input.focus();
      return;
    }
    showStatus(`${url.hostname} is a valid address. Analysis isn't connected yet, so nothing was crawled.`, "ok");
  });

  // Claim label carousel
  const track = document.querySelector(".track");
  document.querySelectorAll("[data-scroll]").forEach((button) => {
    button.addEventListener("click", () => {
      const step = track.querySelector(".label-card").offsetWidth + 18;
      track.scrollBy({ left: step * Number(button.dataset.scroll) });
    });
  });
})();
