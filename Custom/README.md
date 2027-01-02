# 个人规则与上游同步

日常只需编辑 [settings.json](settings.json)。提交到 main 后，可在 [Actions](https://github.com/changshengyu/MyClash/actions/workflows/sync-upstream.yml) 运行 **Sync upstream and apply DIRECT rules**，或等待每天三次的定时同步。

- `direct` 按顺序列出要放到前置规则中的 DIRECT 规则。
- `regions` 管理扩展地区、国旗、别名及匹配词。`exclude` 用于排除订阅流量和到期提示。手动运行时填写 `DE,NL` 只生成这两个扩展地区。上游内置地区仍然保留，下次定时运行恢复所有扩展地区。
- `fullEnabledRegions` 指定 mihomo 和 Concord 全量版脚本默认开启的地区。当前为英国、法国、加拿大、澳大利亚和印度。每次同步都会重新应用，即使手动指定了其他地区子集。精简版、旧版脚本和 YAML 不受此项影响。
- 上游已内置同名地区时，JS 保留其图标和匹配规则。未列入 `fullEnabledRegions` 的内置地区沿用上游开关，韩国、德国、俄罗斯和马来西亚当前在全量版默认关闭（德国由上游新内置；精简版仍按个人扩展地区规则生成）。只有订阅中有匹配节点时才会生成对应地区组。
- mihomo 的故障转移跟随自动选择组。Concord 默认优先 Smart，另加故障转移。倍率、家宽和其他节点沿用上游逻辑。新版 mihomo 的 Bettbox 合并订阅名称后缀默认关闭；开启时自动选择及故障转移组均使用上游返回的实际地区组名，避免不同配置的子组重名。旧三参数工厂仍受支持。

## 同步过程

[工作流](../.github/workflows/sync-upstream.yml) 先合并上游，只有指定生成文件的冲突可以自动处理。[build.py](build.py) 从 Git 读取干净的上游版本，再调用 [build-js.cjs](build-js.cjs) 和 [config_yaml.py](config_yaml.py) 生成独立可订阅文件。直接编辑这些产物会在下次同步时被覆盖。

[source.json](source.json) 记录生成所用的上游提交和地区子集，空列表表示全部。旧版 `Script/Script.js` 和两份 `Config/*ConfigLite.yaml` 沿用原有订阅地址，分别从历史版本 `c1f7bb8` 和 `96d4958` 生成。它们继续应用个人规则，不会自动获得上游已删除文件的后续功能。

## 本地复现

使用完整 Git 历史、Node.js 24、项目指定的 pnpm 和 Python 3.10 以上版本。在仓库根目录运行以下命令，建议在 Python 虚拟环境中安装 PyYAML。

```sh
pnpm install --frozen-lockfile --ignore-scripts
python3 -m pip install PyYAML==6.0.3
python3 -B Custom/build.py --check
python3 -B Test/test_sync.py
node Test/run-tests.js
```

修改设置后运行 `python3 -B Custom/build.py` 重新生成。加上 `--check` 只检查差异。上游文件结构变化、未知冲突、生成结果不一致或测试失败时，工作流停止推送，保留上一次发布的版本。
