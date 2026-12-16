// Print brochures/*.html to PDF, on brand and ready to email.
//
// Through a headless browser rather than a PDF library, for the same reason
// tools/render_favicons.mjs does: the brochure is a page built from the
// site's own two typefaces, its inks and its door mark, and the browser is
// the thing that knows how to lay that out. A reportlab script would be a
// second, drifting idea of what the brand looks like.
//
// Served over HTTP rather than opened as file://. The page loads fonts and
// the door mark by relative path, and Chromium refuses a font fetched from
// a file:// document — the PDF comes out in Times, which looks like a bug
// nobody made and is easy to miss until it is in a customer's inbox.
//
// Needs playwright. This repo has no package.json, so install it next to the
// script and run from the repo root (node_modules/ is gitignored):
//   npm install playwright
//   node tools/render_brochure.mjs
//
// Paths resolve against the repo rather than the cwd, so it also runs from
// anywhere by absolute path.

import { createRequire } from 'module';
import { createServer } from 'http';
import { readFile } from 'fs/promises';
import { createReadStream, existsSync, statSync } from 'fs';
import { fileURLToPath } from 'url';
import { dirname, join, extname, normalize } from 'path';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

// Loaded through require rather than `import ... from 'playwright'`. An ESM
// import resolves only against node_modules directories on the path up from
// this file, so it finds a local `npm install` and nothing else; require
// also honours NODE_PATH and the global installs some machines put it in.
// The same line therefore works on a laptop with it installed next door and
// on a box where it is already there.
const { chromium } = createRequire(import.meta.url)('playwright');

const JOBS = [
  { html: 'brochures/tastings.html', out: 'brochures/tastings.pdf' },
];

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
  '.jpeg': 'image/jpeg',
  '.jpg': 'image/jpeg',
};

// A static server over the repo, bound to loopback and gone again when the
// script ends. Port 0 so two runs at once cannot collide.
const server = createServer((req, res) => {
  // normalize() first, or a path with .. in it reads outside the repo. This
  // serves only to a browser this script started, and the habit is still
  // worth keeping.
  const rel = normalize(decodeURIComponent(req.url.split('?')[0])).replace(/^(\.\.[/\\])+/, '');
  const path = join(ROOT, rel);
  if (!path.startsWith(ROOT) || !existsSync(path) || !statSync(path).isFile()) {
    res.writeHead(404).end('not found');
    return;
  }
  res.writeHead(200, { 'Content-Type': TYPES[extname(path)] || 'application/octet-stream' });
  createReadStream(path).pipe(res);
});

await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const base = `http://127.0.0.1:${server.address().port}`;

const executablePath = existsSync('/opt/pw-browsers/chromium')
  ? '/opt/pw-browsers/chromium' : undefined;
const browser = await chromium.launch(executablePath ? { executablePath } : {});

for (const { html, out } of JOBS) {
  const page = await browser.newPage();
  await page.goto(`${base}/${html}`, { waitUntil: 'load' });
  // Fonts load after `load` fires, and printing before they are ready is how
  // a brochure goes out set in the fallback serif.
  await page.evaluate(() => document.fonts.ready);

  await page.pdf({
    path: join(ROOT, out),
    format: 'Letter',
    // The sheet draws its own margins, so the PDF has none: anything here
    // would be added to the padding the page already has.
    margin: { top: 0, right: 0, bottom: 0, left: 0 },
    // Without this the cream ground and the wine rules are dropped — print
    // defaults strip backgrounds, and the brochure is mostly ground.
    printBackground: true,
  });

  const size = (await readFile(join(ROOT, out))).length;
  console.log(`${out}  ${(size / 1024).toFixed(0)}kB`);
  await page.close();
}

await browser.close();
server.close();
