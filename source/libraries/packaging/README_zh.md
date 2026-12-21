[English](README.md)

# 图书馆包装

由于它们遵循不同的包装标准,Python轮和本土档案使用不同的工作流程.
本文使用[主要图书馆README](../README.md#terminology)中定义的术语.

## 车轮Python

每个可运输的分布都在包根上有一个`pyproject.toml`. 这适用于正常的二目录布局,
例如`isaacsim/common/pyproject.toml`,以及像`isaacsim_deprecated/pyproject.toml`这样的平面根.

`pyproject.toml`定义了Python项目名称,版本源,支持的Python版本,运行时间依赖性,以及
PEP 517 后端. CMake 定义了进入轮子的文件. `[build-system].requires` 列出需要构建的工具
而`[project].dependencies`成为车轮的公共运行时间要求.

列出`isaacsim_libraries_metadata`供应商内部依赖性,
共同 `VERSION` 使用配合字母的PEP508名称在  Python 转载数据
在 CMake 选择器中,如`isaacsim-common`,以及`--group isaacsim_common`中的突显名称.

建造图书馆,并组装它们的轮子.

```text
cd source/libraries
./build.sh -r --wheel
```

通过重复`--group`来选择分布,并在必要时覆盖输出目录:

```text
./build.sh -r --wheel --group isaacsim_common --output-dir ../../_cmake_build/my-wheelhouse
```

炼支持的下边界,以独立的环境,并建造树木:

```text
./build.sh -r --test --wheel --dependency-profile minimum
```

默认的 `locked` 版本的版本是为发布构建所选的. `minimum` 个人资料使用
每个直接构建和测试工具的支持最低版本.普通构建永远不会解决浮动版本;新版本
通过审查的`pixi.lock`更新输入版本. 这些配置文件影响了建筑和测试,而不是轮子运行时间
其他数据.

没有`--group`,该工具为每一个声明Python进口的包装构建一个轮子.
显然选择一个只为本土的包装是一个错误.

独立命令配置和构建整个模块图
`_cmake_build/isaacsim-libraries-release` 轮组验证了CMake源目录,配置, Python
在安装任何东西之前需要执行的包装选项.
改变编译的模块源或CMake配置.

每个包装,轮工具创建一个独特的临时目录
`_cmake_build/isaacsim-libraries-wheel-stage` 只有已建的设备 `<group>-python` 制材料组件,以及
通过 CMake 选择的工具链来释放文物.
`python -m build --wheel` 没有调用CMake. 调试轮阶段保留其符号. Scikit-build-core创建
工具在发布之前验证完成的轮子
它可以将单独的包装组装到输出目录,即使发生故障,也可以删除临时文件.
在同一时间.

在非Windows平台上,每个发行都有其本地图书馆,进口运行时间和运行时间目录.
消费轮依赖于其内部轮子的精确要求,而不是重新包装依赖性拥有的有效载荷.
Windows 车轮保留了平台加载器所要求的完整的绑定本地DLL和数据关闭.  Linux 和 macOS
轮子存储运行时间的SONAME,并省略开发链接名称的名;本土的SDK档案保持正常
链接时间布局.对Kit的轮盘阶段化实现了从 SDK布局中没有明确声明的运行时间别名
增加名字在一般消费者轮子上.

方案项目可能在`[tool.isaacsim-library]`中声明命名轮变体.
匹配`<group>-python-<variant>`组件并获得PEP 427构建标签,如`1usd2505`;扩展表达
显然选择所需的变体,例如`usd2511`. 方案轮子仍然是`py3-none-any`,因为它们的有效载荷
包含Python和USD数据,而不是本地代码.
车轮构建标签可以区分文物,但不能表达运行时间与流程解决器的兼容性.
在将单轮本地索引暴露给 pip 之前,选择准确版本,构建标签和纯轮标签.

验证检查分布名称和版本,内部依赖性,进口,`py.typed`标记,名称空间
在原始包装图中也必须存在内部轮子依赖性,并且使用一个
无条件的精确共享版本. 只有原生依赖性可以被遗漏在轮子元数据中.轮子不能
包含源测试,缓存,字节代码或符号链接. `pyproject.toml`仍然拥有外部 Python 要求.

使用轮工具而不是直接运行`python -m build`. 它提供了私人CMake阶段目录,
后端需求;`pyproject.toml`故意没有源或构建目录路径.

对于具有本地代码的轮子,生成的平台标签描述了构建主机.CI执行任何额外的维修
无需手动编辑车轮文件名或元数据标签.

通过安装在没有源源的清洁环境中或在`PYTHONPATH`上建立树木来验证轮子,进口
每个模块在新过程中,通过`importlib.metadata`查询其版本,并检查其安装的文件.
新的过程使独立支持的原生后台无法加载兼容的运行时间变体.
源测试,缓存和符号链接不得存在.

命令默认地将轮子写到`_cmake_build/isaacsim-libraries-artifacts/<configuration>`.
轮子旁边的`wheel_sizes.json`,每个文物的压缩尺寸,安装尺寸和文件数量加上
历史仪表板报告压缩轮的总数
文件的尺寸,清洁的安装尺寸,安装时间,源库构建时间,以及源库的磁盘尺寸和
后端划痕树木,CMake安装阶段,以及生成的文物不是包装的一部分
它们的来源布局,不要将它们提交.

将完成的轮盘安装在清洁的目标中,验证所有已声明的进口,并写下安装指标:

```text
./build.sh --validate-wheelhouse ../../_cmake_build/isaacsim-libraries-artifacts/release \
  --install-metrics-output ../../_cmake_build/isaacsim-libraries-artifacts/release/wheel_install_metrics.json
```

这些指标包含安装时间,最终安装的文件大小和数量,以及验证的包装和进口
车轮尺寸是信息性的,并且不会失败.

运行包装单元测试,没有编译的库构建:

```text
PYTHONPATH=<python-test-deps> <library-python> -m unittest discover -s packaging/tests -v
```

在这里,`<library-python>`是`.pixi/envs/build-driver`中的锁定解释器,而`<python-test-deps>`则是
在选择的锁定或最小Pixi测试环境中的网站包目录.

## 在Kit扩展中设置一个轮子和SDK

使用`--stage-wheel`当Kit扩展需要Python轮和编译时间本土SDK用于一个分布时:

```text
./build.sh -r --test --stage-wheel isaacsim.common
```

构建配置完整的本地模块图表,创建轮子,并安装选定的分布的运行时间
在多个Kit扩展共享一轮时,每个扩展可以
选择一个不重叠的Python叶片包装组件为其`pip_prebundle`. 构建确认轮子和SDK
使用下面的本土档案工作流程创建可运输的SDK档案.

查看[在Kit扩展](../README.md#stage-a-library-wheel-in-a-kit-extension)中设置图库轮,
根构建集成,依赖性所有权和验证规则.

## 土著档案

`package.py`从CMake安装组件中创建原生文物. 它仅使用Python标准库和
构建的 CMake可执行.

- `runtime`创建了一个基于平台的`.tar.gz`,包含共享库,注册运行时间数据,包元数据,
  存储库发布版本和每个模块的本地ABI元数据.
- `sdk` 结合运行时间和开发组件,添加公共标题,进口图书馆和可移动的
  包邮包装.

在包装之前,只需建立原产品的配置文件:

```text
./build.sh -r --profile cpp-library
python packaging/package.py runtime \
    --build-dir ../../_cmake_build/isaacsim-libraries-cpp-library \
    --output-dir ../../_cmake_build/isaacsim-libraries-artifacts/release --group isaacsim_common
python packaging/package.py sdk \
    --build-dir ../../_cmake_build/isaacsim-libraries-cpp-library \
    --output-dir ../../_cmake_build/isaacsim-libraries-artifacts/release --group isaacsim_common
```

`--build-dir` 现在 `--output-dir` 其他 `--group` 使用 `--config` 具有多配置发电机,
只有在配置 CMake 执行式不在 `PATH` 上时,`--cmake`. 该工具重建一个私人 `.staging`
在输出目录下面的目录,然后在返回之前删除.

工具可以从安装的表格中读取文物版本.你不能取消它,所以文物名称总是
匹配 `source/libraries/VERSION` 艺术品名字是
`<group>-<version>-<platform>-runtime.tar.gz` 或 `<group>-<version>-<platform>-sdk.tar.gz` 原住民档案是普通的
通过提取 SDK 并从一个单独的 SDK 中调用 `find_package(<group> CONFIG REQUIRED)`
每个档案只包含选定的分布.
将其档案存储在相同的前中或将其前添加到`CMAKE_PREFIX_PATH`中.生成的包装配置
检查版本,而不是将其复制到依赖的档案中.
