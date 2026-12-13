# arcloom-mcp

`stdio_tools_plugin` 将指定的 MCP stdio 工具注册到 ArcLoom。使用协议 `2025-11-25`，支持平面参数、分页发现和结构化响应。协议错误映射为 `mcp_request_failed`，远端工具失败映射为 `mcp_tool_error`。装配失败和运行结束时关闭连接。示例和测试使用真实子进程。

## 安装和验证

Python 3.10+。在当前仓库根目录运行。下列命令假设依赖仓库已按原名检出到同级目录。

```shell
python -m pip install ../arcloom ../arcloom-documents ../arcloom-jsonl ../arcloom-shipping ../arcloom-single-tool ".[test]"
python -m unittest discover -s examples -v
python examples/demo.py
```

[ArcLoom 核心](https://github.com/ArcLoomHQ/arcloom)
