[English](README.md)

# Docker 建造工具

这个目录包含用于构建的脚本 Docker 图像 Isaac Sim 建设过程包括两个主要步骤: Docker 照片

## 内容

- [条件](#prerequisites)
  - [安装先决条件](#installing-prerequisites)
  - [克隆库](#clone-the-repository)
  - [检查编译版本](#verify-compiler-version)]
- [构建过程](#build-process)
- [示例使用](#example-usage)
- [`docker run`](#environment-variables-for-docker-run)的环境变量
- [流媒体端口](#ports-for-streaming)
- 现在, Docker 编译 ( Isaac Sim 浏览器 ](#docker-compose-isaac-sim--web-viewer)
  - [快速启动](#quick-start)]
  - [使用预建的Isaac Sim图像](#using-a-prebuilt-isaac-sim-image)
  - [检查状态和终点](#checking-status-and-endpoints)
  - [重建网络观看器](#rebuilding-the-web-viewer)
  - [多个实例与专用GPU](#multiple-instances-with-dedicated-gpus)
- [中心工作站缓存](#hub-workstation-cache)
- 云部署 (AWS,GCP,Azure) ](#cloud-deployment-aws-gcp-azure)
  - [检索VM的公开IP](#retrieving-the-vms-public-ip)
  - [与公众发射 IP](#launching-with-the-public-ip)
  - [使用防火墙限制访问规则](#restricting-access-with-firewall-rules)
- [重要注释](#important-notes)
- [键盘快捷方式 (Web Viewer) ](#keyboard-shortcuts-web-viewer)
- [解决问题](#troubleshooting)]

## 预先条件

在运行这些脚本之前,请确保您在主机上安装了以下:

- **Git** -用于版本控制和存储库管理
- **Git LFS** -用于存储库内管理大型文件
- **建筑必需品** - 包括`make`和其他必需的建筑工具
- **GCC/G++ 11** - 要求编译版本 (GCC/G ++ 12+不支持)
- **rsync** - 在准备阶段需要进行文件同步
- **python3** - 需要运行准备脚本和安装依赖性
- **Docker** - 需要构建最终图像
- **NVIDIA集装箱工具包** - 在运行图像时,需要在集装箱内访问GPU
- **GPU** - 查看[NVIDIA GPU要求](https://docs.omniverse.nvidia.com/dev-guide/latest/common/technical-requirements.html)
- **司机** - 查看[NVIDIA司机要求](https://docs.omniverse.nvidia.com/dev-guide/latest/common/technical-requirements.html)
- **互联网访问** - 需要下载Omniverse Kit SDK,扩展和工具

查看Isaac Sim文档中[集装箱设置](https://docs.isaacsim.omniverse.nvidia.com/latest/installation/install_container.html#container-setup).

### 设置先决条件

On Ubuntu/Debian:

```bash
sudo apt-get update
sudo apt-get install -y git git-lfs build-essential rsync python3 docker.io
```

**GCC/G++ 11** (需要更高版本不支持):

```bash
sudo apt-get install -y gcc-11 g++-11
sudo update-alternatives --install /usr/bin/gcc gcc /usr/bin/gcc-11 200
sudo update-alternatives --install /usr/bin/g++ g++ /usr/bin/g++-11 200
```

> 在Ubuntu 24.04 上,
> Ubuntu 24.04 默认情况下使用GCC/G++ 12+.您必须使用上述命令安装和选择GCC/G ++ 11.

**aarch64主机的额外包** (例如DGX Spark):一些Python包,如`imgui-bundle`,不发布`linux_aarch64`的预制轮子,因此Pip从源头构建它们.这需要X11开发标题:

```bash
sudo apt-get install -y libx11-dev xorg-dev
```

**NVIDIA集装箱工具包** (需要使用GPU支持的内置图像运行):

```bash
# Configure the repository
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg \
  && curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | \
  sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' | \
  sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list \
  && sudo apt-get update

# Install the NVIDIA Container Toolkit packages
sudo apt-get install -y nvidia-container-toolkit
sudo systemctl restart docker

# Configure the container runtime
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker

# Verify (optional) — uses the public NGC CUDA base image to avoid Docker Hub anonymous pull rate limits (HTTP 429)
docker run --rm --runtime=nvidia --gpus all nvcr.io/nvidia/cuda:12.8.0-base-ubuntu24.04 nvidia-smi
```

在其他系统上,使用系统的包管理器安装这些包.详细信息和替代品请参阅 [Container Setup](https://docs.isaacsim.omniverse.nvidia.com/latest/installation/install_container.html#container-setup).

### 克隆存储库

```bash
git clone -b main https://github.com/isaac-sim/IsaacSim.git isaacsim
cd isaacsim
git lfs install
git lfs pull
```

### 检查编译版本

在建造之前确认使用GCC/G++ 11:

```bash
gcc --version
g++ --version
```

## 构建过程

### 第一个步骤:准备建筑环境

使用`prep_docker_build.sh`来准备Docker构建文本:

```bash
./tools/docker/prep_docker_build.sh [OPTIONS]
```

#### 选择:

- `--build` - 运行全程 Isaac Sim 在准备之前,构建序列 Docker 文件:
  - 执行`build.sh -r`
- `--x86_64` - 构建x86_64容器 (默认)
- `--aarch64` - 构建aarch64容器
- `--skip-dedupe` - 跳过文件缩过程 (更快但更大的图像)
- `-h, --help` - 显示帮助信息

#### 这部剧本做了什么:

1. **构建验证**:检查`_build/$CONTAINER_PLATFORM/release`是否存在 (Docker构建需要)
2. **依赖性安装**:从`tools/docker/requirements.txt`安装Python要求
3. **文件准备**:生成并运行rsync脚本,将必要的文件复制到`_container_temp`
4. **数据复制**:复制`tools/docker/data`和`tools/docker/oss`的额外数据
5. **Deduplication**:找到重复文件并用符号链接取代它们,以减少图像大小
6. **Symlink Cleanup**:修复可能创建的链接

### 步骤 2: 构建Docker图像

使用`build_docker.sh`构建实际Docker图像:

```bash
./tools/docker/build_docker.sh [OPTIONS]
```

#### 选择:

- `--tag TAG` - 指定Docker图像标签 (默认:`isaac-sim-docker:latest`)
- `--x86_64` - 为 x86_64 平台构建 (默认)
- `--aarch64` - 适用于 arm64 平台
- `--push` - 推达码头图像标签
- `-h, --help` - 显示帮助信息

## 举例使用

### 基本构建:

```bash
# Prepare build environment (includes full build)
./tools/docker/prep_docker_build.sh --build

# Build Docker image with default tag
./tools/docker/build_docker.sh
```

### 定制标签:

```bash
# Prepare build environment
./tools/docker/prep_docker_build.sh --build

# Build with custom tag
./tools/docker/build_docker.sh --tag my-isaac-sim:v1.0
```

### 快速重建 (跳转减倍):

```bash
# If you've already built once and want to rebuild quickly
./tools/docker/prep_docker_build.sh --skip-dedupe

# Build the image
./tools/docker/build_docker.sh
```

## 环境变量为`docker run`

在运行容器时,您可以通过这些环境变量 (例如`docker run --rm -e VAR=value ...`) 来控制入口点行为. **ACCEPT_EULA**是需要运行容量;其余是可选的.当对应变量设置时才会添加可选的旗.


| 变量                 | 需要吗? | 描述                                                                                                                 |
| ------------------------ | --------- | --------------------------------------------------------------------------------------------------------------------------- |
| **ACCEPT_EULA**          | ,   | 接受许可协议 (必须运行;设置例如为`Y`).                                                            |
| **ISAACSIM_PHYSICS_ENGINE** | No     | 流动物理后端:`physx` (默认) 或`newton`. 牛顿需要包含`isaac-sim.newton.streaming.sh`和这个入口点选项的图像. |
| **OMNI_SERVER**          | No        | 取消默认资产根 (以`--/persistent/isaac/asset_root/default`为代号).                                       |
| **ISAACSIM_HOST**        | No        | 作为直播的主机的公共或私人IP (简称直播`publicIp`).默认:`127.0.0.1`. 对于云VM,请参见[云部署](#cloud-deployment-aws-gcp-azure)]. |
| **ISAACSIM_SIGNAL_PORT** | No        | 网络RTC流通的信号端口. 默认:  `49100` 现在,我们要去.                                                                         |
| **ISAACSIM_STREAM_PORT** | No        | 默认:`47998`.                                                                                |


### 最低运行:

```bash
docker run --rm -it --gpus all --network=host \
  -e ACCEPT_EULA=Y \
  isaac-sim-docker:latest
```

也可以使用提供的辅助脚本,

```bash
./tools/docker/run_docker.sh
```

### 使用音量挂机:

```bash
# Create cache/log mounts (optional; use uid 1234 to match container user)
mkdir -p ~/docker/isaac-sim/{cache/main,cache/computecache,cache/kit,config,data,logs,pkg}
mkdir -p ~/.cache/ov/hub
sudo chown -R 1234:1234 ~/docker ~/.cache/ov/hub

docker run --name isaac-sim --rm -it --gpus all --network=host \
  -e ACCEPT_EULA=Y \
  -e ISAACSIM_HOST=<host-ip> \
  -e ISAACSIM_SIGNAL_PORT=<signal-port> \
  -e ISAACSIM_STREAM_PORT=<stream-port> \
  -v ~/docker/isaac-sim/cache/main:/isaac-sim/.cache:rw \
  -v ~/docker/isaac-sim/cache/computecache:/isaac-sim/.nv/ComputeCache:rw \
  -v ~/docker/isaac-sim/cache/kit:/isaac-sim/kit/cache:rw \
  -v ~/docker/isaac-sim/logs:/isaac-sim/.nvidia-omniverse/logs:rw \
  -v ~/docker/isaac-sim/config:/isaac-sim/.nvidia-omniverse/config:rw \
  -v ~/docker/isaac-sim/data:/isaac-sim/.local/share/ov/data:rw \
  -v ~/docker/isaac-sim/pkg:/isaac-sim/.local/share/ov/pkg:rw \
  -v ~/.cache/ov/hub:/var/cache/hub:rw \
  -u 1234:1234 \
  isaac-sim-docker:latest
```

> **重要:** 容器作为用户运行`1234:1234`.`:rw`安装选项不允许写作
> 在您将可编写的用户数据绑定安装到主机目录之前,请允许UID 1234编写访问.
>
> 如果Ubuntu上不提供`setfacl`,请安装`acl`包与`sudo apt install acl`.
>
> 例如,保存现有阶段目录的所有者,并使新文件可以由主机用户都编写
> 和使用POSIX访问控制列表 (ACL) 的容器用户:
>
> ``bash
> mkdir -p ~/我的阶段
> 设法 -m u:1234:rwx ~/我的阶段
> 设法: 设法:1234:rwx ~/我的阶段
> 设置 -d -m u:$(id -u):rwx ~/my-stages
> ```
>
> 将`-v ~/my-stages:/workspace:rw`添加到`docker run`命令中,并保存`/workspace`下的阶段.

**`--network=host`是 WebRTC 直播所需的.**NVIDIA 流媒体 SDK 将其 UDP 媒体插座绑定到 `ISAACSIM_HOST` 地址,该地址必须是集装箱内部的真正网络接口. Docker桥梁网络 (`-p`端口发布) 不满足这一要求,因为托管 IP 在集装箱的网络名字空间内无法使用.

取代 `<host-ip>` 们在家里, LAN/public 其他类型 `192.168.1.100` ),  `<signal-port>` 随着所需的信号端口 (默认 `49100` ),以及 `<stream-port>` 随着所需的流媒体端口 (默认 `47998` 与 `--network=host` 没有 `-p` 需要旗 - - 容器直接分享主机的网络.

如果主机防火墙是活跃的,请打开下列端口 (例如 UFW).

### 为什么没有Docker桥梁网络 (`-p`)?

NVIDIA流媒体SDK将其UDP媒体插座绑定到`ISAACSIM_HOST`指定的IP. 随着Docker桥接网络,这种IP在容器内不存在 (容器只有`172.17.x.x`地址),因此UDP绑定失败,没有媒体流.信号 (TCP 49100) 可能会连接,但实际视频流不会. **使用`--network=host`进行直播.**

## 流媒体端口

在使用`--network=host`时,容器共享主机的网络.如果主机防火墙是活跃的 (例如 UFW),则允许以下端口:


| 港口      | 议定书 | 目的                          |
| --------- | -------- | -------------------------------- |
| **8210**  | TCP      | 网络浏览器 ( Docker 仅编写) |
| **49100** | TCP      | WebRTC信号 (信号)        |
| **47998** | 欧元联盟      | 网络RTC流 (媒体)            |


最低的UFW规则:

```bash
sudo ufw allow 8210/tcp  comment 'Web viewer'
sudo ufw allow 49100/tcp comment 'Isaac Sim WebRTC signal'
sudo ufw allow 47998/udp comment 'Isaac Sim WebRTC stream'
sudo ufw reload
```

如果您通过`ISAACSIM_SIGNAL_PORT`,`ISAACSIM_STREAM_PORT`或`WEB_VIEWER_PORT`过渡端口,则更好地打开这些端口.

## Docker 编译 ( Isaac Sim 浏览器

提供了一个`docker-compose.yml`,可将Isaac Sim (无头流) 和WebRTC网络观众容器一边运行.该网络观众是从`@nvidia/create-ov-web-rtc-app`在本地流媒体模式中构建的,并将浏览器直接连接到Isaac Sim WebRTC终端点.

> ** 支持注:** 仅在Ubuntu主机和DGX Spark系统上支持Docker编译网络观众部署.包括WSL在内的Windows主机不支持.

> **安全通知:** Isaac Sim和网络浏览器是用于private/trusted网络中使用的.它们不包括身份验证或加密.不要****在公共互联网上不需要额外的保障.如果您需要远程访问,请使用防火墙规则限制端口或添加反向代理,使用HTTPS/TLS与身份验证 (例如 nginx与SSL证书和基本身份验证).参见[云部署](#cloud-deployment-aws-gcp-azure)). 用户负责确保任何面向公众的部署

### 快速启动

```bash
# Create cache/log mounts (use uid 1234 to match container user)
mkdir -p ~/docker/isaac-sim/{cache/main,cache/computecache,cache/kit,config,data,logs,pkg}
mkdir -p ~/.cache/ov/hub
sudo chown -R 1234:1234 ~/docker ~/.cache/ov/hub

# 1. Build the Isaac Sim image (existing workflow)
./tools/docker/prep_docker_build.sh --build --x86_64
./tools/docker/build_docker.sh --x86_64

# 2. Launch both services (logs stream to the terminal; Ctrl+C stops everything)
docker compose -p isim -f tools/docker/docker-compose.yml up --build

# Or, launch in detached mode (runs in the background)
docker compose -p isim -f tools/docker/docker-compose.yml up --build -d
```

> ** 注:** 在DGX Spark上,在上面的构建命令中使用`--aarch64`而不是`--x86_64`.

运行没有`-d` (前景) 流,将两个容器的日志组合到终端,这是用于调试. 按`Ctrl+C`停止所有服务.运行`-d`

在首次运行时,Docker Compose将自动构建`web-viewer`图像.在启动之前,网络观众等待Isaac Sim健康检查 (日志中`App is loaded.`).

> ** 单个浏览器连接:** 只有一个浏览器tab/window可以一次连接到Isaac Sim. 如果浏览器已经连接到流媒体会话,其他浏览器或卡将无法连接直到该会话关闭.

### 使用预先构建的Isaac Sim图像

默认的编写文件使用本地构建的  `isaac-sim-docker:latest` 设置一个预先构建的NGC图像. `ISAAC_SIM_IMAGE` 其他:

```bash
ISAAC_SIM_IMAGE=nvcr.io/nvidia/isaac-sim:6.2.0 docker compose -p isim -f tools/docker/docker-compose.yml up --build -d
```

这将跳过本地Isaac Sim构建步骤 (`prep_docker_build.sh`和`build_docker.sh`).

集装箱开始通过`/isaac-sim/runheadless.sh`流动,
`isaac-sim.streaming.sh` 在默认情况下 PhysX 启动消息从
单独的桌面应用程序无法确认流媒体已经准备好.

### 检查状态和终点

```bash
docker compose -p isim logs              # combined logs from both containers
docker compose -p isim logs web-viewer   # web viewer only (shows the URL)
docker compose -p isim logs isaac-sim    # Isaac Sim only (look for "app ready")
docker compose -p isim logs -f           # follow live logs (Ctrl+C to stop)
```

### 环境变量

通过Shell或`.env`文件在`docker-compose.yml`旁边的任何变量:


| 变量                 | 默认                      | 描述                                                              |
| ------------------------ | ---------------------------- | ------------------------------------------------------------------------ |
| **ISAAC_SIM_IMAGE**      | `isaac-sim-docker:latest`    | Docker 设置为预建的NGC图像 (例如  `nvcr.io/nvidia/isaac-sim:6.2.0` ) 跳过本地建设步骤. |
| **ISAACSIM_PHYSICS_ENGINE** | `physx`                  | 流动物理后端:`physx`或`newton`. 需要支持这个入口点选项的图像. |
| **ISAACSIM_HOST**        | `127.0.0.1`                  | 对于云VM,请参阅[云部署](#cloud-deployment-aws-gcp-azure)]. |
| **ISAACSIM_SIGNAL_PORT** | `49100`                      | 网络RTC信号端口 (TCP)                                              |
| **ISAACSIM_STREAM_PORT** | `47998`                      | 网络RTC媒体端口 (UDP)                                                  |
| **WEB_VIEWER_PORT**      | `8210`                       | 网络浏览器的主机端口                                             |
| **GPU_DEVICE**           | `all`                        | GPU 指数将Isaac Sim容器插入到 (例如`0`,`1`)             |
| **ISAAC_SIM_DATA**       | `~/docker/isaac-sim`         | 在`.env`文件中使用完整的绝对路径 (`~`没有被Docker Compose扩展). |


### 牛顿的流量

从包含`isaac-sim.newton.streaming.sh`的包装中构建Isaac Sim图像
支持的入口点 `ISAACSIM_PHYSICS_ENGINE` 然后选择牛顿
从存储库根开始堆:

```bash
ISAACSIM_PHYSICS_ENGINE=newton ISAACSIM_HOST=<host-ip> \
  docker compose -p isim -f tools/docker/docker-compose.yml up --build -d
```

对于`docker run`,通过`-e ISAACSIM_PHYSICS_ENGINE=newton`与其他流媒体
默认仍然是PhysX.两个引擎都使用相同的浏览器浏览器和
没有需要更改浏览器代码.
在使用此选项之前,必须重新构建选择器.

在连接浏览器浏览器或本地流媒体客户端之前,等待
在Isaac Sim集装箱日志中的信息:

```text
Isaac Sim Streaming (Newton Physics) App is loaded.
```

之前的`Started primary stream server`消息证实服务器是
你第一次播放
在牛顿场景中,GPU内核编译可能需要几分钟,
检查容器日志,查看编译进展,然后等待
编译的内核将被缓存用于重复使用.

### 重建网络浏览器

网页浏览器在构建时将`ISAACSIM_HOST`,`ISAACSIM_SIGNAL_PORT`和`ISAACSIM_STREAM_PORT`入JavaScript捆绑中.如果您改变这些值 (例如在`.env`文件中),在将堆升级时,添加`--build`以便重建网页观看器图像,浏览器接收更新的值:

```bash
docker compose -p isim -f tools/docker/docker-compose.yml up --build -d
```

### 停止

```bash
docker compose -p isim -f tools/docker/docker-compose.yml down
```

### 有专用GPU的多个实例

你可以在同一主机上运行多个Isaac Sim实例,使用Docker 编写项目名称 (`-p`) 来为每个部署命名空间.每个实例需要独特的端口和自己的数据目录.使用`GPU_DEVICE`将每个实例粘贴到专门的GPU.

```bash
# Prepare separate data directories (one per instance, owned by uid 1234)
mkdir -p ~/docker/isaac-sim-1/{cache/main,cache/computecache,cache/kit,config,data,logs,pkg}
mkdir -p ~/docker/isaac-sim-2/{cache/main,cache/computecache,cache/kit,config,data,logs,pkg}
mkdir -p ~/.cache/ov/hub
sudo chown -R 1234:1234 ~/docker ~/.cache/ov/hub

# Instance 1 — GPU 0, default ports, web viewer on 8210
GPU_DEVICE=0 \
ISAACSIM_SIGNAL_PORT=49100 \
ISAACSIM_STREAM_PORT=47998 \
WEB_VIEWER_PORT=8210 \
ISAAC_SIM_DATA=~/docker/isaac-sim-1 \
  docker compose -p isim1 -f tools/docker/docker-compose.yml up --build -d

# Instance 2 — GPU 1, custom ports, web viewer on 8211
GPU_DEVICE=1 \
ISAACSIM_SIGNAL_PORT=49200 \
ISAACSIM_STREAM_PORT=48100 \
WEB_VIEWER_PORT=8211 \
ISAAC_SIM_DATA=~/docker/isaac-sim-2 \
  docker compose -p isim2 -f tools/docker/docker-compose.yml up --build -d
```

检查每个实例的状态和终端点:

```bash
docker compose -p isim1 logs
docker compose -p isim2 logs
```

每个实例只能看到其分配的GPU.

```bash
docker exec isim1-isaac-sim-1 nvidia-smi -L   # GPU 0 only
docker exec isim2-isaac-sim-1 nvidia-smi -L   # GPU 1 only
```

为了阻止一个特定的实例:

```bash
docker compose -p isim1 -f tools/docker/docker-compose.yml down
docker compose -p isim2 -f tools/docker/docker-compose.yml down
```

## 中枢工作站缓存

[Hub Workstation Cache](https://docs.omniverse.nvidia.com/utilities/latest/cache/hub-workstation.html) 是一个通过本地缓存存取的数据来加快USD工作流的服务.在容器中运行Isaac Sim时,Hub也应该作为一个容器运行在同一主机上,以便所有基于Kit的客户端都可以从共享缓存中受益.

> ** 注:** Hub 工作站缓存仅用于**本地工作站使用** 例如,在本地工作台上使用裸金属运行或容器.它不用于多用户服务器或云部署. ](https://docs.nvidia.com/cloud-functions/current/latest/ddcs.html) 现在,我们要去.

哈勃工作站缓存图像是公开的,并且可以在不登录的情况下拉入. `nvcr.io` 如果你的 Docker 客户已经登录了 `nvcr.io` 在允许引进之前,NGC检查您的NGC组织是否接受了管理条款.

在使用Docker凭证拉取Hub图像之前,在浏览器中打开[Hub Workstation Cache容器页面](https://catalog.ngc.nvidia.com/orgs/nvidia/teams/omniverse/containers/hub_workstation_cache?version=2.2.0)],登录NGC,选择版本`2.2.0`,并接受管理条款.NGC需要每NGC组织接受条款一次.对于官方NGC程序,请参见[在下载](https://docs.nvidia.com/ngc/latest/ngc-catalog-user-guide.html#accepting-terms-before-downloading)之前接受条款].

如果Docker将`DENIED`与`Please accept license on the browser to be able to download`报告,则要么接受`docker login nvcr.io`使用的同一个NGC组织的浏览器中的条款,要么在匿名地将此公开图像拉开之前退出`nvcr.io`:

```bash
docker logout nvcr.io
docker pull nvcr.io/nvidia/omniverse/hub_workstation_cache:2.2.0
```

![Hub Workstation Cache NGC Governing Terms panel with an Accept Terms button](../../docs/isaacsim/images/isim_6.0_full_ref_gui_hub_workstation_cache_accept_terms.png)

在发射Isaac Sim之前启动Hub容器:

```bash
mkdir -p ~/.cache/ov/hub
sudo chown -R 1234:1234 ~/.cache/ov/hub
docker run --name hub-cache --rm -d --network=host \
  -v ~/.cache/ov/hub:/var/cache/hub:rw \
  -u 1234:1234 \
  nvcr.io/nvidia/omniverse/hub_workstation_cache:2.2.0
```

一旦容器运行,Hub设置UI在`http://localhost:14090/index.html`上可用.

已经配置了Isaac Sim容器,通过下列环境变量,在运行时发现Hub:

| 变量                  | 价值                 | 目的                                                    |
| ------------------------- | --------------------- | ---------------------------------------------------------- |
| `HUB__CACHE__PATH`        | `/var/cache/hub`      | 告诉本地 Hub 执行器在哪里找到缓存     |
| `HUB__ARGS__DETECT_ONLY`  | `true`                | 阻止客户端启动自己的Hub实例     |
| `OMNICLIENT_HUB_EXE`     | `/usr/local/bin/hub`  | 用于客户端协调的执行式的Hub路径    |

在 Isaac Sim `docker run` 示例中,`~/.cache/ov/hub` 大量安装器将相同的主机目录映射到两个容器中,以便它们共享缓存.因此,需要`--network=host`,以便Isaac Sim 中的Hub客户端可以在`localhost`上访问Hub服务.

> 运行 Isaac Sim 由于容器设置了 `HUB__ARGS__DETECT_ONLY=true` 哈勃客户端在启动时寻找一个哈勃服务, 当没有人听到时,
>
> `` 文字
> [警告] [carb.omniclient.plugin] OmniHub:Hub遇到了错误,试图连接到Hub.
> retry_reason "Hub未能发射:"
> ```
>
> 然后重复尝试停止,并且Isaac Sim继续没有缓存.这些警告在该配置中预计并不会表明启动失败.启动上图的Hub容器来删除它们.

查看[Hub as a Docker Container](https://docs.omniverse.nvidia.com/utilities/latest/cache/hub-workstation.html#hub-as-a-docker-container)文档].

## 云部署 (AWS,GCP,Azure)

在云VM上运行Isaac Sim时 (例如AWS EC2,GCP计算引擎,Azure VM),您必须设置`ISAACSIM_HOST`为VM的公共IP,以便从浏览器中访问WebRTC流,并使用防火墙规则限制端口,以便未认证的流不会暴露于开放的互联网.

### 检索 VM 的公开 IP

云VM没有将其公开IP分配给本地网络接口. 命令如`hostname -I`只显示私人IP.您必须自行获取公开IP并通过`ISAACSIM_HOST`明确传递.

```bash
# AWS EC2 (IMDSv2)
PUBLIC_IP=$(TOKEN=$(curl -s -X PUT "http://169.254.169.254/latest/api/token" \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 21600") && \
  curl -s -H "X-aws-ec2-metadata-token: $TOKEN" \
  http://169.254.169.254/latest/meta-data/public-ipv4)
echo "$PUBLIC_IP"

# GCP
PUBLIC_IP=$(curl -s -H "Metadata-Flavor: Google" \
  http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip)

# Azure
PUBLIC_IP=$(curl -s -H Metadata:true \
  "http://169.254.169.254/metadata/instance/network/interface/0/ipv4/ipAddress/0/publicIpAddress?api-version=2021-02-01&format=text")

# Or simply check the cloud console for the instance's public IP.
```

### 与公开知识产权发射

```bash
ISAACSIM_HOST=$PUBLIC_IP docker compose -p isim -f tools/docker/docker-compose.yml up --build -d
```

然后在浏览器中打开`http://<PUBLIC_IP>:8210` (您在`ISAACSIM_HOST`中设置的 IP).

### 使用防火墙规则限制访问

在发射之前,锁定Isaac Sim端口,

**AWS安全小组** 只允许从您的IP接入:


| 港口      | 议定书 | 来源         |
| --------- | -------- | -------------- |
| **8210**  | TCP      | `<your-ip>/32` |
| **49100** | TCP      | `<your-ip>/32` |
| **47998** | 欧元联盟      | `<your-ip>/32` |


**GCP防火墙规则:**

```bash
gcloud compute firewall-rules create allow-isaacsim \
  --allow tcp:8210,tcp:49100,udp:47998 \
  --source-ranges <your-ip>/32 \
  --target-tags isaacsim
```

**Azure NSG:** 创建与客户端IP限定的相同端口的输入规则.

> **永远不要**为这些生产端口使用`0.0.0.0/0` (所有流量).这样做将暴露在互联网上任何未经认证的流量.

## 重要注意

- ** 构建要求**:`_build/$CONTAINER_PLATFORM/release`目录必须在运行Docker准备之前存在.如果您尚未构建Isaac Sim,请使用`--build`选项.
- ** 减倍**:减倍过程可以显著减少 Docker 通过用符号链接取代重复文件,但需要时间. 使用  `--skip-dedupe` 在开发过程中,更快的重建.
- **文件路径**:除复制过程将其路径中存在空间的文件跳过,以确保可靠性.
- ** 构建背景**:最终的Docker构建使用`_container_temp`作为构建背景和`tools/docker/Dockerfile`为Docker文件.
- ** 平台**:添加`--aarch64`旗,为arm64平台构建.在arm64主机上建议使用此旗.

## 键盘快捷方式 (Web Viewer)


| 行动                         | Windows / Linux         | 马克                              |
| ------------------------------ | ----------------------- | -------------------------------- |
| 复制/粘贴                   | **Ctrl+C** / **CtrL+V** | **Ctrl+C** / **CtrL+V (应用程序中) ** |
| 更新浏览器页面       | **F5**或**Ctrl+R**    | **Fn+F5**或 **Cmd+R**           |
| 在Isaac Sim中最大限度地实现视频端 | **F7**                  | **Fn+F7**                        |
| 切换浏览器全屏幕      | **F11**                 | **转变+Fn+F11**                 |
| 打开 DevTools                  | **F12**                 | **Fn+F12**或 **Cmd+选择+I**   |


## 解决问题

- **不能连接直播/黑屏/不听的端口**: (1) 确认Isaac Sim应用程序已达到加载状态. (2) 确保您正在使用`--network=host` (WebRTC播放所需). (3) 设置`ISAACSIM_HOST`为客户端访问主机的IP地址 (例如LAN IP或云公开IP). (4) 在主机防火墙 (例如UFW) 中允许8210/tcp,49100/tcp和47998/udp端口.仅打开TCP端口是不够的,因为WebRTC媒体使用UDP 47998.
- **在之前的测试后,Hub启动或连接问题**:从 [Hub Workstation Cache](#hub-workstation-cache) 部分重新启动Hub容器,然后再尝试Docker Compose.
- ** 静止音量安装导致问题 (例如崩,配置错误或直播故障) **:Docker 音量安裝目录中的旧缓存数据可能导致意外行为.
  ```bash
  sudo rm -rf ~/docker
  mkdir -p ~/docker/isaac-sim/{cache/main,cache/computecache,cache/kit,config,data,logs,pkg}
  sudo rm -rf ~/.cache/ov/hub
  mkdir -p ~/.cache/ov/hub
  sudo chown -R 1234:1234 ~/docker ~/.cache/ov/hub
  ```
- **Docker图像在中断的构建,失败的提取或磁盘满载事件**之后开始出现缺失模块或插件错误:删除生成的Docker构建文本,然后再准备图像:
  ```bash
  rm -rf _container_temp
  ./tools/docker/prep_docker_build.sh --x86_64
  ./tools/docker/build_docker.sh --x86_64
  ```
  如果构建输出本身可能是不完整的,则在准备Docker文本之前,还要删除`_build`并重新构建:
  ```bash
  rm -rf _build _container_temp
  ./tools/docker/prep_docker_build.sh --build --x86_64
  ./tools/docker/build_docker.sh --x86_64
  ```
- **第二个浏览器或标签无法连接**:一次只支持一个浏览器连接到Isaac Sim.关闭与网页浏览器相连的现有浏览器标签或窗口,然后在单个标签中再次打开URL.
- **Clipboard (Ctrl+C/V) 在网页浏览器中不工作**:浏览器Clipboard API需要一个安全的环境.从非本地主机地址访问网页浏覽器通过HTTP,将剪辑板转发到Isaac Sim被阻止.为了实现这一功能,在Chrome中打开`chrome://flags/#unsafely-treat-insecure-origin-as-secure`,添加网页观众URL (例如`http://192.168.1.100:8210`),并重新启动浏览器.
- ** 错误: "_build/$CONTAINER_PLATFORM/release不存在"**:使用`--build`选项运行脚本,先构建Isaac Sim.
- **rsync未找到**:使用系统的包管理器安装rsync.
- **Python要求安装失败**:确保python3和pipe安装正确.
- **Docker 构建失败**:检查Docker daemon是否运行,并且您有足够的磁盘空间.
- ** ERROR:本主机的 buildx 构建器不支持 linux/arm64**:当前的 Docker 构建程序不列出 `linux/arm64`.在 DGX Spark (本土aarch64) 上,使用默认构建器,以便它使用主机平台:
  ```bash
  docker buildx use default
  docker buildx inspect --bootstrap
  ./tools/docker/build_docker.sh --aarch64
  ```
  如果您在x86_64主机上并为 arm64进行交叉构建,则启用QEMU并创建多平台构建器:
  ```bash
  docker run --privileged --rm tonistiigi/binfmt --install all
  docker buildx create --name multiarch --driver docker-container --use
  docker buildx inspect --bootstrap
  ./tools/docker/build_docker.sh --aarch64
  ```
