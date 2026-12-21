[English](README.md)

# Isaac Sim扩展模板

使用`repo template`工具从标准化模板创建新的Isaac Sim扩展.

## 可用模板

| 模板 | 描述 |
|----------|-------------|
| **Isaac Sim Python 扩展** | 只有Python的扩展,具有`omni.ext.IExt`生命周期,测试和文件 |
| **Isaac Sim UI扩展** | 扩展Python 提供示例 浏览器集成,场景管理,物理回调和定制UI |
| **Isaac Sim C++ 和 Python 扩展** | C++ 碳化插件,有pybind11结合和Python包装 |
| **Isaac Sim OmniGraph节点扩展** | C++和Python OmniGraph节点,具有`.ogn`定义,碳化插件和pybind11绑定 |

## 使用

### 互动创建一个新的扩展

```bash
./repo.sh template new
```

这会启动一个互动提示,

1. 选择**扩展**作为模板类型
2. 选择上述四个模板中的一个
3. 输入变量值 (扩展名称,标题,版本等)

生成的扩展器被放置在`source/extensions/<extension_name>/`中,并被构建系统自动发现.

### 变量

每个模板都要求以下变量:

| 变量 | 默认 | 描述 |
|----------|---------|-------------|
| `extension_name` | `isaacsim.my.extension` | 满点扩展名称 (例如`isaacsim.sensors.lidar`) |
| `title` | `My Extension` | 在扩展管理器中显示的可读标题 |
| `version` | `0.1.0` | 初始语义版本 |
| `description` | *(不同) * | 对`extension.toml`的单行描述 |
| `category` | `Simulation` | 扩展类别 |

在 C++ 模板中,还需要:

| 变量 | 默认 | 描述 |
|----------|---------|-------------|
| `binding_module` | `my_extension` | pybind11模块名称 (产品`_<name>.so`) |

OmniGraph 模板不需要 `binding_module` ,它自动由 OGN 构建系统从扩展名称中提取.

下列变量自动从`extension_name`中提取:

| 变量 | 举个例子 |
|----------|---------|
| `python_module` | `isaacsim.sensors.lidar` |
| `python_module_path` | `isaacsim/sensors/lidar` |
| `python_module_toplevel` | `isaacsim` |
| `current_date` | `2026-03-31` |

### 非互动使用 (自动化/CI)

首先生成一个播放文件:

```bash
./repo.sh template new --generate-playback my_extension.toml
```

然后再播放它,没有提示:

```bash
./repo.sh template replay my_extension.toml
```

例如播放文件:

```toml
[isaacsim-python-extension]
extension_name = "isaacsim.sensors.lidar"
title = "Lidar Sensor"
version = "0.1.0"
description = "Provides lidar sensor simulation."
category = "Sensors"
```

### 列出现有扩展

```bash
./repo.sh template list
```

## 构建和验证

在创建扩展后:

```bash
# Build
./build.sh

# Run tests
cd _build/linux-x86_64/release
./tests/tests-<extension_name>.sh
```

新扩展的`premake5.lua`自动发现在`source/extensions/`下.

## 命名公约

扩展**必须**遵循`isaacsim.<category>[.<subcategory>...]`命名模式.例如:

- `isaacsim.sensors.camera`
- `isaacsim.core.utils`
- `isaacsim.robot.controllers`

## 模板结构

每个模板都属于`templates/<template-name>/`,包含在创建时呈现的`{{variable}}` Jinja2位持有人文件.模板目录是定义在`templates/templates.toml`.

为了添加一个新的模板,创建一个有架子文件的目录,并将其注册在  `templates.toml` 看到的 repo_kit_template 文件 ](https://github.com/NVIDIA-Omniverse/repo_kit_template) 对于作者的全部指南.
