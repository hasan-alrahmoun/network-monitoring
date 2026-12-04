const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const [modulePath, executablePath, origin, output] = process.argv.slice(2);
const { chromium } = require(modulePath);
const largeId = 9007199254740993n;
const base = '/devices/1/snmp';

async function login(page, username) {
  await page.goto(origin + '/auth/login');
  await page.locator('[name=username]').fill(username);
  await page.locator('[name=password]').fill('PB integration synthetic fixture');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.waitForURL(origin + '/monitoring');
  await page.getByRole('button', { name: 'Inspect Synthetic router', exact: true }).waitFor();
}

async function requestAfter(page, path, action) {
  const [request] = await Promise.all([
    page.waitForRequest(request => new URL(request.url()).pathname === path, { timeout: 10000 }),
    action(),
  ]);
  return new URL(request.url()).searchParams;
}

async function delayOldDetail(page, first, second) {
  await page.evaluate(path => {
    const fetch = window.fetch;
    const pause = new Promise(resolve => { window.deliverOldDetail = resolve; });
    window.fetch = async (input, options) => {
      if (input !== path) return fetch(input, options);
      window.fetch = fetch;
      const old = await fetch(input, { ...options, signal: undefined });
      window.oldDetailReady = true;
      await pause;
      return old;
    };
  }, first);
  await page.getByRole('button', { name: 'Inspect interface 1', exact: true }).click();
  await page.waitForFunction(() => window.oldDetailReady);
  await page.getByText('Loading interface detail…', { exact: true }).waitFor();
  const current = await requestAfter(page, second + '/history',
    () => page.getByRole('button', { name: 'Inspect interface 2', exact: true }).click());
  assert.equal(current.has('after_id'), false);
  await page.getByText('No stored sample for this interface.', { exact: true }).waitFor();
  await page.getByText('No stored samples in this window.', { exact: true }).waitFor();
  await page.evaluate(async () => {
    window.deliverOldDetail();
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
  assert.equal(await page.locator('#snmp-interface-title').textContent(), 'Interface 2 samples');
  assert.match(await page.locator('#snmp-interface-detail').textContent(), /Synthetic interface 2/);
}

(async () => {
  const browser = await chromium.launch({ executablePath, headless: true });
  const checks = [];
  const browserErrors = [];
  try {
    const viewer = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await viewer.newPage();
    page.on('pageerror', error => browserErrors.push(error.message));
    assert.equal((await viewer.request.get(origin + base + '/interfaces')).status(), 401);
    assert.equal((await viewer.request.get(origin + '/monitoring/devices/1')).status(), 401);
    const telemetry = [];
    page.on('request', request => { if (new URL(request.url()).pathname.startsWith(base)) telemetry.push(request.url()); });
    await login(page, 'smoke-viewer');
    assert.equal(await page.locator('#device-snmp').isHidden(), true);
    assert.deepEqual(telemetry, []);
    assert.equal((await viewer.request.get(origin + '/administration')).status(), 403);

    const collectionsPath = base + '/collections';
    const initial = await requestAfter(page, collectionsPath,
      () => page.getByRole('link', { name: 'Full details' }).first().click());
    assert.equal(BigInt(initial.get('to_us')) - BigInt(initial.get('from_us')), 86400000000n);
    assert.equal(initial.get('limit'), '25');
    const inventory = page.locator('#snmp-inventory');
    const first = page.getByRole('button', { name: 'Inspect interface 1', exact: true });
    await first.waitFor();
    assert.match(await inventory.textContent(), /Latest SNMP collection outcomeRequest timeout/);
    assert.equal(await page.locator('#inspector .state').textContent(), 'UP');
    assert.equal(await inventory.locator('img').count(), 0);
    await inventory.getByText('<img src=x onerror=alert(1)>', { exact: true }).waitFor();
    checks.push('Viewer detail is scoped to one device and keeps stored SNMP separate from ICMP');

    const continued = await requestAfter(page, base + '/interfaces',
      () => page.getByRole('button', { name: 'Next interface page' }).click());
    assert.equal(continued.get('after_if_index'), '25');
    await page.getByRole('button', { name: 'Inspect interface 26' }).waitFor();
    const restarted = await requestAfter(page, base + '/interfaces',
      () => page.getByRole('button', { name: 'First interface page' }).click());
    assert.equal(restarted.has('after_if_index'), false);
    await first.waitFor();

    const detailPath = base + '/interfaces/' + largeId;
    const samplesPath = detailPath + '/history';
    const firstSamples = await requestAfter(page, samplesPath, () => first.click());
    assert.equal(firstSamples.has('after_id'), false);
    const latest = page.getByRole('region', { name: 'Latest stored sample' });
    await latest.waitFor();
    assert.match(await latest.locator('tbody tr').textContent(), /UTCDownUp18446744073709551615Unavailable/);
    const sampleTable = page.getByRole('region', { name: 'Stored interface samples' });
    await sampleTable.getByRole('cell', { name: '0', exact: true }).waitFor();
    const nextSamples = await requestAfter(page, samplesPath,
      () => page.getByRole('button', { name: 'Next sample page' }).click());
    assert.equal(nextSamples.get('after_id'), String(largeId+24n));
    assert.match(nextSamples.get('after_collected_at'), /^\d+$/);
    await page.getByRole('button', { name: 'First sample page' }).waitFor();
    checks.push('Inventory and samples page with exact IDs, Counter64 strings, nulls, and real zero values');

    await page.route('**/devices/1/snmp/collections?*',
      route => route.fulfill({ status: 503, json: { detail: 'service_unavailable' } }), { times: 1 });
    const nextCollections = await requestAfter(page, collectionsPath,
      () => page.getByRole('button', { name: 'Next collection page' }).click());
    assert.equal(nextCollections.get('after_id'), String(largeId+24n));
    const retried = await requestAfter(page, collectionsPath,
      () => page.getByRole('button', { name: 'Retry collection history' }).click());
    assert.equal(retried.toString(), nextCollections.toString());
    await page.getByRole('button', { name: 'First collection page' }).waitFor();

    await page.getByLabel('History range').selectOption('168');
    const historyEnd = page.locator('#snmp-window').getByLabel('End time (UTC)');
    await historyEnd.fill('2000-01-01T00:00');
    const [sampleWindow, collectionWindow] = await Promise.all([
      page.waitForRequest(request => new URL(request.url()).pathname === samplesPath),
      page.waitForRequest(request => new URL(request.url()).pathname === collectionsPath),
      page.getByRole('button', { name: 'Apply to samples and collections' }).click(),
    ]);
    for (const request of [sampleWindow, collectionWindow]) {
      const params = new URL(request.url()).searchParams;
      assert.equal(params.get('to_us'), '946684800000000');
      assert.equal(BigInt(params.get('to_us')) - BigInt(params.get('from_us')), 604800000000n);
      assert.equal(params.has('after_id'), false);
      assert.equal(params.has('after_collected_at'), false);
    }
    await page.getByText('No stored samples in this window.', { exact: true }).waitFor();
    await page.getByText('No stored collections in this window.', { exact: true }).waitFor();
    await historyEnd.fill('');
    await page.getByRole('button', { name: 'Apply to samples and collections' }).click();
    await sampleTable.getByRole('cell', { name: '0', exact: true }).waitFor();
    checks.push('Collection retry keeps its cursor and an applied UTC window resets both histories');

    await delayOldDetail(page, detailPath, base + '/interfaces/' + (largeId+1n));
    await page.getByRole('link', { name: 'Back to monitoring' }).click();
    const otherDevice = page.getByRole('row').filter({ hasText: 'Empty synthetic router' });
    const otherLink = otherDevice.getByRole('link', { name: 'Full details' });
    assert.equal(await otherLink.getAttribute('href'), '/monitoring/devices/' + largeId);
    const emptyPath = '/devices/' + largeId + '/snmp/interfaces';
    const empty = await requestAfter(page, emptyPath, () => otherLink.click());
    assert.equal(empty.has('after_if_index'), false);
    await page.getByText('No current interfaces in this inventory page.', { exact: true }).waitFor();
    assert.equal(await page.locator('#snmp-interface-title').textContent(), 'Interface samples');
    checks.push('A delayed prior interface response is ignored and device navigation resets selection and cursors');

    const admin = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const narrow = await admin.newPage();
    narrow.on('pageerror', error => browserErrors.push(error.message));
    await login(narrow, 'smoke-admin');
    assert.equal(await narrow.locator('#admin-link').isVisible(), true);
    assert.equal((await admin.request.get(origin + '/administration')).status(), 200);
    await narrow.goto(origin + '/monitoring/devices/1');
    await narrow.getByRole('link', { name: 'View stored SNMP' }).click();
    await narrow.getByRole('button', { name: 'Inspect interface 1', exact: true }).click();
    const narrowSamples = narrow.getByRole('region', { name: 'Stored interface samples' });
    await narrowSamples.waitFor();
    assert.equal(await narrow.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    assert.equal(await narrowSamples.evaluate(element => element.scrollWidth > element.clientWidth), true);
    await viewer.clearCookies();
    await page.getByRole('button', { name: 'Reload SNMP' }).click();
    await page.waitForURL(origin + '/auth/login');
    assert.deepEqual(browserErrors, []);
    checks.push('Administrator inspected SNMP at 390px, and a missing session returned the Viewer to sign-in');
    await fs.writeFile(output, JSON.stringify(checks, null, 2));
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
