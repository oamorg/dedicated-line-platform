const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/app.js', 'utf8');
const context = {URLSearchParams, window: {location: {search: '?preview=1'}}};
vm.createContext(context);
vm.runInContext(source.slice(0, source.indexOf('const state =')), context);
assert.equal(vm.runInContext('previewData.lineItems.length', context), 5);
assert.ok(vm.runInContext('previewData.lineItems.every(x => x.customer_name.includes("虚构"))', context));
const csv = source.slice(source.indexOf('function csvEscape('), source.indexOf('function exportToCSV('));
vm.runInContext(csv, context);
for (const value of ['=1+1', '+SUM(A1)', '@SUM(A1)', '-1+1', '\t=1']) {
  assert.ok(context.csvEscape(value).replace(/^"/, '').startsWith("'"), value);
}
assert.equal(context.csvEscape('ordinary'), 'ordinary');
const declarations = source.slice(source.indexOf('const LINE_COLUMNS_ALL'), source.indexOf('function getColumnClassName'));
vm.runInContext(declarations, context);
assert.equal(vm.runInContext('LINE_COLUMNS_ALL[4].key', context), 'bandwidth');
assert.equal(vm.runInContext('LINE_COLUMNS_ALL[5].key', context), 'access_method');
assert.equal(vm.runInContext('getLineColumns("互联网专线")[4].key', context), 'access_method');
console.log('Frontend fixtures, CSV safety and column order passed');
vm.runInContext(source.slice(source.indexOf('function textIncludes('), source.indexOf('function filterPreviewOnu(')), context);
vm.runInContext(`
  const originalLineItems = previewData.lineItems;
  previewData.lineItems = [
    {id: 1, source_type: '互联网专线', user_address: '192.0.2.10,2001:DB8::10/64', gateway_address: '192.0.2.9', order_no: 'ORDER-1'},
    {id: 2, source_type: 'IPVPN专线', raw_data: {'自带客户端互联IP': '198.51.100.210/29|198.51.100.214/29', '自带局端互联IP': '198.51.100.209/29'}},
    {id: 3, source_type: '传输专线', raw_data: {'备注': '192.0.2.10'}, client_room_address: 'Synthetic room'}
  ];
`, context);
for (const field of ['ip_address', 'keyword']) {
  for (const [value, id] of [['192.0.2.10', 1], ['192.0.2.9', 1], ['2001:db8::10', 1],
    ['198.51.100.214', 2], ['198.51.100.209/29', 2]]) {
    const result = context.filterPreviewLines({[field]: value});
    assert.equal(result.length, 1);
    assert.equal(result[0].id, id);
  }
}
assert.equal(context.filterPreviewLines({ip_address: '192.0.2.10', source_type: 'IPVPN专线'}).length, 0);
assert.equal(context.filterPreviewLines({ip_address: '%'}).length, 0);
assert.equal(context.filterPreviewLines({ip_address: 'Synthetic room'}).length, 0);
assert.equal(context.filterPreviewLines({keyword: 'ORDER-1'}).length, 1);
assert.equal(context.filterPreviewLines({}).length, 3);
vm.runInContext('previewData.lineItems = originalLineItems;', context);
console.log('IP filters, IPVPN raw fields and keyword preview checks passed');
assert.equal(context.csvEscape('alpha\rbeta'), '"alpha\rbeta"');
assert.equal(context.csvEscape('a,b'), '"a,b"');
assert.equal(context.csvEscape('a"b'), '"a""b"');
assert.equal(context.csvEscape(null), '');
assert.equal(context.csvEscape('示例字段'), '示例字段');
assert.equal(context.csvEscape('00123'), '00123');

// Preview must neither send real requests nor overwrite a live user's token.
context.fetch = () => { throw new Error('Unexpected real network request'); };
context.window.localStorage = {
  setItem() { throw new Error('Unexpected token write'); },
  removeItem() { throw new Error('Unexpected token deletion'); },
};
vm.runInContext('const state = {auth: {token: ""}};', context);
vm.runInContext(source.slice(source.indexOf('function saveToken('), source.indexOf('function setSession(')), context);
context.saveToken('preview-token');
vm.runInContext(source.slice(source.indexOf('async function requestJSON('), source.indexOf('function setTableEmpty(')), context);
(async () => {
  const result = await context.requestJSON('/api/auth/me');
  assert.equal(result.user.username, 'admin');
  await assert.rejects(context.requestJSON('/api/unknown'), /预览模式不访问真实接口/);
  await context.requestJSON('/api/admin/import/run', {method: 'POST'});
  const rules = await context.requestJSON('/api/admin/login-security/rules');
  assert.equal(rules.rules.account_limit, 10);
  await assert.rejects(context.requestJSON('/api/admin/login-security/rules', {method: 'PUT'}), /离线演示不修改/);
  console.log('CSV round-trip cases and preview isolation passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
