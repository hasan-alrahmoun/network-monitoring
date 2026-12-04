const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const [modulePath, executablePath, origin, output] = process.argv.slice(2);
const { chromium } = require(modulePath);
const firstId = 9007199254740993n;
const hostileId = firstId + 26n;
const unassociatedId = firstId + 25n;
const historicalId = firstId + 24n;
const retiredDevice = firstId + 50n;
const listPath = '/syslog-events';

async function login(page, username) {
  await page.goto(origin + '/auth/login');
  await page.locator('[name=username]').fill(username);
  await page.locator('[name=password]').fill('PB integration synthetic fixture');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.waitForURL(origin + '/monitoring');
  await page.getByRole('button', { name: 'Inspect Synthetic router', exact: true }).waitFor();
}

async function listAfter(page, action) {
  const [request] = await Promise.all([
    page.waitForRequest(request => new URL(request.url()).pathname === listPath, { timeout: 10000 }),
    action(),
  ]);
  return new URL(request.url()).searchParams;
}
const inspect = (page, id) => page.getByRole('button', { name: 'View event ' + id, exact: true });
const apply = page => page.getByRole('button', { name: 'Apply filters' }).click();

// Delay the result after the real response, even if the original request is
// aborted, to exercise the stale-response protection in the browser.
async function holdResponse(page, endpoint) {
  await page.evaluate(path => {
    const fetch = window.fetch;
    window.syslogHeld = false;
    const pause = new Promise(resolve => { window.releaseSyslog = resolve; });
    window.fetch = async (input, options) => {
      if (new URL(input, location.origin).pathname !== path) return fetch(input, options);
      window.fetch = fetch;
      const response = await fetch(input, { ...options, signal: undefined });
      window.syslogHeld = true;
      await pause;
      return response;
    };
  }, endpoint);
}

async function releaseResponse(page) {
  await page.evaluate(async () => {
    window.releaseSyslog();
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
}

(async () => {
  const browser = await chromium.launch({ executablePath, headless: true });
  const checks = [];
  const browserErrors = [];
  try {
    const viewer = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await viewer.newPage();
    page.setDefaultTimeout(10000);
    page.on('pageerror', error => browserErrors.push(error.message));
    assert.equal((await viewer.request.get(origin + '/syslog')).status(), 401);
    await login(page, 'smoke-viewer');
    const monitoringRequests = [];
    page.on('request', request => {
      if (new URL(request.url()).pathname === '/monitoring-snapshot') monitoringRequests.push(request);
    });
    const initial = await listAfter(page, () => page.getByRole('link', { name: 'Syslog', exact: true }).click());
    assert.equal(initial.get('limit'), '25');
    assert.equal(BigInt(initial.get('to_us')) - BigInt(initial.get('from_us')), 3600000000n);
    assert.equal(initial.has('device_id'), false);
    assert.equal(await page.locator('#syslog-link').getAttribute('aria-current'), 'page');
    await inspect(page, hostileId).waitFor();
    const table = page.getByRole('region', { name: 'Stored Syslog events' });
    assert.equal(await table.locator('tbody tr').count(), 25);
    await table.getByText('Unassociated', { exact: true }).waitFor();
    await table.getByText('Parse failed', { exact: true }).waitFor();
    await table.getByText('Parsed preview (truncated)', { exact: true }).waitFor();
    assert.equal(monitoringRequests.length, 0);
    checks.push('Viewer opened a one-hour global view with no monitoring requests, explicit unassociated events, and parse status');

    const detail = page.locator('#syslog-detail');
    await inspect(page, hostileId).click();
    await detail.getByText('Stored raw text (truncated)', { exact: true }).waitFor();
    await detail.getByText('Parsed message', { exact: true }).waitFor();
    assert.equal(await detail.locator('img').count(), 0);
    assert.match(await detail.textContent(), /<img src=x onerror=alert\(1\)>/);
    await detail.getByText('Original bytes (Base64)', { exact: true }).click();
    assert.equal(await detail.locator('.syslog-bytes').textContent(), '/wA=');
    await holdResponse(page, listPath + '/' + hostileId);
    await inspect(page, hostileId).click();
    await page.waitForFunction(() => window.syslogHeld);
    await inspect(page, unassociatedId).click();
    await detail.getByText('Failed synthetic parse', { exact: true }).waitFor();
    await releaseResponse(page);
    await detail.getByText('Original bytes unavailable.', { exact: true }).waitFor();
    assert.match(await detail.textContent(), /Parsed messageUnavailable/);
    assert.equal(await inspect(page, unassociatedId).getAttribute('aria-pressed'), 'true');
    checks.push('Event details preserved hostile text, truncation and bounded Base64, and ignored a delayed previous selection');

    const next = await listAfter(page, () => page.getByRole('button', { name: 'Next event page' }).click());
    assert.equal(next.get('before_id'), String(firstId + 2n));
    assert.match(next.get('before_received_at'), /^\d+$/);
    assert.equal(next.get('to_us'), initial.get('to_us'));
    await page.getByRole('button', { name: 'First event page' }).waitFor();
    assert.equal(await table.locator('tbody tr').count(), 2);
    await detail.getByText('Select an event to see its stored detail.').waitFor();

    const filters = page.locator('#syslog-filters');
    await filters.getByLabel('Severity').selectOption('6');
    await holdResponse(page, listPath);
    await apply(page);
    await page.waitForFunction(() => window.syslogHeld);
    await page.getByText('Loading event list…', { exact: true }).waitFor();
    await page.getByLabel('Source IPv4').fill('198.51.100.7');
    await filters.getByLabel('Severity').selectOption('unknown');
    await page.getByLabel('Device association').selectOption('unlinked');
    await filters.getByLabel('Parse status').selectOption('FAILED');
    const filtered = await listAfter(page, () => apply(page));
    assert.equal(filtered.get('association'), 'unlinked');
    assert.equal(filtered.get('parse_status'), 'FAILED');
    assert.equal(filtered.get('source_address'), '198.51.100.7');
    assert.equal(filtered.get('severity'), 'unknown');
    assert.equal(filtered.has('before_id'), false);
    assert.equal(filtered.get('to_us'), initial.get('to_us'));
    await inspect(page, unassociatedId).waitFor();
    await releaseResponse(page);
    assert.equal(await table.locator('tbody tr').count(), 1);
    assert.equal(await inspect(page, unassociatedId).count(), 1);

    await page.route('**/syslog-events?*', route => route.fulfill({ status: 503, json: {} }), { times: 1 });
    const refreshed = await listAfter(page, () => page.getByRole('button', { name: 'Refresh events' }).click());
    assert(BigInt(refreshed.get('to_us')) > BigInt(initial.get('to_us')));
    await page.getByText('Event list unavailable.', { exact: false }).waitFor();
    const retried = await listAfter(page, () => page.getByRole('button', { name: 'Retry event list' }).click());
    assert.equal(retried.toString(), refreshed.toString());
    await inspect(page, unassociatedId).waitFor();
    await page.getByLabel('Source IPv4').fill('192.0.2.222');
    await apply(page);
    await page.getByText('No events match the applied filters in this window.').waitFor();
    checks.push('Tied rows paged exactly; filters reset the cursor, stale list results were ignored, and retry kept the refreshed query');

    await page.getByLabel('Source IPv4').fill('127.0.0.1');
    await filters.getByLabel('Severity').selectOption('4');
    await filters.getByLabel('Parse status').selectOption('SUCCESS');
    await page.getByLabel('Device association').selectOption('linked');
    await page.getByLabel('Stored device ID').fill(String(retiredDevice));
    const byId = await listAfter(page, () => apply(page));
    assert.equal(byId.get('device_id'), String(retiredDevice));
    await inspect(page, historicalId).waitFor();
    const historicalLink = table.getByRole('link', { name: /Retired synthetic router \(deleted\)/ });
    const historical = await listAfter(page, () => historicalLink.click());
    assert.equal(historical.get('device_id'), String(retiredDevice));
    await inspect(page, historicalId).waitFor();
    assert.equal(await table.locator('tbody tr').count(), 1);

    await page.goto(origin + '/monitoring/devices/1');
    const active = await listAfter(page, () => page.getByRole('link', { name: 'View stored Syslog' }).click());
    assert.equal(active.get('device_id'), '1');
    assert.equal(active.has('source_address'), false);
    await inspect(page, hostileId).waitFor();
    assert.equal(await inspect(page, historicalId).count(), 0);
    await filters.getByLabel('Time range').selectOption('1440');
    await filters.getByLabel('End time (UTC)').fill('2000-01-01T00:00');
    const empty = await listAfter(page, () => apply(page));
    assert.equal(BigInt(empty.get('to_us')) - BigInt(empty.get('from_us')), 86400000000n);
    await page.getByText('No stored events in this time window.').waitFor();
    checks.push('Device scope uses stored IDs across deletion and IP reuse, and distinguishes empty history from no matches');

    const admin = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const narrow = await admin.newPage();
    narrow.setDefaultTimeout(10000);
    narrow.on('pageerror', error => browserErrors.push(error.message));
    await login(narrow, 'smoke-admin');
    assert.equal(await narrow.locator('#admin-link').isVisible(), true);
    await narrow.getByRole('link', { name: 'Syslog', exact: true }).click();
    await inspect(narrow, hostileId).click();
    await narrow.getByText('Stored raw text (truncated)', { exact: true }).waitFor();
    const narrowTable = narrow.getByRole('region', { name: 'Stored Syslog events' });
    assert.equal(await narrow.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    assert.equal(await narrowTable.evaluate(element => element.scrollWidth > element.clientWidth), true);
    await narrow.route('**/auth/logout', route => route.fulfill({ status: 503, json: {} }), { times: 1 });
    await narrow.getByRole('button', { name: 'Sign out' }).click();
    await narrow.getByText('Request unavailable (503).', { exact: true }).waitFor();
    assert.equal(await narrow.locator('#notice').textContent(), 'Request unavailable (503).');
    assert.equal(new URL(narrow.url()).pathname, '/syslog');
    await viewer.clearCookies();
    await page.getByRole('button', { name: 'Refresh events' }).click();
    await page.waitForURL(origin + '/auth/login');
    assert.deepEqual(browserErrors, []);
    checks.push('Administrator opened event detail at 390px, saw a sign-out failure, and a 401 redirected Viewer to sign-in');
    await fs.writeFile(output, JSON.stringify(checks, null, 2));
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
