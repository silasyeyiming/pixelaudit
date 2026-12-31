// Presentation language is local to the file's fragment. It never mutates
// the archived reports, JSON exports, evidence or machine-facing values.
const langParam = new URLSearchParams(location.hash.slice(1)).get("lang");
const EN = langParam === "en" || (langParam !== "zh" && document.documentElement.lang === "en");
const L = (zh, en) => EN ? en : zh;
document.documentElement.lang = EN ? "en" : "zh-CN";
const language = $("language");
language.textContent = EN ? "中文" : "English";
language.lang = EN ? "zh-CN" : "en";
language.onclick = () => {
  const params = new URLSearchParams(location.hash.slice(1));
  params.set("lang", EN ? "zh" : "en");
  history.replaceState(null, "", "#" + params);
  location.reload();
};
if (EN) {
  document.title = "PixelAudit · Offline report";
  $("download").lastChild.textContent = "Export JSON";
  $("query").placeholder = "Sample ID or #";
  $("position").title = "Position in the filtered list. # refers to the original report.";
  $("empty").firstChild.textContent = "No matching samples. ";
  $("next-step").firstElementChild.textContent = "Next";
  const footer = document.querySelector("footer");
  footer.lastChild.textContent = " · Offline. Review digests and configuration before sharing.";
  for (const [id, label] of Object.entries({
    overview: "Batch overview", patterns: "Groups", query: "Sample ID or original report #",
    status: "Filter status", sample: "Select sample", previous: "Previous sample", next: "Next sample",
    brief: "Review and handoff", "copy-agent": "Copy for Agent", comparison: "Check by report number",
    explain: "Read-only trials", steps: "Capture stage", transfer: "Batch handoff",
    "share-text": "Check privacy before copying"
  })) $(id).setAttribute("aria-label", label);
  for (const [id, text] of Object.entries({
    clear: "Clear filters", "copy-summary": "Copy findings", "copy-agent": "Copy for Agent",
    "copy-sample": "Share sample", "close-share": "Close", "confirm-copy": "Copy",
    "share-privacy": "Summaries omit paths, business IDs and border colors. Detailed JSON may contain measured colors. Keep original evidence and obtain permission before sharing."
  })) $(id).textContent = text;
  const filters = ["All samples", "Exceptions", "Incomplete", "Confirmed", "Input violation", "Passed"];
  [...$("status").options].forEach((option, i) => option.textContent = filters[i]);
}
function invalidReport(message) {
  $("overview").replaceChildren(div("warning", message));
  $("download").disabled = true;
  $("detail").hidden = true;
  $("evidence").hidden = true;
}
