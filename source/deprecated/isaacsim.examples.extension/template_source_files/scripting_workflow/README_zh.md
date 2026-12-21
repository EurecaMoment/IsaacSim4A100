[English](README.md)

# 装载延长
为了实现此扩展,运行 Isaac Sim 随着旗--ext-folder { path_to_ext_folder 允许 ext_directory_name 现在,我们要去做什么?
使用者将在启动时在工具上看到扩展,在扩展生成器中指定的标题.

通过提供本地路径并在
"第三方扩展"


# 扩展使用
这个模板扩展在简单的UI中创建了加载,重置和运行按.
按加载和重置与 isaacsim.core.api World () 互动
简化用户与模拟器的互动,并向用户提供某些保证
在他们的回调函数被调用时.

运行按运行一个脚本的模拟,允许用户运行长时间
需要多个框架才能完成的代码,例如将机器人移动到目标.
这种方法仅限于能够在每一个框架上产生收益的代码.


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
    This file is nearly identical to the ui_builder.py found in the Loaded Scenario template, but the example code in that template is much simpler.
    If your goal is to understand and program a UI that connects to the core.World, you may find it a useful reference.

    This file takes care of building the UI and programming the UI buttons. Here, the user can see useful callback functions that have been
    set up for them, and they may also create UI buttons that are hooked up to more user-defined callback functions.  This file is
    thoroughly documented, and the user should read through it before making serious modification.

scenario.py:
    This file handles the logical flow of this template, including implementing a script to pick up and move a block around obstacles.
    This file demonstrates how to write scripted behavior through the Extension Workflow with minimal overhead or setup.  This is also thoroughly
    documented, and it will be the most interesting read in this template.
