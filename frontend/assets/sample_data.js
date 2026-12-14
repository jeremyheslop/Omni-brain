// Marks pages whose data still comes from the hackathon mock API instead of real systems.
// Remove a page from this list once its data source is live.
(() => {
  const notes = {
    "process_plans.html": "Projects and tasks are live from Accelo, read-only: changes must be made in Accelo for now.",
    "knowledge_base.html": "Sample data: these documents are fictional hackathon content, not real client documentation.",
    "ai_assistant.html": "Ticket, task, device and alert answers use live data. Documentation answers still come from fictional hackathon documents.",
  };
  const page = window.location.pathname.split("/").pop() || "index.html";
  const note = notes[page];
  if (!note) return;
  const show = () => {
    const banner = document.createElement("div");
    banner.setAttribute("role", "note");
    banner.textContent = note;
    banner.style.cssText = "margin:12px auto;max-width:1200px;padding:10px 14px;border:1px solid #d4a017;border-radius:8px;background:rgba(212,160,23,.12);color:var(--text);font-size:14px;";
    const main = document.querySelector("main");
    if (main) main.prepend(banner); else document.body.prepend(banner);
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", show); else show();
})();
