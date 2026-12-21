[English](README.md)

卡瓦萨基RS机器人 URDF 文件都被修改以使+X轴位于机器人前面,以适应Isaac Sim规则.

<joint name="world2base" type="fixed">
    <parent link="world"/>
    <child link="base_link"/>
    <origin rpy="0 0 -1.5707963267948966" xyz="0 0 0"/>
</joint>

从原本中

<joint name="world2base" type="fixed">
    <parent link="world"/>
    <child link="base_link"/>
    <origin rpy="0 0 0" xyz="0 0 0"/>
</joint>.

此外, URDF 已被修改,以将"gripper_center"称为机器人抓住器的中心部设置为新的框架.

<link name="gripper_center"/>
  <joint name="gripper_center_joint" type="fixed">
    <origin rpy="0 0 0" xyz="0.0 0.0 .2"/>
    <parent link="onrobot_rg2_base_link"/>
    <child link="gripper_center"/>
</joint>


这些修改的 URDF 文件被用于生成存储在 Nucleus Isaac Sim 服务器上的川崎 RS USD 文件.
