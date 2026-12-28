# ParkBeam · 停车余位与诱导屏管理

[English](README.en.md) · [MIT 许可证](LICENSE) · [示例配置](core/example_policy.py)

ParkBeam 是一个用 Python、FastAPI 和 SQLite 实现的停车诱导示例。它把停车场的余位变化显示在虚拟 LED 屏上，让你在没有硬件的情况下验证屏幕绑定、数字排版、重复事件处理和发布回执。

![虚拟屏参数测试，展示 48 × 32 点阵上的绿色数字和参数面板](docs/display.png)

## 快速开始

建议使用 Python 3.12。在仓库根目录创建虚拟环境。

```sh
python -m venv .venv
```

Windows PowerShell 执行 `.\.venv\Scripts\Activate.ps1`，macOS 或 Linux 执行 `source .venv/bin/activate`。激活后运行

```sh
python -m pip install -r core/requirements.txt
python -m lot_preview.server
```

打开 [本机演示](http://127.0.0.1:28088/)，自设演示用户名和 12 至 128 位临时密码。无需外部账号。用 Ctrl+C 结束服务，默认预览的临时数据和登录信息随进程退出清除。

## 试一次余位联动

1. 打开「屏幕参数测试」，选择已绑定示例车场甲的虚拟屏 A。调整字号，输入三位数，在点阵预览中检查数字是否超出边界。
2. 点击「模拟发送」，在「本屏试验记录」里核对结果。试着更换模拟结果，观察发布记录的变化。
3. 在「停车场管理」中模拟车场余位变化，在「运行概览」核对本次和上次的差值。也可以在「屏幕管理」里将档案副本绑定到其他示例车场。

![运行概览中五个虚构车场的余位、运营状态和采集时间](docs/overview.png)

截图全部来自本地合成数据。演示含 5 个示例车场、4 份虚拟设备档案和 3 块预设虚拟屏。界面上的接收服务显示「未连接」是预期行为，演示不会探测外部服务。

## 架构与代码导航

```mermaid
flowchart LR
    subgraph Demo["本机演示"]
        UI["浏览器"] --> App["FastAPI"]
        App --> DB[("临时 SQLite")]
        App --> Panel["虚拟屏与模拟回执"]
        Panel --> DB
    end
    subgraph Modules["独立参考模块"]
        Event["示例余位事件"] --> Check["幂等与时序检查"]
        Check --> Snap[("最新状态与快照")]
        Snap --> Plan["绑定、开关与间隔判断"]
        Plan --> Render["本地渲染对象"]
        Snap -.-> Backup["备份与关联检查"]
    end
```

| 想了解的问题 | 入口 |
|---|---|
| 重复事件或迟到的数据如何处理？ | [事件接收](core/ingress.py) · [快照更新](receive_snapshot.py) |
| 一块屏幕如何关联车场、记录上下线？ | [车场档案](lot_registry.py) · [设备档案](screen_registry.py) · [状态校验](screen_poll.py) |
| 如何模拟显示效果和发布结果？ | [本地服务](lot_preview/server.py) · [虚拟屏](lot_preview/display.py) |
| 如何处理开关、间隔、手动占用和未决回执？ | [发布调度](lot_preview/publisher.py) · [设置与模板](lot_preview/field.py) |
| 如何管理恢复点与历史数据？ | [备份](core/backup_inbox.py) · [轮转](publication_retention.py) · [关联检查](core/relationships.py) |
| 如何检查后台任务与进程健康？ | [运行监控](core/runtime_monitor.py) · [进程巡检](core/process_guard.py) |

默认演示与独立参考模块分开运行。[接收测试](tests/test_ingress.py) 使用内存请求和动态生成的测试凭据。[渲染适配器](lot_preview/publish_vendor.py) 只构造本地对象，不包含设备服务商的通信实现。管理页面扩展和 Linux 服务样例用于阅读和测试，不能直接部署为线上系统。

## 配置与验证

[example_policy.py](core/example_policy.py) 提供参考模块的示例参数，包括 10 秒自动发布间隔、8 GiB 备份预算和 5 个日恢复点。它们是演示值，虚拟屏手动测试不受自动发布间隔限制。进程巡检命令只观察，不会重启服务。

```sh
python -m unittest
python -m unittest tests.test_local_preview
python -m unittest tests.test_publication tests.test_process_guard
```

第一条运行全套测试，后两条分别验证预览流程与发布、进程保护逻辑。测试不需要启动网络服务。

## 贡献与许可

请仅使用合成样本，勿提交真实设备信息、业务记录、凭据、部署配置或备份。提交前请运行测试，并检查暂存区文件。

本项目采用 [MIT 许可证](LICENSE)。
