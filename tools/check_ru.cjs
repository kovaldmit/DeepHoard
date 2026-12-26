// Run from the repository root with node tools/check_ru.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync('deephoard/page.html', 'utf8');
for (const [, js] of html.matchAll(/<script>([\s\S]*?)<\/script>/g)) new vm.Script(js);
const context = {};
vm.runInNewContext(html.slice(html.indexOf('var L = {'), html.indexOf('var S = null')), context);
const {L, LANGS, LOC, ERR_EN, plural} = context;
context.LANG = LANGS.indexOf('ru');
assert.equal(LOC[context.LANG], 'ru-RU');
assert.equal(html.match(/data-lang="ru"/g).length, 2);
const tokens = s => (s.match(/\{\d+\}|\$\d+|<[^>]+>/g) || []).sort();
for (const [k,v] of Object.entries(L)) {
  assert.ok(v[context.LANG], k);
  assert.deepEqual(tokens(v[1]), tokens(v[context.LANG]), k);
}
for (const [, en, ru] of ERR_EN) {
  assert.ok(ru, en);
  assert.deepEqual(tokens(en), tokens(ru), en);
}
for (const [n, word] of [[0,'книг'], [1,'книга'], [2,'книги'], [5,'книг'], [11,'книг'], [14,'книг'], [21,'книга'], [102,'книги']]) {
  assert.equal(plural(n,'book'), word);
}
console.log(Object.keys(L).length, 'strings,', ERR_EN.length, 'errors, plural forms OK');
vm.runInNewContext(html.slice(html.indexOf('function errText('), html.indexOf('function api(')), context);
vm.runInNewContext(html.slice(html.indexOf('function latHtml()'), html.indexOf("$('hLat').onclick")), context);
context.esc = String;
context.S = { latin: { status: 'error', error: 'команда завершилася з кодом 1' } };
assert.match(context.latHtml(), /Команда завершилась с кодом 1/);
context.S.latin.offline = true;
assert.match(context.latHtml(), /автономный режим/);
assert.doesNotMatch(context.latHtml(), /data-lat-go/);
context.S.latin.ready = true;
assert.doesNotMatch(context.latHtml(), /автономный режим/);
