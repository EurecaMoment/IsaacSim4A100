[English](README.md)

# 装载延长
为了实现此扩展,运行 Isaac Sim 随着旗--ext-folder { path_to_ext_folder 允许 ext_directory_name 现在,我们要去做什么?
用户将在启动时的工具上看到扩展显示在扩展生成器中指定的标题


# 扩展使用
这个模板扩展在简单的UI中创建了加载,重置和运行按.
按加载和重置与 isaacsim.core.api World () 互动
简化用户与模拟器的互动,并向用户提供某些保证
在他们的回调函数被调用时.


# 模板代码概述
模板是好文档化的,它是为了向用户解释自己,如果他们
开始阅读提供的python文件. 简短的概述也提供在这里:

global_variables.py:
    A script that stores in global variables that the user specified when creating this extension such as the Title and Description.

extension.py:
    A class containing the standard boilerplate necessary to have the user extension show up on the Toolbar.  This
    class is meant to fulfill most ues-cases without modification.
    In extension.py, useful standard callback functions are created that the user may complete in ui_builder.py.

ui_builder.py:
    This file is the user's main entrypoint into the template.  Here, the user can see useful callback functions that have been
    set up for them, and they may also create UI buttons that are hooked up to more user-defined callback functions.  This file is
    the most thoroughly documented, and the user should read through it before making serious modification.

scenario.py:
    This file contains an implementation of an example "Scenario" that implements a "teardown", "setup", and "update" function.
    This particular structure was chosen to make a clear code separation between UI management and the scenario logic.  In this way, the
    ExampleScenario() class serves as a simple backend to the UI.  The user should feel encouraged to implement the backend to their UI
    that best suits their needs.
