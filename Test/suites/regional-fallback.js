'use strict';

const { withOptions } = require('../lib/options');

const settings = require('../../Custom/settings.json');
const selected = require('../../Custom/source.json').regions;
const regions = (selected.length ? selected : Object.keys(settings.regions)).map((code) => settings.regions[code].name);

// 上游按节点内容指纹去重；地区测试中的模拟节点必须对应不同连接信息，不能仅修改名称。
function addRegionalNodes(sub, names) {
  const start = sub.proxies.length;
  sub.proxies.push(
    ...names.map((name, i) => ({
      ...sub.proxies[0],
      name,
      server: `regional-test-${start + i}.example.com`,
    })),
  );
}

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
      addRegionalNodes(
        sub,
        [...regions, '低倍率节点 0.2x', '高倍率节点 3x', '家宽节点', '其他线路'].map((name) => name + ' Z'),
      );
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
    addRegionalNodes(sub, ['德国 Z', '香港 家宽 01']);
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
        addRegionalNodes(sub, ['德国 Z']);
        const groups = new Map(api.main(sub)['proxy-groups'].map((g) => [g.name, g]));
        for (const name of ['德国', '德国-智能选择', '德国-自动选择', '德国-故障转移']) {
          h.assert(!groups.has(name), `关闭后不应生成 ${name}`);
        }
        h.assert(groups.get('其他节点').proxies.includes('🇩🇪 德国 Z'), '德国节点不应丢失');
      }),
    );
  }

  if ('合并订阅时区分节点组' in api.ruleOptionsEnable) {
    // 手动按地区子集同步时，精简版可能没有德国；使用本次实际生成的扩展地区。
    const extraRegion = checkDE ? '德国' : regions[0];
    const extraFlag = Object.values(settings.regions).find((entry) => entry.name === extraRegion).flag;
    const builds = (profile) => {
      const sub = fx.minimalSubscription();
      addRegionalNodes(sub, ['香港 Z', `${extraRegion} Z`, `${extraRegion} A`, '其他线路']);
      return api.main(sub, profile);
    };
    h.test('Bettbox 后缀默认关闭时保留旧地区故障转移名称', () => {
      const out = builds('机场甲');
      const groups = new Map(out['proxy-groups'].map((g) => [g.name, g]));
      h.assert(groups.has('香港-故障转移'), '默认关闭时故障转移保留原名称');
      h.assert(!groups.has('香港-机场甲-故障转移'), '默认关闭时不得附加后缀');
    });
    h.test('Bettbox 合并订阅：两个不同配置的内置与扩展地区故障转移名称和引用独立', () =>
      withOptions(api, { 合并订阅时区分节点组: true, 生成节点自动选择组: true, [extraRegion]: true }, () => {
        const byProfile = [];
        for (const profile of ['机场甲', '机场乙']) {
          const out = builds(profile);
          const groups = new Map(out['proxy-groups'].map((g) => [g.name, g]));
          const valid = new Set([
            ...groups.keys(),
            ...out.proxies.map((p) => p.name),
            'DIRECT',
            'REJECT',
            'REJECT-DROP',
            'PASS',
          ]);
          h.assertEqual(groups.size, out['proxy-groups'].length, '策略组名称不重复');
          for (const [region, nodes] of [
            ['香港', ['🇭🇰 香港 A', '🇭🇰 香港 Z']],
            [extraRegion, [`${extraFlag} ${extraRegion} Z`, `${extraFlag} ${extraRegion} A`]],
          ]) {
            const base = `${region}-${profile}`;
            const fallback = `${base}-故障转移`;
            const parent = groups.get(base);
            h.assert(parent, base);
            h.assertEqual(parent.proxies[0], `${base}-自动选择`, '自动选择应仍为首项');
            h.assertEqual(parent.proxies.at(-1), fallback, '故障转移应在末项');
            h.assertEqual(parent.proxies.filter((p) => p === fallback).length, 1, fallback);
            h.assertEqual(groups.get(fallback)?.type, 'fallback', fallback);
            h.assertDeep(groups.get(fallback).proxies, nodes, '原有订阅顺序');
            h.assert(!groups.has(`${region}-故障转移`), '不得残留无后缀故障转移组');
            h.assert(groups.get('默认代理').proxies.includes(base), '默认代理应引用带后缀的地区');
          }
          h.assert(!groups.has(`其他节点-${profile}-故障转移`), '其他节点不生成故障转移');
          h.assert(!groups.has(`高倍率节点-${profile}-故障转移`), '倍率组不生成故障转移');
          for (const group of out['proxy-groups']) {
            for (const member of group.proxies) h.assert(valid.has(member), `${group.name} 引用不存在的 ${member}`);
            if ('default-selected' in group)
              h.assert(group.proxies.includes(group['default-selected']), `${group.name} 默认选中有效`);
          }
          for (const rule of settings.direct) h.assertEqual(out.rules.filter((item) => item === rule).length, 1, rule);
          byProfile.push([...groups.keys()].filter((name) => name.endsWith('-故障转移')));
        }
        h.assert(
          byProfile[0].every((name) => !byProfile[1].includes(name)),
          '不同配置不应共享地区故障转移名称',
        );
      }),
    );
    h.test('Bettbox 后缀开启：空配置名仍兼容旧名称，关闭自动选择或地区时不残留故障转移', () =>
      withOptions(api, { 合并订阅时区分节点组: true, 生成节点自动选择组: true }, () => {
        for (const profile of [undefined, '', '   ']) {
          const groups = builds(profile)['proxy-groups'];
          h.assert(
            groups.some((g) => g.name === '香港-故障转移'),
            '无有效配置名称应保留旧名',
          );
        }
        withOptions(api, { 生成节点自动选择组: false }, () => {
          const groups = builds('机场甲')['proxy-groups'];
          h.assert(
            groups.some((g) => g.name === '香港-机场甲'),
            '地区组仍存在',
          );
          h.assert(!groups.some((g) => g.name.endsWith('-故障转移')), '关闭自动选择应不生成故障转移');
        });
        withOptions(api, { [extraRegion]: false }, () => {
          const groups = builds('机场甲')['proxy-groups'];
          h.assert(!groups.some((g) => g.name.startsWith(`${extraRegion}-机场甲`)), '关闭地区不生成带后缀的子组');
          h.assert(
            groups.find((g) => g.name === '其他节点-机场甲').proxies.some((name) => name.endsWith(`${extraRegion} Z`)),
            '节点仍保留',
          );
        });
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
          addRegionalNodes(sub, ['香港 Z', '德国 Z', '德国 A', '其他线路']);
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
