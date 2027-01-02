"""用真实 Git 输入验证定制构建。依赖和运行方式见 Custom/README.md。"""
import json
from tempfile import TemporaryFile
from pathlib import Path
import subprocess
import sys
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Custom'))
import build
import config_yaml


class SyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ref = json.loads(build.PIN.read_text())['upstream']
        cls.direct, cls.regions = build.load_settings()
        cls.output = build.generate(cls.ref)

    def test_generated_files(self):
        self.assertEqual(set(self.output), set(build.ACTIVE) | set(build.ARCHIVE))
        for path, source in self.output.items():
            with self.subTest(path=path):
                for rule in self.direct:
                    self.assertEqual(source.count(rule), 1)
                if path.endswith('.js'):
                    self.assertEqual(source.count("groups[0].name + '-故障转移'"), 1)
                    for region in self.regions:
                        self.assertEqual(source.count(f"name: '{region['name']}'"), 1)

    def test_region_input(self):
        codes = [r['code'] for r in self.regions[:2]]
        requested = ', '.join(codes + codes).lower()
        self.assertEqual([r['code'] for r in build.load_settings(requested)[1]], codes)
        for invalid in (',,', 'DE,BAD'):
            with self.assertRaises(ValueError):
                build.load_settings(invalid)

    def test_subset_and_native_regions(self):
        if 'GB' not in {r['code'] for r in self.regions}:
            self.skipTest('未选择英国扩展规则')
        files = build.generate(self.ref, 'GB')
        for name, source in files.items():
            with self.subTest(path=name):
                if name.endswith('.js'):
                    if name == 'Script/Script.js':
                        self.assertNotIn("name: '德国'", source)
                    self.assertEqual(source.count("name: '英国'"), 1)
                else:
                    if name in build.ARCHIVE:
                        self.assertNotIn('DE_filter:', source)
                    self.assertIn('GB_filter:', source)

    def test_full_defaults_survive_subset_sync(self):
        settings = json.loads((ROOT / 'Custom/settings.json').read_text())
        enabled = [settings['regions'][code]['name'] for code in settings['fullEnabledRegions']]
        files = build.generate(self.ref, self.regions[0]['code'])
        for path in ('Script/mihomoScript.js', 'Script/concordScript.js'):
            for source in (self.output[path], files[path]):
                for name in enabled:
                    with self.subTest(path=path, region=name):
                        self.assertEqual(source.count(f"name: '{name}'"), 1)
                        self.assertEqual(source.count(f'{name}: true,'), 1)
                        self.assertNotIn(f'{name}: false,', source)
        for path in ('Script/mihomoScriptLite.js', 'Script/concordScriptLite.js', 'Script/Script.js'):
            original = build.git('show', f'{build.ARCHIVE.get(path, self.ref)}:{path}')
            for name in enabled:
                if name != self.regions[0]['name'] and f"name: '{name}'" not in original:
                    self.assertNotIn(f"name: '{name}'", files[path])

    def test_legacy_entrypoint(self):
        # 旧路径不在上游 Node/QuickJS 的四个脚本列表中，单独执行。
        with TemporaryFile(mode='w+', encoding='utf-8') as source:
            source.write(self.output['Script/Script.js'])
            source.seek(0)
            result = subprocess.run(['node', '-e', """
          const vm = require('node:vm');
          const sub = require('./Test/lib/fixtures').minimalSubscription();
          sub.proxies.push({ ...sub.proxies[0], name: '德国 Z' });
          const code = require('node:fs').readFileSync(0, 'utf8');
          const out = vm.runInNewContext(code + '\\nmain(sub)', {sub, console});
          process.stdout.write(JSON.stringify(out));
        """], cwd=ROOT, stdin=source, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg = json.loads(result.stdout)
        groups = {g['name']: g for g in cfg['proxy-groups']}
        for name in ['香港'] + [r['name'] for r in self.regions if r['code'] == 'DE']:
            self.assertEqual(groups[name]['proxies'][-1], name + '-故障转移')
            self.assertEqual(groups[name + '-故障转移']['type'], 'fallback')
        for rule in self.direct:
            self.assertEqual(cfg['rules'].count(rule), 1)

    def test_concord_preserves_manual_choices(self):
        clean = build.git('show', self.ref + ':Config/concordConfig.yaml')
        peer = build.git('show', self.ref + ':Config/mihomoConfig.yaml')
        clean = clean.replace("proxies: ['香港-智能选择']", "proxies: ['香港-智能选择', 'DIRECT']")
        output = config_yaml.customize(clean, peer, self.direct, self.regions)
        config_yaml.verify(output, self.direct, self.regions)
        groups = {g['name']: g for g in yaml.safe_load(output)['proxy-groups']}
        self.assertEqual(groups['香港']['proxies'], ['香港-智能选择', '香港-自动选择', '香港-故障转移', 'DIRECT'])

    def test_js_rejects_ambiguous_inputs(self):
        subprocess.run(['node', '-e', """
          const assert = require('node:assert/strict');
          const { customize } = require('./Custom/build-js.cjs');
          const table = "const renamed = [{name:'英国',type:'region'}];";
          const source = table + "const prefixRules = []; const ruleOptionsEnable = {英国:false};" +
            "const urlTestBaseOption = {}; function createNodeGroup(a,b,c){return []}";
          const data = {direct:[], regions:[{name:'英国'}]};
          const output = customize(source, data);
          assert(output.includes(table));
          assert(output.includes('英国:false'));
          const forced = {direct:[], regions:[{name:'英国',enableFull:true}]};
          assert(customize(source, forced).includes('英国:true'));
          assert.throws(() => customize(source.replace('英国:false','英国:getDefault()'), forced), /布尔值/);
          assert(output.includes('renamed.some('));
          assert.throws(() => customize(output, data), /故障转移/);
          assert.throws(() => customize(source + table.replace('renamed','second'), data), /地区表/);
          assert.throws(() => customize(source.replace('a,b,c','a,b'), data), /工厂参数/);
          const newSource = source.replace('a,b,c', 'a,b,c,nodeGroupNameSuffix');
          const newOutput = customize(newSource, data);
          assert(newOutput.includes('createUpstreamGroup(name, icon, proxies, nodeGroupNameSuffix)'));
          assert(newOutput.includes("groups[0].name + '-故障转移'"));
          assert.throws(() => customize(source.replace('a,b,c','a,b,c,unknown'), data), /工厂参数/);
          assert.throws(() => customize(source.replace('a,b,c','a,b,c,nodeGroupNameSuffix,unknown'), data), /工厂参数/);
          assert.throws(() => customize(source.replace('英国:false','英国:true,英国:false'), data), /开关重复/);
          assert.throws(() => customize(source.replace("type:'region'", "type:'region'},{name:'英国',type:'home'"), data), /冲突/);
        """], cwd=ROOT, check=True)

    def test_invalid_groups_rejected(self):
        for path, source in self.output.items():
            if path.endswith('.yaml'):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    config_yaml.verify(source.replace('type: fallback', 'type: select', 1), self.direct, self.regions)


if __name__ == '__main__':
    unittest.main()
