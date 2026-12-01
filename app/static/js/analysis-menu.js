"use strict";

// The launcher opens the overview with its workbench token in the URL fragment: keep it for the Project
// tab (as the sign-in page does) and take it out of the address bar.
(() => {
  const supplied = new URLSearchParams(location.hash.slice(1)).get("workbench");
  if (!supplied) return;
  try {
    sessionStorage.setItem("h-logsen-workbench", supplied);
  } catch {
    // Without storage the Project tab asks to be reopened from the launcher.
  }
  history.replaceState(history.state, "", location.pathname + location.search);
})();

// Analysis menu: keep dataset links on the dataset in view, and open the Alerts section on #incident-workspace.
(() => {
  const menu = document.getElementById("analysis-menu");
  if (!menu) return;
  const link = (key) => menu.querySelector(`a[data-menu-item="${key}"]`);

  function setDataset(id) {
    if (!/^\d+$/.test(String(id ?? ""))) return;
    for (const key of ["overview", "logs", "alerts", "quality", "pipeline", "schedule"]) {
      const anchor = link(key);
      if (!anchor) continue;
      const url = new URL(anchor.href, location.href);
      url.searchParams.set("dataset_id", id);
      anchor.href = url.pathname + url.search + url.hash;
    }
    const investigation = link("investigation");
    if (investigation) investigation.href = "/?" + new URLSearchParams({ source: "db-" + id });
  }
  window.analysisMenu = { setDataset };

  // Collapse the menu to an icon rail and back; a cookie lets the server draw the same state on the next page.
  const toggle = menu.querySelector(".analysis-menu-toggle");
  toggle?.addEventListener("click", () => {
    const collapsed = !menu.classList.contains("collapsed");
    menu.classList.toggle("collapsed", collapsed);
    const label = collapsed ? toggle.dataset.expand : toggle.dataset.collapse;
    toggle.setAttribute("aria-expanded", String(!collapsed));
    toggle.setAttribute("aria-label", label);
    toggle.title = label;
    for (const item of menu.querySelectorAll("a[data-menu-item]")) {
      if (collapsed) item.title = item.textContent.trim();
      else item.removeAttribute("title");
    }
    document.cookie = "analysis_menu=" + (collapsed ? "collapsed" : "open") + "; path=/; max-age=31536000; SameSite=Lax";
  });

  // "Explain" links show a short explanation under their heading. Delegated, so a fragment reload keeps working.
  document.addEventListener("click", (event) => {
    const toggle = event.target.closest(".explain-toggle");
    if (!toggle) return;
    const text = document.getElementById(toggle.getAttribute("aria-controls"));
    if (!text) return;
    const open = toggle.getAttribute("aria-expanded") !== "true";
    toggle.setAttribute("aria-expanded", String(open));
    text.hidden = !open;
  });

  // Report pages: choosing another dataset shows it at once (the button stays for no-script use).
  for (const select of document.querySelectorAll(".dataset-picker select")) {
    const button = select.form.querySelector("button");
    if (button) button.hidden = true;
    select.addEventListener("change", () => select.form.requestSubmit());
  }

  const alerts = document.getElementById("incident-workspace");
  if (!alerts) return;
  const alertsLink = link("alerts");
  const logsLink = link("logs");
  const logsCurrent = logsLink?.getAttribute("aria-current");
  function showAlerts() {
    const active = location.hash === "#incident-workspace";
    // One highlighted entry: Alerts while its section is the target, Log Explorer otherwise.
    alertsLink?.toggleAttribute("aria-current", active);
    if (active) alertsLink?.setAttribute("aria-current", "page");
    if (logsCurrent) {
      if (active) logsLink.removeAttribute("aria-current");
      else logsLink.setAttribute("aria-current", logsCurrent);
    }
    if (!active) return;
    alerts.open = true;
    follow();
  }
  // The section is hidden until the signed-in workspace loads, and the log table above it grows as
  // results arrive; keep the section in view for a few seconds unless the person scrolls first.
  let following = null;
  function follow() {
    following?.disconnect();
    const stop = () => { following?.disconnect(); following = null; };
    const align = () => {
      if (location.hash !== "#incident-workspace") return stop();
      if (!alerts.hidden) alerts.scrollIntoView({ block: "start" });
    };
    following = new ResizeObserver(align);
    following.observe(document.body);
    new MutationObserver(align).observe(alerts, { attributes: true, attributeFilter: ["hidden"] });
    for (const event of ["wheel", "touchstart", "keydown", "mousedown"]) {
      window.addEventListener(event, stop, { once: true, passive: true });
    }
    setTimeout(stop, 5000);
    align();
  }
  window.addEventListener("hashchange", showAlerts);
  showAlerts();
})();
