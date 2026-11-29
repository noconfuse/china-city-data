#!/usr/bin/env node
/**
 * Cloudflare Pages 构建脚本
 *
 * 把 web/template.html + web/data.json 合成自包含单页，写入 dist/：
 *   - dist/index.html   站点主页
 *   - dist/data.json    同源数据副本，便于直接取数
 *   - dist/_headers     禁止浏览器缓存旧版本
 *
 * 腾讯地图 key 不写进仓库，由 Cloudflare Pages 的构建密钥 MAP_KEY 注入。
 * 本地构建示例：
 *   MAP_KEY=你的key node build.js
 */
const fs = require('node:fs');
const path = require('node:path');

const ROOT = __dirname;
const TPL = path.join(ROOT, 'web', 'template.html');
const DATA = path.join(ROOT, 'web', 'data.json');
const OUT = path.join(ROOT, 'dist');

const KEY_PLACEHOLDER = 'YOUR_TENCENT_MAP_KEY';
const DATA_PLACEHOLDER = '/*__DATA__*/';

function fail(msg) {
  console.error(`build.js: ${msg}`);
  process.exit(1);
}

function main() {
  const key = process.env.MAP_KEY || '';
  if (!key) {
    fail('缺少构建密钥 MAP_KEY。请在 Cloudflare Pages → Settings → Variables and Secrets 添加 Secret：MAP_KEY。');
  }
  if (key.includes(KEY_PLACEHOLDER)) {
    fail('MAP_KEY 仍是占位符，请填入真实的腾讯位置服务 key。');
  }

  let tpl;
  let dataRaw;
  try {
    tpl = fs.readFileSync(TPL, 'utf8');
    dataRaw = fs.readFileSync(DATA, 'utf8');
  } catch (e) {
    fail(`读取源文件失败：${e.message}`);
  }

  // 先验证 JSON，再做 </script> 防护
  try {
    JSON.parse(dataRaw);
  } catch (e) {
    fail(`web/data.json 不是合法 JSON：${e.message}`);
  }
  const safeData = dataRaw.replace(/<\//g, () => '<\\/');

  if (!tpl.includes(KEY_PLACEHOLDER)) fail(`模板里找不到 ${KEY_PLACEHOLDER}`);
  if (!tpl.includes(DATA_PLACEHOLDER)) fail(`模板里找不到 ${DATA_PLACEHOLDER}`);

  // 用函数式替换，避免 key 中的 $& 等被当成替换模式
  const html = tpl
    .replace(KEY_PLACEHOLDER, () => key)
    .replace(DATA_PLACEHOLDER, () => safeData);

  fs.mkdirSync(OUT, { recursive: true });
  fs.writeFileSync(path.join(OUT, 'index.html'), html, 'utf8');
  fs.writeFileSync(path.join(OUT, 'data.json'), dataRaw, 'utf8');
  fs.writeFileSync(
    path.join(OUT, '_headers'),
    '/*\n  Cache-Control: public, max-age=0, must-revalidate\n  X-Content-Type-Options: nosniff\n',
    'utf8'
  );

  const kb = (Buffer.byteLength(html, 'utf8') / 1024).toFixed(1);
  console.log(`build.js: 生成 dist/index.html (${kb} KB)，dist/data.json，dist/_headers`);
}

main();
