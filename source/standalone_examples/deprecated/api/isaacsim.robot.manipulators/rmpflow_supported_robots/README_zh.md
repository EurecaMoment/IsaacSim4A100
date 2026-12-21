[English](README.md)

这个单独的例子提供了一个通用脚本,用于在任何支持的机器人上运行一个追踪目标的例子,该脚本使用RMPflow来达到目标,同时避免障碍.该脚本的目的仅是展示如何使用RMPFlow,为了简单化,它不使用task/controller范式,这是典型的其他Isaac Sim例子.

./supported_robot_follow_target_example.py脚本采用了走向机器人USD资产的路径 (假设存储在核服务器上) 和机器人的名称的运行时间.通过使用默认命令行参数运行脚本,支持的机器人名称列表将在终端中打印.

###### 命令线参数

支持的命令行参数如下:

    -v,--verbose: If True, prints out useful runtime information such as the list of supported robot names that map to RMPflow config files.  Defaults to 'True'

    --robot-name: Name of robot that maps to the stored RMPflow config.  Defaults to "Cobotta_Pro_900"

    --usd-path: Path to robot USD asset on the Nucleus Server.  Defaults to "/Isaac/Robots/Denso/cobotta_pro_900.usd".  The typical location of a specific robot is under
                "/Isaac/Robots/{manufacturer_name}/{robot_name}/{robot_name}.usd"

    --add-orientation-target: Add the orientation of the target cube to the RMPflow target. Defaults to False.


###### 选择正确的机器人名称论点

在默认参数中,上述脚本将使用Cobotta Pro 900机器人运行,并产生以下输出:

    Names of supported robots with provided RMPflow config
        ['Franka', 'UR3', 'UR3e', 'UR5', 'UR5e', 'UR10', 'UR10e', 'UR16e', 'Rizon4', 'Cobotta_Pro_900', 'Cobotta_Pro_1300', 'RS007L', 'RS007N', 'RS013N', 'RS025N', 'RS080N', 'FestoCobot']

    Successfully referenced RMPflow config for Cobotta_Pro_900.  Using the following parameters to initialize RmpFlow class:
    {
        'end_effector_frame_name': 'gripper_center',
        'ignore_robot_state_updates': False,
        'maximum_substep_size': 0.00334,
        'rmpflow_config_path': '/path/to/omni_isaac_sim/_build/linux-x86_64/release/extsDeprecated/isaacsim.robot_motion.motion_generation/motion_policy_configs/./Denso/cobotta_pro_900/rmpflow/cobotta_rmpflow_common.yaml',
        'robot_description_path': '/path/to/omni_isaac_sim/_build/linux-x86_64/release/extsDeprecated/isaacsim.robot_motion.motion_generation/motion_policy_configs/./Denso/cobotta_pro_900/rmpflow/robot_descriptor.yaml',
        'urdf_path': '/path/to/omni_isaac_sim/_build/linux-x86_64/release/extsDeprecated/isaacsim.robot_motion.motion_generation/motion_policy_configs/./Denso/cobotta_pro_900/rmpflow/../cobotta_pro_900_gripper_frame.urdf'
    }

支持的机器人名称适合`--robot-name`参数,每个机器人必须正确地与机器人USD路径相符.在未来的版本中,支持的机械人配置数据将集中,因此只需要一个参数.

剩下的输出显示了名字下面的RMPflow配置信息 Cobotta_Pro_900 设置的位置是: `RmpFlow` 课程.


###### 其他机器人加载的例子

对于不同支持的机器人显示了命令行参数的多个有效组合:

    python.sh supported_robot_follow_target_example.py --robot-name RS080N --usd-path "/Isaac/Robots/Kawasaki/RS080N/rs080n_onrobot_rg2.usd"

    python.sh supported_robot_follow_target_example.py --robot-name UR16e --usd-path "/Isaac/Robots/UniversalRobots/ur16e/ur16e.usd"

    python.sh supported_robot_follow_target_example.py --robot-name FestoCobot --usd-path "/Isaac/Robots/Festo/FestoCobot/festo_cobot.usd"
