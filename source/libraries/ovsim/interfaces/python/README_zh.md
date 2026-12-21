[English](README.md)

# OV SIM Python接口

本目录定义了OV SIM API共享的Python可调用别名.
没有一个Python供应商已经对其进行了检查.

兄弟姐妹的C++接口由`isaacsim-foundation`,`isaacsim-physics`和`isaacsim-ovsim`共享.
它们不安装这些Python号;它们的
Python 通过验证的C++合同支持的API使用特定包的绑定.

当添加一个Python OV SIM 提供商时,它必须暴露与其字母相匹配的具体自由函数
实施并添加供应商侧静态验证.

## 布局

```
ovsim/
├── __init__.py
└── interfaces/
    ├── __init__.py
    ├── data/
    │   └── __init__.py        # ovsim.interfaces.data
    └── control/
        ├── __init__.py
        ├── authoring/
        │   └── __init__.py    # ovsim.interfaces.control.authoring
        └── simulation/
            └── __init__.py    # ovsim.interfaces.control.simulation
```

## 验证

为了静态检查一个提供商,将每个实现函数分配给一个与相应的注释变量
在 `verify_interfaces.py` 中,更换下面的 `provider` 用实现模块:

```python
import provider

import ovsim.interfaces.control.authoring as authoring_interface
import ovsim.interfaces.control.simulation as simulation_interface
import ovsim.interfaces.data as data_interface

_create_stage: authoring_interface.CreateStageFunction = provider.control.authoring.create_stage
_open_stage: authoring_interface.OpenStageFunction = provider.control.authoring.open_stage
_import_stage: authoring_interface.ImportStageFromStringFunction = provider.control.authoring.import_stage_from_string
_define_prim: authoring_interface.DefinePrimFunction = provider.control.authoring.define_prim
_play: simulation_interface.PlayFunction = provider.control.simulation.play
_initialize: simulation_interface.InitializeFunction = provider.control.simulation.initialize
_read: data_interface.ReadFunction = provider.data.read
_write: data_interface.WriteFunction = provider.data.write
```

一个静态类型检查器,如mypy或pyright报告不匹配的签名.
运行时间验证.

## 备忘录

- 默认参数值不会被`Callable`号所采集.
  在此处没有触发静态类型检查错误的默认文件;文件包模块中的正规默认文件.
- 通过号调用者必须明确地通过每个参数,
  基本的实施.
