'use strict';

const { withOptions } = require('../lib/options');

const settings = require('../../Custom/settings.json');
const selected = require('../../Custom/source.json').regions;
const regions = (selected.length ? selected : Object.keys(settings.regions)).map((code) => settings.regions[code].name);

// 单独维护本仓库的故障转移用例，避免同步上游 Smart 测试时被覆盖。
function runRegionalFallbackTests(h, api, fx, script) {
  h.section('集成测试 · 地区故障转移');
  // 德国已由上游全量版内置，缺省关闭；仍须覆盖手动开启的场景。
  const nativeDE = script.meta.regions.includes('德国');
  const full = script.meta.regions.includes('英国');
  const configuredDE = full && settings.fullEnabledRegions.includes('DE');
  const checkDE = regions.includes('德国') || nativeDE || configuredDE;
  const defaultDE = checkDE && (!nativeDE || configuredDE);
  h.test('所选地区均可独立匹配，保留上游开关和非地区组', () => {
    if (regions.includes('韩国')) {
      h.assertEqual(api.ruleOptionsEnable.韩国, !script.meta.regions.includes('韩国'), '韩国开关默认值');
    }
    const enabled = Object.fromEntries(
      regions.filter((name) => script.meta.regions.includes(name)).map((name) => [name, true]),
    );
    withOptions(api, enabled, () => {
      const sub = fx.minimalSubscription();
      for (const name of [...regions, '低倍率节点 0.2x', '高倍率节点 3x', '家宽节点', '其他线路']) {
        sub.proxies.push({ ...sub.proxies[0], name: name + ' Z' });
      }
      const groups = new Map(api.main(sub)['proxy-groups'].map((g) => [g.name, g]));
      for (const region of regions) {
        const fallback = region + '-故障转移';
        h.assertEqual(groups.get(region)?.proxies.at(-1), fallback, region);
        h.assertEqual(groups.get(fallback)?.type, 'fallback', fallback);
        h.assert(
          groups.get(fallback).proxies.some((p) => p.endsWith(region + ' Z')),
          region,
        );
      }
      for (const name of ['低倍率节点', '高倍率节点', '家宽节点', '其他节点']) {
        h.assert(groups.has(name) && !groups.has(name + '-故障转移'), name);
      }
    });
  });

  h.test('默认保留地区故障转移且 DIRECT 规则不重复', () => {
    const sub = fx.minimalSubscription();
    sub.proxies.push({ ...sub.proxies[0], name: '德国 Z' }, { ...sub.proxies[0], name: '香港 家宽 01' });
    const out = api.main(sub);
    const groups = new Map(out['proxy-groups'].map((g) => [g.name, g]));
    if (checkDE) h.assertEqual(api.ruleOptionsEnable.德国, defaultDE, '德国开关默认值');
    if (!defaultDE) {
      for (const name of ['德国', '德国-故障转移', '德国-智能选择', '德国-自动选择']) {
        h.assert(!groups.has(name), `德国未开启时不应生成 ${name}`);
      }
      h.assert(
        groups.get('其他节点').proxies.some((p) => p.endsWith('德国 Z')),
        '未开启德国时节点应归入其他节点',
      );
    }
    for (const region of defaultDE ? ['香港', '德国'] : ['香港']) {
      const fallback = `${region}-故障转移`;
      const parent = groups.get(region);
      h.assertEqual(parent.proxies.at(-1), fallback, '故障转移应在手动节点之后');
      h.assertEqual(parent.proxies.filter((name) => name === fallback).length, 1, fallback);
      h.assertEqual(groups.get(fallback).type, 'fallback', fallback);
      h.assert(groups.get('默认代理').proxies.includes(region), region);
      if (script.meta.smart && api.ruleOptionsEnable.生成地区自动选择组 === undefined) {
        h.assertEqual(parent.proxies[0], `${region}-智能选择`, '新版 Concord 默认优先 Smart');
        h.assert(!groups.has(`${region}-自动选择`), '不应默认恢复已移除的自动选择组');
      }
    }
    h.assert(groups.has('家宽节点') && !groups.has('家宽节点-故障转移'), '家宽组应沿用上游逻辑');
    for (const rule of settings.direct) {
      h.assertEqual(out.rules.filter((item) => item === rule).length, 1, rule);
    }
  });

  if (checkDE) {
    h.test('手动关闭德国地区后移除全部子组并保留节点', () =>
      withOptions(api, { 德国: false }, () => {
        const sub = fx.minimalSubscription();
        sub.proxies.push({ ...sub.proxies[0], name: '德国 Z' });
        const groups = new Map(api.main(sub)['proxy-groups'].map((g) => [g.name, g]));
        for (const name of ['德国', '德国-智能选择', '德国-自动选择', '德国-故障转移']) {
          h.assert(!groups.has(name), `关闭后不应生成 ${name}`);
        }
        h.assert(groups.get('其他节点').proxies.includes('🇩🇪 德国 Z'), '德国节点不应丢失');
      }),
    );
  }

  // 过渡版本同时提供 Smart 与自动选择，顺序由上游决定，集成测试另行校验默认首项。
  const defaultHK = api.main(fx.minimalSubscription())['proxy-groups'].find((g) => g.name === '香港');
  const smartBeforeAuto = defaultHK.proxies[0] === '香港-智能选择' && defaultHK.proxies[1] === '香港-自动选择';
  const smartModes = script.meta.smart ? [true, false] : [false];
  for (const smart of smartModes) {
    for (const auto of [true, false]) {
      const autoKey = '生成节点自动选择组' in api.ruleOptionsEnable ? '生成节点自动选择组' : '生成地区自动选择组';
      const smartKey = '生成节点智能选择组' in api.ruleOptionsEnable ? '生成节点智能选择组' : '生成地区智能选择组';
      const options = { [autoKey]: auto };
      if (script.meta.smart) options[smartKey] = smart;
      if (checkDE) options.德国 = true;
      h.test(`内置和扩展地区保持订阅顺序（自动选择=${auto}，Smart=${smart}）`, () =>
        withOptions(api, options, () => {
          const sub = fx.minimalSubscription();
          sub.proxies.push(...['香港 Z', '德国 Z', '德国 A', '其他线路'].map((name) => ({ ...sub.proxies[0], name })));
          const groups = api.main(sub)['proxy-groups'];
          const byName = new Map(groups.map((group) => [group.name, group]));
          h.assertEqual(byName.size, groups.length, '策略组名称不能重复');
          for (const [region, nodes] of [
            ['香港', ['🇭🇰 香港 A', '🇭🇰 香港 Z']],
            ...(checkDE ? [['德国', ['🇩🇪 德国 Z', '🇩🇪 德国 A']]] : []),
          ]) {
            const choices = [];
            for (const [suffix, type, enabled] of [
              ['自动选择', 'url-test', auto],
              ['智能选择', 'smart', smart],
              ['故障转移', 'fallback', auto],
            ]) {
              const name = `${region}-${suffix}`;
              const group = byName.get(name);
              h.assertEqual(!!group, enabled, name);
              if (!enabled) continue;
              h.assertEqual(group.type, type, name);
              h.assertDeep(group.proxies, nodes, name);
              if (type !== 'fallback') choices.push(name);
            }
            if (smart && auto && smartBeforeAuto) choices.reverse();
            choices.push(...nodes);
            if (auto) choices.push(`${region}-故障转移`);
            h.assertDeep(byName.get(region).proxies, choices, region);
          }
          for (const name of ['高倍率节点', '其他节点']) {
            h.assert(byName.has(name), `缺少测试分组 ${name}`);
            h.assert(!byName.has(`${name}-故障转移`), `${name} 不应生成故障转移组`);
          }
        }),
      );
    }
  }
}

module.exports = { runRegionalFallbackTests };
