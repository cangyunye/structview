# structview（`sv`）

Linux 终端下的协议文件美化打印工具。把协议数据文件解析成字段，用 rich 渲染成表格/详情视图。

当前支持三类**纯文本**协议（gRPC/RPC/DCC 等二进制协议为二期预留，解码器接口已留好）：

- **定长（fixed）**：按字节切片，支持 GBK 中文（len 按字节）、隐含小数、日期、枚举
- **变长分隔符（delimited）**：单字符分隔符走 CSV 引号规则，多字符走普通切分
- **JSON**：整体 JSON / JSON Lines / 日志内嵌 JSON（自动提取并展示 HTTP 头部上下文），浮点按字符串保精度

核心设计：**协议描述（YAML spec）驱动**。协议变更 = 改 spec，改完即生效，零编译。

## 安装

```bash
python3 -m venv .venv --copies   # 外置卷/不支持符号链接的文件系统加 --copies
.venv/bin/pip install -e .
# 或 pipx install .
```

安装后有两个等价入口：console script `sv` 和 `python -m structview`。

> **命令名冲突**：`sv` 与 runit 服务管理命令同名——Void Linux 出厂自带，Debian/Ubuntu 的 `runit` 包、Alpine/Arch 的可选包也提供 `/usr/bin/sv`；Windows 与 macOS 默认无冲突。venv（`.venv/bin`）和 pipx（`~/.local/bin`）的安装路径排在 PATH 前面，交互终端里本工具优先；若 `command -v sv` 指向 `/usr/bin/sv`（runit 版）或在 cron/sudo 等受限环境运行，改用 `python -m structview`。

## Go 精简版（独立仓库）

Go 单二进制实现已迁移到独立仓库 [cangyunye/structview-go](https://github.com/cangyunye/structview-go)：Cobra CLI、yaml.v3 读取 `.structview/config.yaml`、stdlib time 处理日期、Charm/lipgloss v2 表格。保留定长/分隔符解析、sidecar、编码探测、table/detail/hex 与宽表分段；暂不包含 JSON、`gen`、`spec infer` 和索引缓存。Linux amd64 静态二进制约 6 MB。

```bash
go install github.com/cangyunye/structview-go/cmd/sv@latest
```

详见 [structview-go README](https://github.com/cangyunye/structview-go#readme)。

## 快速上手

```bash
sv read samples/data/T1.111.2020.csv        # 按 specs/*.yaml 的 match 自动匹配
sv read samples/data/T2.333.2026.csv        # 头/体/尾文件：同名 .head/.tail sidecar spec
sv read samples/data/prod.222.2026.txt -t detail   # 定长详情视图（原始值/类型/偏移/解析值对照）
sv read big.csv --page 3 --page-size 500    # 只看第 3 页（脚本/管道取页）；终端交互下缺省按窗口高度分页
cat resp.json | sv read -                   # stdin
sv detect unknown.dat                       # 识别诊断
sv gen --spec specs/prod-222.yaml --count 5 --seed 42 --out /tmp/t.txt   # 反向造数据
sv spec check specs/t1-111.yaml             # 校验 spec
sv spec infer unknown.dat                   # 从数据反推草稿 spec
```

`-t detail` 视图约定：类型列 `str(8)` = 类型(协议字节长度)，dec 显示 `dec(7,5)`（len,小数位）；偏移列 `[0,8)` 左闭右开字节区间；解析值 `3000(4)` = 值(文件中实际字节数)。值与类型按数据类型着色：int 蓝 / dec 品红 / date·time 绿 / enum 黄 / hex 青 / str 默认。色彩开关：终端默认彩色，管道/重定向自动关闭；`NO_COLOR=1` 强制无色（含粗体等属性），`FORCE_COLOR=1` 在管道中强制彩色，`--no-color` 参数优先级最高。

## 协议识别优先级

1. CLI 显式（`--proto` / `--format` / `--delimiter` / `--encoding`）
2. `.structview/config.yaml` 的 `overrides`（glob → spec）
3. spec 自带 `match` 文件名模式（扫描 `specs_dir`，默认 `specs/`）
4. 内容启发式（JSON → 定长 → 分隔符 → 兜底表格）

第 3 步走磁盘索引缓存 `.structview/spec_index.json`：缓存各 spec 的 match 模式，spec 文件集合/mtime/size 任一变化自动重建，命中前不再逐个解析全部 spec（协议到 500+ 时 `sv read` 启动从数百毫秒降到毫秒级）。`sv init` 预构建索引并输出摘要——有效/无效 spec 清单、未声明 match 的 spec、match 模式冲突警告（`--force` 跳过新鲜度检查强制重建）。索引是缓存文件，可随时删除，建议加入 `.gitignore`。

编码：spec 声明（`encoding: gbk` 等）优先，CLI `-e` 可强制覆盖；auto 链为 BOM → utf-8 → gb18030 → latin-1。行尾自动识别 DOS(CRLF)/Unix(LF)/Mac(CR)/混用：`read` 头部标注、`detect` 详报，混用告警；行尾不计入字段字节（UTF-16/32 的多字节行尾按编码切分，不产生"尾料"）。宽表按终端宽度自动估算每行字段数并分段打印（`--per-line N` 固定、`0` 不分段），续段标题标明字段范围与记录对应关系。记录多时 table 视图按页渲染：终端交互缺省按窗口高度自动分页，只渲染当前页（上万行也能秒开），空格/回车下一页、`b` 上一页、`q` 退出；`--page-size N` 固定每页记录数（`0` 不分页），`--page K` 只输出第 K 页（适合脚本/管道取页）。管道与重定向缺省不分页，仍输出完整结果。

定长协议若尾部可选字段允许整段缺失（如 5G 话单末尾的会话标识），在 spec 里加 `allow_short: true`：缺失字段按"未提供"展示（table `—`、detail `— 未提供`），不再逐字段告警；`record_len` 与字段 `len` 仍按完整协议写，中途截断和尾料仍会告警。

## spec 编写

完整规范、硬规则（len 按字节、enum 键加引号等）与工作流见 [skills/sv/SKILL.md](skills/sv/SKILL.md)（该文件同时是给 AI agent 用的 skill，可直接放入 `~/.agents/skills/` 或项目 `.zcode/skills/`）。

示例 spec 在 `specs/`，样本数据由 `python3 samples/make_samples.py` 生成。

## 测试

```bash
.venv/bin/python -m pytest
```
