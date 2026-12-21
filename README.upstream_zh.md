[English](README.upstream.md)

![Isaac Sim](docs/readme/hero_shot_compressed.png)

---
# Isaac Sim

[![Python](https://img.shields.io/badge/python-3.12-blue.svg)](https://docs.python.org/3/whatsnew/3.12.html)
[![Linux platform](https://img.shields.io/badge/platform-linux--64-orange.svg)](https://releases.ubuntu.com/22.04/)
[![Linux aarch64 platform](https://img.shields.io/badge/platform-linux--aarch64-orange.svg)](https://docs.nvidia.com/dgx/dgx-os-7-user-guide/introduction.html)
[![Windows platform](https://img.shields.io/badge/platform-windows--64-orange.svg)](https://www.microsoft.com/en-us/)
[![License](https://img.shields.io/badge/license-Apache--2.0-yellow.svg)](LICENSE)

NVIDIA Isaac SimTM是一个基于 NVIDIA Omniverse 构建的模拟平台,旨在在在现实虚拟环境中开发,测试,训练和部署人工智能驱动机器人.它支持从 URDF,MJCF 和 CAD 等常见格式中导入机器人系统.模拟器利用高效率,GPU加速物理引擎模拟精确的动态并支持多传感器RTX放映. 它配备了包括合成数据生成,增强学习,ROS集成和数字双胞胎模拟的端到端工作流程.Isaac Sim提供支持机器人开发的基础设施.

## 主要特征

- [资产进口和出口](https://docs.isaacsim.omniverse.nvidia.com/latest/importer_exporter/importers_exporters.html):从非美元格式进出口机器人和环境.
- [机器人调整](https://docs.isaacsim.omniverse.nvidia.com/latest/robot_setup/index.html):优化机器人对物理准确性,计算效率或光现实性
- [机器人模拟](https://docs.isaacsim.omniverse.nvidia.com/latest/robot_simulation/index.html):移动机器人工具,如控制器,运动生成和动力学解决器,以及政策整合.
- [传感器](https://docs.isaacsim.omniverse.nvidia.com/latest/sensors/index.html):RTX和基于物理的传感器

## 关键应用

- [Isaac Lab](https://docs.isaacsim.omniverse.nvidia.com/latest/isaac_lab_tutorials/index.html):用于增强学习,模仿学习和运动规划的GPU加速框架.
- [ROS Bridge](https://docs.isaacsim.omniverse.nvidia.com/latest/ros2_tutorials/ros2_landing_page.html):与机器人操作系统 (ROS) 集成.
- [合成数据生成](https://docs.isaacsim.omniverse.nvidia.com/latest/synthetic_data_generation/index.html):可持续发展目标工具的收集

## 文件

对于最新的Isaac Sim文档,请参见[Isaac Sim Documentation](https://docs.isaacsim.omniverse.nvidia.com/latest/index.html).
为了开始,请关注以下链接:

- [教程](https://docs.isaacsim.omniverse.nvidia.com/latest/introduction/quickstart_index.html)
- [资产](https://docs.isaacsim.omniverse.nvidia.com/latest/assets/usd_assets_overview.html)


## 条件和环境设置

在构建Isaac Sim之前,确保您的系统设置了以下内容:

- **操作系统**:Windows 11或Linux (Ubuntu 22.04/24.04)

  > 子 Linux ) 乌布图 24.04**
  > 使用Ubuntu 24.04的构建需要安装GCC/G++11,不支持GCC/G ++ 12+.

- **GPU**:关于GPU功能和要求的更多信息,请参见 [NVIDIAGPU要求](https://docs.omniverse.nvidia.com/dev-guide/latest/common/technical-requirements.html)

  #### 地方工作站

  | 时间: | 建议 | 最好的 |
  |-----|-------------|------|
  | RTX 4080 | RTX 5080 | RTX PRO 6000 布莱克威尔工作站 |
  |  | RTX 5880 阿达 | RTX PRO 5000 布莱克威尔工作站 |

  #### 数据中心

  | 时间: | 建议 | 最好的 |
  |-----|-------------|------|
  | A40 | L40S | RTX PRO 6000 黑尔服务器 |
  |  | L20 | |

- **司机**:参见 [NVIDIA司机要求](https://docs.omniverse.nvidia.com/dev-guide/latest/common/technical-requirements.html)

- **互联网访问**:需要下载Omniverse Kit SDK,扩展和工具.允许出发HTTPS
  访问`ovextensionsprod.blob.core.windows.net`,以便构建可以解决公共Kit和Isaac Sim扩展.



### 需要的软件依赖性

- [**Git**](https://git-scm.com/downloads):用于版本控制和存储库管理

- [**Git LFS**](https://git-lfs.com/):用于存储库内管理大型文件

- **(Windows - 只有C++) 微软视觉工作室 2022**:

- 通过 PowerShell 运行下列命令,使用Winget 安装Visual Studio 2022,Windows SDK和MSVC:

  ```powershell
  winget install --id=Microsoft.VisualStudio.2022.Community -e --override "--add Microsoft.VisualStudio.Workload.NativeDesktop --includeRecommended"
  ```

  [关于Windows开发配置的额外信息](docs/readme/windows_developer_configuration.md)


- **(Linux) 构建基本面**:包含`make`和其他构建应用程序的基本工具的包.

  ```bash
  sudo apt-get install build-essential
  ```

  > **(Linux) ⚠️**
  > 请使用 GCC/G 版本还不支持. GCC/G 执行以下命令:
  > ``bash
  > 设置gcc-11g++-11
  > 更新替代方案 - 安装 usr/bin/gcc 子 usr/bin/gcc-11 其他
  > 更新替代方案 - 安装 usr/bin/g 其他类型 usr/bin/g 其他类型
  > ```

  > 子 Linux ️**
  > 在aarch64主机 (例如DGX Spark) 上,X11开发标题需要构建没有预先构建的轮子的Python包:
  > ``bash
  > 软件安装 - y libx11-dev xorg-dev
  > ```

  > **编译版本检查 ️**
  > 我们在构建过程中添加了版本检查器.如果你没有默认版本,你仍然可以执行构建,在构建时添加`--skip-compiler-version-check`到`build.[sh/bat]`. 按照自己的风险进行,不支持的构建环境可能会遇到构建和运行时间问题.

### 推的软件

- [**(Linux) Docker**](https://docs.docker.com/engine/install/ubuntu/):用于集装箱开发和部署. **确保非根用户拥有Docker权限.**

- [**(Linux) NVIDIA集装箱工具包**](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html):用于GPU加速集装箱开发和部署. **需要安装和配置Docker步骤.**

- [**VSCode**](https://code.visualstudio.com/download) (或您喜欢的IDE):用于编辑和开发代码

## 快速开始

这一部分将引导您从源代码中构建Isaac Sim.

### 1. 克隆存储库


```bash
git clone -b main https://github.com/isaac-sim/IsaacSim.git isaacsim
cd isaacsim
git lfs install
git lfs pull
```

### 2. 建设

运行下列命令来启动配置辅导器:

**Linux:**

在使用下列命令之前确认使用GCC/G++ 11:

```bash
gcc --version
g++ --version
```

```bash
./build.sh
```

**Windows:**

> **️Windows 路径长度限制**
> Windows 具有 260 个字符的路径长度限制.如果您遇到与丢失文件或其他构建错误相关的错误,请尝试将存储库移动到更短的路径.

```powershell
build.bat
```

### 3. 跑步

> **️ 开始时间**
> 随着扩展和Shader的加载和缓存,第一次加载Isaac Sim可能需要多分钟.随后的启动时间应该在硬件配置的范围内为10-30秒.



导航到您的平台的相应的二进制目录,并运行可执行的.

**Linux (x86_64):**
```bash
cd _build/linux-x86_64/release
./isaac-sim.sh
```

**Linux (aarch64):**
```bash
cd _build/linux-aarch64/release
./isaac-sim.sh
```

**Windows:**
```powershell
cd _build/windows-x86_64/release
isaac-sim.bat
```

> 注意:如果这是您第一次建立Isaac Sim,



## 高级建筑选项


Isaac Sim采用了以下关键选项的自定义构建系统:


### 核心构建选项
- `-c, --clean`:清理仓库和退出
- `-x, --rebuild`:在建造前清理仓库 (全面重建)
- `-h, --help`:显示所有可用的构建选项


### 配置选项
- `--config [debug|release]`:指定构建配置 (默认:两者)
- `-d, --debug`:只构建调试配置
- `-r, --release`: 构建仅发布配置


### 高级选项
- `-j NUM_CORES, --jobs NUM_CORES`:限制平行编译工作的数量
- `-v, --verbose`: 启用语法构建输出
- `-q, --quiet`:压制构建输出


### 建立步骤的控制
- `--fetch-only`:仅取取依赖性和停止
- `-g, --generate`:生成项目,阶段文件和停止
- `-s, --stage`:阶段文件,跳转生成步骤
- `-b, --build-only`:只执行建筑步骤,跳过其他步骤
- `--post-build-only`:仅执行后建步

## 使用
祝安装 Isaac Sim 开始使用 Isaac Sim 快速学习 ](https://docs.isaacsim.omniverse.nvidia.com/latest/introduction/quickstart_index.html) 更多信息请访问我们的完整文件. ](https://docs.isaacsim.omniverse.nvidia.com/latest/index.html) 现在,我们要去.

## 其他建材工具

除了构建和从源头运行 (见 [快速启动](#quick-start)),Isaac Sim也可以作为一个独立的二进制档案包装,构建为Python轮子,或部署为一个Docker容器.

### 二进制包

在包装之前需要成功的[build](#quick-start)].

**Linux:**

```bash
./repo.sh package --config release -m isaac-sim-standalone
```

> ** 注:** 在 x86_64 和 aarch64 主机上都运行相同的命令.

**Windows:**

```powershell
.\repo.bat package --config release -m isaac-sim-standalone
```

包装的档案被写入`_build/packages/`目录.

### 电气流程包

建立 Isaac Sim   Python 通过成功的 [建筑] ](#quick-start) 预制成的车轮也可在 [pypi.nvidia.com]上使用. ](https://pypi.nvidia.com) ;见 [安装  Isaac Sim 使用PIP ](https://docs.isaacsim.omniverse.nvidia.com/latest/installation/install_python.html#installation-using-pip) 仅用于安装路径.

在包装前需要成功的[build](#quick-start)].

**Linux:**

```bash
./repo.sh python_package --create
./repo.sh comment_archive_deps
./repo.sh python_package --wheel
```

**Windows:**

```powershell
.\repo.bat python_package --create
.\repo.bat comment_archive_deps
.\repo.bat python_package --wheel
```

按照三个步骤:

1. 在 [python_packages.toml](python_packages.toml)]中,`python_package --create`将每个包装源树从`_build/packages/python/`中从轮子定义中进行阶段.
2. `comment_archive_deps` 评论引用Kit pip档案扩展 ( `omni.kit.pip_archive` 现在 `omni.isaac.core_archive` 现在 `omni.isaac.ml_archive` 现在 `omni.pip.compute` 现在 `omni.pip.cloud` 现在 `isaacsim.pip.newton` 现在 `isaacsim.pip.nv` 现在 `isaacsim.pip.onnx` ) 在产生的 `extension.toml` 其他 `*.kit` 文件,因此轮子的元数据是自主的.
3. `python_package --wheel`将`.whl`文件构建成`_build/packages/dist/`.

在 Python 3.12 虚拟环境中安装本地构建的轮子:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install _build/packages/dist/*.whl
```

> 子 Linux ️**
> 在aarch64主机上,X11开发标题需要构建没有预构成的aarch64轮的过渡性Python依赖性 (如下 [条件和环境设置](#prerequisites-and-environment-setup)) 下的注释):
> ``bash
> 软件安装 - y libx11-dev xorg-dev
> ```

### 容器 (Docker)

对于构建Docker图像,运行Docker组合和基于网络的流媒体,请参见[tools/docker/README.md](tools/docker/README.md).


## 解决问题

- 请查看[FAQ](https://docs.isaacsim.omniverse.nvidia.com/latest/overview/faq_index.html),[Troubleshooting](https://docs.isaacsim.omniverse.nvidia.com/latest/overview/troubleshooting.html)和[已知问题](https://docs.isaacsim.omniverse.nvidia.com/latest/overview/known_issues.html)]为常见的问题,解决方案和解决方案.

- 在Linux上,如果你在构建时遇到网络连接问题 (如企业防火墙),运行以下命令:

  ```bash
  export http_proxy="http://{Your IP address}:7890"
  export https_proxy="http://{Your IP address}:7890"
  ```

  - 只需使用代理软件或企业防火墙后面使用这些变量.
    the port used by your proxy.

- 如果依赖性解决方案报告`found 0 packages`为公共注册表,如`kit/prod/sdk`,并与
  通过你的防火墙,验证构建过程可以通过`ovextensionsprod.blob.core.windows.net`到达
  通过浏览器或单独的命令行客户端到达主机并不能确认构建继承了
  同样的代理设置.


## 支持

* 请使用GitHub [Discussions](https://github.com/isaac-sim/IsaacSim/discussions)讨论想法,提出问题和要求新功能.
* Github [Issues](https://github.com/isaac-sim/IsaacSim/issues) 应仅用于追踪具有明确范围和清晰可交付的可执行作品.这些可能是修复错误,文档问题,新功能或一般更新.

## 与NVIDIA全宇宙社区联系

我们很想听从你!
在OmniverseCommunity@nvidia.com的NVIDIA Omniverse社区团队讨论潜在的机会
为了更广泛地传播您的工作.

## 许可证

许可条款可以在 [许可证文件](LICENSE)中找到.

查看[供应库源通知](source/libraries/README.md#vendored-source-notices)第三方源
[生成的第三方库存](THIRD_PARTY_NOTICE.md) 涵盖包装
在此列出的依赖性.

## 引用

为了引用Isaac Sim,在 [Isaac Sim GitHub存储库](https://github.com/isaac-sim/IsaacSim)登陆页面的右侧上点击"引用此存储库",然后选择列出的引用条目之一.

## 贡献

在打开引入请求之前,请向Isaac Sim提供有限的外部代码和文档.
阅读[贡献指导方针](CONTRIBUTING.md) 关于贡献条款,支持范围,验证
要求,以及拖动请求流程.
