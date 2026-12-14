# arcloom-mcp

将本地 MCP stdio 服务发现的工具转换成 ArcLoom 工具，管理连接和错误转换。

**Python 3.10+** · [版本 0.1.4](pyproject.toml) · [源码](src/) · [ArcLoom 内核](https://github.com/ArcLoomHQ/arcloom) · [Apache-2.0](LICENSE)

## 安装

在 [ArcLoomHQ](https://github.com/ArcLoomHQ) 下检出以下依赖仓库，与本仓库放在同一级目录。安装命令包含下方示例和测试所需的本地组件。

[arcloom](https://github.com/ArcLoomHQ/arcloom)、[arcloom-single-tool](https://github.com/ArcLoomHQ/arcloom-single-tool)、[arcloom-documents](https://github.com/ArcLoomHQ/arcloom-documents)、[arcloom-jsonl](https://github.com/ArcLoomHQ/arcloom-jsonl)、[arcloom-shipping](https://github.com/ArcLoomHQ/arcloom-shipping)

激活虚拟环境，在本仓库根目录执行。

```shell
python -m pip install ../arcloom ../arcloom-context ../arcloom-single-tool ../arcloom-documents ../arcloom-jsonl ../arcloom-shipping ".[test]"
```

## 快速开始

先检查一份平面参数说明。真实服务进程的验证见下文。将以下代码保存到临时目录下的 `demo.py`，用当前环境执行 `python demo.py`。

```python
from arcloom_mcp import translate_spec

schema = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
spec = translate_spec("lookup", "Search", schema)
print(spec.name, spec.arguments[0].name, spec.arguments[0].required)
```

预期输出

```text
lookup query True
```

## 使用说明

### 引用资源和模板

安装同级 arcloom-context 后，RemoteReference 以固定的 kind、target、key 和应用 authorize 回调提取一个资源或提示模板，作为 external 数据交给 providers。它不把服务端模板放入系统指令。每次获取建立独立只读会话，额外的 MCP 请求应单独核算。模型接收前再核对授权。参见 [回环对照](examples/test_http.py)。

### 身份过期与重连

headers 可传无参函数，在每次新会话开始时取用有效凭据。请求被服务端拒绝时返回 mcp_unauthorized，关闭连接，不自动重放操作。重新授权后由调用者显式开始新任务。[HTTP 集成测试](examples/test_http.py) 在本机服务端轮换合成身份、检查旧请求未执行，并验证取消等待中的工具不会重复调用。真实 OAuth 授权与外部服务仍由应用集成。

### HTTP、资源和提示

`http_plugin("docs", "https://example.org/mcp", {"search":"lookup"}, resources={"manual":"docs://help/index"}, prompts={"guide":"guide"})` 按运行建立连接。鉴权信息通过 headers 回调由应用注入，仅对显式配置的服务发送。非加密远程地址被拒绝，回环地址可用于本地测试。只选择声明的工具和固定资源，提示模板按数据返回。HTTP 工具按完整 JSON Schema 校验嵌套参数和结构化输出，顶层类型仍需宿主可表示。stdio 默认沿用严格的平面契约。连接失败不会自动重发写入。`examples/test_http.py` 以本机回环服务验证真实 HTTP 会话，不代表公网服务和 OAuth 流程已经验收。

`stdio_tools_plugin` 将指定的 MCP stdio 工具注册到 ArcLoom。使用协议 `2025-11-25`，支持平面参数、分页发现和结构化响应。协议错误映射为 `mcp_request_failed`，远端工具失败映射为 `mcp_tool_error`。装配失败和运行结束时关闭连接。示例和测试使用真实子进程。

```shell
python examples/demo.py
```

### 目录版本

两个连接器均可传入 `on_catalog=records.append`。成功发现后回调接收协议版本、服务标识、实际选用的工具与契约指纹。审核过清单后把 `records[0]["sha256"]` 作为 `expected_catalog` 固定到下一次配置。声明变化会在运行模型和工具前中止，更新时先结束旧会话再建新会话。原始凭据不会进入清单。该指纹只能核对公开声明，无法证明远程实现没有变化。分页最多读取 256 页。

## 测试与验证

在仓库根目录运行[测试用例](examples/)。

```shell
python -m unittest discover -s examples -v
```

测试启动本地 stdio 子进程，请保持当前 Python 环境能够导入 MCP SDK。提交问题时请附上 Python 版本、最小输入和预期结果，并删去本地凭据与用户数据。

## 许可证

本项目采用 [Apache License 2.0](LICENSE)，SPDX 标识为 `Apache-2.0`。
