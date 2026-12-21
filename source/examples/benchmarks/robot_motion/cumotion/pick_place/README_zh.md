[English](README.md)

# 选择位置基准

一个框架完成了控制器更新,物理步骤,
`--render`还完成了1280 × 720的屏幕外染和像素反读.

从本目录中,在`example.toml`中安装了依赖性:

```bash
python main.py --output /tmp/pick_place_state_machine.json --physics-device cpu
```

默认问题:CPU物理,转换,0.005秒的时间步骤,100个排除加热框架,以及1000个测量框架.

框架包括测量状态保护,世界同步,cuMotion和手指
在两个转移完成之前,一个有限的样本窗口可以结束;验证
检查进步的物理和方法或阶段进展.
