const { createServer } = require("node:http");
const { readFileSync } = require("node:fs");
const { basename, extname, join } = require("node:path");
const { execFileSync } = require("node:child_process");

const ROOT = join(__dirname, "..");

// The running release: VERSION, plus "+N" when N commits have landed since VERSION last changed
// (a release step that was skipped), and the build's commit date and hash. Same scheme as OmniSeer.
function versionInfo() {
  const release = readFileSync(join(ROOT, "VERSION"), "utf8").trim();
  const git = (...args) => execFileSync("git", args, { cwd: ROOT, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
  let suffix = "";
  let build = "unknown";
  try {
    const bumpedAt = git("log", "-1", "--format=%H", "--", "VERSION");
    const count = bumpedAt ? git("rev-list", "--count", `${bumpedAt}..HEAD`) : "";
    if (/^[1-9]\d*$/.test(count)) suffix = `+${count}`;
    const when = new Date(git("log", "-1", "--format=%cI"));
    const day = when.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
    const time = when.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
    build = `${day}, ${time} · ${git("rev-parse", "--short", "HEAD")}`;
    if (git("status", "--porcelain", "--untracked-files=no")) build += " · uncommitted changes";
  } catch {
    // Not a git checkout (e.g. the Docker image): the release number alone.
  }
  return { release: release + suffix, build };
}

createServer((request, response) => {
  const path = new URL(request.url, "http://localhost").pathname;
  if (path === "/version.json") {
    try {
      response.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" }).end(JSON.stringify(versionInfo()));
    } catch {
      response.writeHead(404).end();
    }
    return;
  }
  const filename = path === "/" ? "index.html" : basename(path);
  const type = { ".html": "text/html; charset=utf-8", ".png": "image/png", ".jpeg": "image/jpeg", ".jpg": "image/jpeg", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8" }[extname(filename)];
  if (!type) {
    response.writeHead(404).end();
    return;
  }
  try {
    const content = readFileSync(join(__dirname, "assets", filename));
    response.writeHead(200, { "Content-Type": type, "Cache-Control": "no-cache" }).end(content);
  } catch {
    response.writeHead(404).end("Not found");
  }
}).listen(Number(process.env.FRONTEND_PORT) || 3000, process.env.FRONTEND_HOST || "127.0.0.1", () => {
  console.log(`Frontend running at http://127.0.0.1:${Number(process.env.FRONTEND_PORT) || 3000}`);
});
