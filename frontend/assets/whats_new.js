// "What's new" notes, newest release first. Shown from the version number in the header
// (version_badge.js). Each new release raises a "New" pill in every browser until it is clicked.
//
// Versioning: MAJOR.MINOR.PATCH lives in the repo-root VERSION file. To release, after the work
// is committed, run:
//   node scripts/release.mjs patch|minor|major "Title" "First note" "Second note" …
// which updates VERSION, adds an entry here, commits both and tags vMAJOR.MINOR.PATCH.
//   major  a "new and improved Omni-brain" moment: redesign, or a batch of big features
//   minor  a notable new feature or page
//   patch  fixes, tweaks and small additions
window.OMNI_WHATS_NEW = [
  // release.mjs inserts new releases below this line
  {
    version: "1.0.0",
    date: "December 14, 2026",
    title: "Live Accelo and N-central data",
    items: [
      "Tickets, Tasks, My Assignments, Process Plans and the client and staff lists now show real Accelo data, refreshed every 5 minutes. Omni-brain reads Accelo only: changes are still made in Accelo.",
      "Device Monitoring shows your real N-central devices (from OmniSeer, updated at 6 AM and 8 PM), with each device's OmniSeer client name.",
      "Alerts are built from N-central patch and status data: offline servers and failed patch engines are critical; failed high-priority patches and long-unactioned patches are warnings.",
      "Dashboard counts for tickets, tasks, devices and alerts are live.",
      "Omni-brain runs on its own at http://127.0.0.1:3100 and starts automatically with the computer; no Docker needed.",
      "Pages that still show sample content (Knowledge Base and the AI Assistant's documentation answers) say so in a yellow note.",
    ],
  },
  {
    version: "0.9.0",
    date: "November 8, 2026",
    title: "Hackathon prototype",
    items: [
      "Built at the SU GullHacks Omni Brain challenge: Command Center dashboard, Tickets, Tasks, My Assignments, Process Plans, Device Monitoring, Alerts, Knowledge Base and AI Assistant, all on fictional sample data.",
    ],
  },
];
