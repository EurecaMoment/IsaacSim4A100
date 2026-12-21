[English](README.md)

# UR10 + MoveIt 2 ros2_control演示

在过程中控制器管理器的两个过程演示.

## 预先条件 (工作场所方面)

```bash
sudo apt install ros-jazzy-rviz-visual-tools
```

在`isaac_ros2_control_demo`的运动规划视图中,

## 终端1 (Isaac Sim根)

```bash
./python.sh standalone_examples/api/isaacsim.ros2.control/ur10_ros2_control_demo.py
```

这靴 Isaac Sim 开放了UR10美元,发布了 `/clock` 通过ROS 2桥,配置
`ROS2ControlManager` 反对 `ur10_controllers.yaml` 进程中的控制器管理器发布
`/robot_description` 子,子, transient_local 一旦加载和激活,
接下来,我们将使用`scaled_joint_trajectory_controller`来执行"随着Trajectory"的操作.

## 终端2 (工作空间)

```bash
source ~/IsaacSim-ros_workspaces/jazzy_ws/install/setup.bash
ros2 launch isaac_ros2_control_demo ur10_in_process.launch.py
```

这开始了`move_group`,`robot_state_publisher`和RViz,

等到Isaac Sim打印`[ros2.control] backend ready`,CM的服务可见 (`ros2 control list_controllers`应响应).然后在RViz中规划和执行运动;轨迹进入正在进行的CM,Isaac Sim中的UR10移动.

## 直接轨迹烟雾测试

最快的方法是确认完整信息. ros2_control  UR10 应该在 射中移动到目标位置. Isaac Sim 在3秒内:

```bash
ros2 topic pub --once /scaled_joint_trajectory_controller/joint_trajectory \
    trajectory_msgs/msg/JointTrajectory \
    '{joint_names: ["shoulder_pan_joint", "shoulder_lift_joint", "elbow_joint",
                    "wrist_1_joint", "wrist_2_joint", "wrist_3_joint"],
      points: [{positions: [0.5, -1.2, 1.2, -1.5, -1.5, 0.0],
                time_from_start: {sec: 3}}]}'
```

如果手臂移动,模拟侧堆就会工作.

查看`jazzy_ws/src/moveit/isaac_ros2_control_demo/README.md`工作空间详情.
