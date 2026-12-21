[English](README.md)

<!--
版权 (c) 2026 NVIDIA 公司和附属公司.所有权利保留.
产品的使用量:
-->

# 整体驱动控制器

`main.py`将前进速度,侧速度和率命令转换为NVIDIA Kaya机器人的轮目标
`HolonomicController` 通过 OvPhysX来应用它们,并使用OVGL来呈现运动.
