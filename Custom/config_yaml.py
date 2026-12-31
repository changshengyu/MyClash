"""通过 PyYAML 节点位置修改上游原文，保留注释、锚点和合并键。"""
import re

import yaml


def mapping(node):
    result = {k.value: v for k, v in node.value}
    if len(result) != len(node.value):
        raise ValueError('YAML 存在重复键')
    return result


def quote(value):
    return "'" + value.replace("'", "''") + "'"


def sequence(values):
    return '[' + ', '.join(map(quote, values)) + ']'


def children(smart):
    return ([('智能选择', 'smart')] if smart else []) + [('自动选择', 'auto'), ('故障转移', 'fallback')]


def customize(text, peer, direct, regions):
    tree = yaml.compose(text)
    root = mapping(tree)
    keys = {k.value: k.start_mark.index for k, _ in tree.value}
    smart = 'group_common_smart' in root
    edits = []

    def insert(pos, code):
        if code:
            edits.append((pos, pos, code))

    def replace(node, code):
        edits.append((node.start_mark.index, node.end_mark.index, code))

    def line(node):
        return node.start_mark.index - node.start_mark.column

    if smart and 'group_common_auto' not in root:
        auto = mapping(yaml.compose(peer))['group_common_auto']
        if mapping(auto)['type'].value != 'url-test':
            raise ValueError('mihomo 自动选择模板类型不匹配')
        template = peer[auto.start_mark.index:auto.end_mark.index]
        insert(keys['group_common_smart'], f'group_common_auto:\n  {template}\n\n')

    existing = {r.value for r in root['rules'].value}
    insert(text.index('\n', keys['rules']) + 1, ''.join(f'  - {quote(r)}\n' for r in direct if r not in existing))

    # 通过合并键引用的筛选器识别内置地区，不覆盖上游图标、正则或已有子组。
    groups = root['proxy-groups'].value
    by_name = {mapping(g)['name'].value: g for g in groups}
    filters = {id(v): k for k, v in root.items() if re.fullmatch(r'[A-Z]{2}_filter', k)}
    parents = {}
    for name, node in by_name.items():
        merge = mapping(node).get('<<')
        if isinstance(merge, yaml.SequenceNode):
            for ref in merge.value:
                if id(ref) in filters and root['group_common_select'] in merge.value:
                    parents[name] = filters[id(ref)]
    if not parents or len(parents) != len(filters):
        raise ValueError('无法一一对应上游地区和手动策略组')
    extra = [r for r in regions if r['name'] not in parents]
    new_filters = []
    for r in extra:
        key = r['code'] + '_filter'
        if key in root or r['name'] in by_name:
            raise ValueError(f"地区与已有配置冲突：{r['name']}")
        new_filters.append(f"{key}: &{key}\n  filter: {quote('(?i)(' + r['pattern'] + ')')}\n"
                           f"  exclude-filter: {quote('(?i)(' + r['exclude'] + ')')}\n")
    insert(keys['low_filter'], ''.join(new_filters))

    exclude = mapping(root['exclude_filter'])['exclude-filter']
    if not exclude.value.startswith('(?i)(') or not exclude.value.endswith(')'):
        raise ValueError('其他节点的排除规则结构未知')
    if extra:
        replace(exclude, quote(exclude.value[:-1] + '|' + '|'.join(r['pattern'] for r in extra) + ')'))

    # 更新所有包含原生地区的公共选择列表。别名可能多次引用同一节点。
    visited = set()
    for group in [root['proxies_default'], root['proxies_direct'], *groups]:
        options = mapping(group).get('proxies')
        if not options or id(options) in visited:
            continue
        visited.add(id(options))
        names = [n.value for n in options.value]
        positions = [i for i, name in enumerate(names) if name in parents]
        if positions:
            pos = positions[-1] + 1
            names[pos:pos] = [r['name'] for r in extra if r['name'] not in names]
            replace(options, sequence(names))

    # 原生子组保留原来的首选项，其余手动选项照旧排在子组后面。
    def child_groups(name, key, order):
        lines = []
        for suffix, kind in order:
            child = f'{name}-{suffix}'
            if child in by_name:
                continue
            anchor = 'auto' if kind == 'fallback' else kind
            lines.append(f'  - name: {quote(child)}\n    <<: [*group_common_{anchor}, *{key}]\n')
            if kind == 'fallback':
                lines.append('    type: fallback\n')
        return ''.join(lines)

    order = children(smart)
    for name, key in parents.items():
        group = by_name[name]
        options = mapping(group)['proxies']
        old = [n.value for n in options.value]
        expected = [f'{name}-{suffix}' for suffix, _ in order]
        original = [n for n in old if n in expected]
        if not original:
            raise ValueError(f'{name} 缺少可识别的地区子组')
        replace(options, sequence(original + [n for n in expected if n not in old] +
                                  [n for n in old if n not in expected]))
        last = max([groups.index(group)] + [groups.index(by_name[n]) for n in expected if n in by_name])
        end = groups[last].end_mark.index
        insert(len(text[:end].rstrip()) + 1, child_groups(name, key, order))

    blocks = []
    for r in extra:
        name, key = r['name'], r['code'] + '_filter'
        choices = sequence([f'{name}-{suffix}' for suffix, _ in order])
        blocks.append(f"  - name: {quote(name)}\n    <<: [*group_common_select, *{key}]\n"
                      f"    include-all: true\n    proxies: {choices}\n    icon: {quote(r['icon'])}\n"
                      + child_groups(name, key, order))
    insert(line(by_name['低倍率节点']), ''.join(blocks))
    for start, end, code in sorted(edits, reverse=True):
        text = text[:start] + code + text[end:]
    return text


def verify(text, direct, regions):
    data = yaml.safe_load(text)
    groups = data['proxy-groups']
    by_name = {g['name']: g for g in groups}
    if len(groups) != len(by_name):
        raise ValueError('策略组重名')
    for group in groups:
        for name in group.get('proxies', []):
            if name.endswith(('-自动选择', '-智能选择', '-故障转移')) and name not in by_name:
                raise ValueError(f'引用不存在的子组：{name}')
    for region in regions:
        name = region['name']
        for choices in [data['proxies_default'], data['proxies_direct'], by_name['默认代理']]:
            if choices['proxies'].count(name) != 1:
                raise ValueError(f'选择列表缺少地区或重复：{name}')
    for key, spec in data.items():
        if not re.fullmatch(r'[A-Z]{2}_filter', key):
            continue
        parent, = [g for g in groups if g.get('type') == 'select' and g.get('filter') == spec['filter']]
        for suffix, kind in children('group_common_smart' in data):
            name = f"{parent['name']}-{suffix}"
            child = by_name[name]
            if (parent['proxies'].count(name) != 1 or child['type'] != ('url-test' if kind == 'auto' else kind)
                    or not child.get('include-all') or child.get('filter') != spec['filter']
                    or child.get('exclude-filter') != parent.get('exclude-filter')):
                raise ValueError(f'子组类型、引用或筛选规则错误：{name}')
    for rule in direct:
        if data['rules'].count(rule) != 1:
            raise ValueError(f'DIRECT 规则缺失或重复：{rule}')
