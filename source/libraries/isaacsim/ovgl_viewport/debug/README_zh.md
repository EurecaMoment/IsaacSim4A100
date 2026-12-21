[English](README.md)

# OVGL 视频端口

`isaacsim.ovgl_viewport.debug`为测试和调试提供轻量级的OVGL视频端口.
在 SDL OpenGL 窗口中从现有 OVStage 中进行RenderProduct,并提供第一人摄像头控制. Linux 使用
开放GL ES;Windows使用桌面开放GL.隐藏染使用每个平台的离屏环境.

您的应用程序仍然负责创建场景和运行模拟循环. Python
`author_viewport()`助手将标准摄像头,RenderVar和RenderProduct添加到 Foundation OpenUSD阶段.
`Viewport`保留了产生的OVStage,发布了相机的运动,并在本文中释放了本地资源
关闭:

```python
author_viewport(openusd_stage)

with Viewport(
    ovstage_stage,
    title="Simulation",
    visible=not headless,
    camera=Camera(target=(0.0, 0.0, 0.75), distance=7.0),
) as viewport:
    while viewport.poll_events():
        update_application()
        frame = viewport.render()
```

在应用程序的主线程上,打电话给`poll_events()`,更新应用程序,然后打电话来给`render()`.
视频端直接来自GPU,所以其返回的`Frame`有维度和版本号码,但没有`rgba`
设置`visible=False`以捕捉RGBA8像素.Linux使用EGL,不需要X11或Wayland.Windows采用
隐藏 SDL OpenGL 窗口,需要使用 OpenGL 4.1 的桌面图形会议.下一个 `render()` 调用重新使用
如果需要比较捕捉,请复制`frame.rgba`.

本土的C++视频端口不依赖Fundation.它接受OVStage指针和写摄像头的函数
位,高层 Python 通过 API 连接到 Foundation,并接受一个定制 `camera_pose_writer` 当你需要
取代默认的行为.

应用程序仍然负责填充阶段和构成美元.
通过其固定的OVStage依赖性提供了OmniClient运行时间,以获得本地缓存的材料图像和
顶灯高清文件;视窗轮不携带其他副本.资产加载和存储不是
公共视频端 API.

在可见的视角中,按`H`切换窗口侧调试HUD.它的初始指标是视角每秒的框架.
在场景映射后,HUD被组建成演示框缓冲器.

这个调试模块不定义染器注册表,后端中性染器,染管理器,通用输出
只有在生产要求明确时添加这些抽象.

## 来源布局

- `include/isaacsim/ovgl_viewport/debug`包含支持的C++ API.
- `src`含有SDL演示和视角管弦; `src/details`包含所有私人OVStage和OVGL
  执行代码.
- `src/details/ovgl/gl`包含了内部的OpenGL拉斯特राइزر.
  `stb_image`标题和SDL SDK;SDL作为共享实现细节私下链接.
  在本地构建中,Manifest提供了固定的OmniClient标题和链接库,而Python安装使用
  运行时间从结 `ovstage` 他们的许可证是安装在运行时间包.
- `bindings/python`暴露了本地API,而 `python`提供了基础集成的 Python接口.
- `tests/cpp`和 `tests/python`含有特定语言测试.
