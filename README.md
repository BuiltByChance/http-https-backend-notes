# HTTP / HTTPS 后端复习笔记

一笔订单已经写入数据库，HTTP 连接却在返回状态码之前断了。客户端能从这个现象推断出什么？这套笔记从此类后端问题出发，把协议语义、线上现象和可运行的实验放在一起。六章共 **28 个可单独运行的实验**，另附一个可在开发者工具中观察的跨源页面。

## 先做一个实验

准备好 Git 和 Python 3.10 或更高版本，在准备存放笔记的目录里执行以下命令。

```sh
git clone https://github.com/BuiltByChance/http-https-backend-notes.git
cd http-https-backend-notes
python labs/retries.py
```

第一次请求都会在 SQLite 提交后丢失响应。手动重试一次，向集合 POST 的结果是 `committed_ids=[1, 2]`，向固定 URI 重发相同 PUT 的结果是 `committed_ids=[42]`。**客户端读不到状态码时，服务端可能已经提交。** 第 1 章解释方法语义，第 6 章让你对照两次落库的结果。如果系统使用 `python3` 或 Windows 的 `py`，把示例里的 `python` 换成对应命令即可。[实验解析](notes/06-retries.md)

## 复习路线

第一次阅读可按章节顺序。复习某个故障时，可直接从“用实验回答的问题”进入相应章节。每节都给出运行命令、预期观察和对应的官方条款。

| 章 | 用实验回答的问题 | 单独运行的示例 |
| --- | --- | --- |
| [01 · HTTP 语义与 HTTP/1.1 报文](notes/01-http.md) | URI 的哪些部分抵达服务端？303 和 307 怎样影响下一跳？`Content-Length`、gzip、chunked 各描述什么？ | `python labs/http_basics.py framing` |
| [02 · 缓存、条件请求与断点续传](notes/02-cache.md) | 下游收到 200 时，CDN 可能刚收到 304 吗？两个编辑者怎样避免互相覆盖？下载端何时能追加字节？ | `python labs/cache.py freshness` |
| [03 · 浏览器、认证与反向代理](notes/03-backend.md) | 为什么接口 200，页面仍然报错？401 和 403 怎样区分？502 和 504 分别由哪一跳生成？ | `python labs/web.py cors` |
| [04 · HTTPS 与 TLS 1.3](notes/04-https.md) | 客户端如何验证服务器身份？证书链缺中间证书与主机名不匹配分别会发生什么？TLS 和 ALPN 各协商什么？ | `python labs/transport/run.py trust` |
| [05 · HTTP/1.1、HTTP/2 与 HTTP/3](notes/05-versions.md) | 一个慢请求怎样影响其他请求？HTTP/3 怎样使用 QUIC 流？HPACK、QPACK 压缩什么？ | `python labs/transport/run.py h3` |
| [06 · 综合练习：提交后断线](notes/06-retries.md) | 一次没有响应的创建请求如何导致两条任务？接口如何给重试以确定的业务含义？ | `python labs/retries.py post` |

## 运行整套实验

**仅标准库。** 下面一条命令运行 HTTP/1.1、缓存、Cookie、CORS、网关和 SQLite 重试等 20 个实验。脚本自动使用本机回环地址和临时端口，结束时关闭服务。

```sh
python labs/run_all.py --core
```

**完整环境。** 推荐使用带 TLS 1.3 支持的 CPython 3.13。先创建虚拟环境，安装固定版本的协议库，再运行整套自检。TLS 证书由程序临时签发，信任根只装载进实验客户端。HTTP/2 使用 TCP，HTTP/3 客户端和服务端通过本机 UDP 实际交换请求。

Windows PowerShell：

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r labs/transport/requirements.txt
.\.venv\Scripts\python.exe labs/run_all.py
```

macOS / Linux：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r labs/transport/requirements.txt
.venv/bin/python labs/run_all.py
```

自检成功会打印 `PASS: 6 experiment groups.`。单跑第 3 章的 Bearer 实验或第 4、5 章时，也要使用刚才虚拟环境里的 Python。各实验脚本接受 `--list` 查看用例，传入用例名运行一项，省略用例名则跑完该组。HTTP/3 需要本机允许 UDP 回环。

**浏览器实操。** 执行 `python labs/web.py --browser`，打开打印的页面，在网络面板中刷新。可以直接比较成功预检、被拒绝的预检，以及服务端已返回 200 但浏览器未向脚本提供响应的情形。Ctrl+C 结束实验。[字段与浏览器预期](notes/03-backend.md)

## 用官方文档核对结论

- 查方法、字段、状态码、条件请求时，从 HTTP 共同语义入手；查缓存如何存储和复用响应时，转到缓存规范。[RFC 9110 · HTTP Semantics](https://datatracker.ietf.org/doc/html/rfc9110) · [RFC 9111 · HTTP Caching](https://datatracker.ietf.org/doc/html/rfc9111)
- 查一条消息在线路上如何定界、映射到哪条流时，按版本选择文档。[RFC 9112 · HTTP/1.1](https://datatracker.ietf.org/doc/html/rfc9112) · [RFC 9113 · HTTP/2](https://datatracker.ietf.org/doc/html/rfc9113) · [RFC 9114 · HTTP/3](https://datatracker.ietf.org/doc/html/rfc9114)
- 查握手、证书身份匹配和 QUIC 的流语义时，分别查看传输安全、服务身份与传输协议规范。[RFC 8446 · TLS 1.3](https://datatracker.ietf.org/doc/html/rfc8446) · [RFC 9525 · 服务身份](https://datatracker.ietf.org/doc/html/rfc9525) · [RFC 9000 · QUIC](https://datatracker.ietf.org/doc/html/rfc9000)
- 查浏览器为何预检、何时允许 JavaScript 读取跨源响应时，对照浏览器的 Fetch 算法。[WHATWG Fetch · CORS](https://fetch.spec.whatwg.org/#http-cors-protocol)
