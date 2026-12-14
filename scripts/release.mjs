#!/usr/bin/env node
// Prepare a release: run once, after the work is committed, before it goes to the team.
//
//   node scripts/release.mjs patch "Title" "First note" "Second note" …     1.0.0 -> 1.0.1
//   node scripts/release.mjs minor "Title" "First note" …                   1.0.x -> 1.1.0
//   node scripts/release.mjs major "Title" "First note" …                   1.x.y -> 2.0.0
//
// Updates VERSION, adds the entry to frontend/assets/whats_new.js, commits both and tags vX.Y.Z.
// It does not push: run `git push --follow-tags` when ready. The running site picks the new
// number up on the next page load (no restart needed).
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const [kind, title, ...items] = process.argv.slice(2);
if (!['patch', 'minor', 'major'].includes(kind) || !title || !items.length) {
  console.error('Usage: node scripts/release.mjs patch|minor|major "Title" "First note" ["Second note" …]');
  process.exit(1);
}
const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8' }).trim();

const versionFile = path.join(root, 'VERSION');
const notesPath = 'frontend/assets/whats_new.js';
const notesFile = path.join(root, notesPath);
const [maj, min, pat] = fs.readFileSync(versionFile, 'utf8').trim().split('.').map(Number);
if (![maj, min, pat].every(Number.isInteger)) throw new Error('VERSION must look like 1.0.0');
const next = kind === 'major' ? `${maj + 1}.0.0` : kind === 'minor' ? `${maj}.${min + 1}.0` : `${maj}.${min}.${pat + 1}`;
const tag = `v${next}`;
if (git('tag', '--list', tag)) throw new Error(`Tag ${tag} already exists`);
if (git('status', '--porcelain', '--', 'VERSION', notesPath)) throw new Error(`VERSION or ${notesPath} has uncommitted changes; commit or revert them first`);

const MARK = '  // release.mjs inserts new releases below this line\n';
const notes = fs.readFileSync(notesFile, 'utf8');
if (!notes.includes(MARK)) throw new Error(`Marker line missing from ${notesPath}`);
const date = new Date().toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' });
const entry = `  {\n    version: ${JSON.stringify(next)},\n    date: ${JSON.stringify(date)},\n    title: ${JSON.stringify(title)},\n    items: [\n${items.map((i) => `      ${JSON.stringify(i)},`).join('\n')}\n    ],\n  },\n`;
fs.writeFileSync(notesFile, notes.replace(MARK, MARK + entry));
fs.writeFileSync(versionFile, `${next}\n`);

git('add', 'VERSION', notesPath);
git('commit', '-m', `Release ${tag}: ${title}`);
git('tag', '-a', tag, '-m', title);
console.log(`Released ${tag}. Push with: git push --follow-tags`);
