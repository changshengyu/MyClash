"""以固定上游 Git 对象为输入，生成可直接订阅的独立文件。"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

import config_yaml

CUSTOM = Path(__file__).resolve().parent
ROOT = CUSTOM.parent
PIN = CUSTOM / 'source.json'
# 旧入口的原始版本与现有 fork 去除个人定制后的内容相同。
ARCHIVE = {
    'Script/Script.js': 'c1f7bb805c5c03a92b083dc82e809becbd207f00',
    'Config/mihomoConfigLite.yaml': '96d495892349020dede0d743e95e7c5dfd52babb',
    'Config/concordConfigLite.yaml': '96d495892349020dede0d743e95e7c5dfd52babb',
}
ACTIVE = ('Script/mihomoScript.js', 'Script/mihomoScriptLite.js',
          'Script/concordScript.js', 'Script/concordScriptLite.js',
          'Config/mihomoConfig.yaml', 'Config/concordConfig.yaml')


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True, encoding='utf-8')


def load_settings(codes='', *, full=False):
    settings = json.loads((CUSTOM / 'settings.json').read_text(encoding='utf-8'))
    direct = settings['direct']
    if len(set(direct)) != len(direct) or not all(r.endswith(',DIRECT') for r in direct):
        raise ValueError('DIRECT 规则重复或格式不正确')
    table = settings['regions']
    requested = list(dict.fromkeys(c.strip().upper() for c in codes.split(',') if c.strip())) if codes.strip() else list(table)
    if not requested or set(requested) - table.keys():
        raise ValueError(f'请指定有效地区代码，可选：{", ".join(table)}')
    enabled = settings['fullEnabledRegions'] if full else []
    if not isinstance(enabled, list) or set(enabled) - table.keys():
        raise ValueError('fullEnabledRegions 必须是 regions 中的地区代码列表')
    # 手动指定其他地区子集时，全量版仍然保留个人指定的默认地区。
    requested.extend(code for code in enabled if code not in requested)
    regions = []
    for code in requested:
        r = table[code]
        if not re.fullmatch('[A-Z]{2}', code) or any(x['name'] == r['name'] for x in regions):
            raise ValueError(f'地区代码无效或名称重复：{code}')
        flag = r['flag']
        filename = '-'.join(f'{ord(ch):x}' for ch in flag) + '.svg'
        terms = f"{flag}|{r['keywords']}|"
        pattern = terms + f"(?<![A-Za-z0-9])(?:{code}|{r['aliases']})(?![A-Za-z0-9])"
        js = pattern
        if code == 'GB':
            # JS 支持 GB01，但排除 1.5 GB、100GB 等容量。
            js = terms + r'(?<![A-Za-z])UK(?![A-Za-z])|(?:^|[^\d\s])\s*(?<![A-Za-z])GBR?(?![A-Za-z])'
        regions.append(dict(code=code, name=r['name'], enableFull=code in enabled,
                            flag=flag, pattern=pattern, exclude=settings['exclude'],
                            jsPattern=f"^(?!.*(?:{settings['exclude']})).*(?:{js})",
                            icon='https://fastly.jsdelivr.net/gh/twitter/twemoji@14.0.2/assets/svg/' + filename))
    return direct, regions


def generate(ref, codes=''):
    direct, regions = load_settings(codes)
    files = {}
    for name in (*ACTIVE, *ARCHIVE):
        source = ARCHIVE.get(name, ref)
        files[name] = git('show', f'{source}:{name}')
    for name, text in list(files.items()):
        if name.endswith('.yaml'):
            peer = files[name.replace('concordConfig', 'mihomoConfig')]
            try:
                files[name] = config_yaml.customize(text, peer, direct, regions)
            except Exception as exc:
                raise ValueError(f'{name}: {exc}') from exc
    _, full_regions = load_settings(codes, full=True)
    payload = dict(direct=direct, regions=regions, fullRegions=full_regions, files=files)
    result = subprocess.run(['node', 'Custom/build-js.cjs'], input=json.dumps(payload),
                            text=True, cwd=ROOT, stdout=subprocess.PIPE, check=True)
    output = json.loads(result.stdout)
    if output.keys() != files.keys():
        raise ValueError('生成文件列表不完整')
    for name, text in output.items():
        if name.endswith('.yaml'):
            try:
                config_yaml.verify(text, direct, regions)
            except Exception as exc:
                raise ValueError(f'{name}: {exc}') from exc
        elif any(text.count(rule) != 1 for rule in direct):
            raise ValueError(f'{name}: DIRECT 规则缺失或重复')
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', help='上游提交或分支')
    parser.add_argument('--check', action='store_true', help='只比对，不写入')
    args = parser.parse_args()
    pin = json.loads(PIN.read_text())
    source = args.source or pin['upstream']
    ref = git('rev-parse', '--verify', '--end-of-options', source + '^{commit}').strip()
    codes = os.environ.get('EXTRA_REGION_CODES', '' if args.source else ','.join(pin['regions']))
    output = generate(ref, codes)
    selected = list(dict.fromkeys(c.strip().upper() for c in codes.split(',') if c.strip()))
    output['Custom/source.json'] = json.dumps({'upstream': ref, 'regions': selected}, indent=2) + '\n'
    changed = [name for name, text in output.items()
               if not (ROOT / name).is_file() or (ROOT / name).read_bytes() != text.encode()]
    if args.check and changed:
        raise SystemExit('生成结果有差异：' + ', '.join(changed))
    for name in changed:
        (ROOT / name).write_bytes(output[name].encode())
    print(f'上游 {ref[:10]}，校验通过，更新 {len(changed)} 个文件', *changed, sep='\n')


if __name__ == '__main__':
    main()
