'use strict';

// 使用项目已有的 Prettier 解析器，只改声明节点和工厂入口，不依赖 flatMap 写法或缩进；新增工厂参数需明确识别。
const { babel } = require('prettier/plugins/babel').parsers;
const prettier = require('prettier');
const { text } = require('node:stream/consumers');

function unique(items, label) {
  if (items.length !== 1) throw new Error(`${label} 应有一处，实际 ${items.length} 处`);
  return items[0];
}

function key(prop) {
  return prop.key?.name ?? prop.key?.value;
}

function value(obj, name) {
  return obj?.properties?.find((prop) => key(prop) === name)?.value?.value;
}

// 在上游工厂返回后补充地区子组，不改变上游的节点归类、Smart 或手动组顺序。
function fallbackWrapper(factory, table, legacy, smart, hasSuffix) {
  // 新版 mihomo 传入配置名称后缀；旧版与 Concord 仍是三参数工厂。
  const suffixParam = hasSuffix ? ", nodeGroupNameSuffix = ''" : '';
  const suffixArg = hasSuffix ? ', nodeGroupNameSuffix' : '';
  const isRegion = legacy ? 'entry.name === name' : "entry.type === 'region' && entry.name === name";
  const strategy = smart
    ? `
      if (ruleOptionsEnable.生成地区自动选择组 === false) return groups;
      const options = { ...smartBaseOption, icon: \`\${iconBaseUrl}Auto.svg\` };
      if (ruleOptionsEnable.生成地区自动选择组) {
        const autoName = groups[0].name + '-自动选择';
        groups[0].proxies = [autoName, ...groups[0].proxies];
        groups.splice(1, 0, { ...options, type: 'url-test', name: autoName, proxies });
      }`
    : `
      // 跟随自动选择组的实际开关，兼容上游选项改名。
      if (!groups.some((group) => group.type === 'url-test')) return groups;
      const options = urlTestBaseOption;`;
  return `
    // 个人定制由 Custom/build-js.cjs 生成。
    function ${factory}(name, icon, proxies${suffixParam}) {
      const groups = createUpstreamGroup(name, icon, proxies${suffixArg});
      if (!${table}.some((entry) => ${isRegion})) return groups;
      ${strategy}
      // 使用工厂实际返回的名称，而地区表匹配仍使用原始地区名。
      const fallbackName = groups[0].name + '-故障转移';
      groups[0].proxies = [...groups[0].proxies, fallbackName];
      groups.push({ ...options, type: 'fallback', name: fallbackName, proxies });
      return groups;
    }
  `;
}

function customize(source, { direct, regions }) {
  const body = babel.parse(source, {}).program.body;
  const vars = body.flatMap((node) => node.declarations ?? []);
  const decl = (name) =>
    unique(
      vars.filter((v) => v.id.name === name),
      name,
    ).init;
  const prefix = decl('prefixRules');
  const options = decl('ruleOptionsEnable');
  if (prefix.type !== 'ArrayExpression' || options.type !== 'ObjectExpression') throw new Error('规则或开关结构未知');
  const table = unique(
    vars.filter(
      (v) =>
        v.init?.type === 'ArrayExpression' &&
        (v.id.name === 'regionDefinitions' || v.init.elements.some((e) => value(e, 'type') === 'region')),
    ),
    '地区表',
  );
  const legacy = table.id.name === 'regionDefinitions';
  const factory = unique(
    body.filter(
      (n) => n.type === 'FunctionDeclaration' && ['createNodeGroup', 'createRegionGroup'].includes(n.id.name),
    ),
    '节点组工厂',
  );
  const hasSuffix = factory.params.length === 4 && factory.params[3].name === 'nodeGroupNameSuffix';
  if (
    !factory.params.every((param) => param.type === 'Identifier') ||
    (factory.params.length !== 3 && !hasSuffix) ||
    /\bcreateUpstreamGroup\b|-故障转移/.test(source)
  ) {
    throw new Error('工厂参数已变化或输入包含故障转移，请检查上游原始文件');
  }
  const smart = vars.some((v) => v.id.name === 'smartBaseOption');
  if (!smart) decl('urlTestBaseOption');
  const entries = table.init.elements;
  const native = new Set();
  for (const entry of entries) {
    if (entry?.type !== 'ObjectExpression') throw new Error('节点表含无法确认名称的条目');
    const name = value(entry, 'name');
    if (!legacy && value(entry, 'type') !== 'region') {
      if (regions.some((r) => r.name === name)) throw new Error(`${name} 与非地区节点冲突`);
      continue;
    }
    if (!name || native.has(name)) throw new Error(`无效或重复的上游地区：${name}`);
    native.add(name);
  }
  const keys = options.properties.map(key);
  if (new Set(keys).size !== keys.length) throw new Error('上游开关重复');
  const missing = regions.filter((r) => !native.has(r.name));
  const objects = missing.map((r) => {
    const regex = new RegExp(r.jsPattern, 'i');
    return `{ name: ${JSON.stringify(r.name)}, ${legacy ? '' : "type:'region',"}
      flag: ${JSON.stringify(r.flag)}, regex: ${regex}, icon: ${JSON.stringify(r.icon)} },`;
  });
  const switches = legacy
    ? []
    : regions.filter((r) => !keys.includes(r.name)).map((r) => `${JSON.stringify(r.name)}: true,`);
  const rules = direct.filter((rule) => !prefix.elements.some((e) => e?.value === rule));
  const next = legacy ? null : entries.find((e) => value(e, 'type') !== 'region');
  const edits = [];
  // 只覆盖个人指定的布尔值，保留原来的位置和注释。缺少的开关由 switches 统一补齐。
  for (const region of regions.filter((r) => r.enableFull)) {
    const prop = options.properties.find((p) => key(p) === region.name);
    if (!prop) continue;
    if (prop.value?.type !== 'BooleanLiteral') throw new Error(`${region.name} 的地区开关不是布尔值`);
    edits.push([prop.value.start, prop.value.end, 'true']);
  }
  function insert(list, items, before) {
    if (!items.length) return;
    const pos = before?.start ?? list.end - 1;
    const comma = !before && !/[,\[{]\s*$/.test(source.slice(list.start, pos)) ? ',' : '';
    edits.push([pos, pos, comma + '\n' + items.join('\n') + '\n']);
  }
  insert(
    prefix,
    rules.map((r) => JSON.stringify(r) + ','),
    { start: prefix.start + 1 },
  );
  insert(
    options,
    switches,
    options.properties.find((p) => key(p) === '低倍率节点'),
  );
  insert(table.init, objects, next);
  edits.push([factory.id.start, factory.id.end, 'createUpstreamGroup']);
  edits.push([factory.end, factory.end, fallbackWrapper(factory.id.name, table.id.name, legacy, smart, hasSuffix)]);
  for (const [start, end, text] of edits.sort((a, b) => b[0] - a[0])) {
    source = source.slice(0, start) + text + source.slice(end);
  }
  return source;
}

async function build() {
  const input = JSON.parse(await text(process.stdin));
  const config = await prettier.resolveConfig('Script/mihomoScript.js');
  for (const [file, source] of Object.entries(input.files)) {
    try {
      const full = file === 'Script/mihomoScript.js' || file === 'Script/concordScript.js';
      const regions = full ? input.fullRegions : input.regions;
      const code = file.endsWith('.js') ? customize(source, { direct: input.direct, regions }) : source;
      input.files[file] = await prettier.format(code, { ...config, filepath: file });
    } catch (err) {
      throw new Error(`${file}: ${err.message}`, { cause: err });
    }
  }
  process.stdout.write(JSON.stringify(input.files));
}

if (require.main === module)
  build().catch((err) => {
    console.error(err);
    process.exitCode = 1;
  });
module.exports = { customize };
