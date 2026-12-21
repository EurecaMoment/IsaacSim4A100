[English](README.md)

# OV SIM C++ 接口

这本目录定义了OV SIM API的共享C++函数签名别名.
包装,而不是单独的模块或分布.

每个使用这些接口的公共SDK的发行都安装在`include/ovsim/interfaces`上相同的标题.
这使得每个 SDK 独立,而不会使包裹依赖于其他包的包含目录.
目录仍然是真理的来源;包 CMake文件安装它不变,而不是维护副本.

目前的消费者是:

- `isaacsim-foundation`,其OV SIM编写,模拟和数据提供者标题包含了法典名;
- "`isaacsim-physics`",其OV SIM编写,模拟和数据提供者标题包含相同的称;以及
- 采用地址:`isaacsim-ovsim`,其本地和gRPC客户端,公共API,协议支持和服务器使用号,
  包装安装一个共享副本的公共 SDK.

混凝土供应商必须暴露与其签名匹配的免费功能.

## 布局

```
ovsim/interfaces/
├── control/
│   ├── authoring/
│   │   └── Authoring.hpp   # ovsim::interfaces::control::authoring
│   └── simulation/
│       └── Simulation.hpp  # ovsim::interfaces::control::simulation
├── data/
│   └── Data.hpp            # ovsim::interfaces::data
└── details/
    └── Exception.hpp       # Shared implementation exceptions
```

## 验证

每个提供商都有一个`VerifyInterfaces.cpp`文件,在编译时检查合同.
接口和供应商的具体标题,然后将每个函数分配到相应的号类型. 例如:

```cpp
#include <isaacsim/foundation/ovsim/control/authoring/Authoring.hpp>
#include <isaacsim/foundation/ovsim/control/simulation/Simulation.hpp>
#include <isaacsim/foundation/ovsim/data/Data.hpp>
#include <ovsim/interfaces/control/authoring/Authoring.hpp>
#include <ovsim/interfaces/control/simulation/Simulation.hpp>
#include <ovsim/interfaces/data/Data.hpp>

namespace authoringInterface = ovsim::interfaces::control::authoring;
namespace simulationInterface = ovsim::interfaces::control::simulation;
namespace dataInterface = ovsim::interfaces::data;
namespace foundationControl = isaacsim::foundation::ovsim::control;
namespace foundationData = isaacsim::foundation::ovsim::data;

[[maybe_unused]] const dataInterface::ReadFunction g_kRead = &foundationData::read;
[[maybe_unused]] const authoringInterface::CreateStageFunction g_kCreateStage =
    &foundationControl::authoring::createStage;
[[maybe_unused]] const simulationInterface::PlayFunction g_kPlay = &foundationControl::simulation::play;
```

如果返回类型,参数类型或参数计数不匹配,则任务无法编译.

## 备忘录

- 默认参数值不属于可调用签名的一部分.
  在此,没有触发编译错误; 文件包头中的标准标准.
- 通过号调用者必须明确地通过每个参数,
  具体声明.
