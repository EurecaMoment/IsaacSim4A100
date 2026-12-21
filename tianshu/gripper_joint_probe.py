"""Readiness check for grasp, transport and a driven lid in the same native scene."""
from tianshu.retained_gripper_control import probe_runtime

if __name__ == "__main__":
    probe_runtime(with_joint=True)
