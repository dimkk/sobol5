import assert from 'node:assert/strict'
import { sha256 } from '../prepare.mjs'

// One fresh browser observation shared byte-for-byte across the three adapter invocations.
export async function observe(chromium, executablePath) {
  const html = '<!doctype html><meta charset=utf-8><style>body{background:navy;color:white}</style>' +
    '<output>pending</output><script>document.querySelector("output").textContent="transport-ready";' +
    'console.info("pr104-browser-diagnostic")</script>'
  const browser = await chromium.launch({executablePath, args:['--disable-background-networking','--no-sandbox']})
  try {
    const page = await browser.newPage({viewport:{width:240,height:160}, deviceScaleFactor:1})
    await page.route('**/*', route => route.abort())
    const observed = page.waitForEvent('console', {predicate:m => m.type() === 'info', timeout:8000})
    await page.setContent(html)
    const diagnostic = (await observed).text(), dom = await page.locator('output').innerText()
    assert.equal(diagnostic, 'pr104-browser-diagnostic')
    assert.equal(dom, 'transport-ready')
    const bytes = await page.screenshot({type:'png'})
    return { observation:JSON.stringify({dom,diagnostic}), png:bytes.toString('base64'),
      browser:{engine:browser.version(), htmlSha256:sha256(html), pngBytes:bytes.length, pngSha256:sha256(bytes)} }
  } finally { await browser.close() }
}
