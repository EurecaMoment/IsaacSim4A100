[English](README.md)

<!--
版权 (c) 2026 NVIDIA 公司和附属公司.所有权利保留.
产品的使用量:
-->

# Isaac Sim 实例

这些例子显示了如何使用安装的Isaac Sim图书馆的公共API.
建立和进口路径.  Windows 需要的例子
Windows 11.

## 布局和作文

- `benchmarks/` 包含独立的性能工作负载. ](benchmarks/README.md) 现在,我们要去.
- `libraries/`包含一个公共图书馆API的专注示例.
- `series/<name>/`包含由`series.toml`文件组合的独立可运行的示例.
- `benchmarks/<category>/`含有可独立运行的性能基准,测量为
  `isaacsim.performance.benchmarking` 它们宣布,就像其他图书馆要求一样.
- 每个例子都有一个简洁的`README.md`和一个`example.toml`表格.

保持每个输入点集中在一个工作流程.使用`isaacsim.foundation`和其他公共API而不是创建USD
在 `test.py` 中,将仅用于测试的设置和断言,然后选择该文件
`[[test]].path` 放一个更长的步骤在教程文档中.

运行器会循环查找`example.toml`文件. 默认发布示例;设置`published = false`为
文件的身份证件在目录移动时保持稳定.表达验证拒绝丢失或丢失
不知名的字段,无效的值,不安全的路径和不兼容的构建或运行设置.

## 显而易见的引用

### 顶级领域

| 领域 | 要求 | 描述 |
| --- | --- | --- |
| `id` | 是的. | 由小字母,分点段,与`[a-z][a-z0-9_]*`相匹配的稳定选择器制成 |
| `title` | 是的. | 不空的用户面向标题. |
| `summary` | 是的. | 没有空白的例子目的总结. |
| `owners` | 是的. | 不空,唯一的公共API所有者ID,如`isaacsim.common.logging`. |
| `published` | No | 布尔式发现开关;默认为`true`. |
| `categories` | No | 与`[a-z][a-z0-9_]*`相匹配的独特发现名称;可能是空的. |
| `topics` | No | 唯一的跨界发现名称;可能是空的. |
| `build` | 是的. | 打造一个适配机桌. |
| `run` | 是的. | 默认入口点表,可选包含命名的运行表表. |
| `requirements` | 是的. | 直接的库,包和系统要求. |
| `test` | No | 命名测试配置的数组. |

宣言不需要版本,因为示例,运行器,安装器和图书馆一起运输.

### 构建和运行适配器

| 表 | 领域 | 要求 | 描述 |
| --- | --- | --- | --- |
| `[build]` | `adapter` | 是的. | `none` or `cmake`. |
| `[build]` | `targets` | 对于`cmake` | 不空,与`[A-Za-z0-9_][A-Za-z0-9_.+-]*`相匹配的独特目标. |
| `[run]` | `adapter` | 是的. | `executable`, `python`, or `command`. |
| `[run]` | `target` | 对于`executable` | 在`build.targets`中列出的目标. |
| `[run]` | `path` | 对于`python` | 在示例根下面的现有脚本,表达为相对 POSIX 路径. |
| `[run]` | `command` | 对于`command` | 在准备环境的`PATH`中解决的可执行名称;没有路径或语法. |
| `[run]` | `arguments` | No | 排列的默认参数;允许空格和重复字符串. |

其他 `none` 构建适配器不接受任何额外的字段. `cmake` 适配器需要 `CMakeLists.txt` 且可执行
一个仅为Python的例子通常将`build.adapter = "none"`与
`run.adapter = "python"`.

### 命名运行命令

使用`[run]`为默认输入点和`[run.NAME]`用于相关命令.名称必须匹配
`[a-z][a-z0-9_]*`不能是`adapter`,`arguments` ,`command`,`path`或`target`.每个命名的命令声明所有
没有继承`[run]`的字段.所有命令都有相同的构建和要求.

```toml
[run]
adapter = "python"
path = "main.py"

[run.server]
adapter = "command"
command = "isaacsim-ovsim-grpc-server"
arguments = ["--listen-address", "127.0.0.1:50051"]
```

为源构建,构建所需的库,并从存储库根中准备示例依赖:

```bash
source/examples/examples.sh build falling_cube_ovsim.simulate_cube_grpc
```

然后在单独的终端中运行这些命令:

```bash
source/examples/examples.sh run falling_cube_ovsim.simulate_cube_grpc:server
source/examples/examples.sh run falling_cube_ovsim.simulate_cube_grpc -- --endpoint 127.0.0.1:50051
```

在 Windows 上使用 `source\examples\examples.bat`. 命令在前景中运行;按**Ctrl+C**来停止服务器.
从开发者构建或安装的工作空间中准备`PATH`和本土图书馆路径.
`command` 直接执行,通过 `arguments` 之后的任何额外的论点 `--` 现在,我们要去.

`test EXAMPLE_ID:NAME`选择了测试配置.目录`commands`包含每个命名运行的`run:NAME`输入.

### 要求

| 领域 | 要求 | 描述 |
| --- | --- | --- |
| `system` | No | 独特的功能来自`cmake`,`c` ,`cpp`  `gpu` `python` 和 `python_development`. |
| `python_packages` | No | 正确的外部Python要求,例如`transitions==0.9.3`. |
| `cpp_packages` | No | 正确的小字母皮克西包,如`fmt==7.0.3`. |
| `modules` | 是的. | 直接Isaac Sim图书馆分布的非空格阵列. |

写`modules`作为`[requirements]`下列直线记录列表:

```toml
[requirements]
system = ["python"]
modules = [
    { name = "isaacsim_foundation", surfaces = ["python"] },
    { name = "isaacsim_ovsim", surfaces = ["native_sdk", "python"] },
]
```

每张唱片都有一个独特的`name`与`[a-z][a-z0-9_]*`相匹配.它的`surfaces`阵列包含`native_sdk`,`python`或
这些值选择分布的发展或Python文件;运行时间文件总是安装. 声明
对于每个分布的表面,不管例子中的`system`功能如何.
`[[requirements.modules]]` 语法.

声明仅直接的依赖性和能力:

- `cmake`构建需要 `native_sdk`, `cmake`和至少一个 `c`或 `cpp`.
- 运行Python需要`python`.
- CMake 制造的Python示例也需要`python_development`.
- 要求`python_development`的`python`.
- `python_packages` 需要一个 Python 运行适配器和 `python` 现在,我们要去.
- 要求`cpp_packages`采用CMake适配器和`cpp`

`gpu` 表示,该例子需要在运行时间中采用NVIDIA GPU.
不能安装,所以运行者询问司机对主机的设备,并报告示例的测试是跳过时
如果没有 GPU,则只能表示结果.

每个 Python 和 C++ 包都用 `==` 绑定到一个精确的版本. Python 的要求不能使用URL,路径,可编辑
如果多个例子使用相同的
工具和语言版本来自
`source/libraries/system_requirements.toml` 没有任何例子表现.

### 测试

每个`[[test]]`表定义了一个命名的配置.它运行正常的入口点,除非一个Python示例选择一个
专用`test.py`与`path`.

| 领域 | 要求 | 默认 | 描述 |
| --- | --- | --- | --- |
| `name` | 是的. | — | 唯一的名称与`[a-z][a-z0-9_]*`相匹配. |
| `path` | No | `[run].path` | 在示例根下面的现有Python测试脚本. |
| `arguments` | No | `run.arguments` | 替换参数列表;一个明确的空格数组不会通过参数. |
| `timeout_seconds` | No | `60` | 在跑步者结束过程树之前, |
| `expected_exit_code` | No | `0` | 要求的整数出口码. |
| `stdout_contains` | No | 没有任何东西 | 在标准输出中必须出现的独特输出子字符串. |
| `stderr_contains` | No | 没有任何东西 | 在标准错误中必须出现的独特输出子字符串. |
| `environment` | No | 没有任何东西 | 测试的环节覆盖值. |

写一个环境覆盖 `[test.environment]` 之后 `[[test]]` 名称必须一致
`[A-Za-z_][A-Za-z0-9_]*`,值不能包含秘密,并且覆盖不能取消
`PYTHONDONTWRITEBYTECODE` 跑步者报告一个没有测试配置的例子,
测试一个需要宿主没有`gpu`的例子.

### 系列

一系列由`series/<name>/series.toml`定义.当示例有有意义的顺序时,使用`kind = "sequence"`,或
`kind = "collection"` 只有在一个工作流程或问题上,他们都能分享. `[[step]]` 给一个例子
列表,并将它分配为 `beginner` 现在 `intermediate` 其他 `expert` 列出列表中的每一个例子
一次.

## 运行示例

在源检查中,先构建图书馆.然后从库根中使用平台启动器.它选择
匹配开发者环境,包括第三方运行时间包,如`ovrtx`.

```bash
source/libraries/build.sh -r
source/examples/examples.sh list
source/examples/examples.sh build [EXAMPLE_ID ...]
source/examples/examples.sh run EXAMPLE_ID_OR_PATH[:COMMAND] -- [EXAMPLE_ARGUMENT ...]
source/examples/examples.sh run --no-build EXAMPLE_ID_OR_PATH[:COMMAND]
source/examples/examples.sh test [EXAMPLE_ID[:TEST_NAME] ...]
source/examples/examples.sh test --no-build [EXAMPLE_ID[:TEST_NAME] ...]
source/examples/examples.sh catalog --output /tmp/examples.json
```

使用`source\examples\examples.bat`与Windows相同的参数.使用`--help`为CMake配置和定制
建立根源的选项.

一个安装的示例工作空间包含`examples.py`,这个 README,选定的示例和共享系统
在使用之前:

1. 激活包含`packaging`,已声明的Python分布和所需第三方的环境
   运行时间.
2. 在本地例子中,添加安装的SDK前到`CMAKE_PREFIX_PATH`.
3. 如果一个例子将一个包从活跃环境中链接,则将该环境添加到`CMAKE_PREFIX_PATH`中.

然后运行:

```bash
python examples.py build
python examples.py run hello_world.python
python examples.py test
```

采用`build`和正常的`test`命令,准备了所有由选定的示例声明的外部包.
工作空间声明外部包,运行 `build` 在之前 `run` 或 `test --no-build` 现在, Python 包装使用你的管
配置.C++ 包需要 Pixi 通过 `PIXI_EXE` 或 `PATH`.
例如源树.

安装器必须一起解决选定的Isaac Sim和外部依赖性.
源树和安装的工作空间没有生成的构建或依赖文件.


## 开发终端前端

从终端浏览,构建,运行和测试示例:

```bash
./source/examples/examples.sh tui
```

在Windows上,使用`source\examples\examples.bat tui`.
锁定`examples-runner` Pixi环境,并从源头上加载前端;
不需要手动安装流程或内置的SDK来浏览.

选项遵循`tui`:使用`--config Debug`进行调试构建或
`--source-root PATH` 默认的是:
包含发射器的现货.

- 单击一个示例或使用箭头键来选择它.
- 输入 toggles一个类别或调用选择的例子的首要操作.
- **Build (b) ** 如果需要,准备SDK和依赖性,然后构建示例.
  **运行 (r) **重复使用当前输出;过时或缺失的构建需要首先构建.
- **Args (a) **编辑额外运行参数:每行一个准确的参数,附件
  默认的例子. **测试 (t) **运行了选定的例子的声明测试.
- 输出在TUI中停留.逃跑关闭对话,取消活跃的工作或停止
  在空中时,`q`在清理后停止.

在编辑前端代码或重新加载目录后重新启动 TUI.
接受互动的 stdin;使用CLI为需要终端输入的例子.
这部前端还在开发中.

前端是`isaacsim-installer`中的`source/installer`包的一部分,
单独的 `core/` 现在 `cli/` 其他 `tui/` 文件 `_run.py` 是内部的发射器.
构建一个轮子,运行后端,CLI和TUI源测试:

```bash
./source/installer/build.sh --test
```

轮子以`_build/packages/installer/`为标记;`--output-dir PATH`过关
现在,Windows使用`source\installer\build.bat`的选项.
设置生成的轮子与其`[tui]`额外,或使用可编辑的安装:

```bash
python -m pip install -e 'source/installer[tui]'
isaacsim-installer list
isaacsim-installer build hello_world.python
isaacsim-installer run hello_world.python
isaacsim-installer test hello_world.python
isaacsim-installer tui
```

源和可编辑的安装检测其含有检查.轮安装
要求命令后的`--source-root PATH`,在示例ID或运行器之前
CLI命令使用与`examples.sh`相同的检查发送器,
`examples.bat` 包括其皮克西环境和正常 build/run/test 设置了
对于这些CLI命令,没有`[tui]`的基包;只有TUI需要Texttual.
显而易见的`--source-root`总是超越现金检测.
转发命令选项;对于全球运行选项,如`--build-root`,
直接使用`examples.sh`或`examples.bat`.

这些测试在没有启动Isaac Sim的情况下执行UI行为和子工艺处理.
