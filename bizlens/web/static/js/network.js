// Owner network diagnostic: send a made-up forwarded address to this same page
// and show the server's description of where it landed. No external requests.
const button = document.querySelector("[data-forged-test]");
const status = document.querySelector("[data-forged-status]");
const result = document.querySelector("[data-forged-result]");

button?.addEventListener("click", async () => {
  status.textContent = "Testing…";
  result.replaceChildren();
  try {
    const marker = "192.0.2.123";
    const reply = await fetch("/owner/network?forged=1", {
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-Forwarded-For": marker, "X-Real-IP": marker, "Forwarded": `for=${marker}`, "CF-Worker": "forged-test.invalid",
                 "X-Vercel-IP-Country": "AQ" },
    });
    const page = new DOMParser().parseFromString(await reply.text(), "text/html");
    const report = page.querySelector("[data-forged-result] [data-network-report]");
    if (!reply.ok || !report) throw new Error(`HTTP ${reply.status}`);
    result.replaceChildren(document.importNode(report, true));
    status.textContent = "Done.";
  } catch (error) {
    status.textContent = `The test request failed (${error.message}). Reload and sign in again.`;
  }
});
