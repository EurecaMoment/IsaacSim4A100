[English](README.md)

# 装载延长
为了实现此扩展,运行 Isaac Sim 随着旗--ext-folder { path_to_ext_folder 允许 ext_directory_name 现在,我们要去做什么?
用户将在启动时的工具上看到扩展显示在扩展生成器中指定的标题

# 扩展使用
这个模板扩展创建了一个与机器人交互的基本工具
通过改变其联合位置目标通过UI.
为了帮助机器人配置或检查的 UI 工具.

为了使用该模板如写的样子,用户必须将机器人 Articulation 装载到舞台上,
然后,在扩展UI中,他们可以选择
从下降菜单中关节并开始控制机器人联合位置目标.

在时间线运行时,扩展只能运行,因为机器人只能对象 Articulation
在时间线正在播放时的函数 (在时间线停止时,物理不会运行).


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
