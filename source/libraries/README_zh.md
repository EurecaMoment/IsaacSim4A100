[English](README.md)

# 图库Isaac Sim

`source/libraries`是Isaac Sim代码的所在地,该代码必须没有Kit工作.它包含C和C++图书馆,纯
通过纳米结合构建Python模块和可选的Python结合. 在添加,构建,测试,包装或
提供其中一个模块.

公共API不得暴露碳化类型或标题.大多数模块使用共享的
`isaacsim.common.logging` 基础设施模块可以将碳化物私人连接到
但结果的二进制不能动态依赖碳化或出口碳化符号.

## 术语

本文使用以下术语来表达不同的责任:

| 术语 | 含义 |
|---|---|
| **主机适配器** | 连接模块到主机应用程序拥有的服务或生命周期事件的代码.例如,主机适配器可以连接记录后端或处理启动和关闭. |
| **兼容性包装 (shim) ** | 选择性API层在迁移过程中保存或翻译旧API.这是一个特定类型的包装;代码基础还使用 *包装*用于普通对象和绑定包装.简单地包装一个未改变的模块不会创建兼容包装. |

套件扩展可以设置图书馆轮,还包含本地主机适配器.只添加兼容性包装
当公共API与底层模块API不同时.

## 结构

```text
source/libraries/
├── build.sh                               # Standalone Linux dependency, CMake, test, and wheel entry point.
├── build.bat                              # Standalone Windows entry point with the same arguments.
├── CMakeLists.txt                         # Standalone project and explicit distribution-package inventory.
├── CMakePresets.json                     # Supported local build configurations.
├── README.md                              # Module structure and build contract.
├── VERSION                                # One canonical version shared by every distribution package.
├── package_manifest.py                    # Shared generated-package manifest validation.
├── system_requirements.toml               # Authoritative C, C++, Python, and CMake version contract.
├── cmake/
│   ├── README.md                          # Public helper reference and generated-name contract.
│   ├── IsaacSimModule.cmake               # Public entry point for build helpers.
│   ├── IsaacSimModuleCore.cmake           # C++ targets, dependencies, installation, and source boundary.
│   ├── IsaacSimPackage.cmake              # Distribution registration, metadata, and install components.
│   ├── IsaacSimPackagingFilters.cmake      # Shared exclusions for generated caches and Python bytecode.
│   ├── IsaacSimPython.cmake                # Python package staging, installation, and registration.
│   ├── IsaacSimUsdSchema.cmake             # Codeless USD schema generation and packaging.
│   ├── IsaacSimNanobind.cmake             # Bindings, runtime closure, and loader paths.
│   ├── IsaacSimTesting.cmake              # Unit, ABI, binary-boundary, and install-contract tests.
│   ├── IsaacSimDocumentationCatalog.cmake # Generates the public documentation inventory.
│   ├── IsaacSimSystemRequirements.cmake   # Loads the shared language and tool version contract.
│   ├── FindCarbonite.cmake                 # Demand-driven pinned static Carbonite discovery.
│   ├── IsaacSimPackageConfig.cmake.in     # Per-package installed CMake configuration.
│   ├── IsaacSimPackageConfigVersion.cmake.in # Per-package CMake version policy.
│   ├── IsaacSimPackageManifest.json.in    # Installed package identity and membership manifest.
│   ├── CheckBinaryDependencies.cmake      # Rejects dynamic Kit and Carbonite dependencies.
│   ├── CheckExportedSymbols.cmake         # Checks an explicitly stable C ABI.
│   ├── CopyPythonPackage.cmake            # Copies package trees without generated cache files.
│   ├── CopyRuntimeDirectory.cmake         # Copies runtime data without transient Python files.
│   ├── initialize_nanobind_runtime.py      # Initializes installed binding runtime search paths.
│   ├── run_nanobind_stubgen.py             # Enables Windows binding runtime paths during stub generation.
│   ├── run_usd_gen_schema.py               # Runs USD schema generation in the locked environment.
│   ├── StageEditableDirectory.cmake       # Links editable Python trees with a portable copy fallback.
│   ├── RunInstallContractTest.cmake       # Tests relocated C, C++, and Python installations.
│   └── tests/                             # Generic CMake helper contract tests.
├── ovsim/interfaces/
│   ├── cpp/                               # Canonical OV SIM C++ function-pointer type aliases.
│   └── python/                            # Source-only OV SIM Python callable type aliases.
├── packaging/
│   ├── README.md                          # Native archive and Python wheel workflow.
│   ├── isaacsim_libraries_metadata.py     # Exact shared-version Python dependency provider.
│   ├── package.py                         # Standard-library native archive builder.
│   ├── wheel.py                           # Packaging-only PEP 517 wheel orchestrator.
│   └── tests/                             # Unit tests for packaging orchestration.
├── tools/
│   ├── build.py                           # Cross-platform standalone build orchestration.
│   ├── prepare_root_build.py              # Discovers wheel-staging manifests for the root application build.
│   ├── stage_extension_wheel.py           # Installs and validates a wheel and SDK for a Kit extension.
│   ├── update_version.py                  # Checks or updates the lockstep library version.
│   └── tests/                             # Host, root-integration, artifact, and build-layout contract tests.
├── testing/                               # Shared test infrastructure; not module test suites.
│   ├── README.md                          # Purpose and ownership of every shared test file.
│   ├── cpp/                               # Shared compiled-test support.
│   ├── examples/                          # Repository examples integration-test driver.
│   ├── install_contract/                  # Generic downstream C, C++, and Python consumer templates.
│   └── python/                            # Shared pytest configuration and test utilities.
├── licenses/                              # Authored notices for redistributed native dependencies.
├── isaacsim_deprecated/                   # Flat compatibility distribution with an explicit module prefix.
├── isaacsim_usd_schemas/<schema>/          # USD schema distributions with explicit module prefixes.
│   ├── CMakeLists.txt                      # Registers schema inputs, import roots, and public headers.
│   └── pyproject.toml                      # Authoritative schema wheel metadata.
└── isaacsim/<distribution>/                # Derives the isaacsim_<distribution> package name.
    ├── CMakeLists.txt                     # Registers the package, then its modules in dependency order.
    ├── pyproject.toml                     # Authoritative Python distribution and wheel build metadata.
    ├── docs/                              # Optional package-level documentation rooted at index.rst.
    └── <module-suffix>/                   # Full path derives isaacsim.<distribution>.<module-suffix>.
        ├── CMakeLists.txt
        ├── CHANGELOG.md                   # Required history for this module's public APIs.
        ├── include/                       # Installed public headers under their full namespace path.
        │   └── .../details/               # Public inline/template implementation details when required.
        ├── src/                           # C/C++ implementation and private headers.
        │   └── details/                   # Private detail-namespace headers and implementations.
        ├── bindings/python/               # Optional nanobind definition and binding-only headers.
        ├── python/                        # Optional leaf package content.
        │   ├── __init__.py                # Fixed facade re-exporting impl.__all__.
        │   ├── impl/                      # Public API inventory and Python implementation.
        │   └── py.typed                   # Inline typing marker.
        ├── tests/                         # Optional tests, organized strictly by implementation language.
        │   ├── c/                         # C API doctest cases, compiled as C++.
        │   ├── cpp/                       # C++ API doctest cases.
        │   └── python/                    # pytest and Hypothesis tests.
        ├── resources/                     # Optional explicitly registered test or runtime data.
        ├── abi/                           # Optional stable C symbol baseline.
        └── docs/                          # Optional module API documentation rooted at index.rst.
```

在其发行者将其注册到 CMake 辅助器之前,一个目录不会建立或安装.
与模块相匹配:

- **编译:** `isaacsim_add_module`从C11,C++17或两者都创建了共享库.
- **仅用于标题:** `isaacsim_add_header_module` 没有创建一个
  一个二进制.
- **纯Python:** `isaacsim_add_python_module`安装了一个编译目标的Python页面包.
- **兼容性 Python:** `isaacsim_add_compat_python_module`保持模块的源身份,但安装在
  一个明确声明的传统进口路径.
- **美元方案:** `isaacsim_add_usd_schema_module`生成无码方案资源,输入类型的 Python,
  可选的公共C++标题.
- **Native with Python bindings:** 注册本地模块与 `isaacsim_add_module`或
  `isaacsim_add_header_module` 然后加上其私人 Python 与 `isaacsim_add_nanobind` 现在,我们要去.

对于兼容性迁移,只需要保持`PRESERVE_PACKAGE_LAYOUT`到`isaacsim_add_python_module`
新模块采用标准`impl/`布局.

仅在模块时将`REQUIRES_BINDINGS`转换为`isaacsim_add_python_module`或`isaacsim_add_compat_python_module`
没有纳米结合扩展,不能进口. 设置无约束的测试,跳过这些进口,但仍然验证
这种模块选项与Python测试选项分开,
同一个名字.

一个 *分发包*是一个单元,可以独立安装和运输.其CMake名称通常来自
从其两个部分的源路径:例如,`isaacsim/common`变成`isaacsim_common`.
在声明`MODULE_PREFIX`时也支持;例如,`isaacsim_deprecated`声明
`MODULE_PREFIX isaacsim.deprecated`.

CMake API 使用较早的术语 *组*用于分发包,因此辅助者名称和位置持有人仍然使用
`group` 一个包装可以包含多个C,C++,仅仅是标题,纯粹 Python 其他 Python - 结合模块.
`isaacsim/common/logging` 定义逻辑模块 `isaacsim.common.logging` 模块不需要暴露
Python 们的们.

每个模块都有自己的变更日志,但所有包和模块都使用了`source/libraries/VERSION`的版本.
产生的运行时间,开发文件,Python文件和文档是相同包的可安装部分,而不是
单独版本的包装.

在 CMake 组,组件,表格和本地档案名称中使用突显.使用可信的字符串名称,如
`isaacsim-common` 在 Python 项目元数据和要求. 逻辑模块和进口使用点名.

在组件前注册组:

```cmake
isaacsim_add_group(
    NAME isaacsim_common
    MODULES
        isaacsim.common.array
        isaacsim.common.logging
        isaacsim.common.profiling
)

add_subdirectory(array)
add_subdirectory(logging)
add_subdirectory(profiling)
```

对于一个正常的两个部分根,`isaacsim/<distribution>`确定了分离底部分布名称.
模块路径决定了点点逻辑模块名称.
`MODULE_PREFIX` 根底的路径提供了其余的.
如果一个名称不匹配其路径,则配置失败.一个兼容性Python模块保持这个
基于路径的逻辑名称,并单独声明其遗产进口:

| 与`source/libraries`相对的源路径 | CMake组 | 逻辑模块 | Python 进口 |
|---|---|---|---|
| `isaacsim/common/logging` | `isaacsim_common` | `isaacsim.common.logging` | `isaacsim.common.logging` |
| `isaacsim/common/profiling` | `isaacsim_common` | `isaacsim.common.profiling` | `isaacsim.common.profiling` |
| `isaacsim/navigation/route_planner` | `isaacsim_navigation` | `isaacsim.navigation.route_planner` | `isaacsim.navigation.route_planner` |
| `isaacsim/robot/kinematics/inverse` | `isaacsim_robot` | `isaacsim.robot.kinematics.inverse` | `isaacsim.robot.kinematics.inverse` |
| `isaacsim_deprecated/core/experimental/objects` | `isaacsim_deprecated` | `isaacsim.deprecated.core.experimental.objects` | `isaacsim.core.experimental.objects` |

在`isaacsim_usd_schemas`下的USD方案分布遵循`newton-usd-schemas`的包边界,
`physx-usd-schemas` 他们宣称 `MODULE_PREFIX` 因为它们的源格局,分销名称和公开进口
通常的模块必须遵循源路命名规则.

方案生成支持两个独立的兼容性变体.自主构建生成`usd2505`资源.
套件扩展可以要求`usd2511`,该套件使用`_build/target-deps/usd`中的匹配OpenUSD依赖性.
Python轮子使用了`1usd2505`和`1usd2511`的构建标签.轮子阶段化需要一个准确的标签,而不是依赖于
选择一个变体.

一个模块必须位于分布根以下;其根本身不能是模块.
目录不需要一个 `CMakeLists.txt` 例如,分布可以调用
`add_subdirectory(kinematics/inverse)` 模块根不能重叠:如果 `isaacsim.robot.kinematics` 是一个
模块 `isaacsim.robot.kinematics.inverse` 集团级别 `docs` 目录为
包装文件.

Python 包装使用模块根上隐含的名称空间,如PEP 420所定义.
车轮`isaacsim.common.logging`包括`isaacsim/common/logging/__init__.py`,但不是`isaacsim/__init__.py`或
`isaacsim/common/__init__.py` 这使得独立安装的分布能够分享  `isaacsim` 名称空间.
分布根是包装结构,而不是可进口的API.兼容性分布可能声明遗产
但每种进口都必须具备一个拥有者.

报名后,请向另一个包装声明每个依赖性 `isaacsim_add_group_dependency` 登记
所有依赖性使用`source/libraries/VERSION`的共享版本;
不同的版本.

采用`MODULES`列表,必须完全匹配包装注册的模块.
设置测试只有当列表匹配,所有依赖性都可以被包装.
配置错误,设置`ISAACSIM_PACKAGE_GROUP=<name>`或`ISAACSIM_ENFORCE_COMPLETE_PACKAGES=ON`.

包中的`pyproject.toml`定义了其Python元数据和运行时间依赖性.
国际金融体系 `[project.dependencies]` 对于依赖于其他 `source/libraries` 包装,使用
动态元数据提供商,因此每个包都使用共享版本:

```toml
[project]
dynamic = ["version", "dependencies"]

[[tool.dynamic-metadata]]
provider = { path = "../../packaging", module = "isaacsim_libraries_metadata" }
field = "dependencies"
names = ["isaacsim-common"]
```

提供商读取`source/libraries/VERSION`并添加如:
`isaacsim-common==7.0.0a2` 固有包装依赖性不会自动变成轮子
如果一个轮子声明内部依赖性,验证证证实依赖性存在于
使用共享版本.

CMake不创建或编辑Python项目元数据.独立构建编译了整个模块图表.
组装只安装了选定的包装的`<group>-python`组件,然后在没有运行的情况下包装这些文件
再一次.

仅创建一个组或模块使用的目录. 构建不会自动发现源目录.
根项目将每个分布添加到`add_subdirectory`,每个分布增加了其模块路径.

一个集团可在所有要求的外部目标可用时条件地注册一个模块.
如果有可用的目标,则停止配置错误,而不是构建一个缩小的模块.
如果完全不可用,请在配置输出中报告.

生成的文件不是源文件.标准的树木在
`<repo>/_cmake_build/isaacsim-libraries-<configuration>` 释放树木,其他树木的树木
`<repo>/_cmake_build/isaacsim-libraries-<profile>` 补充  `-debug` 人口依赖性生活在
`<repo>/_cmake_build/isaacsim-libraries-target-deps` 根据原始的技术,
在使用文件包装命令时,`<repo>/_cmake_build/isaacsim-libraries-artifacts/<configuration>`.
为Kit准备的轮子及其验证的延伸阶段
`<repo>/_cmake_build/extension-wheel-artifacts/<configuration>` 其他
`<repo>/_cmake_build/extension-wheel-stages/<configuration>/<extension>` 保持可编辑的 Python 产生的阶段
导出标题,纳米结合二进制,片,包装表格和安装测试文件在构建树内.
处理工具创建的缓存,字节代码或包装阶段目录作为源结构或将它们纳入一个
装备包.

经过成功的默认扩展轮组装和阶段化后,
在下面的`module-carrier-artifacts/<configuration>`和`module-carriers/<configuration>/<extension>`路径
`_cmake_build` 链接到同样的分别输出. `--output-dir` 仍属于电话给客户,并且没有
更新历史文物路径. 仅生成准备链接目标目录,保存任何现有
在该扩展成功进行之前,通常的遗产阶段目录及其文件.

图书馆依赖性与Kit应用依赖性分开.私人和补丁的本地依赖性属于
在 `deps/isaacsim-libraries.packman.xml` 中安装在
`_cmake_build/isaacsim-libraries-target-deps` 公共原生档案,包括OVPhysX SDK,使用Pixi食谱
通过检查数来固定.

根源 `pixi.toml` 其他 `pixi.lock` 定义所有公共建筑和 Python 包装,正确版本的 Python ,
忍者,DLPack,doctest,fmt,nanobind,SDL,stb和tsl-robin-map都记录在`pixi.lock`中.
结合自主模块的二进制组件,并从检查数中构建选定的包件
在需要时使用官方档案. CMake使用安装的文件,从来没有自行下载依赖性.

DLPack 头脑安装与其开发组件,因此SDK是自主.锁定和最小
依赖环境生活在 `.pixi/envs` 包裹来自公共PyPI或 NVIDIA 公共指数
使用NVIDIA的内部PyPI只用于这些来源无法获得的固定版本.

库构建在Repo之前准备用`wheel-staging.toml`到`tools/repoman/repoman.py`的扩展
内部的Linux构建等待线路构建重新启动,所以阶段二进制使用应用程序
工具链 Windows 其他 `--no-docker` 直接准备它们.
独立发射器从锁定的`native-runtime`环境中收集重新分配的包裹许可证.
它在`_cmake_build/PACKAGE-LICENSES/<key>`下存储组合许可证,并将其复制到每个构建中
运行时间,SDK,Python轮子和扩展轮阶段安装适当的副本
`share/licenses/<distribution>`.

一个成功的完整的`standard`构建与锁定的依赖也在构建树中创建了一个`developer-environment`.
它包含每个完整包的运行时间,开发和Python组件.
环境直接,因此它们不会安装或取代依赖性. 同时的例子具有共享阅读锁;
清理或更换等待它们完成.

不要在`deps/isaac-sim.packman.xml`或Kit Python预包中添加仅为库的依赖性.

声明依赖性尽可能接近使用它们的代码:

- 在每个支持的平台上更喜欢一个准确的公共套件.
  平台包不可或与主机提供的运行时间冲突.不要添加CMake下载
  倒退.
- 在 `deps/isaacsim-libraries.packman.xml` 中添加或更新私人,补丁和绑定包.
- 然后在根 `pixi.toml` 中添加或更新外部 Python 运行时间,本地支持,构建和测试依赖,
  复制和复制 `pixi.lock` 保持非公开的包表指数以个人依赖度进行排序.
- 声明消费模块中目标水平构建依赖性 `CMakeLists.txt` 使用 `PACKAGE_DEPENDENCIES` 当
  在装载出口目标之前,消费者必须找到包装.
- 声明依赖性与`isaacsim_add_group_dependency`的另一种分布.
  如果轮子也需要包裹,添加其名称
  在`pyproject.toml`中提供`isaacsim_libraries_metadata`.
- 声明第三方Python运行时间要求及其支持范围在`[project.dependencies]`中.
  build/test工具选择仍然是建筑环境的私人输入,并不会成为车轮运行时间的要求.

碳化是私人实施依赖性,有额外的限制.
的主机集成主机可能会接受一个不透明的本地手柄,允许主机适配器
使用主机拥有的后端,而不使功能消费者包括或链接Carbonite.

`isaacsim.common.logging` 和 `isaacsim.common.profiling` 包含了共享的碳化实现.
一个基础设施模块可以私下链接Carbonite
只有当CMake将其确定为静态图书馆时,结果仍然必须通过二进制依赖和出口符号
只有在使用它的模块中才可以拨打`find_package(Carbonite REQUIRED MODULE)`.

该项目需要CMake 3.26或更新版本和Ninja.
皮克西CMake 4.3.2 和忍者 1.13.2 包.  Linux 接待者需要标准条件 shell/archive 公共设施,
证书,或是 `curl` 或 `wget` 对于"包曼"启动带下载.
Windows 11,安装Visual Studio 2022和Windows SDK.Windows 10不支持.构建重复使用初始化版本
开发者环境或与`vswhere`的视觉工作室位置.NVIDIACI可以提供其不可再分配的Windows
通过Pacman单独编译;它不是公众依赖公布的一部分.

查看[cmake/README.md](cmake/README.md)]关于公众助理参考和生成名称的完整规则.

### 销售来源通知

gRPC协议模块包括下列第三方源文件:

| 组件 | 源文件 | 版权所有 | 许可证 |
| --- | --- | --- | --- |
| 谷歌 API RPC 状态协议 | [`google/rpc/status.proto`](isaacsim/ovsim/protos/grpc/src/grpc/google/rpc/status.proto) | 版权所有 2026 Google LLC | [阿帕奇-2.0](licenses/googleapis-LICENSE.txt)] |

文件保留了原始的谷歌版权和许可标题.
在修订时, `ebd1d23ac613b177828dad42ad8dfb13ba498279`  ](https://github.com/googleapis/googleapis/blob/ebd1d23ac613b177828dad42ad8dfb13ba498279/google/rpc/status.proto)
除了三条被删除的空行外,附带许可证文本是从该修改中未变的复制.

这条条目涵盖了自动化的协议源,而不是为构建下载的gRPC和Protobuf图书馆.
构建的图书馆分布包含上述依赖许可证总体.

## 编译模块

```cmake
isaacsim_add_module(
    NAME isaacsim.common.logging
    EXPORT_HEADER isaacsim/common/logging/Export.h
    EXPORT_MACRO ISAACSIM_COMMON_LOGGING_API
    PUBLIC_C_HEADERS
        isaacsim/common/logging/Logging.h
    PUBLIC_CPP_HEADERS
        isaacsim/common/logging/Logging.hpp
    PUBLIC_C_SYMBOLS_FILE abi/c-api.symbols
    SOURCES
        src/Logging.cpp
)
```

`NAME`必须与 `source/libraries` 相对的模块路径相匹配,切片由点取代.
来自本地和出口目标,Python路径,测试名称和输出目录.
据报道,`isaacsim.common.logging`出口了`isaacsim::common-logging`,而`isaacsim.navigation.route_planner`则出口了
`isaacsim::navigation-route_planner`.

每个编译的模块都是C11或C++17共享图书馆,或者两者.它有隐藏的符号可见性,生成出口
在使用共享图书馆版本的平台上,
运行时间包括完整版本的文件和一个未分类的链接,如`libisaacsim-common-logging.so.7.0.0`和
`libisaacsim-common-logging.so` .本版本标识其分布中的图书馆;模块不是
包装装中安装了公开和生成的出口标题.

```cmake
find_package(isaacsim_common CONFIG REQUIRED)
target_link_libraries(application PRIVATE isaacsim::common-logging)
```

使用 `.h` 对于C接口和 `.hpp` 对于C++界面.使用 `.c` 对于C实施来源和 `.cpp` 对于C++
执行来源. 名称C和C++标题和源源,包含`PascalCase`文件干.公开标题扩展和
在配置时检查整个存储库中的PEP 440 `VERSION`文件.一个模块可能会暴露一个稳定的C API,一个C++
应用程序或两者;C++来源和消费者需要C++17.

仅将公共,安装的标题放在`include/`下. 设置私人标题在`src/`上,只使用纳米带的适配器在
`bindings/python/`. 您可以使用只构建接口目标来共享模块之间的绑定代码,但不要出口
作为公共C++包的一部分.`PUBLIC_C_HEADERS`和`PUBLIC_CPP_HEADERS`必须列出每个文件在下面:
`include/` 只有这些文件和生成的出口标题是安装的.

使用目标依赖而不是环境包括或图书馆目录:

```cmake
PUBLIC_DEPENDENCIES isaacsim::other-module ThirdParty::Core
PRIVATE_DEPENDENCIES ThirdParty::Implementation
PACKAGE_DEPENDENCIES ThirdParty
```

采用`PACKAGE_DEPENDENCIES`列出了消费者在运输目标之前必须找到的外部包装.
使用内部模块依赖性来找到所有需要Python绑定的共享库.
其他Isaac Sim分布在组级,而不是在`PACKAGE_DEPENDENCIES`中重复.

例如,在另一个分布中的一个通过`isaacsim.common.logging`记录的模块声明了包裹
依赖性和目标联系:

```cmake
isaacsim_add_group(
    NAME isaacsim_feature
    MODULES isaacsim.feature.runtime
)

isaacsim_add_group_dependency(
    GROUP isaacsim_feature
    DEPENDS_ON isaacsim_common
)

isaacsim_add_module(
    NAME isaacsim.feature.runtime
    # Other required arguments omitted.
    PRIVATE_DEPENDENCIES isaacsim::common-logging
)
```

使用`PRIVATE_DEPENDENCIES`当记录是实现细节时.使用`PUBLIC_DEPENDENCIES`只有当公开
如果依赖分布产生轮子,将`isaacsim-common`添加到
在 `pyproject.toml`中的`isaacsim_libraries_metadata`供应商.
在依赖包中复制.

使用`isaacsim_add_header_module`仅为标题C或C++API. 使用
`isaacsim_install_runtime_dependencies` 复制进口共享库到独立的C++运行时间.
`isaacsim_add_runtime_directory` 其他运行时间数据,如方案注册表.
使用文件的模块.一个`resources/`目录没有自动构建行为;记录测试和运行时间数据
显而易见.

源检查拒绝Kit,OmniGraph和pybind11包括进口和依赖.
测试证实,建造的图书馆
具有稳定的C ABI的模块只可以出口其声明的符号.
在这个树外的主机适配器和Kit生命周期代码.

## Python 模块

纯Python模块将其页面包进行注册,而不声明编译库或绑定:

```cmake
isaacsim_add_python_module(
    NAME isaacsim.example.utilities
)
```

一个兼容性分布可以保留旧进口,而不会将其逻辑模块置于该废弃的
名称空间:

```cmake
isaacsim_add_compat_python_module(
    NAME isaacsim.deprecated.core.experimental.objects
    IMPORT_NAME isaacsim.core.experimental.objects
)
```

`NAME`仍然匹配源路径,并在构建过程中识别模块. `IMPORT_NAME`设置了遗产 Python
两组模块不能拥有相同的进口.

`python/`目录包含模块的叶子包;它不是另一个包根.不要重复名称空间
作为 `python/isaacsim/...` 定义公共API在 `python/impl/__init__.py` 其他 `impl.__all__` 并且使用这个固定
公共`python/__init__.py`,在要求许可证标题之后:

```python
from .impl import *
from .impl import __all__ as __all__
```

纯粹的... Python 执行文件和绑定适配器 `python/impl/` 包括 `py.typed` 在 `python/`
根,纯净的根. Python 模块不需要 `include/` 现在 `src/` 现在 `bindings/` 现在 `abi/` 现在 `tests/c/` 其他 `tests/cpp/` 现在,我们要去.

所有的Python模块都被组建成一个构建树.母目录是隐含的命名空间包;只有注册页面
模块包含作者面孔和打字标记:

```text
<build>/python/isaacsim/
├── lib/                                   # Shared-library closure needed by bindings.
└── <registered-import-path>/              # Public API, implementation, typing, and optional binding.
```

为开发,构建复制`__init__.py`和`py.typed`,然后将`impl/`与测试连接到其源头
网站支持目录符号链接. Python 代码和测试变化是没有可见的
否则,构建使用拷贝,当它们的来源发生变化时更新.

这种可编辑的行为仅适用于构建树.安装和轮子包含常规复制的文件,测试是
使用可编辑包的工具不得在`__file__`旁边写生成的数据;使用暂时
而不是目录.

每个进口Python的集团都提供了`<group>-python`安装组件,其中包含该集团的Python模块,
其他组的代码仍然是一个包
无可复制到该组件中.

通过安装这个CMake组件,创建一个可进口的Python目录,而不是一个完整的 Python分布.
工具包装组件并添加标准分布元数据. 模块没有定义自己的`__version__`.
使用`importlib.metadata.version("<group-name>")`来阅读安装的分布版本.

## 结合Python

```cmake
isaacsim_add_nanobind(
    MODULE isaacsim.common.logging
    SOURCES bindings/python/Bindings.cpp
    DEPENDENCIES SomeBindingSupportTarget
    STUB_PRELOADS dependency.module
)
```

助手会注册Python叶包,然后构建一个私人`bindings._bindings`扩展器,
它生成`bindings/_bindings.pyi`,并安装类型在二进制文件旁边.
首要使用`isaacsim_add_module`或`isaacsim_add_header_module`的本机模块.

使用 `NO_STABLE_ABI` 没有空的 `STABLE_ABI_EXCEPTION` 只有在结合不能使用稳定的ABI时.  `SOURCE`
是一个文件的缩写;使用`SOURCES`为一个或多个文件.`DEPENDENCIES`列出了仅仅被绑定使用的额外目标.
`STUB_PRELOADS` 列出在生成之前必须加载的纳米键模块,以便跨模块C++类型接收其
Python 其他名字 Windows 使用 `WINDOWS_RUNTIME_SIBLING_DIRECTORY` 只有一个 SDK,其运行时间目录位于旁边
具有约束力的运行时间目录.

在构建树中生成出口标题,本地绑定二进制文件和`_bindings.pyi`文件.不要检查它们
在模块的源目录中. `py.typed`是作者源:它告诉类型检查器安装的Python
输入信息的包装供应.

对于重新出口的绑定函数,不要保持第二个包级`.pyi`. 将更丰富的注释放到Python
包装或使用 `nb::sig` 子代不能推断公共类型. `check-python-stubs` 目标构建
所有已注册的图片,没有修改源文件.

在 Linux 和 macOS 上,共享库安装在
`python/isaacsim/lib` 关于 Windows 需要安装在绑定旁边的DLL.

## 测试

```cmake
isaacsim_add_c_tests(
    MODULE isaacsim.common.logging
    SOURCES
        tests/c/Logging.cpp
)

isaacsim_add_cpp_tests(
    MODULE isaacsim.common.logging
    SOURCES
        tests/cpp/Logging.cpp
    RESOURCE_DIR resources/tests
)

isaacsim_add_python_tests(
    MODULE isaacsim.example.utilities
)
```

加入 `REQUIRES_BINDINGS` 当一个 Python 检测进口纳米延伸. 使用  `TEST_SUPPORT <module>...` 当一个 Python
这些辅助器仍然存在源树中,从未被检测到.
已经安装.

仅在依赖性具有独立,不兼容的本地和Python启用时,将`REQUIRES_NO_BINDINGS`添加到C++测试中
设置C和C++API实验案例为`tests/c`和`tests/cpp`,并设置Python测试为`tests/python`.
永远不要把进口品放入检验室. `python/` 选的方法 `.cpp` 因为doctest是一个C++框架,
它们只能包含公开C标题,并且只需要C符号.

对于本地测试,`RESOURCE_DIR`设置了工作目录.对于Python测试,它限制了资源搜索.
文件目录必须包含`TEST_RESOURCES.md`.
设置`TIMEOUT <seconds>`在`isaacsim_add_python_tests`上,当一个Python套件需要每次测试的CTest时间限期为阳性时;
独立的`--test-timeout`选项设置了无限时间测试的命令范围默认.

当`BUILD_TESTING=ON`时,构建包括:

- 编制在`tests/c`下编制的C API doctest单元测试,并以C++编译,以便列出和过单个案例.
- 在`tests/cpp`下编制的C++API博士测试单元测试.测试助手添加共享博士测试入口点
  自动;模块`SOURCES`列表仅包含模块所有的`.cpp`测试源,并拒绝`Main.cpp`.
- 在Python支持时,从一个孤立的测试树对阶段包装进行Python pytest和假设测试
  结合依赖的测试只有在结合被启用时运行.
- 每个C++模块的二进制依赖性检查.
- 只有在`PUBLIC_C_SYMBOLS_FILE`供应时才能检查确切的稳定C符号.
- 每个完整的分发都需要一个单独的安装测试.
  根据其出口目标,独立编制每个公开标题,运行消费者,以及安装进口
  Python 检查了内部依赖度,并证实错误的
  取决性版本被拒绝.

这些安装测试仅用于测试构建.添加一个包,公共标题,Python模块,或
绑定自动延长适当的测试.

## 代码风格和API文档

独立库树使用C11,C++17和Python 3.12.C和C++共享存储库`.clang-format`
设置:Allman支,四个空间插入,120列的限制,左边指针.
格式化器控制机械布局;语言规则控制命名,所有权,错误处理和API设计.

文件扩展标识了母语合同:

- `.h`和 `.c`是C,使用`PascalCase`文件干.公开C标题必须独立编译为C11和当
  从C++17中包含.
- `.hpp`和 `.cpp`是C++,使用`PascalCase`文件茎.一个`.cpp`档案,实现或测试C ABI仍然
  遵循C++源式.
- C API doctest 案例在 `tests/c` 下,但是 `.cpp`,因为 doctest 是C++框架.它们包括和调用
  只有公共C API;安装合同将安装的标题和消费者与C编译器编译.

公共CAPI使用与C++相同的标识器外盖:模块前置的`camelCase`函数,`PascalCase`类型,
`camelCase` 点点模块名称是没有分离器的平坦化,所以
`isaacsim.common.logging`成为`isaacsimCommonLogging`函数前和`IsaacSimCommonLogging`类型
宏观和未经扩展的C enum常数仍然是大写和模块前写.C API Doxygen评论文档
指针所有权,零性,缓冲尺寸,单位,结果值,线程安全性,回调行为,以及ABI
公共C++API使用Doxygen,并记录相同的可见电话客户的合同,包括只有例外
当API可以投时.

Python实现代码属于`python/impl`,拥有`__all__`. 使用类型注释和Google风格
文件链和目标 Python 3.12. 外部 `python/__init__.py` 仍然是固定包装面. Python 应用程序测试
使用`tests/python`下 pytest和假设;构建和包装工具测试可能使用`unittest`. Python面向
在纳米固体C++源中编写的docstrings遵循Python文档公约,并保持与
产生的子.

根据`.cursor/rules`的存储器指南是全球性的语言:C和C++有不同的代码风格和Doxygen规则,
其他 Python 已共享代码风格 Python 应用程序文件串规则 Python 面向纳米源的链接遵循
同样的Python文档字符串合约,而其周围代码则遵循C++风格.
仅限于此文档中所记录的结构,构建,测试,包装和ABI合同.
CMake风格:基于目标的依赖性,明确的库存,小字母命令和四个空间插入.
手动格式生成的出口标题,生成的`.pyi`文件,包装表格或ABI符号输出.

## 执行模式

CMake和测试套件执行影响包格身份,二进制兼容性,安装和
在审查过程中,需要人为判断的规则被检查.

| 合同 | 执行 |
|---|---|
| 模块和组名,独特的注册,版本语法,以及确切的组成员 | 配置时间 |
| 需要的来源,公开标题库存和扩展,Python包装形状和文档输入点 | 配置时间 |
| 在匹配的`tests/<language>`目录中,C,C+++和Python测试位置 | 配置时间 |
| 跨包的原生目标链接和共享版本的确切依赖性 | 配置时间 |
| C11/C++17,隐藏可见性,由群体衍生的二进制版本和相对载荷路径 | 配置和构建时间 |
| 禁止框架source/public依赖性和动态碳化或Kit库 | 配置时间和CTest |
| 纳米结合稳定的ABI政策和拒绝替代约束力框架 | 配置时间 |
| 出口标题在源树之外的产品 | 配置时间拒绝和构建布局 |
| 稳定C符号基线 | 选择CTest检查;更新需要明确的目标 |
| 安装的C/C++标题,转移的消费者,Python进口,元数据和依赖性关闭 | 安装合同CTest |
| 区分Python测试,缓存,字节代码和符号链接从安装的包中 | 来源布局,安装规则和安装合同CTest |
| 车轮身份,精确的内部依赖性,进口库存,打字,命名空间布局和内容排斥 | 车轮组合验证 |
| 车轮测试发现,文物身份, SDK直接安装和wheel/SDK协议 | 基础飞行前,阶段测试和工具测试 |
| 在Kit扩展元数据中的镜像模块包依赖性 | 来源审查 |

CMake仅在注册模块正确时生成包装元数据,安装组件和安装测试
匹配 `MODULES` 设置 设置 `ISAACSIM_PACKAGE_GROUP` 或
`ISAACSIM_ENFORCE_COMPLETE_PACKAGES` 让一个不完整的包成为一个配置错误,而不是报告,
跳过它.

每个 `pyproject.toml` 拥有自己的 Python 轮胎验证证证实每一个内部 Python
在本地依赖图中存在的要求,并使用共享版本.
在轮子元数据中出现,外部Python依赖可能使用支持的版本范围.
项目Python的元数据.

审查者检查依据意图的规则,包括依赖性顺序,源文件扩展,文档,
变更日志的发布,生成文件的清洁度,以及API是否应该承诺稳定的C ABI.
只有提供足够的价值来证明维护成本时才能检查.

## 版本,变更记录,文档和兼容性政策

`source/libraries/VERSION` 仅供所有包装和模块使用. `isaacsim_add_group` 检查
模块列表,以及 `isaacsim_finalize_modules` 只有为完整组生成释放的元数据.
`CHANGELOG.md` 包装级文件是不可选的,但包装 `docs/` 目录必须包含 `index.rst` 现在,我们要去.

`VERSION`仅包含包装版本和后续新线:

```text
7.0.0a2
```

更新共享版本:

```bash
python3.12 source/libraries/tools/update_version.py <version>
```

运行`python3.12 source/libraries/tools/update_version.py --check`以验证版本和内部动态依赖性
在不改变源树的情况下,

版本使用有限形式的 [PEP 440](https://peps.python.org/pep-0440/):三个发行号码,随后是可选的
( `aN` ),beta ( `bN` ), 申请释放 ( `rcN` ),后释放 ( `.postN` ),发展 ( `.devN` ),或地方
( `+local.parts` ) 后. 在数值字段中使用小字母标识符,而没有领先零. 7.0.0 的第一个阿尔法.
例如,是 `7.0.0a1` 其他有效的例子包括 `7.0.0.dev0` 其他 `7.0.0rc1` 现在,我们要去.

构建将此版本写入包表格,CMake配置和Python分布元数据.
图书馆仅使用三个数字释放字段,因为平台图书馆版本不能代表PEP 440
它们不使用单独的字符. `SOVERSION` 版本变更重建和放弃所有图书馆和消费者
因为它们被释放在一起.

检查ABI与最新发布的文物兼容性. 检查已更改的公共标题,出口
构建可以验证已声明的C符号列表,
但它不能确定C++二进制兼容性.

图书馆版本遵循Isaac Sim发布列车;单个图书馆不使用独立的语义版本.
轻微的Isaac Sim版本可能会破坏模块的API或ABI,而补丁版本应该保持兼容性.

一个包装中的模块总是一起运输.
`source/libraries/VERSION` 编制记录和检查该版本的母语和语言
Python 包装元数据.CMake的数量包装查找仅在同一主要和
消费者必须明确选择稍后的轻量化释放.

模块级`docs/`目录仍然与它们描述的API旁边,并且也是可选的.
注册需要`docs/index.rst`并自动安装文档;模块`CMakeLists.txt`文件
不需要单独的文件调用.`<group>-documentation`组件使用:

```text
share/isaacsim/packages/<group>/
├── VERSION
├── package.json                           # Package identity, membership, components, and exact dependencies.
├── index.rst                              # Present only when the group has docs/.
├── ...                                    # Other optional group documentation files and assets.
└── modules/<module-name>/
    ├── CHANGELOG.md                       # Always present.
    └── ...                                # Optional module documentation.
```

在包装和模块`docs/`目录中使用重组文本. 在Markdown中保存更换日志. 建议的模块
布局是:

```text
docs/
├── index.rst                              # Required overview, local table of contents, and entry point.
├── api_c.rst                              # Optional C reference for modules exposing C.
├── api_cpp.rst                            # Optional C++ reference for modules exposing C++.
└── api_python.rst                         # Optional Python reference for modules exposing Python.
```

将模块概述和本地内容表放入`index.rst`. 链接更长的概念,示例或迁移指南
编写一个文件,并从该内容表中创建只需要模块的语言参考文件.
它们的源头标题,Python面,绑定文件串,以及类型信息.
复制文本文件,但不会构建一个Sphinx网站.不要将Python签名复制成散文;
绑定文件是真理的源头.

在每个模块的`CHANGELOG.md`中保持一个变更记录.即使是空的,保持`## [Unreleased]`在顶部.添加
只有人口齐全的`Added`,`Changed` ,`Deprecated` ،`Removed` ፣`Fixed`或`Security`部分.在释放时,移动输入
在与`source/libraries/VERSION`相匹配的已有日期版本部分中.不添加空格输入给未改变的模块.
记录用户可以观察的变化,而不是实施细节或发布数字.

在alpha期间,变量记录描述了自上次发布以来的用户可见的净德尔塔;
每个代码更改或合并请求. 常规的构建修复,内部清理和仅进行测试的更改都不需要输入.
修改现有未发布的输入 随着功能的进化而不是添加未发布的 `Fixed` 输入
在图书馆或其验证时,CI检查共享版本和依赖性元数据一致性
工具变化.可选的本地`pre_merge_validate.py --libraries`命令检查共享版本一致性
及范围 Python 没有检查变更日志内容,格式化,或者每个更改的库是否有输入.

```markdown
# Changelog

## [Unreleased]

### Added
- `isaacsim.common.logging`: add the new public capability.

## [6.1.0] - 2026-07-13

### Added
- `isaacsim.common.logging`: add the initial logging APIs.
```

一个符号基线是选择. 只有承诺保持稳定的C ABI后才能提供`PUBLIC_C_SYMBOLS_FILE`.
根据模块的衍生C前,比较基线与确切出口的集合,例如`isaacsimCommonLogging`.
采集取取消,更名,失踪和意外添加出口;它不验证函数签名.

运行`cmake --build <build> --target check-abi`进行仅阅读检查.
移除,运行模块特定的 `update-abi-baseline-<module-target>` 目标,总数 `update-abi-baselines`
标准的构建和测试永远不会重写一个
基本线.

## 配置

在Linux上使用`source/libraries/build.sh`和`source/libraries/build.bat`在Windows中使用.
皮克斯发射器带着Pacman的Python启动器,然后在锁定的Python3.12.13环境中运行构建.
提供CMake,Ninja,DLPack以及所需的 Python 没有 文件的个人资料 Python 只有小的当地人才会接收
这些独立脚本不会运行`repo.sh`,Premake,linbuild,Kit或扩展构建.

从`source/libraries`执行下列命令:

```text
# Linux
./build.sh -r
./build.sh -r --test
./build.sh -r --test --coverage
./build.sh -r --test-only
./build.sh -r --wheel
./build.sh -r --test --stage-wheel isaacsim.common
./build.sh -r --test --wheel --dependency-profile minimum

# Windows
build.bat -r
build.bat -r --test
build.bat -r --test-only
build.bat -r --wheel
build.bat -r --test --stage-wheel isaacsim.common
```

脚本从官方的GitHubURL下载了存储器嵌的Pixi版本,验证了其承诺的SHA-256
包曼继续提供私人,补丁和二元原生
对于 Pixi 的运行,使用的Python解释器.

发行是默认的,当没有`-r`或`-d`.通过两者都构建了两个配置.
进入点的选项是:

| 选择 | 目的 |
|---|---|
| `-c`, `--clean` | 删除所选的配置文件和配置构建树,然后退出. |
| `-x`, `--rebuild` | 在配置和构建之前,删除所选的构建树. |
| `-g`, `--generate` | 设置不构建. |
| `-t`, `--target <name>` | 建立一个 CMake 目标. |
| `-j`, `--jobs <count>` | 限制平行建设工作. |
| `--profile <name>` | 选择 `standard` 现在 `cpp-tests` 现在 `python-modules` 现在 `cpp-library` 其他 `werror` 现在,我们要去. |
| `--test` | 构建后运行CTest;支持Python的配置总是记录锁定的测试依赖性,以便CI稍后可以测试文物. |
| `--coverage` | 产品本地目标覆盖;需要GCC或Clang. |
| `--test-only` | 恢复测试依赖性,并从匹配现有构建树进行CTest,而不会重新构建. |
| `--junit-output <path>` | 写CTest结果为JUnit XML;需要`--test`或`--test-only`. |
| `--test-timeout <seconds>` | 设置每次测试的默认CTest时间;需要`--test`或`--test-only`. |
| `--test-jobs <count>` | 限制并行CTest工作;要求`--test`或`--test-only`. |
| `--wheel` | 从已完成的`standard`构造中组装轮子,而不需要从PEP 517后端调用CMake. |
| `--stage-wheel <extension>` | 构建扩展的`wheel-staging.toml`所声明的分布,然后将其轮子和SDK进行阶段;根据需要重复. |
| `--carrier <extension>` | 为`--stage-wheel`的M1兼容的别名. |
| `--group <name>` | 限制`--wheel`到一个分布;重复选择多个. |
| `--output-dir <path>` | 取代`--wheel`或`--stage-wheel`的轮输出目录. |
| `--dependency-profile <name>` | 选择`locked` (默认) 或`minimum`外部Python依赖. |
| `--no-pull` | 需要当前的本地Pacman和锁定的Pixi环境,没有网络访问. |
| `--pull-only` | 填充 Packman 和所有支持的 Pixi 环境,包括锁定的源配方包,然后退出. |

其他 `locked`    根据标准版本的版本, 版本的版本是完全的. `minimum` 个人资料
使用每个直接Python依赖性的最低支持版本.普通的构建永远不会解决浮动版本;
只有审查的依赖更新工作流程评估了`pixi.toml`和`pixi.lock`的范围和更新.

每个非默认的构建配置文件都有独立的依赖性和CMake目录,因此配置文件不能重复使用过时的文件.
测试和车轮构造仅使用`PYTHONPATH`上选定的配置文件.
皮克西重建一个环境,当它在
它的锁定内容发生变化.

`--test-only`支持IC工作,可从另一个工作中恢复配置的构建,可能在不同的收银处
它更新生成的CMake路径,恢复锁定的构建和测试环境,重建生成的
`developer-environment` 没有重建. Windows CI还恢复了匹配的MSVC和 Windows
使用GitLab报告中`--junit-output`,停止悬挂测试的`--test-timeout`和选择测试regex选项
或排除CT测试.

配置文件名称与CMake预设相同的功能选择:

```text
./build.sh -r --profile standard --test
./build.sh -r --profile cpp-tests --test
./build.sh -r --profile python-modules --test
./build.sh -r --profile cpp-library
./build.sh -r --profile werror --test
```

### 在本地复制图书馆CI对

从保存的构建输出中执行一个清洁的构建,然后从保存的构造输出中进行完整的CTest运行.
推动变更到`source/libraries`或`source/examples`:

```text
# Linux
./build.sh -r --rebuild --profile standard
./build.sh -r --profile standard --test-only --no-pull --test-timeout 600 \
    --junit-output ../../_cmake_build/isaacsim-libraries-release/source-libraries-tests.xml

# Windows
build.bat -r --rebuild --profile standard
build.bat -r --profile standard --test-only --no-pull --test-timeout 600 ^
    --junit-output ..\..\_cmake_build\isaacsim-libraries-release\source-libraries-tests.xml
```

完整的CTest运行包括安装的示例集成测试.
`--test-regex '^tests-examples$'` 在推前移除,以便你运行整个CI套件.

支持的选项是:

| 选择 | 默认 | 目的 |
|---|---:|---|
| `BUILD_TESTING` | `ON` | 构建单位测试和安装合同. |
| `ISAACSIM_ENABLE_PYTHON` | `ON` | 阶段,安装和测试Python模块. |
| `ISAACSIM_ENABLE_PYTHON_BINDINGS` | `ON` | 构建,阶段,安装和测试纳米带API;需要Python. |
| `ISAACSIM_WARNINGS_AS_ERRORS` | `OFF` | 提升编译器警告错误. |
| `ISAACSIM_ENABLE_COVERAGE` | `OFF` | 加入本地覆盖仪器;需要GCC或Clang. |
| `ISAACSIM_PACKAGE_GROUP` | 没有人 | 要求一个命名的组是完整的和可包装的. |
| `ISAACSIM_ENFORCE_COMPLETE_PACKAGES` | `OFF` | 如果任何注册组是不完整的,则设置失败. |
| `ISAACSIM_TARGET_DEPS_DIR` | `<repo>/_cmake_build/isaacsim-libraries-target-deps` | 覆盖图书馆依赖. |
| `ISAACSIM_NATIVE_RUNTIME_DEPS_DIR` | 没有人 | 基于 Pixi 发射器所选的原始支持方案包. |
| `ISAACSIM_PUBLIC_DEPS_ROOT` | 没有人 | 包含固定公共构建工具,标题和来源的皮克西前. |
| `ISAACSIM_PYTHON_RUNTIME_DEPS_DIR` | 没有人 | 采用Pixi发射器选择的Python运行时间包. |
| `ISAACSIM_EXTENSION_USD_ROOT` | 没有人 | 使用Kit OpenUSD根添加扩展兼容的方案变体. |
| `ISAACSIM_PYTHON_TEST_DEPS_DIR` | 没有人 | 测试包由皮克西发射器选择. |
| `ISAACSIM_PYTHON_INSTALL_DIR` | `python` | 设置进口包根用于直接组件安装. |

排便器和释放可移植性矩阵是CI或工具链问题,而不是模块CMake选项.

预设描述每个配置文件的CMake设置,但它们不准备依赖性. `build.sh` 或
对于正常的构建来说,`build.bat`,所以Packman和Pixi的路径是一致的.

`standard` 建立C和C++库, Python 模块和结合,以及所有测试. `cpp-tests` 证明
库和C和C++本土测试不依赖 Python 它们是的. `python-modules` 构建编译的图书馆
纯净的 Python 包装并使用无线纳米结合器进行适用的测试.
`cpp-library`仅构建独立使用的C和C++库.

## 在Kit扩展中设置图库轮

在`source/libraries`中构建可重复使用的代码作为分布,然后将其轮子和必要时,其本土SDK
套件扩展. 扩展可以提供其Python包装的完整分发或声明的选择.
在扩展根上添加`wheel-staging.toml`:

```toml
[wheel]
distribution = "isaacsim_common"
```

通常,一个扩展提供了完整的分布.多个扩展可以通过声明
不重叠的Python叶包装组件:

```toml
[wheel]
distribution = "isaacsim_asset"
python-modules = ["isaacsim.asset.transformer"]
```

每个共享分布的扩展都必须声明`python-modules`,它们的模块路径不得重叠.
车轮仍然完整;只过每个Kit扩展的文件.

使用`wheel-paths`来预测相同包装的额外的顶级运行时间有效载荷,例如本土的Python
使用`platform-wheel-paths`用于只在一个正常化的Python上存在的有效载荷
平台标签:

```toml
[wheel]
distribution = "isaacsim_robot_motion"
python-modules = ["isaacsim.robot_motion.cumotion"]
wheel-paths = ["_cumotion*", "cumotion"]

[wheel.platform-wheel-paths]
win_amd64 = ["cumotion.dll"]
```

每条路径与安装轮子相对,只能在最后的路径组件中使用`*`.
`wheel-paths` 必须声明 `python-modules` 路不安全,不匹配,或重叠时,
另一个预测的有效载荷.

库构建使用`tools/repoman/repoman.py`找到每个`wheel-staging.toml`并准备其轮子和SDK之前
复制生成和阶段申请. Linux 在线建设中重新启动后, Windows 其他
`--no-docker` 产量保持在低水平. `_cmake_build` 在雷波外面 `_build`
为了直接进行一个扩展,运行
执行`source/libraries/build.sh -r --stage-wheel <extension>`或同等的Windows命令.

构建配置了完整的CMake模块图表,然后只包装在表中命名的分布.
在 SDK 目录中安装运行时间和开发组件,
对于一个完整的分布,该装置成为`pip_prebundle`.
工具只复制声明的页面包,并省略分布元数据,因为结果是
没有完整的流程安装.

通过 SDK 存储器创建一个可分开运输的 SDK 档案.
如果轮子缺失或模糊,包装说明书不完整,
没有选定的模块,两个扩展声称相同的模块,或者轮子和SDK描述不同的包.

发行和扩展有单独的版本. `source/libraries/VERSION`识别了轮子,SDK和
包邮说明书.`config/extension.toml`控制了扩展版本.它们不需要匹配.使用可选的
`wheel-variant` 扩展需要非默认分布有效载荷时,例如为Kit生成的方案
它们的版本是OpenUSD.

根构建选项始终适用于车轮阶段.正常构建准备选定的调试和释放
`--build-only`使用现有依赖性,而无需网络访问. `--rebuild`或 `-x`删除和
在清理应用程序之前,`--clean` 删除该输出.
`--fetch-only`在不配置CMake的情况下下载依赖,而 `--generate`则在不编译或配置
阶段化. `--enable-gcov`可为阶段化图书馆模块提供本地覆盖.
命令不设置图书馆轮子.

每个扩展的阶段目录都有两个扩展构建输入:

```text
_cmake_build/extension-wheel-stages/<configuration>/<extension>/
├── pip_prebundle/                         # Complete wheel install or selected Python leaf-package projection.
└── sdk/                                   # CMake-installed headers, libraries, and package metadata.
```

在扩展的`premake5.lua`中,加载`tools/isaac_build/extension_wheel.lua`.
`stage_isaacsim_extension_wheel`将生成的 `pip_prebundle` 连接到构建扩展器中.设置其可选的第三
论证 `true` 扩展程序将其自己的标题添加到 SDK 标题中. Python 在舞台内路径上的适配器
包装,使用`stage_isaacsim_extension_wheel_with_python_overlays`复制轮子内容,然后添加这些
两个助手将安装的文件放入了构建的扩展
`pip_prebundle` 包装在 `exts/<extension>/pip_prebundle` 现在,我们要去.

`use_isaacsim_module_sdk` 将 SDK 包含和库目录添加到本地扩展项目中.
`add_local_runtime_rpath` 仅用于邻近的扩展区内的本地项目 `pip_prebundle` 现在,我们要去.
其他扩展依赖于该扩展,并将其禁用.
`links`.

在 `extension.toml` 中,声明安装的 Python 路径与 `[[python.module]]`,预装所需的共享库与
通过平台过的`[[native.library]]`输入,并将任何运行时间主机适配器与`[[native.plugin]]`声明.
兼容性包装是正规扩展的Python代码;将其与车轮阶段和本地主机保持分开
适配器.

本地图书馆路径可能使用Kit的`${lib_prefix}`,`${lib_ext}` ,`${platform}`和`${config}`代币.不要使用
基特将它们视为本土图书馆预装的字体. 设置解决了代币并确认了
参考未删除的图书馆名称,以便发布不需要显而易见的更改.

添加将轮子分阶段的扩展作为每个消耗扩展的依赖.
在链接 SDK 库的插件之前.不要复制 SDK 或轮到扩展源,并且不要承诺
产生的阶段输出.

扩展器只需要在车载表中声明的轮子,因为安装使用`pip --no-deps`.
这就防止多个扩展加载单独的副本.
同一个本地图书馆.

通常,另一个扩展阶段的依赖轮子. 在当前中添加该扩展到`[dependencies]`
扩展器是`config/extension.toml`.

如果其他Kit扩展提供轮子依赖性,则将分布映射到`wheel-staging.toml`中的这些扩展.
例如:

```toml
[wheel.dependency-extensions]
isaacsim_deprecated = [
    "isaacsim.core.experimental.objects",
    "isaacsim.core.experimental.utils",
]
```

这张地图显示,列出的两个扩展提供了`isaacsim_deprecated`轮子依赖性.
目前扩展的`config/extension.toml`中的扩展:

```toml
[dependencies]
"isaacsim.core.experimental.objects" = {}
"isaacsim.core.experimental.utils" = {}
```

首先,Staging寻找一个与`wheel-staging.toml`相匹配的扩展,然后检查了明确的提供商映射.
如果 `extension.toml` 省略了所需的供应商,则会失败.
列出它们全部,因为轮子元数据不识别提供每个模块的扩展.
这些文件,但不编辑它们.

对于直接包括或连接一个阶段图书馆的本土扩展项目,请拨打`use_isaacsim_module_sdk`
添加该库的SDK包括和库目录. 这适用于扩展是否阶段自己的轮子或
只有当该原生项目拥有相邻的项目时才能启用`add_local_runtime_rpath`.
`pip_prebundle`. 仅在已经构建的功能库内使用的依赖需要Kit扩展依赖
运行时间预装,但没有附加的主机适配器或链路.

`werror`是一个配置,构建和测试预设,而不是工作流预设.

```text
cmake --preset werror --fresh
cmake --build --preset werror
ctest --preset werror
```

## 安装组件

每个完整组都有四个特定组件.下面取代`<group>`以注册的分销名称:

```text
cmake --install <build> --prefix <prefix> --component <group>-runtime
cmake --install <build> --prefix <prefix> --component <group>-development
cmake --install <build> --prefix <prefix> --component <group>-python
cmake --install <build> --prefix <prefix> --component <group>-documentation
```

- `<group>-runtime`包含了该包的版本共享库,注册的运行时间数据,
  注册的第三方运行时间图书馆.
- `<group>-development`包含公共标题,进口图书馆和可转移的
  导出`find_package(<group> CONFIG)`. 将其安装与原生SDK的运行时间组件.
- `<group>-python`包含该包的PythonAPI,实现,键字,绑定以及同一组共享图书馆
  关闭;它不包括Python分布元数据和源测试.安装精确版本内部依赖性
  包装 Python 组件在相同的前中,当它们 Python 需要API或本地图书馆.
- `<group>-documentation`包含共享版本,每个模块变更记录,以及可选的组或模块文件.

每个组件包括`share/isaacsim/packages/<group>/package.json`和`VERSION`,使安装器能够识别
文件名的检查. 表格记录模块,Python进口,组件名称和精确的内部
Python的元数据和要求仍然存在于 `pyproject.toml` 中.

四个组件是单个版本包的可选择部分,而不是单独的包.
通常含有 `runtime`  SDK 包含 `runtime` 其他 `development` 及一个 Python 装备包含 `python`
文件可以单独或与其中任何一个运输.

使用每个版本格式的匹配工作流程. 建立本地运行时间和SDK档案,无需绑定
( `cpp-library` 为了组建它们 `cpp-tests` 为了验证它们,他们从来没有依赖于 Python 建立一个 Python
通过包装装装装载的`<group>-python`组件与其PEP 517后端的分布.
编译 CMake 目标.

不要将运行时间或开发文件从绑定启用的构建中作为独立的本地版本发布.
装机测试将无绑定本地图书馆加载,并将Python进口单独测试,并启用绑定.

生成的CMake配置在加载目标之前会找到每个内部包装,并检查其完整版本.
如果轮子需要内部包装,将分布名称添加到
在 `pyproject.toml` 中提供`isaacsim_libraries_metadata`. 提供商添加了准确的共享版本要求.
在轮子元数据中,可能会省略仅本地依赖性.

## 包装文物

[packaging/package.py](packaging/package.py)从现有的CMake构建中创建原生运行时间和SDK档案.
`./build.sh -r --wheel` 安装每个分发的 Python 组件,并运行其PEP 517后端而不调用
CMake. 轮工具给后端一个临时的私人阶段目录; `pyproject.toml`文件不指
存储器分类路径.
[packaging/README.md](packaging/README.md)用于命令和验证期望.

## 添加一个模块

1. 对于一个新的包,通常添加其两个组件的源根,如
   作为`isaacsim/navigation`的`isaacsim_navigation`,
   `isaacsim_add_group(NAME <distribution-name> MODULES ...)` 根据分发的名称,一个根可以代替
   声明`MODULE_PREFIX <dotted-logical-prefix>`.给它一个`pyproject.toml`,声明已经注册的依赖
   在 `isaacsim_add_group_dependency` 中,并明确添加包根到 `source/libraries/CMakeLists.txt`.
   设置使用`wheel.cmake = false`和一个
   零的`wheel.packages`列表;车轮工具将安装组件作为包装输入.
2. 添加该根底的模块,使用其点名后方作为目录.
   `isaacsim.navigation.route_planner` 住在 `isaacsim/navigation/route_planner` 加入 `CMakeLists.txt` 其他
   `CHANGELOG.md`,然后明确注册在分布的 `CMakeLists.txt`;不要给它一个独立的
   发行版本.
3. 在编译模块中,使用`.h`/`.c`为C和`.hpp` /`.cpp`用于C++,然后声明来源,公开标题和
   与`isaacsim_add_module`的目标依赖性.
4. 对于Python API,在`python/`下添加一个打字的叶子包,并将其注册给`isaacsim_add_python_module`,
   直接用于纯 Python 模块或间接通过 `isaacsim_add_nanobind`.
5. 根据`tests/c`,`tests/cpp`和`tests/python`分别添加C,C++,Python测试.
   用`REQUIRES_BINDINGS`进行Python测试.
6. 如果模块增加了依赖性,请根据
   添加原生跨包式依赖性
   `isaacsim_add_group_dependency` 并且添加相当数 Python 包装的依赖名称
   当其轮子需要它们时,`isaacsim_libraries_metadata`供应商可能使用外部Python运行时间依赖
   在`[project.dependencies]`中支持范围.
7. 仅在Python API包裹编译代码时添加纳米结合定义;结合结合器生成是自动的.
8. 如果C ABI故意稳定,只需添加C符号基线.
9. 将模块名称添加到组的`MODULES`,更新模块`CHANGELOG.md`并添加模块
   在 `docs/index.rst` 中根植的文本文档
   公共合同需要不仅仅是标题和Python文件.
10. 通过独立的程序运行`standard`,`cpp-tests` ,`python-modules`,`cpp-library`和`werror`配置文件
   进入点.

### M1轮车段兼容性

`--carrier`仍然是`--stage-wheel`的号.源扩展可以保留
采用`module-carrier.toml`及其`[carrier]`表;构建和阶段化工具
什么时候? `wheel-staging.toml` 如果两者都存在,
旧的`tools/isaac_build/module_carrier.lua`助手和
`source/libraries/tools/stage_carrier.py`前进进入当前阶段
执行并使用其输出目录.
