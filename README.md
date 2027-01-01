# fs module

[主项目](https://github.com/lshub2010/Vade) · [配对与部署](https://github.com/lshub2010/Vade/blob/dev_gingshan/docs/DEPLOYMENT.zh-CN.md) · [下载与校验](https://github.com/lshub2010/Vade/releases)

本分支面向 **Vade 0.10.0**。安装同次构建的 `vade-sdk==0.10.0` 和
`fs-module==1.0.0+sdk0100`，再运行 `python -m fs_module --check` 核对清单。
清单中的模块功能版本仍为 `1.0.0`。连接 Core 还需要匹配的协议库和 SDK 的 `core` 可选依赖。

在**白名单根目录**内提供 `list` / `stat` / `read` / `write` / `delete` / `search`。
模块的价值不在六个工具，而在那条边界：`../../etc/passwd`、绝对路径越界、
指向外部的软链，全部必须在 `Path.resolve()` 之后被拒。

本模块独立开发、测试和部署。业务实现只在本仓，跨模块协作由 Core 路由，不直接调用其他模块。
`--check` 是本地清单检查，不证明联网或审批已通过；`--standalone` **不经过 Core 审批**，仅对受信输入使用。

## 工具

| 工具 | 逻辑面 | 签名 | 结果 | risk | idempotent |
|---|---|---|---|---|---|
| `fs_list` | `fs.list` | `fs_list(path: str)` | `{entries:[{name,kind,size,mtime}], truncated}` | medium | true |
| `fs_stat` | `fs.stat` | `fs_stat(path: str)` | `{kind,size,mtime,mode}` | medium | true |
| `fs_read` | `fs.read` | `fs_read(path: str, max_bytes: int = 32768)` | `{text,bytes,truncated}` | medium | true |
| `fs_write` | `fs.write` | `fs_write(path: str, content: str, create_parents: bool = false)` | `{bytes,created}` | **high** | **false** |
| `fs_delete` | `fs.delete` | `fs_delete(path: str, recursive: bool = false)` | `{deleted}` | **high** | true |
| `fs_search` | `search_files` | `fs_search(pattern: str, root: str = "", limit: int = 50)` | `{matches: [str], truncated}` | medium | true |

按 REQ-001 A14，只读工具标为 medium，写入和删除仍为 high。搜索按文件名（如
`*.md`）匹配，仅返回相对于搜索起点的普通文件路径，不读文件内容、不往下跟随软链。
限制为 1–200 个结果、8 层子目录、累计扫描 10000 个目录项及 48 KiB JSON；超限或
子目录不可访问时 `truncated: true`。各入口拒绝整卷根目录配置，屏蔽
`.ssh`、`.git`、`.env`、`.env.*`、`id_rsa`。搜索还会跳过隐藏项。
仍须为 FS_ROOTS 配置专用非敏感目录。搜索使用 Linux/macOS 的目录文件描述符；
缺少安全遍历原语时返回 `UNSUPPORTED`。

**名字为什么是下划线**：SDK 的 `ToolSpec` 只接受 `^[a-z][a-z0-9_]{0,63}$`，
`.` 不合法，所以 `fs.list` 在 manifest 里的真名是 `fs_list`；module_id 是
`com.example.fs`，core 对模型暴露的名字是 `fs__fs_list`。文档与讨论里仍可用
`fs.list` 指代，代码与 manifest 一律用 `fs_list`。

结果字段的约定：

- `entry.size` / `stat.size`：字节；软链按 lstat 计（长度 = 目标字符串长度）。
- `mtime`：epoch 秒（int），不返回纳秒。
- `stat.mode`：权限位（`st_mode & 0o777`，int，例如 `0o640` = 416）。
- `entry.kind`：`file` | `dir` | `symlink`，**只描述目录项本身**（`scandir` 不跟随）。
- `read.bytes`：返回的 `text` 的 UTF-8 字节数（窗口截断或结果预算截断后都可能小于文件大小）。
- `write.created`：写之前文件是否不存在；`write.bytes` 是写入内容的字节数。

## 安全模型（本模块的重点）

### 1. 独立启动的白名单根

```bash
FS_ROOTS=/data/workspace:/tmp/agent     # ':' 分隔，按声明顺序匹配
FS_DATA_DIR=/data/workspace             # 未设置 FS_ROOTS 时的默认根
```

- **每次调用**重新读取环境变量并 `resolve()` 根目录（根自己可以是软链）。
- 两个都没设 → **所有调用** `PERMISSION_DENIED`（fail closed，不是 fail open）。
- 相对路径相对**第一个**根解释；空串 / `"."` 就是第一个根。
- 多个根时按声明顺序取第一个包含该路径的根。

> **不要把 `FS_ROOTS` 配成 `/` 或 `$HOME`。** 那等于把整台机器交给模型，
> 本模块的所有检查都还在，只是没有意义了。容器里只给 `/data/workspace`。

### 2. 一次 resolve，然后才判断

每个工具的第一步都是同一个 `resolve_path()`：

```python
real = (roots[0] / Path(path) if not absolute else Path(path)).resolve(strict=False)
for root in roots:
    if real == root or real.is_relative_to(root):
        return real, root, relative
raise ToolFailure("PERMISSION_DENIED", "path escapes the configured roots")
```

三个必须写对的细节，本模块都写了：

1. **先 resolve 再判断**。`..` 与软链在判断之前就已经被解析掉，不存在
   "判断的是字面量、用的是解析后路径" 的缝隙。
2. **根也 resolve**。根是软链时，比较的是它指向的真实目录。
3. **用 `Path.is_relative_to`，不用字符串 `startswith`**。
   `/data/workspace-evil` 不会骗过 `/data/workspace`；`test_sibling_with_the_same_prefix_is_denied`
   钉住这条。

之后所有操作都作用在**解析后的路径**上，因此不存在"检查 A、操作 B"：

- `read` / `stat` / `list` 打开的就是被检查过的那个路径；
- `write` 用 `O_NOFOLLOW` 打开最后一段（检查后才发现是软链 → `ELOOP` → `PERMISSION_DENIED`）；
- `delete` 用解析后的路径 `unlink`/`rmdir`/`rmtree`，`rmtree` 不跟随树内软链。

### 3. 软链

| 情况 | 行为 |
|---|---|
| 根内软链 → 根外 | 解析后越界 → `PERMISSION_DENIED`（read/stat/write/delete/list 一致） |
| 根内软链 → 根内 | 允许，操作作用在**目标**上（写就是写目标，删就是删目标） |
| 根内软链目录 → 根外 | `list` 该目录 → `PERMISSION_DENIED`；列出**父目录**时它只是一个 `kind=symlink` 的条目，不会被跟随 |
| 根自己是软链 | 允许（根先 resolve） |

`list` 用 `scandir(follow_symlinks=False)` + `lstat` 语义，所以"看一眼"不会把
根外的 inode 暴露出来（连 `size` 都是链接自身的长度）。

### 4. 上限与结果预算

| 上限 | 值 | 触发 |
|---|---|---|
| 结果预算 | 48 KiB（`MAX_RESULT_BYTES`） | 结果的 JSON 超过它 → `read` 截短文本 / `list` 少放条目，`truncated=true` |
| 单次读窗口 | 默认 32 KiB，硬顶 48 KiB | `max_bytes` 超出 `[1, 49152]` → `INVALID_ARGUMENT` |
| 单次写 | 1 MiB（`MAX_IO_BYTES`） | 内容超出 → `PAYLOAD_TOO_LARGE`，文件不会被创建/截断 |
| `list` 扫描条目 | 10 000（`MAX_LIST_ENTRIES`） | 超出 → 先只扫前 10 000 条，再按字节预算截，`truncated=true` |

预算按 SDK **实际写上线的方式**度量：`json.dumps(..., ensure_ascii=False, separators=(",", ":"))`
的 UTF-8 字节数，所以 `"` → `\"`、换行 → `\n` 这类转义膨胀都算在内。48 KiB 是
65519 字节一帧里留给结果的份额，剩下 ~16 KiB 给 JSON-RPC 信封与 Noise tag。

`read` 永远只读 `max_bytes + 1` 个字节（多读 1 字节只为判断是否截断），
所以 4 GiB 的文件不会被读进内存。截断**不是错误**：`truncated=true`。
默认 32 KiB 在序列化后仍远低于预算；只有 `max_bytes` 贴着硬顶时，JSON 信封与
转义（`"`、`\`、换行）才会让文本再被截短一些——`bytes` 始终是实际返回的字节数。

### 5. 错误码与信息

| 码 | 何时 |
|---|---|
| `INVALID_ARGUMENT` | 参数类型不对、路径含 NUL、`max_bytes` 越界、目标是目录/非常规文件、二进制（含 NUL）、非法 UTF-8、非空目录但 `recursive=false` |
| `PERMISSION_DENIED` | 越界（`..` / 绝对路径 / 软链）、未配置根、写/删根目录本身、OS 权限拒绝、`O_NOFOLLOW` 命中 |
| `NOT_FOUND` | 路径不存在、父目录不存在且 `create_parents=false` |
| `PAYLOAD_TOO_LARGE` | 写入内容 > 1 MiB |
| `INTERNAL` | 未归类的 OS 错误（只带 `strerror`，不带路径） |

**错误信息里没有绝对路径**：越界错误连调用方给的路径都不回显，其余错误只带
*相对根* 的路径（根本身显示为 `"."`）。`test_error_messages_never_leak_absolute_paths`
对 `tmp_path` / 根 / 根外目录做子串断言。

### 6. 边界选择

- 写/删**根目录本身**：`PERMISSION_DENIED`（`fs_delete(".", recursive=true)` 不是清空根）。
- `fs_delete` 删不存在的路径：`NOT_FOUND`，不是 `{deleted:false}`。`idempotent=true`
  的含义是"重复调用不会产生额外副作用"，不是"第二次调用返回成功"——把打错的路径
  静默当成删成功更危险。
- `fs_write` 覆盖已有文件不报错（`created=false`）；没有 `if_exists` 开关，
  因为任务面要求最小。
- `fs_read` 的窗口切在多字节 UTF-8 字符中间时，最多回退 3 个字节而不是报"二进制"
  （`test_read_trims_a_multibyte_character_cut_by_the_window`）。
- `stat` 报告**解析后**的对象：`stat("link")` 看到的是目标文件，而 `list` 看到的是
  `kind=symlink` 的目录项。两者回答的是不同问题，README 明确写出来而不是让它成为惊喜。

## Core 本机安装：可选的专用工作区（D112 格式 2 候选）

只需让 Agent 在一个独立、非敏感的空目录里存取文件时，可选此方式。若要访问既有文档目录，
请继续独立部署并设置 `FS_ROOTS`。**不要**把用户目录或密钥等挂到这里。

1. 在独立审核的 Linux/macOS 主机上，用 Core RFC-0031 格式 2 的安装流程。审核本模块、
   SDK、绑定和全部依赖。模块标识 `com.example.fs`、示例实例 `main`、入口 `fs_module`、
   清单版本 `1.0.0`，来源可标 `public-profile-fs-private`。来源标签不代表授权。
2. `com.example.fs/main/launch.json` 必须为下列**精确字节**（可带一个末尾 LF）。
   配套有限取值表为 `{"format":[1],"workspace":["private"]}`。按实际字节计算摘要，按
   RFC-0031 同时锁定包清单及独立审核的 `public-profiles.json`，保持只读。
   不提供 CLI 选择、主机路径、密钥或环境变量。格式 1 不会启用此工作区。

   ```json
   {"format":1,"workspace":"private"}
   ```

3. 在已登记原生设备的管理页，选择「安装模块与查看状态」，核对 Core、模块、实例、版本和
   整项 SHA-256，再确认安装。浏览器不能代办。看到「已认证连接」只证明接入，不证明读写成功。
   在会话中请求列出 `.`，再写入一份无敏感内容的测试文本，按提示单次批准，读回核对。
   单独审批仍有效；拒绝不会写入。不要凭工具名或标签自动放行。
4. 固定根是模块私有数据目录下的 `workspace/`，与登记密钥和收据**同级而非包含它们**。
   只使用相对路径；不接受上级目录、点开头的名称、软链、硬链接文件、非私有目录或文件。
   同一实例的会话共享这里的文件，不是每会话一份。根在缺失时创建，重启复用原目录；
   删除它会丢失内容。撤销连接不清空数据，单独离线备份并按主机保留政策管理。
5. 运行条件：非 root 专用服务账户、仅该模块写入工作区、固定私有目录（0700），
   运行时禁止其他进程改写或挂载工作区。在不满足条件的机器上应选择独立账户或容器。
   **同账户不构成 OS 沙箱**，不防同权限的其他进程并发替换文件。核验或启动不通过时
   不会退回环境变量配置；先停用或撤销登录设备管理页中的模块登记，按 RFC-0031 排查，
   不要替换收据、重写密钥或自动重发邀请。

## 布局

```
vade-module-fs/
├── manifest.json            generated — never hand-edited
├── pyproject.toml
├── src/fs_module/
│   ├── tools.py             pure functions, stdlib only, no SDK import
│   └── server.py            ModuleApp + ToolSpec, only forwards
├── tests/test_tools.py      runs without vade-sdk installed
├── tests/test_server.py     skipped when vade-sdk is missing
├── Dockerfile               build from this module repository
└── data/                    module key lives here (gitignored, volume it)
```

`tools.py` 不 import `vade_sdk`（AST 测试钉住），所以工具可以在没有 SDK 的机器上
写完、审完、测完；`server.py` 不碰任何路径，只做 `ToolFailure → ToolError` 的翻译。
`ToolSpec` 由 SDK 从函数签名生成 JSON Schema —— 签名就是 schema，默认值直接进 manifest。

## 运行

```bash
# 在本模块独立仓内用自己的 Python 3.12 虚拟环境。../wheels 只放一个
# 经校验且符合 pyproject.toml 版本约束的 SDK wheel，不能用 Core 的 venv。
python -m pip install ../wheels/vade_sdk-*.whl -e '.[core]'
python -m pip check
python -m pip install pytest pytest-asyncio

python -m pytest tests -q -rs
python -m fs_module --check        # exit 0，并把 manifest 打到 stdout

FS_ROOTS=/data/workspace \
  python -m fs_module --standalone fs_list --args '{"path":"."}'
# {"ok": true, "result": {"entries": [...], "truncated": false}}

FS_ROOTS=/data/workspace \
  python -m fs_module --standalone fs_read --args '{"path":"../../etc/passwd"}'
# {"ok": false, "error": {"code": "PERMISSION_DENIED", ...}}   exit 1
```

`manifest.json` 由同一条生成路径产出（`--print-manifest` / `--check` / `module/register`
共用一个函数）：

```bash
PYTHONPATH=src python -m fs_module --print-manifest > manifest.json
PYTHONPATH=src python -m fs_module --print-manifest | diff - manifest.json   # 空
```

连接 Core 还需要同构建、同平台的 C-01 绑定目录（`vade_protocol.py` 与配套原生库）在 `PYTHONPATH`。
先将**本实例**公钥加入 Core 白名单，妥善保存对应的 `MODULE_KEY_PATH`；设置可信的 `CORE_PUBLIC_KEY`
（Noise 公钥，64 位十六进制）及 `VADE_CORE_URL`（证书受信、主机名匹配的 `wss://` 地址）。
不要用浏览器配对码、管理员令牌或 TLS 指纹替代公钥。

```bash
CORE_PUBLIC_KEY="${CORE_PUBLIC_KEY:?}" MODULE_KEY_PATH=data/module.key \
  FS_ROOTS=/data/workspace \
  python -m fs_module --core "${VADE_CORE_URL:?}"
```

`concurrency="exclusive"`：一个实例独占根目录。两个实例会互写同一批文件，而
`fs_write` 不是幂等的。

## 结果预算与 Frame ceiling（部署前必读）

v1 传输**没有分片**，一帧明文上限 65519 字节（`FRAME_PLAINTEXT_BYTES`）。Transport
在 `payload > 65519` 时直接 `PAYLOAD_TOO_LARGE` 并断开（fatal），所以本模块不按
"文件/目录多大" 设上限，而按"结果上线后多大"设：`MAX_RESULT_BYTES = 48 KiB`，
度量的是 SDK 实际序列化出的整个结果 JSON（紧凑分隔符、`ensure_ascii=False`），
剩余 ~16 KiB 留给 JSON-RPC 信封与 Noise tag。

- `fs_read`：默认窗口 32 KiB，硬顶 48 KiB。`max_bytes` 是磁盘窗口；若转义把结果
  撑过预算，文本会再被截短并置 `truncated=true`，`bytes` 是实际返回的字节数。
- `fs_list`：先按 10 000 条封顶扫描，再按名字序逐条累加序列化字节数，放不下就停，
  `truncated=true`。条目的转义也按同样方式计入。
- `fs_stat` / `fs_write` / `fs_delete`：定长小结果，不受此预算影响。

`--standalone` 不经过 transport，但仍然走同一层结果预算（截断发生在工具内部）。

## 容器

在**本模块仓库根目录**构建，不依赖 Core 的源码树。使用全新的 `dist/container`，只放一个
满足 `pyproject.toml` 约束且已核验的 SDK wheel，以及经审核的目标 Linux 架构依赖。
下例在目标架构的 Linux Docker 主机上执行（POSIX shell）：

```bash
set -eu
mkdir -p dist
mkdir dist/container
cp ../wheels/vade_sdk-*.whl dist/container/
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/dist/container:/wheels" \
  python:3.12-slim python -m pip download --no-cache-dir --only-binary=:all: \
  -d /wheels 'setuptools>=68' wheel packaging 'websockets>=13' 'cryptography>=42'
docker build -t vade-fs:local .
docker run --rm --network=none vade-fs:local --check
```

**可选：用已核验的一对发行 wheel 构建。** 默认源码构建仍遵守 `pyproject.toml`，不能仅替换为不兼容的新版 SDK。
如已有配套发行制品，用全新的 `dist/container`，放入上述依赖 wheel，以及同批的一个 `vade_sdk-*.whl`
和一个 `fs_module-*.whl`。当前检出的 `manifest.json` 必须与发行模块一致。
从独立可信的核验记录取得两份小写 SHA-256，不要把待验证文件的自算值当作信任依据。
此模式直接安装这对 wheel，不修改源码版本或跳过依赖检查。摘要缺失/错误、依赖不匹配、清单不一致都会停止构建。

```bash
docker build --build-arg VADE_SDK_SHA256="${VADE_SDK_SHA256:?}" \
  --build-arg VADE_MODULE_SHA256="${VADE_MODULE_SHA256:?}" -t vade-fs:pair .
docker run --rm --network=none vade-fs:pair --check
```

下载步骤要访问软件源；镜像中的 pip **只使用本地 wheel**。镜像自带 SDK，入口直接接收模块参数。
联机时给每个实例挂独立持久卷 `/data`（uid 10001 可写，保留 `/data/module.key`），将匹配的 Linux
C-01 绑定目录只读挂到 `/opt/vade-protocol`。运行时传入 `CORE_PUBLIC_KEY` 和 `--core wss://…`，
不要在构建上下文放 Core 配置、实例私钥或凭据。裸进程与容器的真实调用一致性须另验。

`FS_DATA_DIR` 与 `FS_ROOTS` 默认指向 `/data/workspace`，业务目录不要包含密钥。
只挂载允许访问的工作区；避免挂载宿主机根目录或给容器额外权限。

## 两条不变量

1. `tools.py` 零 SDK import（AST 测试），`server.py` 零业务逻辑。
2. 每个工具的第一行都是 `resolve_path()`；没有任何一条路径能绕过它。
