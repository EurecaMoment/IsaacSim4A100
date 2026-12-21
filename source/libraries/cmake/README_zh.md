[English](README.md)

# CMake辅助器参考

包含`IsaacSimModule.cmake`一次. 按依赖顺序注册分布组,添加每个模块目录
直接,并呼叫 `isaacsim_finalize_modules()` 在最后一组之后. `source/libraries/CMakeLists.txt` 对于一个
工作例子.

在本API中,*集团*是独立运输的分销包,而不是另一层包装.
组件名称保留了这种旧的兼容性术语.
在本文中的定义
[主要图书馆 README](../README.md#terminology).

帮助者找到他们的脚本和模板与`IsaacSimModule.cmake`相对,所以另一个源树可以使用它们
没有复制 `cmake/` 消耗项目仍然定义了库和版本路径,输出
索引,功能选项和依赖性.

这些辅助器不会下载依赖或选择构建工具. 在这个库中,`build.sh`和`build.bat`
准备锁定的依赖性,并运行固定的Python和CMake版本.没有PythonAPI的个人资料仍然使用
固定的Python解释器,用于协调构建和阶段方案轮.

## 文件

| 文件 | 责任 |
|---|---|
| `IsaacSimModule.cmake` | 公共包括点. |
| `IsaacSimModuleCore.cmake` | 目标,公众头,运行时间的有效载荷,命名和边界检查. |
| `IsaacSimPackage.cmake` | 分布注册,共享版本元数据,安装组件和完成. |
| `IsaacSimPackagingFilters.cmake` | 在包装有效载荷中生成的缓存和Python字节代码的共享排斥. |
| `IsaacSimPython.cmake` | 纯Python包装装和安装. |
| `IsaacSimUsdSchema.cmake` | 无码美元方案生成,Python阶段化和SDK标题安装. |
| `IsaacSimNanobind.cmake` | 纳米带目标,生成的块,载体路径, |
| `IsaacSimTesting.cmake` | C,C++,Python,ABI,二进制边界和移动安装测试. |
| `IsaacSimDocumentationCatalog.cmake` | 生成公众发行,模块,标题和Python API库存. |
| `IsaacSimSystemRequirements.cmake` | 装载和验证共享语言和构建工具版本合同. |
| `FindCarbonite.cmake` | 在消耗模块要求时,它会找到固定的静态碳化档案. |
| `CheckBinaryDependencies.cmake` | 拒绝在模块边界之外的链接框架库. |
| `CheckExportedSymbols.cmake` | 与选择的稳定C符号基线进行比较或明确更新. |
| `initialize_nanobind_runtime.py` | 在安装的包中启动绑定本地Windows运行时间搜索路径. |
| `run_nanobind_stubgen.py` | 使用Windows运行时间目录和隔离输出手柄运行纳米带的生成. |
| `StageEditableDirectory.cmake` | 随着复制后落的Python目录. |
| `CopyPythonPackage.cmake` | 复制一个干净的Python包树,同时排除生成和缓存文件. |
| `CopyRuntimeDirectory.cmake` | 复制运行时间有效载荷,同时排除过渡 Python缓存文件. |
| `run_usd_gen_schema.py` | 运行OpenUSD模式生成,使用单独的模块依赖. |
| `RunInstallContractTest.cmake` | 安装封闭包,并向下游的本地和Python消费者进行实践. |
| `tests/PackageDependencies.cmake` | 实行有效和对立的准确包装依赖声明. |
| `tests/PythonImports.cmake` | 实施适合性进口登记和所有权验证. |
| `tests/Testing.cmake` | 实践本地测试助手源验证. |
| `tests/CopyRuntimeDirectory.cmake` | 检查运行时间阶段保留有效载荷,不包括Python缓存. |
| `IsaacSimPackageConfig.cmake.in` | 安装的包装发现模板. |
| `IsaacSimPackageConfigVersion.cmake.in` | 安装的包版本政策模板. |
| `IsaacSimPackageManifest.json.in` | 安装的包装身份和组件表格模板. |

始于`_isaacsim_`的名称是私有的.模块`CMakeLists.txt`文件只应使用下面的公共函数
公共辅助员拒绝未知的参数,因此错误拼写的关键字在
配置.

## 包装注册

```cmake
isaacsim_add_group(
    NAME isaacsim_common
    MODULES
        isaacsim.common.array
        isaacsim.common.logging
)
```

- `NAME`是可独立安装的分销名称.
- `MODULE_PREFIX`仅用于平面分布根,并提供其点点逻辑命名空间.
- `MODULES` 缺失或未申报的模块防止包装.

`isaacsim_add_group_dependency`宣布依赖已注册的内部分布.
它没有版本参数,因为所有`source/libraries`包都使用了
`source/libraries/VERSION` 登记拒绝复制,自引用,未知和不匹配的依赖性.
生成的包装配置也比较了完整的安装版本,包括CMake的PEP 440后
不能在版本论点中表达.

在最后一组后,就连 `isaacsim_finalize_modules()` 一次打电话.它验证了模块列表,并生成了原生
每个组根都需要一个`pyproject.toml`,即使是
如果它只包含本地代码,那么该文件拥有Python元数据和依赖性.

如果原产包装和轮需要内部依赖,将其分布名称添加到
`isaacsim_libraries_metadata` 提供商 `pyproject.toml` 提供商添加了正确的共享版本,
验证检查与本产包表. 轮子元数据中可能会省略仅本产依赖性.
外部Python依赖可能使用支持版本范围.

一个组可以从`ISAACSIM_LIBRARIES_DIR`以下的一个或两个组件的目录中注册.
使用`isaacsim/<distribution>`;将这些组件连接到底点必须等于`NAME`,点路为
一个平根根必须本身等于`NAME`,并明确声明`MODULE_PREFIX`. 例如,
`isaacsim/common`注册`isaacsim_common`以衍生的`isaacsim.common`前,而
`isaacsim_deprecated`将`isaacsim_deprecated`与`MODULE_PREFIX isaacsim.deprecated`进行注册.
根项目明确添加了分布目录.

意图反映外部名称空间的方案分布可以明确通过`MODULE_PREFIX`.
在`ISAACSIM_LIBRARIES_DIR`以下的源目录必须仍然是两个,并且声明的模块必须是以下的
例如,`isaacsim_usd_schemas/robot`注册分布`isaacsim_robot_schema`
`MODULE_PREFIX usd.schema` 分布名称在 `pyproject.toml` 过失不
从源目录中推出包裹身份.

跨组目标链接需要匹配的组依赖性.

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

生成的`isaacsim_featureConfig.cmake`调用`find_dependency(isaacsim_common CONFIG)`并拒绝依赖
在链接时使用私有目标依赖性.
只有在安装标题要求时,模块是实现细节和公共目标依赖性.
在`PACKAGE_DEPENDENCIES`中列出内部分布.

## 车轮输入 Python

单独,轮子,和Kit轮子阶段构建,所有配置完整的模块图表从顶级
`CMakeLists.txt` 对于原住民依赖,包括那些被遗漏的,
车轮的元数据.
轮工具只安装`<group>-python`在清洁的阶段目录中;PEP 517后端不配置或
组件必须包含完整的Python包装,绑定,要求相同的包装原产品
图书馆,键入信息,资源和包表.

PEP 517 后端创建了`.dist-info`,选择了轮标签,编写记录,并构建了档案.
通过一个临时的舞台目录在建设时间. `pyproject.toml` 含有固定的
开始的步伐.

## 原产模块

编译模块使用可移植C11用于`.c`,C++17用于`.cpp` ,`.h`用于C界面,`.hpp`适用于C++界面.
公共C标题也必须安全地从C++17中包含. 顶级项目禁用编译器特定的C和C++
语言扩展和安装合同编译安装的C和C++标题及其相应的编译器.

```cmake
isaacsim_add_module(
    NAME isaacsim.common.logging
    SOURCES src/Logging.cpp
    EXPORT_HEADER isaacsim/common/logging/Export.h
    EXPORT_MACRO ISAACSIM_COMMON_LOGGING_API
    PUBLIC_C_HEADERS isaacsim/common/logging/Logging.h
    PUBLIC_CPP_HEADERS isaacsim/common/logging/Logging.hpp
    PUBLIC_DEPENDENCIES dependency::public
    PRIVATE_DEPENDENCIES dependency::implementation
    PACKAGE_DEPENDENCIES DependencyPackage
    PUBLIC_C_SYMBOLS_FILE abi/c-api.symbols
)
```

要求`NAME`,`SOURCES` ,`EXPORT_HEADER`和`EXPORT_MACRO`. 声明每个安装的标题在其中一个
`PUBLIC_C_HEADERS`或 `PUBLIC_CPP_HEADERS`. `PUBLIC_C_SYMBOLS_FILE`是可选的,并将模块提交到正确的C
ABI. ABI兼容性仍然是一个手动审查责任,特别是在C++API.
`PACKAGE_DEPENDENCIES`是安装消费者所需的外部包装名称.

包含不可避免的内线或模板实现机器的公开标题属于名区排列
`include/.../details/` 专用标题和实施在一个
模块的`details`命名空间属于`src/details/`.

公共和包装依赖性不能暴露碳化类型或标题.
`PRIVATE_DEPENDENCIES` 只有当它是 CMake 静态图书馆目标,并且公开标题检查碳化物
单独注册的二进制边界测试仍然拒绝了
模块.

在`isaacsim.common.logging`基础设施模块中,`find_package(Carbonite REQUIRED MODULE)`和私人调用
链接 `carb::static` 需要记录链接的功能模块 `isaacsim::common-logging` 它们不发现或连接
这使得一个共享图书馆保持静态的碳化实现,并允许主机适配器
发现仍然是需求驱动的其他合法
基础设施消费者:没有静态碳化消费者的项目不需要SDK.
`FindCarbonite.cmake` 需要一个完全填充的平台目录和两个调试和释放档案,避免
一个模糊的跨平台全球.

使用`isaacsim_add_header_module()`为没有二进制的本机模块:

```cmake
isaacsim_add_header_module(
    NAME isaacsim.example.header_api
    PUBLIC_CPP_HEADERS isaacsim/example/header_api/HeaderApi.hpp
    PUBLIC_DEPENDENCIES dependency::public
    PACKAGE_DEPENDENCIES DependencyPackage
)
```

它接受`NAME`,`PUBLIC_C_HEADERS` ,`PUBLIC_CPP_HEADERS`,`PUBLIC_DEPENDENCIES`和`PACKAGE_DEPENDENCIES`.至少
需要一个公共标题.一个编译或仅为标题的本机模块可能会被`isaacsim_add_nanobind()`接下来.

## Python模块和结合

```cmake
isaacsim_add_python_module(NAME isaacsim.example.utilities)
```

这足以注册纯粹的Python模块.它的`python/`目录必须包含`__init__.py`,
`impl/__init__.py` 其他 `py.typed` 定义 `__all__` 在实施初始化器中. 公开初始化符包含
只有`from .impl import *`和`from .impl import __all__ as __all__`.

为开发,构建复制公开初始化器和打字标记,并将`impl/`链接到源目录.
没有目录符号链接的平台使用跟踪副本.安装的包总是包含常规文件.
在包装外保持`tests/python/`的测试.

仅在迁移过程中必须保持现有的叶子包装不变时使用`PRESERVE_PACKAGE_LAYOUT`.
辅助器需要`__init__.py`和`py.typed`,并将整个`python/`目录进行阶段,而不需要`impl/`.
新的模块采用标准布局.

通过`REQUIRES_BINDINGS`在进口纯 Python模块时立即进口原生绑定.
在每个支持Python的配置文件中安装,但没有绑定的安装测试跳过进口.使用此选项
仅适用于进口时间要求;可选或功能本地绑定使用不需要.

使用`isaacsim_add_compat_python_module`,当兼容性分发必须拥有其外部传承进口
逻辑源名称空间:

```cmake
isaacsim_add_compat_python_module(
    NAME isaacsim.deprecated.core.experimental.objects
    IMPORT_NAME isaacsim.core.experimental.objects
    REQUIRES_BINDINGS
)
```

`NAME`仍然受到物理身份规则的约束,并确定目标,输出目录,测试,变量记录,
和分销会员.`IMPORT_NAME`必须是有效的`isaacsim.*`模块名称,并确定Python阶段,
每个进口名称只能有一个注册供应商.
`REQUIRES_BINDINGS`具有与 `isaacsim_add_python_module`相同的安装合同意义.

无代码的USD方案包直接使用源导入布局,并声明每个导入的根和方案输入:

```cmake
isaacsim_add_usd_schema_module(
    NAME usd.schema.isaac
    PYTHON_IMPORTS
        usd.schema.isaac
        omni.isaac.IsaacSensorSchema
    SCHEMAS
        usd/schema/isaac/robot_schema/RobotSchema.usda
    PUBLIC_CPP_HEADERS
        isaacsim/robot/schema/robot_schema.hpp
)
```

每个进口根都提供了`__init__.py`和`py.typed`.助手将维护的包源复制到构建中
树,排除任何源树`generatedSchema.usda`,运行OpenUSD发电机在那里,并安装只有清洁
默认的`usd2505`组件使用以下独立依赖性:
`ISAACSIM_TARGET_DEPS_DIR/openusd` 设置 `ISAACSIM_EXTENSION_USD_ROOT` 增加一个孤立的 `usd2511` 产生的组件
基的OpenUSD;发电机在生成资源之前验证了两个运行时间版本.
`plugInfo.json` 为了实现原始的资源路径,
测试使用独立组件和与其他Python模块相同的`isaacsim_add_python_tests`辅助器.

```cmake
isaacsim_add_nanobind(
    MODULE isaacsim.common.logging
    SOURCES bindings/python/Bindings.cpp
    DEPENDENCIES binding_support_target
    STUB_PRELOADS dependency.module
)
```

首先注册编译或仅为标题的模块. `SOURCE`接受一个文件; `SOURCES`接收一个或多个文件.
`DEPENDENCIES`添加了仅通过绑定使用的目标. `STUB_PRELOADS`列出了在生成之前需要进口的纳米结合模块
这样交叉模块的C++类型保留了它们的Python名称.

绑定默认使用稳定的CPython ABI.`NO_STABLE_ABI`需要一个不空的`STABLE_ABI_EXCEPTION`解释
生成的`_bindings.pyi`文件仍然存在于构建树中,并安装在二进制文件旁边.
Windows 使用 `WINDOWS_RUNTIME_SIBLING_DIRECTORY` 只在 SDK 运行时间目录与绑定运行时间隔壁
文件目录;助手将其复制到`<module>/plugins`.

所有模块辅助器都使用相同的源路规则.例如,注册 `isaacsim.common.logging` 根据
`<ISAACSIM_LIBRARIES_DIR>/isaacsim/common/logging` 在一个平坦的分布根下, `MODULE_PREFIX` 取代根
模块必须在分布根以下,并且注册的模块根
它们不能包含彼此. 中间目录仅仅是名字空间.
已声明的不同 Python 进口品,而不会改变其逻辑身份. `docs` 直接在A下面的目录
发行仅用于包装文件.

## 运行时间的有效载荷

`isaacsim_install_runtime_dependencies(MODULE <name> TARGETS ... [DESTINATION ...] [NATIVE_ONLY])`安装库
在使用SONAMEs的平台上,它安装了
目标文件和运行时间加载器所使用的名称. `DESTINATION` 将图书馆置于安装图书馆以下
在 Python 包中,`isaacsim/lib` 下的目录和镜头. 通过只有运行时间可加载的库目标.
使用`NATIVE_ONLY`以避免对Python包装的依赖.

`isaacsim_add_runtime_directory(MODULE <name> SOURCE ... DESTINATION ... [NATIVE_ONLY])`记录非图书馆数据
例如图案注册表.`SOURCE`可能是绝对或模块相关的;`DESTINATION`与安装的相对
图书馆目录
而不能含有`..`.`WINDOWS_BESIDE_MODULE`标志着模块从其自己的目录中解决的有效载荷,
Windows 它安装在模块的DLL所占用的二进制目录下面,在相同的相对目的地.
`WINDOWS_PYTHON_SHARED`将Python的有效载荷保持在`isaacsim/lib`下,而不是
在`resources/`下放的文件没有效果,直到这些辅助器或
测试助手明确引用它们. `NATIVE_ONLY` 防止目录也被复制到 Python
使用模块的包装.

通过`isaacsim_install_runtime_dependencies`注册的图书馆也成为已安装的进口目标
CMake包,让消费者可以通过`$<TARGET_RUNTIME_DLLS>`或`$<TARGET_FILE_DIR>`找到它们,而不需要命名
只有它们的位置才能出口,因为这些图书馆是加载的,而不是链接的.

## 测试

`isaacsim_add_c_tests(MODULE <name> SOURCES ... DEPENDENCIES ... RESOURCE_DIR ... LABELS ...)`创建一个C API
在`tests/c`下编写的`.cpp`来源中可执行的doctest.
编译为C++以提供最好的发现和过.安装合同单独编译
连接一个真正的C消费者.

`isaacsim_add_cpp_tests(MODULE <name> SOURCES ... DEPENDENCIES ... RESOURCE_DIR ... LABELS ...)` 创建了一个博士试验
`REQUIRES_NO_BINDINGS`限制测试仅限于原生配置.

运行的`isaacsim_add_python_tests(MODULE <name> RESOURCE_DIR ... TIMEOUT <seconds> LABELS ... TEST_SUPPORT <module>...)`
编辑可行的 `tests/python/` 与阶段包的构建树视图. `REQUIRES_BINDINGS`在纳米结合时省略它
测试中,`TIMEOUT`设置了每次测试的正确CTest时间. `TEST_SUPPORT`添加了阶段 `tests/python`
单独测试`PYTHONPATH`的已命名注册模块目录.该套件的测试优先,
支持模块以申报顺序,然后运行时间和测试依赖.
测试辅助器,不需要安装或移动到通用`testing/`基础设施中.

从`testing/cpp/DoctestMain.cpp`中添加共享的 doctest入口点.模块源列表必须
仅包含模块所有的试验源,不得提供`Main.cpp`.

所有资源选项都需要一个`TEST_RESOURCES.md`标记.标记记录了测试为什么取决于外部数据
它的源文件.

只有本土的试验助手接受 `.cpp` 匹配文件 `tests/c` 或 `tests/cpp` 文件目录 Python 测试
注册总是使用`tests/python`;不要将测试放在可进口的`python/`目录中.

## 生成的名称

对于`isaacsim.common.logging`,辅助器取出:

| 使用 | 名称 |
|---|---|
| 建立目标 | `isaacsim-common-logging` |
| 出口目标 | `isaacsim::common-logging` |
| Python 进口 | `isaacsim.common.logging` |
| 输出目录 | `modules/isaacsim.common.logging` |
| C ABI前 | `isaacsimCommonLogging` |

衍生式可以接受任何在 `isaacsim/<distribution>` 根以下的小字母模块段数.
只有`isaacsim_add_compat_python_module`才能提供纯 Python模块
一个独立的安装进口身份.
