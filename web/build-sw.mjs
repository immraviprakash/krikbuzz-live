import { readFile, writeFile, readdir } from 'node:fs/promises'
import { createHash } from 'node:crypto'
const assets = (await readdir('dist/assets'))
  .filter((f) => /\.(css|js)$/.test(f))
  .map((f) => '/assets/' + f)
const shell = [
  '/',
  '/appearance.js',
  '/mark.svg',
  '/cricket-ball.svg',
  '/cricket-bat.svg',
  '/batting-stance.svg',
  '/batting-drive.svg',
  '/icon-192.png',
  '/icon-512.png',
  '/manifest.webmanifest',
  '/fonts/BarlowCondensed-BoldItalic.ttf',
  '/fonts/inter-latin-wght-normal.woff2',
  ...assets,
]
const worker = await readFile('sw.js', 'utf8')
const version = createHash('sha256')
  .update(worker + JSON.stringify(shell))
  .update(
    Buffer.concat(
      await Promise.all(
        shell.map((path) => readFile('dist' + (path === '/' ? '/index.html' : path))),
      ),
    ),
  )
  .digest('hex')
  .slice(0, 16)
await writeFile(
  'dist/sw.js',
  'const VERSION=' + JSON.stringify(version) + ', SHELL=' + JSON.stringify(shell) + ';\n' + worker,
)
