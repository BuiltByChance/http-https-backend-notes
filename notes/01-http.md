# 01 · 从一次请求读懂 HTTP/1.1

假设订单服务收到两次相同的请求。要判断是否重复下单，先看方法与目标资源。要判断第二条请求能否沿用原连接，再看第一条消息怎样结束。这是两个层面的问题。RFC 9110 定义 HTTP 各版本共用的语义，RFC 9112 描述这些语义在 HTTP/1.1 连接上的消息格式。[RFC 9110 §3](https://www.rfc-editor.org/rfc/rfc9110.html#section-3) · [RFC 9112 §2](https://www.rfc-editor.org/rfc/rfc9112.html#section-2)

在仓库根目录执行各节命令。脚本使用 Python 3.10+ 标准库，每个实验都会启动一个独立的回环服务，运行断言后关闭连接。一次运行全部八项可用 `python labs/http_basics.py`，查看用例名可用 `python labs/http_basics.py --list`。[实验源码](../labs/http_basics.py)

## 1.1 · URL 的哪部分会抵达后端？

直连源站时，HTTP/1.1 客户端通常把路径与查询写入请求行的请求目标，把主机和显式非默认端口写入 `Host`。片段标识符由客户端处理。所以同一页面的 `#row-4` 和 `#row-8` 可以定位不同位置，服务端路由从该请求目标只能读到同一个路径与查询。[RFC 9110 §7.1–7.2](https://www.rfc-editor.org/rfc/rfc9110.html#section-7.1) · [RFC 9112 §3.2.1](https://www.rfc-editor.org/rfc/rfc9112.html#section-3.2.1)

```sh
python labs/http_basics.py target
```

**观察**　脚本将带 `#row-4` 的完整 URL 交给客户端，打印服务端实际收到的请求行与主机字段。假定系统分配端口 54321，摘录如下。

```http
GET /inspect?page=2 HTTP/1.1
Host: 127.0.0.1:54321
```

第一行依次给出方法、请求目标和版本。随后是字段区，空行标记字段区结束。响应以状态行开头，例如 `HTTP/1.1 200 OK`。需要判断空行后有无消息体、读多少字节时，继续看第 1.6 节。[RFC 9112 §2.1](https://www.rfc-editor.org/rfc/rfc9112.html#section-2.1) · [RFC 9112 §4](https://www.rfc-editor.org/rfc/rfc9112.html#section-4)

## 1.2 · 连接断了，可以直接重试写请求吗？

**安全方法**表达读取意图，服务仍可记录访问日志。**幂等方法**关注多次相同请求对服务端的预期效果。安全方法以及 PUT、DELETE 都具有幂等语义。客户端在还没读到响应就断线时，可以依据幂等性判断能否自动重试。POST 的重试需要额外依据，例如业务明确承诺使用同一幂等键去重。[RFC 9110 §9.2.1–9.2.2](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.1)

```sh
python labs/http_basics.py methods
```

| 请求 | 实际观察 | 后端如何解释 |
| --- | --- | --- |
| 两次 PUT `/record`，内容均为 `blue` | 首次 201，再次 204 | 客户端选定 URI。首次创建，第二次将同一资源置为相同状态。 |
| 两次 GET `/record` | 两次都读出 `blue` | 在没有并发写入的实验中，读取保持业务值。 |
| 两次 DELETE `/record` | 先 204，再 404，之后 GET 也是 404 | 两次删除完成后资源均不存在。两次响应可以不同。 |
| 两次 POST `/orders`，内容相同 | 两次 201，`Location` 分别为 `/orders/1` 与 `/orders/2` | 本接口每次新建一单。若第一次仅丢失响应，盲目补发就会下两单。 |

## 1.3 · 怎样从状态码和字段定位问题？

先读百位。1xx 表示临时进展，2xx 表示成功，3xx 指示进一步动作，4xx 指向请求侧问题，5xx 表示服务端处理失败。再结合具体状态和对应字段决定下一步。重定向的第二次请求见第 1.4 节。[RFC 9110 §15](https://www.rfc-editor.org/rfc/rfc9110.html#section-15)

```sh
python labs/http_basics.py status
```

| 场景 | 观察 | 解释 |
| --- | --- | --- |
| 客户端先发订单请求头，带 `Expect: 100-continue` | 先读到 100，再发请求体，最终得到 201 | 上传前的临时响应表示可以继续发送。只有收到最终响应才能确认创建结果。 |
| GET `/unknown` | 404 | 示例服务没有这个资源。 |
| GET `/orders` | 405 与 `Allow: POST` | 路由存在，订单集合只接受 POST。405 响应必须列出该资源当前支持的方法。 |
| PUT `/record`，提交 `application/json` | 415 | 该接口只接收 `text/plain`，需要调整上传内容与声明的类型。 |
| GET `/maintenance` | 503 与 `Retry-After: 1` | 示例模拟维护窗口，建议等 1 秒后重试。是否重放实际请求仍取决于方法和业务约定。 |

对照状态定义与字段语义。[100](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.2.1) · [201](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.3.2) · [404](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.5.5) · [405](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.5.6) · [415](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.5.16) · [503](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.6.4) · [Retry-After](https://www.rfc-editor.org/rfc/rfc9110.html#section-10.2.3)

## 1.4 · POST 后跳转，下一跳要带原来的请求体吗？

表单提交成功后，服务端可以用 303 和 `Location` 引导客户端读取收据。307 表示临时迁移，自动跟随时必须保留原方法。本实验选择 GET 跟随 303，并将收到的 307 按原方法和载荷重发。[RFC 9110 §15.4.4](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.4.4) · [RFC 9110 §15.4.8](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.4.8)

```sh
python labs/http_basics.py redirects
```

```text
POST /see-other -> 303 -> GET /receipt -> GET receipt
POST /temporary -> 307 -> POST /receipt -> POST order=7
```

两次响应给出相同的 `Location: /receipt`，接收端却看到了不同的方法与载荷。阅读客户端重定向日志时，应查看第二次请求。实验客户端显式执行跟随逻辑，方便在 `redirects()` 中看到方法选择。

## 1.5 · 相同的 URI 为什么返回不同的内容？

URI 标识资源，同一资源可以有多种表示。客户端通过 `Accept` 表达响应格式偏好，服务端用 `Content-Type` 标明实际返回的媒体类型。若服务端依照 `Accept` 选择表示，`Vary: Accept` 告知缓存再次选用响应时要比较该字段。[RFC 9110 §8.3](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.3) · [RFC 9110 §12.5.1](https://www.rfc-editor.org/rfc/rfc9110.html#section-12.5.1) · [RFC 9110 §12.5.5](https://www.rfc-editor.org/rfc/rfc9110.html#section-12.5.5)

```sh
python labs/http_basics.py negotiation
```

**观察**　三次 GET 的目标均为 `/menu`。指定 `application/json` 得到 `{"drink":"coffee"}`，指定 `text/plain` 得到 `coffee`，二者均返回 200 和各自的媒体类型。指定 `image/png` 时，本服务选择返回 406。三个响应均带 `Vary: Accept`。这里仅实现实验使用的单值媒体类型和默认选择。调试 406 时检查客户端希望**收到**什么，调试第 1.3 节的 415 时检查客户端**发送**了什么。[RFC 9110 §12.1](https://www.rfc-editor.org/rfc/rfc9110.html#section-12.1) · [RFC 9110 §15.5.7](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.5.7)

## 1.6 · 收到多少字节才能读下一条消息？

消息长度按字节计。对于本实验中的普通 GET 响应，已知长度的内容可以用 `Content-Length` 定界。流式发送可以采用 HTTP/1.1 的 `Transfer-Encoding: chunked`。每块先写十六进制长度，再写数据。零长度块及后续的尾部字段区终止传输，本例尾部字段为空。发送端不能在带 `Transfer-Encoding` 的消息中同时发送 `Content-Length`。[RFC 9112 §6.2–6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.2) · [RFC 9112 §7.1](https://www.rfc-editor.org/rfc/rfc9112.html#section-7.1)

```sh
python labs/http_basics.py framing
```

| 读取方式 | 观察 |
| --- | --- |
| GET `/fixed` | `杯杯杯杯!` 有 5 个字符，UTF-8 长度为 13 字节，因此 `Content-Length: 13`。 |
| HEAD `/fixed` | 同样给出 `Content-Length: 13`，但响应体为 0 字节。此处的长度是相应 GET 会返回的长度。 |
| GET `/chunks`，读取原始字节 | 输出中 `c\r\n` 标记 12 字节，正好容纳四个“杯”。第二块为 `1\r\n!\r\n`，最后为 `0\r\n\r\n`。 |
| GET `/chunks`，用 HTTP 客户端解码 | 仍得到相同的 13 字节。应用看到的是拼接后的表示。 |

实现接收逻辑时先判断方法和状态。HEAD 响应的消息在头部空行处结束，即使带有长度字段也无需等待后续内容。本章的 204 响应同样没有消息体。[RFC 9110 §9.3.2](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.3.2) · [RFC 9112 §6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3)

## 1.7 · 同一个客户端实例，是否一直使用同一个 TCP 连接？

HTTP/1.1 默认支持持久连接。要在同一连接上继续读写，双方必须能确定上一条消息的边界。服务端要读完请求体或关闭连接。客户端准备复用连接时，也要读完上一条响应体。连接池通常复用满足上述条件的连接。[RFC 9112 §9.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-9.3)

```sh
python labs/http_basics.py reuse
```

**观察**　客户端连续两次 GET `/peer`，服务器看到相同的客户端源端口，脚本也验证客户端复用了同一个 socket。第三次请服务端 `Connection: close`，读完响应后客户端的连接已关闭。再次 GET 时，同一个客户端实例建立了新的 socket。打印的端口随操作系统分配而变化。[RFC 9112 §9.6](https://www.rfc-editor.org/rfc/rfc9112.html#section-9.6)

## 1.8 · 下载后解压了 6656 字节，为什么 Content-Length 只有 64？

`Accept-Encoding` 声明客户端接受的内容编码，`identity` 表示未编码的原始形式。服务器选用 gzip 时，`Content-Encoding: gzip` 告知客户端如何还原内容，`Content-Type` 仍可为 `text/plain`。本实验用同一个 URI 返回两种形式，均带 `Vary: Accept-Encoding`，让缓存按请求的编码偏好区分响应。[RFC 9110 §8.4](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.4) · [§12.5.3](https://www.rfc-editor.org/rfc/rfc9110.html#section-12.5.3) · [§12.5.5](https://www.rfc-editor.org/rfc/rfc9110.html#section-12.5.5)

```sh
python labs/http_basics.py encoding
```

| 请求头 | 响应中的 Content-Encoding | Content-Length 实测值 | 客户端还原的内容 |
| --- | --- | --- | --- |
| `Accept-Encoding: identity` | 省略 | 6656 字节 | 512 行 `status=ready` |
| `Accept-Encoding: gzip` | `gzip` | 64 字节 | 同样的 512 行，共 6656 字节 |

此处 `Content-Length` 计算实际发送的内容字节，gzip 的具体大小可随压缩实现变化。对照第 1.6 节，`chunked` 负责一跳 HTTP/1.1 消息的定界。同一响应可以先压缩表示，再将压缩后的字节分块传输。此时接收方先去掉块边界，再按 `Content-Encoding` 解压。第 1.6 节展示独立的分块步骤，本节单独观察内容编码。[RFC 9110 §8.6](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.6) · [RFC 9112 §7.1](https://www.rfc-editor.org/rfc/rfc9112.html#section-7.1)

## 合上笔记后自测

1. 网关在一次创建订单的 POST 后超时。仅根据超时能断定订单创建失败吗？用 `methods` 中的两条 `Location` 解释重试风险。
2. 客户端看见 `Content-Length: 13`，但没有读到响应体。用 `framing` 指出必须先确认的请求方法。
3. 接口报 406、405、415 时，应分别检查哪个头部或哪次请求？用 `negotiation` 和 `status` 找到现场证据。

[返回目录](../README.md) · [下一章：缓存与条件请求](02-cache.md)
