// Opt-in live-app check. Only fictional input and fresh temporary browser storage.
// No application code is changed. No server mutation or third-party request is allowed.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createStateLens } from './state-lens-v0.7.0-experimental.1.mjs';

const require = createRequire(new URL('../tools/playwright-state-lens/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const ORIGIN = 'https://meisai-lens.vercel.app';
const KEY = 'meisai-lens:data:v1';
const MERCHANT = 'カフェ こもれび';
const AMOUNT = 1731;
const FILE_NAME = 'state-lens-synthetic.csv';
const COMMON_SHA = '7fa480e5d8286d3c7ae51c695bb0e9d16f24ef8f712438c37338451736e2437c';
const EXPECTED_ASSETS = {
  '/_next/static/chunks/3w_8ynrp9pvv7.js': 'df7c6510f45cdad902225fc20ba2a85e1bf4acda6faf15b0ad244bef5ced7466',
  '/_next/static/chunks/10qk6v6416kh8.js': '273a53e7e267ffba3a532d5d7c9ce70d6716c22a4fb3f02fa6acd1d9e5c608cd',
};
const hash = data => createHash('sha256').update(data).digest('hex');
const commonBytes = await readFile(new URL('./state-lens-v0.7.0-experimental.1.mjs', import.meta.url));
assert.equal(hash(commonBytes), COMMON_SHA, 'Use the unchanged public common0.7 file');
const output = process.argv[2] ?? await mkdtemp(join(tmpdir(), 'state-lens-merchant-rules-'));
if (process.argv[2]) await mkdir(output); // Refuse to replace an existing run.
const browser = await chromium.launch();
const results = [];

async function run(override, observed) {
  const variant = `${override ? 'override' : 'default'}-${observed ? 'lens' : 'native'}`;
  const dir = join(output, variant);
  await mkdir(dir);
  const context = await browser.newContext({
    viewport: { width: 1280, height: 900 }, locale: 'ja-JP', timezoneId: 'Asia/Tokyo',
    colorScheme: 'light', reducedMotion: 'reduce', serviceWorkers: 'block',
  });
  const blocked = [], pageErrors = [], assetTasks = [], assetReadErrors = [], assets = new Map(), snapshots = [];
  await context.route('**/*', async route => {
    const request = route.request();
    if (!['GET', 'HEAD'].includes(request.method()) || new URL(request.url()).origin !== ORIGIN) {
      blocked.push({ method: request.method(), url: request.url() });
      return route.abort();
    }
    return route.continue();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  page.on('pageerror', error => pageErrors.push(error.message));
  page.on('response', response => {
    const path = new URL(response.url()).pathname;
    if (Object.hasOwn(EXPECTED_ASSETS, path)) assetTasks.push((async () => {
      const bytes = await response.body();
      assets.set(path, { sha256: hash(bytes), bytes: bytes.length });
    })().catch(error => { assetReadErrors.push({ path, message: error.message }); }));
  });
  await context.tracing.start({ screenshots: true, snapshots: true, sources: true });
  let lens, original, importDate, initialHeadId;
  const category = override ? 'other' : 'dining';
  const categoryText = override ? 'その他' : '飲食店';
  const readSaved = () => page.evaluate(key => {
    const raw = localStorage.getItem(key);
    return raw === null ? null : JSON.parse(raw);
  }, KEY);
  const originalRow = () => page.getByRole('row').filter({ hasText: MERCHANT })
    .filter({ hasText: original.date.replaceAll('-', '/') });
  const importedRow = () => page.getByRole('row').filter({ hasText: MERCHANT })
    .filter({ hasText: importDate.replaceAll('-', '/') });
  async function openTransactions() {
    await page.getByRole('link', { name: '利用明細', exact: true }).click();
    await expect(page.getByRole('heading', { name: '利用明細', exact: true })).toBeVisible();
    await page.getByPlaceholder('利用先・店舗名で検索', { exact: true }).fill(MERCHANT);
  }
  async function savedCount(expected) {
    await expect.poll(async () => (await readSaved())?.transactions.length, { timeout: 15000 }).toBe(expected);
  }
  async function checkpoint(label, { edited = false, imported = false } = {}) {
    const nativeState = await context.storageState();
    const raw = nativeState.origins.find(x => x.origin === ORIGIN)?.localStorage.find(x => x.name === KEY)?.value;
    assert.ok(raw, 'Native snapshot includes only the known app key from this fresh context');
    const data = JSON.parse(raw);
    assert.deepEqual(data, await readSaved());
    assert.equal(data.transactions.length, imported ? 49 : 48);
    const selectedOriginal = data.transactions.filter(x => x.id === original.id);
    assert.equal(selectedOriginal.length, 1);
    assert.equal(selectedOriginal[0].merchantOriginal, MERCHANT);
    assert.equal(selectedOriginal[0].date, original.date);
    assert.equal(selectedOriginal[0].amount, original.amount);
    assert.equal(selectedOriginal[0].categoryId, edited && override ? 'other' : 'dining');
    assert.equal(data.merchantRules.length, edited && override ? 1 : 0);
    if (edited && override) {
      assert.equal(data.merchantRules[0].normalizedMerchant, MERCHANT);
      assert.equal(data.merchantRules[0].categoryId, 'other');
    }
    const importedRows = data.transactions.filter(x => x.sourceFileName === FILE_NAME);
    assert.equal(importedRows.length, imported ? 1 : 0);
    if (imported) {
      const value = importedRows[0];
      assert.equal(value.date, importDate);
      assert.equal(value.merchantOriginal, MERCHANT);
      assert.equal(value.amount, AMOUNT);
      assert.equal(value.categoryId, category);
      assert.notEqual(value.id, original.id);
      assert.equal(data.transactions[0].id, value.id, 'CSV inserts a NEW head record; do not treat index0 as the old record');
      await expect(importedRow()).toHaveCount(1);
      await expect(importedRow()).toContainText('￥1,731');
      await expect(importedRow().getByLabel(`${MERCHANT}のカテゴリ`, { exact: true })).toHaveValue(category);
    } else assert.equal(data.transactions[0].id, initialHeadId, 'Before import, index0 must still be the original seeded head record');
    const point = {
      label, transactionCount: data.transactions.length,
      rules: data.merchantRules,
      head: data.transactions[0],
      original: selectedOriginal[0], imported: importedRows[0] ?? null,
    };
    snapshots.push(point);
    if (lens) {
      const captured = await lens.checkpoint(label);
      assert.equal(captured.action.status, 'CHECKPOINT');
      for (const [name, expected] of [['merchant-rules', point.rules], ['first-saved-record', point.head]]) {
        const field = captured.values[name];
        assert.equal(field.status, 'OBSERVED');
        assert.equal(field.exists, true);
        assert.equal(field.selection.exists, true);
        assert.deepEqual(field.value, expected, `Common lens and native selected ${name} agree at ${label}`);
      }
      assert.ok(captured.screenshot);
    }
    await page.screenshot({ path: join(dir, `checkpoint-${snapshots.length}.png`), animations: 'disabled' });
  }
  try {
    await page.goto(ORIGIN + '/');
    await page.getByRole('button', { name: '48件の架空デモを試す', exact: true }).click();
    await savedCount(48);
    const seeded = await readSaved();
    assert.equal(seeded.merchantRules.length, 0);
    original = seeded.transactions.filter(x => x.merchantOriginal === MERCHANT).sort((a, b) => b.date.localeCompare(a.date))[0];
    assert.ok(original, 'The app-provided fictional demo contains the known merchant');
    assert.equal(original.categoryId, 'dining');
    importDate = original.date.slice(0, 8) + '28';
    assert.notEqual(original.date, importDate);
    initialHeadId = seeded.transactions[0].id;
    if (observed) lens = createStateLens(page, {
      title: `Meisai Lens · ${override ? 'manual override' : 'default classifier'} · fictional operator check`,
      probes: [
        { name: 'merchant-rules', source: 'localStorage', key: KEY, json: true, pointer: '/merchantRules' },
        { name: 'first-saved-record', source: 'localStorage', key: KEY, json: true, pointer: '/transactions/0' },
      ],
    });
    await openTransactions();
    await expect(originalRow()).toHaveCount(1);
    await expect(originalRow().getByLabel(`${MERCHANT}のカテゴリ`, { exact: true })).toHaveValue('dining');
    await checkpoint('App-provided fictional demo');
    if (override) {
      await originalRow().getByLabel(`${MERCHANT}のカテゴリ`, { exact: true }).selectOption('other');
      await expect.poll(async () => (await readSaved()).merchantRules[0]?.categoryId).toBe('other');
    }
    await checkpoint(override ? 'User override saved' : 'Default classifier retained', { edited: true });
    await page.reload();
    await expect(page.getByRole('heading', { name: '利用明細', exact: true })).toBeVisible();
    await page.getByPlaceholder('利用先・店舗名で検索', { exact: true }).fill(MERCHANT);
    await expect(originalRow().getByLabel(`${MERCHANT}のカテゴリ`, { exact: true })).toHaveValue(category);
    await checkpoint('Reloaded original transaction', { edited: true });
    await page.getByRole('link', { name: 'CSV取込', exact: true }).click();
    await page.locator('input[type=file]').setInputFiles({
      name: FILE_NAME, mimeType: 'text/csv',
      buffer: Buffer.from(`\uFEFF利用日,利用先,金額\n${importDate.replaceAll('-', '/')},${MERCHANT},${AMOUNT}\n`, 'utf8'),
    });
    await expect(page.getByText('インポート内容を確認', { exact: true })).toBeVisible();
    await expect(page.getByRole('main')).toContainText(new RegExp(`${categoryText}\\s*1(?!\\d)`));
    await page.getByRole('button', { name: 'インポート実行', exact: true }).click();
    await savedCount(49);
    await openTransactions();
    await checkpoint('New CSV transaction classified', { edited: true, imported: true });
    await page.reload();
    await expect(page.getByRole('heading', { name: '利用明細', exact: true })).toBeVisible();
    await page.getByPlaceholder('利用先・店舗名で検索', { exact: true }).fill(MERCHANT);
    await checkpoint('Reloaded imported transaction', { edited: true, imported: true });
    await Promise.all(assetTasks);
    assert.deepEqual(assetReadErrors, []);
    for (const [path, sha] of Object.entries(EXPECTED_ASSETS)) {
      assert.equal(assets.get(path)?.sha256, sha, 'Live app assets changed; review this dated case before interpreting its result');
    }
    assert.deepEqual(blocked, [], 'No attempted mutation or external-origin request was allowed');
    assert.deepEqual(pageErrors, []);
    assert.equal(snapshots.length, 5);
    return { variant, override, observed, expectedImportedCategory: category, expectedImportedCategoryText: categoryText,
      originalDate: original.date, importedDate: importDate, importedAmount: AMOUNT,
      nativeSnapshots: snapshots, sourceAssets: Object.fromEntries(assets), blockedRequests: blocked, pageErrors };
  } catch (error) {
    await writeFile(join(dir, 'failure.txt'), error.stack + '\n' + await page.locator('body').innerText());
    await page.screenshot({ path: join(dir, 'failure.png') }).catch(() => {});
    throw error;
  } finally {
    try {
      await Promise.all(assetTasks);
      if (lens?.report().checkpoints.length) {
        await lens.writeHTML(join(dir, 'state-lens.html'));
        await writeFile(join(dir, 'state-lens.json'), JSON.stringify(lens.report(), null, 2) + '\n');
      }
      await writeFile(join(dir, 'native-snapshots.json'), JSON.stringify(snapshots, null, 2) + '\n');
      await context.tracing.stop({ path: join(dir, 'native-trace.zip') });
    } finally { await context.close(); }
  }
}

try {
  for (const override of [false, true]) for (const observed of [false, true]) results.push(await run(override, observed));
  const semantic = row => ({
    counts: row.nativeSnapshots.map(x => x.transactionCount),
    ruleCategories: row.nativeSnapshots.map(x => x.rules.map(r => ({ merchant: r.normalizedMerchant, category: r.categoryId }))),
    originalCategories: row.nativeSnapshots.map(x => x.original.categoryId),
    importedCategories: row.nativeSnapshots.map(x => x.imported?.categoryId ?? null),
    date: row.importedDate, amount: row.importedAmount,
  });
  for (const override of [false, true]) assert.deepEqual(
    semantic(results.find(x => x.override === override && !x.observed)),
    semantic(results.find(x => x.override === override && x.observed)),
  );
  assert.equal(hash(await readFile(new URL('./state-lens-v0.7.0-experimental.1.mjs', import.meta.url))), COMMON_SHA);
  const result = {
    observedAt: new Date().toISOString(), kind: 'LIVE_APP_FICTIONAL_OPERATOR_COMPARISON_NOT_ADOPTION',
    app: ORIGIN, appSourceCommit: null, appIdentity: 'Two observed live JS asset hashes, not a deployment source commit',
    commonVersion: '0.7.0-experimental.1', commonSHA256: COMMON_SHA,
    caseScriptSHA256: hash(await readFile(new URL(import.meta.url))),
    node: process.version, playwright: require('@playwright/test/package.json').version, chromium: browser.version(),
    freshContexts: results.length, nativeAndLensSemanticOutcomesEqual: true,
    assertionResult: 'PASS', individualDeveloperExecutionCredit: 0, realFinancialDataUsed: false,
    sourceOrServerMutation: false, runs: results,
    limits: 'Sequential observations, not causal/timing or financial correctness proof. Index0 changes identity on import and is asserted explicitly. No claim of a defect or time savings.',
  };
  await writeFile(join(output, 'measurement.json'), JSON.stringify(result, null, 2) + '\n');
  console.log(JSON.stringify({ output, assertionResult: result.assertionResult, freshContexts: result.freshContexts,
    importedCategories: results.map(x => ({ variant: x.variant, expected: x.expectedImportedCategory, actual: x.nativeSnapshots.at(-1).imported.categoryId })) }));
} finally { await browser.close(); }
