[English](README.md)

# 装载延长
为了实现此扩展,运行 Isaac Sim 随着旗--ext-folder { path_to_ext_folder 允许 ext_directory_name 现在,我们要去做什么?
用户将在启动时的工具上看到扩展显示在扩展生成器中指定的标题

# 扩展使用
这个模板提供了 UIElementWrapper对象库的例子使用,帮助快速开发
具有最小的板代码的自定义UI工具.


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
