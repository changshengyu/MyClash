"""在临时目录执行工作流内的真实转换逻辑。运行方式为 python3 Test/test_sync.py（需 PyYAML）。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github/workflows/sync-upstream.yml'
STEPS = yaml.safe_load(WORKFLOW.read_text(encoding='utf-8'))['jobs']['sync']['steps']
APPLY, = (s['run'] for s in STEPS if 'def apply_js_fallback(' in s.get('run', ''))
CODE = APPLY.split("<<'PY'\n", 1)[1].split('\nPY\n', 1)[0]

# 保留 3fcb7b9 之后 Concord 的关键结构，防止在已生成的 main 上运行测试掩盖回归。
CONCORD = """const ruleOptionsEnable = {
  生成地区智能选择组: true,
  韩国: false,
};
const prefixRules = [
];
const regionDefinitions = [
];
const smartBaseOption = { type: 'smart' };
function createNodeGroup(name, icon, proxies) {
  const smart = ruleOptionsEnable.生成地区智能选择组;
  return [{ name, proxies }];
}
function buildNodeGroups() {
  const isRegionEnabled = (nodeGroupDef) => Boolean(ruleOptionsEnable[nodeGroupDef.name]);
  const generatedNodeGroups = allNodeGroupDefinitions
    .filter((nodeGroupDef) => isRegionEnabled(nodeGroupDef))
    .flatMap((nodeGroupDef) =>
      createNodeGroup(nodeGroupDef.name, nodeGroupDef.icon, proxyNamesByNodeGroup[nodeGroupDef.name]),
    );
  return generatedNodeGroups;
}
"""


UNIFIED_TABLE = """const nodeGroupDefinitions = [
  {
    name: '香港',
    type: 'region',
    regex: /香港/i,
  },
  {
    name: lowRateGroupName,
    type: 'rate',
    regex: /低倍/i,
  },
  {
    name: homeGroupName,
    type: 'home',
    regex: /家宽/i,
  },
];"""


def unified(source):
    return source.replace('const regionDefinitions = [\n];', UNIFIED_TABLE).replace(
        'allNodeGroupDefinitions', 'nodeGroupDefinitions')


class SyncTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'Script').mkdir()
        self.js = self.root / 'Script/concordScript.js'

    def apply(self, codes='DE,KR,DE', fail=False):
        result = subprocess.run(
            [sys.executable, '-'], input=CODE, text=True, capture_output=True, cwd=self.root,
            env={**os.environ, 'EXTRA_REGION_CODES': codes},
        )
        if fail:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('concordScript.js:', result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_smart_only_and_prettier(self):
        self.js.write_text(CONCORD)
        self.apply()
        body = self.js.read_text()
        self.assertNotIn('urlTestBaseOption', body)
        self.assertEqual(body.count('德国: true,'), 1)
        self.assertEqual(body.count('韩国: false,'), 1)
        self.assertNotIn('韩国: true,', body)
        self.assertNotIn('荷兰', body)
        self.assertEqual(body.count('-故障转移`'), 1)
        formatted = body.replace("type: 'fallback', name: fallbackName, proxies }",
                                 'type: "fallback",\n          name: fallbackName, proxies, }')
        self.assertNotEqual(body, formatted)
        self.js.write_text(formatted)
        self.apply()
        self.assertEqual(self.js.read_text(), formatted)

    def test_unknown_duplicate_and_partial_fail_closed(self):
        self.js.write_text(CONCORD)
        self.apply()
        partial = self.js.read_text().replace('groups[0].proxies.push(fallbackName);', '')
        for bad in (CONCORD.replace('nodeGroupDef.icon', 'getIcon()'), CONCORD + CONCORD[CONCORD.index('    .flatMap'):],
                    CONCORD.replace('.flatMap(', '.map('), partial):
            with self.subTest(length=len(bad)):
                self.js.write_text(bad)
                self.apply(fail=True)
                self.assertEqual(self.js.read_text(), bad)

    def test_unified_fresh_and_renamed(self):
        for table, param in [('nodeGroupDefinitions', 'nodeGroupDef'), ('groupsByType', 'entry')]:
            with self.subTest(table=table):
                self.js.write_text(unified(CONCORD).replace('nodeGroupDefinitions', table)
                                   .replace('nodeGroupDef', param))
                self.apply()
                body = self.js.read_text()
                self.assertEqual(body.count("type: 'region'"), 3)
                self.assertIn(f"{param}.type === 'region'", body)
                self.assertIn("name: '德国',\n    type: 'region',", body)
                self.assertLess(body.index("name: '德国'"), body.index('name: lowRateGroupName'))
                self.assertIn(UNIFIED_TABLE[UNIFIED_TABLE.index('    name: lowRateGroupName'):], body)
                self.assertEqual(body.count('韩国: false,'), 1)
                self.assertNotIn('韩国: true,', body)
                self.assertNotIn('regionDefinitions', body)
                self.apply()
                self.assertEqual(body, self.js.read_text())

    def test_unified_partial_merge_and_subset(self):
        self.js.write_text(CONCORD)
        self.apply()
        # 模拟 Git 保留原有扩展地区和故障转移，只合入新版的内置节点定义。
        old = self.js.read_text()
        entries = old.split('const regionDefinitions = [\n')[1].split('];')[0]
        merged = unified(old.replace(entries, '')).replace('  {\n    name: lowRateGroupName',
                                                            entries + '  {\n    name: lowRateGroupName')
        self.js.write_text(merged)
        self.apply('DE')
        body = self.js.read_text()
        self.assertNotIn('regionDefinitions.includes', body)
        self.assertIn("nodeGroupDef.type === 'region'", body)
        self.assertEqual(body.count('-故障转移`'), 1)
        self.assertEqual(body.count("type: 'region'"), 3)
        self.assertNotIn('荷兰', body)
        self.apply('DE')
        self.assertEqual(body, self.js.read_text())

    def test_unified_rejects_ambiguous_or_conflicting_definitions(self):
        source = unified(CONCORD)
        for bad in (source + UNIFIED_TABLE, source.replace('name: homeGroupName', "name: '德国'")):
            self.js.write_text(bad)
            self.apply(fail=True)
            self.assertEqual(self.js.read_text(), bad)

    def test_smart_first_and_missing_auto_anchor(self):
        # 模拟两次上游调整，保留已有的手动选项和孤立的 fallback 子组。
        cfg = self.root / 'Config'
        cfg.mkdir()
        peer = ROOT / 'Config/mihomoConfig.yaml'
        shutil.copy(peer, cfg)
        target = cfg / 'concordConfig.yaml'
        source = (ROOT / 'Config/concordConfig.yaml').read_text()
        start = source.index('group_common_auto:')
        end = source.index('group_common_smart:', start)
        source = source[:start] + source[end:]
        for region, choices in [('香港', "'香港-智能选择'"),
                                ('台湾', "'台湾-智能选择', '台湾-自动选择', 'DIRECT'")]:
            pos = source.index('proxies: [', source.index(f"- name: '{region}'"))
            source = source[:pos] + f'proxies: [{choices}' + source[source.index(']', pos):]
        target.write_text(source.replace("  - name: '香港-自动选择'\n    <<: [*group_common_auto, *HK_filter]\n", ''))
        self.apply()
        data = yaml.safe_load(target.read_text())
        groups = {g['name']: g for g in data['proxy-groups']}
        self.assertEqual(groups['台湾']['proxies'], ['台湾-智能选择', '台湾-自动选择', '台湾-故障转移', 'DIRECT'])
        self.assertEqual(groups['香港-自动选择']['type'], 'url-test')
        self.assertEqual(groups['香港-故障转移']['type'], 'fallback')
        self.assertEqual(groups['香港-智能选择']['type'], 'smart')
        self.assertEqual(groups['香港-故障转移']['filter'], groups['香港']['filter'])
        once = target.read_bytes()
        self.apply()
        self.assertEqual(target.read_bytes(), once)

    def test_whole_tree_is_idempotent(self):
        for folder in ('Script', 'Config'):
            shutil.copytree(ROOT / folder, self.root / folder, dirs_exist_ok=True)

        def snapshot():
            return {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

        codes = os.environ.get('EXTRA_REGION_CODES', 'DE,GB,KR')
        self.apply(codes)
        once = snapshot()
        self.apply(codes)
        self.assertEqual(once.keys(), snapshot().keys())
        for path, expected in once.items():
            if path.suffix == '.js':
                for rule in ('DOMAIN-SUFFIX,yuchsh.top,DIRECT', 'DOMAIN,prts.maa.plus,DIRECT',
                             'DOMAIN-SUFFIX,lumina.lumina00001.com,DIRECT'):
                    self.assertEqual(expected.decode().count(rule), 1, f'{path.name} {rule}')
            self.assertTrue(path.read_bytes() == expected, f'第二次同步仍修改 {path.name}')


if __name__ == '__main__':
    unittest.main()
