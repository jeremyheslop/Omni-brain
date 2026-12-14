// Release number beside the Omni-brain name in the header. Click it for "What's new".
// A "New" pill stays until this browser has opened the notes for the running release.
// The running release comes from /version.json (frontend/server.js reads VERSION and git).
(() => {
  const SEEN_KEY = "omni-brain:seenRelease";
  const notes = window.OMNI_WHATS_NEW || [];

  const el = (tag, style, text) => {
    const node = document.createElement(tag);
    if (style) node.style.cssText = style;
    if (text != null) node.textContent = text;
    return node;
  };
  const readSeen = () => { try { return localStorage.getItem(SEEN_KEY) || ""; } catch { return ""; } };
  const writeSeen = (v) => { try { localStorage.setItem(SEEN_KEY, v); } catch { /* private window */ } };

  function openDialog(info, onClose) {
    const overlay = el("div", "position:fixed;inset:0;z-index:10000;display:flex;align-items:flex-start;justify-content:center;padding:80px 16px 16px;background:rgba(0,0,0,.4);");
    const box = el("div", "width:100%;max-width:680px;max-height:75vh;overflow-y:auto;border-radius:10px;background:var(--panel,#fff);color:var(--text,#222);border:1px solid var(--line,#ddd);box-shadow:0 12px 40px rgba(0,0,0,.25);");
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-modal", "true");
    box.setAttribute("aria-label", "What's new in Omni-brain");
    const head = el("div", "display:flex;align-items:center;justify-content:space-between;padding:12px 20px;border-bottom:1px solid var(--line,#ddd);");
    const titles = el("div");
    titles.append(el("div", "font-size:18px;font-weight:650;", "What’s new in Omni-brain"),
      el("div", "font-size:12px;color:var(--muted,#666);", `You’re on v${info.release} · build ${info.build}`));
    const close = el("button", "border:0;background:none;color:var(--muted,#666);font-size:16px;cursor:pointer;padding:4px 8px;", "✕");
    close.type = "button";
    close.setAttribute("aria-label", "Close");
    head.append(titles, close);
    const body = el("div", "padding:16px 20px;display:grid;gap:20px;");
    const unlisted = (String(info.release).match(/\+(\d+)$/) || [])[1];
    if (unlisted) {
      body.append(el("div", "border:1px solid #d4a017;background:rgba(212,160,23,.12);border-radius:6px;padding:8px 12px;font-size:14px;",
        `This build has ${unlisted} change${unlisted === "1" ? "" : "s"} made after the last release that ${unlisted === "1" ? "is" : "are"} not written up here yet.`));
    }
    for (const r of notes) {
      const section = el("div");
      const line = el("div", "display:flex;flex-wrap:wrap;align-items:baseline;gap:8px;");
      line.append(el("span", "border-radius:4px;background:var(--accent,#2563eb);color:#fff;padding:1px 8px;font-size:12px;font-weight:650;", `v${r.version}`),
        el("span", "font-size:15px;font-weight:650;", r.title),
        el("span", "font-size:12px;color:var(--muted,#666);", r.date));
      const list = el("ul", "margin:8px 0 0;padding-left:20px;display:grid;gap:4px;font-size:14px;line-height:1.45;");
      for (const item of r.items) list.append(el("li", "", item));
      section.append(line, list);
      body.append(section);
    }
    box.append(head, body);
    overlay.append(box);
    const done = () => { overlay.remove(); document.removeEventListener("keydown", onKey); onClose(); };
    const onKey = (e) => { if (e.key === "Escape") done(); };
    overlay.addEventListener("click", (e) => { if (e.target === overlay) done(); });
    close.addEventListener("click", done);
    document.addEventListener("keydown", onKey);
    document.body.append(overlay);
    close.focus();
  }

  async function mount() {
    const brand = document.querySelector("header .brand");
    if (!brand) return;
    let info = { release: notes[0] ? notes[0].version : "?", build: "unknown" };
    try {
      const res = await fetch("/version.json", { cache: "no-store" });
      if (res.ok) info = await res.json();
    } catch { /* opened as a file: fall back to the newest note */ }

    const wrap = el("span", "display:inline-flex;align-items:center;gap:6px;margin-left:-4px;");
    const badge = el("button", "border:1px solid var(--line,#ddd);background:transparent;color:var(--muted,#666);border-radius:999px;padding:2px 9px;font-size:12px;font-weight:600;cursor:pointer;", `v${info.release}`);
    badge.type = "button";
    badge.title = `What’s new · build ${info.build}`;
    badge.setAttribute("aria-label", `Version ${info.release}. Show what's new`);
    const pill = el("button", "border:0;background:var(--accent,#2563eb);color:#fff;border-radius:999px;padding:2px 9px;font-size:12px;font-weight:650;cursor:pointer;", "New — see what changed");
    pill.type = "button";
    const show = () => openDialog(info, () => { writeSeen(info.release); pill.remove(); });
    badge.addEventListener("click", show);
    pill.addEventListener("click", show);
    wrap.append(badge);
    if (readSeen() !== info.release) wrap.append(pill);
    brand.insertAdjacentElement("afterend", wrap);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount); else mount();
})();
