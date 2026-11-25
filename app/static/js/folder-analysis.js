"use strict";
// Analyse a data folder: create a dataset, upload every log file of the folder as one batch, then follow the
// import and the two detectors the worker queues once the whole batch is imported.
(() => {
  const t = window.logsenseTranslate;
  const root = document.getElementById("folder-analysis");
  if (!root) return;
  const form = document.getElementById("folder-form"),
    input = document.getElementById("folder-input"),
    nameInput = document.getElementById("folder-name"),
    start = document.getElementById("folder-start"),
    summary = document.getElementById("folder-summary"),
    steps = document.getElementById("folder-steps"),
    done = document.getElementById("folder-done"),
    openLink = document.getElementById("folder-open"),
    logsLink = document.getElementById("folder-logs");
  const LIMIT = 16 * 1024 * 1024, MAX_FILES = 50, POLL_MS = 1500, MAX_WAIT_MS = 20 * 60 * 1000;
  const EXTENSION = /\.(log|txt|csv)$/i;
  const DETECTORS = { rule: "Rule detector", isolation_forest: "Isolation Forest" };
  const ERRORS = {
    insufficient_data: "The log covers too short a time to split into training, validation and test periods.",
    no_events: "No event could be read from these files.",
    mixed_log_formats: "This folder mixes log formats; keep files of one format per folder.",
    range_too_long: "The log spans more than a year; analyse a shorter period.",
  };
  let chosen = [], session = null, running = false;

  const megabytes = (bytes) => (bytes / 1024 / 1024).toFixed(1);
  const hex = (count) => {
    const bytes = new Uint8Array(count);
    crypto.getRandomValues(bytes);
    return [...bytes].map((value) => value.toString(16).padStart(2, "0")).join("");
  };

  async function request(path, method = "GET", body = undefined) {
    const options = { method, headers: { Accept: "application/json" } };
    if (method !== "GET") options.headers["X-CSRF-Token"] = session?.csrf_token || "";
    if (body instanceof FormData) options.body = body;
    else if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const response = await fetch(path, options);
    let data = {};
    try { data = await response.json(); } catch (_) { /* reported below */ }
    if (!response.ok) throw new Error(data.error?.message || data.error?.code || t("Operation failed"));
    return data;
  }

  // One list item per stage; each shows a status dot (ok, info, bad or idle) and a line of text.
  function step(key, label) {
    let item = steps.querySelector(`[data-step="${key}"]`);
    if (!item) {
      item = document.createElement("li");
      item.dataset.step = key;
      const title = document.createElement("span");
      title.className = "folder-step-title";
      title.textContent = label;
      const state = document.createElement("span");
      state.className = "ui-status idle";
      item.append(title, state);
      steps.append(item);
    }
    return (kind, text) => {
      const state = item.lastElementChild;
      state.className = "ui-status " + kind;
      state.textContent = text;
    };
  }

  function choose(keepSummary = false) {
    const files = [...input.files];
    const name = files[0]?.webkitRelativePath?.split("/")[0] || "";
    const usable = files.filter((file) => {
      const base = file.name;
      return !base.startsWith(".") && EXTENSION.test(base) && file.size > 0;
    });
    const tooLarge = usable.filter((file) => file.size > LIMIT);
    chosen = usable.filter((file) => file.size <= LIMIT).sort((a, b) => a.webkitRelativePath.localeCompare(b.webkitRelativePath));
    const skipped = files.length - chosen.length;
    if (!nameInput.value || nameInput.dataset.auto === "true") {
      nameInput.value = name;
      nameInput.dataset.auto = "true";
    }
    if (keepSummary) { /* keep the message of the run that just ended */ }
    else if (!files.length) summary.textContent = t("No folder chosen.");
    else if (!chosen.length) summary.textContent = t("No .log, .txt or .csv file of at most 16 MiB in this folder.");
    else if (chosen.length > MAX_FILES) summary.textContent = t("At most {0} files per folder; this folder has {1}.", MAX_FILES, chosen.length);
    else {
      const total = chosen.reduce((sum, file) => sum + file.size, 0);
      summary.textContent = t("{0} log files · {1} MB · {2} other files skipped", chosen.length, megabytes(total), skipped)
        + (tooLarge.length ? " · " + t("{0} files larger than 16 MiB skipped", tooLarge.length) : "");
    }
    start.disabled = running || !chosen.length || chosen.length > MAX_FILES || !session;
  }

  function datasetKey(name) {
    const ascii = name.normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/đ/g, "d").replace(/Đ/g, "D");
    const slug = ascii.replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^[^A-Za-z0-9]+|-+$/g, "").slice(0, 60);
    return (slug || "folder") + "-" + hex(3);
  }

  async function upload(datasetId, file, batch, index) {
    const data = new FormData();
    const form = await request("/api/v1/forms/csrf");
    data.set("csrf_token", form.csrf_token);
    data.set("dataset_id", String(datasetId));
    data.set("idempotency_key", `folder-${batch}-${index}`);
    data.set("batch_key", batch);
    data.set("batch_total", String(chosen.length));
    data.set("file", file, file.name);
    return request("/api/v1/uploads", "POST", data);
  }

  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  async function follow(uploads, dataset) {
    const importStep = step("import", t("Import the log lines"));
    const started = Date.now();
    let analysis = [];
    while (Date.now() - started < MAX_WAIT_MS) {
      const states = await Promise.all(uploads.map((item) => request(item.status_url)));
      const total = states.reduce((sum, item) => sum + item.total_lines, 0);
      const processed = states.reduce((sum, item) => sum + Math.min(item.processed_count, item.total_lines), 0);
      const failed = states.filter((item) => item.state === "failed");
      const finished = states.every((item) => ["completed", "failed"].includes(item.state));
      if (!finished) importStep("info", t("{0} of {1} lines imported", processed.toLocaleString(), total.toLocaleString()));
      else if (failed.length === states.length) {
        importStep("bad", t(ERRORS[failed[0].error_code] || "Import failed · {0}.", failed[0].error_code));
        return;
      } else {
        const events = states.reduce((sum, item) => sum + item.parsed_events, 0);
        importStep(failed.length ? "warn" : "ok", t("{0} events imported", events.toLocaleString())
          + (failed.length ? " · " + t("{0} files failed", failed.length) : ""));
      }
      analysis = states.find((item) => item.analysis_jobs?.length)?.analysis_jobs || [];
      for (const job of analysis) {
        const label = t(DETECTORS[job.detector] || job.detector);
        const set = step(job.detector, label);
        if (job.state === "completed") set("ok", t("{0} anomalies found", (job.anomalies ?? 0).toLocaleString()));
        else if (job.state === "failed") set("bad", t(ERRORS[job.error_code] || "Analysis failed."));
        else set("info", job.state === "running" ? t("Running…") : t("Waiting for the worker…"));
      }
      if (analysis.length && analysis.every((job) => ["completed", "failed"].includes(job.state))) break;
      await wait(POLL_MS);
    }
    openLink.href = `/?source=db-${dataset.id}`;
    logsLink.href = `/?workspace=logs&dataset_id=${dataset.id}`;
    done.hidden = false;
    openLink.focus({ preventScroll: false });
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (running || !chosen.length || chosen.length > MAX_FILES) return;
    const name = nameInput.value.trim() || "Folder";
    running = true;
    start.disabled = input.disabled = nameInput.disabled = true;
    steps.replaceChildren();
    steps.hidden = false;
    done.hidden = true;
    const create = step("dataset", t("Create the dataset"));
    let dataset = null, accepted = 0, failed = false;
    try {
      create("info", t("Creating…"));
      dataset = (await request("/api/v1/datasets", "POST", { name, dataset_key: datasetKey(name), data_mode: "real" })).dataset;
      create("ok", `${dataset.name} · ${dataset.dataset_key}`);
      const send = step("upload", t("Upload the files"));
      const batch = hex(16), uploads = [];
      for (const [index, file] of chosen.entries()) {
        send("info", t("{0} of {1} · {2}", index + 1, chosen.length, file.name));
        try {
          uploads.push(await upload(dataset.id, file, batch, index));
          accepted++;
        } catch (error) {
          send("bad", t("{0}: {1}", file.name, error.message));
          throw error;
        }
      }
      send("ok", t("{0} files · format {1}", uploads.length, t(uploads[0].log_format_name)));
      await follow(uploads, dataset);
    } catch (error) {
      failed = true;
      summary.textContent = t("Folder analysis stopped: {0}", error.message);
      // No file was accepted: remove the empty dataset this run created, so a retry starts clean.
      if (dataset && !accepted) {
        try {
          await request(`/api/v1/datasets/${dataset.id}`, "DELETE");
          create("idle", t("Empty dataset removed."));
        } catch (_) { /* the empty dataset stays listed; it can be deleted on this page */ }
      }
    } finally {
      running = false;
      input.disabled = nameInput.disabled = false;
      choose(failed);
    }
  });

  input.addEventListener("change", choose);
  nameInput.addEventListener("input", () => { nameInput.dataset.auto = "false"; });
  request("/api/v1/auth/me").then((detail) => { session = detail; choose(); })
    .catch(() => { summary.textContent = t("Sign in again to analyse a folder."); });
})();
