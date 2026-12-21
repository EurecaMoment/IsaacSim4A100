[English](README.md)

# 分享模块测试基础设施

这本目录提供可重复使用的测试支持.
`tests/c` ,C++测试 `tests/cpp` 其他 Python 测试 `tests/python` 现在,我们要去.

两个本土测试套件都使用doctest,并且用C++编写,因此可以列出并过单独的案例.
一个单独的安装测试编译了一个真正的C消费者到
验证C兼容性.本文使用[主要库README](../README.md#terminology)的术语.

## 单元测试和安装合同测试

模块单元测试直接从构建树中执行代码,并回答:"这个API是否表现正确?"

Python测试从单独的构建目录中运行,链接到模块的 `tests/python/`目录.
没有目录符号链接的平台使用了跟踪的
测试必须使用最简单的临时目录装置,而不是在目录旁边写
使用 `TIMEOUT <seconds>` 只有一个套件需要自己的正确的CT测试时间.

当多个模块共享域特定测试辅助器时,将这些辅助器保留在一个模块的`tests/python/`目录中.
其他模块使用`isaacsim_add_python_tests(TEST_SUPPORT ...)`引用它.
`PYTHONPATH` 没有安装测试代码或移动模块特定辅助器
在这个共享目录中.

一个*安装合同测试*使用来自源树以外的组装包.
它捕捉到构建树单元测试无法解决的问题,例如:

- 没有安装公共标题或共享库.
- 一个安装的标题取决于未声明的包含路径或首先包含另一个标题.
- 一个出口的CMake目标包含构建机器路径或遗漏依赖性.
- 包装移动后,`find_package(<group> CONFIG REQUIRED)`失败.
- 没有`PYTHONPATH`的构建树,安装的Python模块不能进口.
- 原产包元数据有错误版本或依赖要求.
- 在Python包中意外包含了源测试或缓存文件.
- 在文档组件中省略了共享的`VERSION`或模块`CHANGELOG.md`.

在`install_contract/`下列文件是共享模板,而不是模块作者进行定制测试.
包装名称,目标,公开标题,Python进口和依赖性.
在这里.

纯 Python和兼容性模块在进口时声明`REQUIRES_BINDINGS`需要本地绑定.
无约束的安装测试将这些进口过渡;有约束的测试仍然进口所有注册的模块.
配置文件安装模块文件和依赖性.

## 安装合同的生命周期

对于每个完整的分布组,测试执行以下步骤:

1. 安装集团运行时间,开发,文档,并在启用时,Python组件
   暂时的前置.
2. 安装依赖组关闭在这些前置中,并保留所有准确的共享版本要求.
3. 从`install_contract/`中的模板中生成一个小的下游CMake项目.
4. 配置该项目仅使用安装的前置和`find_package`.
5. 编译每个安装的公共C和C++标题在其自己的源文件中,并将其链接到其出口模块目标.
6. 运行产生的本土消费者.
7. 启动一个新的Python过程,并导入安装的Python模块.
8. 验证原生包装身份,版本,依赖性,打字标记,变更日志和包装内容排斥.

临时安装目录是关键界限.
包括路径或阶段性开发方案.

## 文件

### `cpp/DoctestMain.cpp`

提供了`isaacsim_add_c_tests`和`isaacsim_add_cpp_tests`为每个本土人添加的共享 docest入口点
模块测试目录只包含测试案例源,不得提供自己的`main`或
定义`DOCTEST_CONFIG_IMPLEMENT_WITH_MAIN`.

### `cpp/IsaacSimTest.hpp`

提供模块博士测试套件共享的C++实用程序.`resolveResourcePath()`解决了测试的低于测试的路径
一个模块选择一个资源工作目录
`isaacsim_add_cpp_tests(RESOURCE_DIR ...)`;目录必须包含`TEST_RESOURCES.md`.

该文件支持普通模块单元测试,与下文描述的安装包装消费者无关.

### `install_contract/CMakeLists.txt.in`

提供下游CMake项目的模板.生成的项目调用`find_package`,声明生成
C和C++的消费者可执行,并将每个消费者连接到包装的安装出口目标.

例如,`isaacsim_common`合同发现了安装的包裹,并将登录的消费者链接到
`isaacsim::common-logging` 这些名称是从包装注册中生成的,它们没有被写入
模板.

### `install_contract/main.c.in` 其他 `install_contract/main.cpp.in`

为生成的本土执行式提供最小的`main`函数. CMake还生成每公众一个源文件
保持标题在单独的翻译单元证明每个安装的标题是自主.

这些可执行器仍然很小,因为它们验证包装,而不是行为.
覆盖范围.

### `install_contract/test_python.py.in`

提供新工艺的Python消费者.

- 进口分销公司所有的所有Python模块.
- 验证打字模块是否安装`py.typed`.
- 定期拒绝每个安装的页面中源测试目录,Python和工具缓存,字节码和符号链接
  包裹.

原始CMake Python组件是可进口的前,而不是安装的 Python分布.
单独检查后端生成的分布版本,依赖性,元数据和档案内容.
只有原生依赖性必须不在轮子元数据中,而任何内部轮子要求必须属于
通过原生图形,使用相同的版本.

`cmake/tests/PackageDependencies.cmake`是一个CMake-helper单元测试,而不是共享模块测试数据.
在内存中进行合成注册的包格身份检查,并检查了精确的共享版本衍生,加上自我,未知,
在第二个生产包出现之前,复制,明确版本和不匹配版本的故障.

Python构建和测试兼容性采用两个配置文件. `locked`采用为正常构建选择的版本;
`minimum`使用每个直接工具的最低支持版本.新版本只通过经过审查的 `pixi.lock` 输入
每个个人资料都有独立的依赖性和构建目录.这些个人资料不会改变包装要求
在一个文物中发表.

### `python/conftest.py`

提供所有模块 Python 测试套件的共享 pytest 会议配置.它在任何
测试运行 (以保持初始化消息在测试输出之外),记录`isaacsim`假设设设置配置文件
(例如,压制的功能扩展装置健康检查),并确保`python/`目录在`sys.path`上
因此,`isaacsim_test.py`中的辅助器可以在没有明确的安装步骤的情况下进口.

### `python/isaacsim_test.py`

提供由模块 pytest套件共享的小型Python实用程序.

- `finite_float_elements()` 返回一个`hypothesis.strategies.floats`关键字-参数直达限制到有限
  在调用者提供的范围中,`float32`值. 使用`hypothesis.extra.numpy.arrays`生成良好条件的
  数字输入.
- `resolve_resource_path(path)`  解决了一条与`ISAACSIM_TEST_RESOURCE_ROOT`命名的目录相对的路径.
  当环境变量未设置或哨兵`TEST_RESOURCES.md`不存在时,显然失败.镜子
  在 `cpp/IsaacSimTest.hpp` 中的C++ `resolveResourcePath()`辅助器.
- `check_array(a, *, shape, dtype, device)`  声称一个Warp阵列 (或阵列列列表) 与预期的规格匹配.
- `check_allclose(a, b, *, rtol, atol)`  声称Warp阵列或NumPy阵列的对之间具有元素的近距离.
- `check_equal(a, b)` 对 Warp/NumPy阵列,字符串和它们的嵌套列表的确切平等.

### `examples/run_examples_test.py`

提供存储器示例集成测试驱动程序. 它只复制作者示例输入到一个孤立的
测试树,并调用公共示例运行器来构建和测试选定的表格.
在POSIX主机上,安装的例子运行时间保持了
在安装的SDK图书馆之前,使用Python环境的本地图书馆.
当翻译的运行时间路径已经选择了GLVND等库时,本地依赖家族.

## 实施权

`cmake/IsaacSimTesting.cmake`为本地单元测试目标提供共享的博士测试入口点,并产生一个
对于每一个完整的分销集团, `cmake/tests/Testing.cmake` 验证已有产品模块所有权
在目标生成之前,`Main.cpp`来源被拒绝.
`cmake/RunInstallContractTest.cmake`安装封闭包,运行本地和Python消费者,并验证
嵌入式消费者重复使用母构建的CMake
因此测试不会引入未声明的 Make或 MSBuild依赖性.

修改这些模板,只有当每个模块的包装合同改变时.
在本模块本身的依赖性,包装性或测试性,而不是在这里添加例外.

## 相关工具和套件扩展测试

单独的管弦乐和文物工具的测试在`source/libraries/tools/tests`下进行,而不是在本共享的
模板目录.它们涵盖支持的主机选择,嵌入式构建工具,有效的根构建环境
选择,根构建参数翻译,车轮阶段表现发现,确定性器件选择, pip
设备的安装语义,以及 SDK 组件的直接阶段化.
在`source/libraries/packaging/tests`下进行了轮子管弦测试.

通常的`build.sh --test`或`build.bat --test`路径运行适用的套件.
在`.pixi/envs/build-driver`中执行Python,只显示`.pixi/envs/test`中的网站包目录.

```text
PYTHONPATH=<python-test-deps> <module-python> -m unittest discover -s tools/tests -v
PYTHONPATH=<python-test-deps> <module-python> -m unittest discover -s packaging/tests -v
```

`<module-python>`是锁定的构建驱动器解释器. `<python-test-deps>` 是选择的锁定或最小测试
环境网站包装目录;它提供了轮工具测试中使用的包装解析器.

这些测试验验证了无需启动Kit的编程.一个扩展程序,将图书馆轮放在阶段,拥有Kit的启动
在此扩展的源树下进行后端集成测试.

- 模块单元测试验证API行为与独立运行时间相比.
- 在安装合同测试中,验证移动原产品和Python包装消耗,包括完全关闭依赖性.
- 包装和装配工具测试验验证了文物施工和装配规则.
- 套件扩展测试验验证扩展依赖顺序,并确认主机适配器连接到
  兼容性包装有自己的API行为测试.
