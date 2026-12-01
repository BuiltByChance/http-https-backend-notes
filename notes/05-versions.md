# 05 · 同一组 HTTP 语义怎样跑在三个版本上？

后端收到的仍然是方法、目标、字段和可选内容。变化主要发生在报文编码、一次连接如何承载多个请求，以及某个字节迟到时谁必须等待。[HTTP 语义](https://www.rfc-editor.org/rfc/rfc9110.html#section-3.4)

| 从客户端观察一条连接 | HTTP/1.1 | HTTP/2 | HTTP/3 |
| --- | --- | --- | --- |
| 本章的协议栈 | HTTP/1.1 → TLS → TCP | HTTP/2 → TLS → TCP | HTTP/3 → QUIC → UDP，QUIC 使用 TLS 1.3 握手 |
| 如何识别请求、响应 | 文本起始行、字段和消息边界 | 二进制帧携带流 ID，伪首部表达方法等控制数据 | HTTP 帧位于对应 QUIC 流中，也使用伪首部 |
| 一条连接的并发 | 流水线响应按请求顺序返回 | 不同 HTTP 流可交错，共享一条有序 TCP 字节流 | 每个请求使用独立的双向 QUIC 流，每个流内部有序 |
| 字段压缩 | HTTP/1.1 报文本身以文本传字段 | HPACK | QPACK |

下面的命令均在仓库根目录运行。先按[上一章](04-https.md)安装一次传输实验依赖。

## 5.1 HTTP/1.1 怎样在同一条连接上对应两个响应？

```sh
python labs/transport/run.py h1
```

客户端一次写入两个完整的 GET，请求目标依次为 `/first` 和 `/second`，然后才开始读。服务端把请求目标作为响应正文。客户端使用每条响应的 `Content-Length` 划定正文边界，读到 `/first -> /second`。HTTP/1.1 管道化允许多个请求先行发送，服务端必须按请求顺序发回相应的最终响应。实践中常用连接池连接到同一后端，连接复用和管道化是两个独立决定。[持久连接与流水线](https://www.rfc-editor.org/rfc/rfc9112.html#section-9.3) · [消息体长度](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3)

## 5.2 HTTP/2 怎样让后发的请求先完成？

```sh
python labs/transport/run.py h2
```

客户端通过 ALPN 选择 `h2`，在流 1 发送 `POST /slow` 的 HEADERS 并保留请求体未结束，然后在流 3 发送完整的 `GET /fast`。服务端在各自的流上响应。客户端读完流 3 的 200 后才发送流 1 的最后一个 DATA 帧。预期为 `finished=3:/fast -> 1:/slow`，同一 TCP 连接中有两个请求同时在途。[HTTP/2 流与多路复用](https://www.rfc-editor.org/rfc/rfc9113.html#section-5) · [帧的定义](https://www.rfc-editor.org/rfc/rfc9113.html#section-6)

在实验代码中，`:method`、`:scheme`、`:authority` 和 `:path` 对应请求控制数据，响应的 `:status` 对应结果，DATA 负责正文。流 ID 决定一段数据属于哪个请求，END_STREAM 标记发送方的这一侧已经结束。业务上某个请求尚未结束，其他流可以继续；如果是底层 TCP 字节出现缺口，接收方必须等待缺口补齐，后续字节才可依次交付给 HTTP/2。[HTTP/2 消息交换](https://www.rfc-editor.org/rfc/rfc9113.html#section-8.1) · [TCP 队头阻塞的背景](https://www.rfc-editor.org/rfc/rfc9114.html#section-1)

## 5.3 HTTP/3 把有序交付放在哪一层？

```sh
python labs/transport/run.py h3
```

第一行来自一次真实的回环 UDP 连接。QUIC 完成经过证书验证的握手，ALPN 结果为 `h3`。同样保留一个 POST 的请求体，在另一个流发送 GET；读到 `finished=4:/fast -> 0:/slow`。0 和 4 都是客户端发起的双向 QUIC 流。QUIC 自己实现可靠交付、重传与流量控制，TLS 握手消息装入 CRYPTO 帧，QUIC 对数据包实施保护。[HTTP/3 请求流](https://www.rfc-editor.org/rfc/rfc9114.html#section-6.1) · [QUIC 流标识](https://www.rfc-editor.org/rfc/rfc9000.html#section-2.1) · [QUIC 如何使用 TLS](https://www.rfc-editor.org/rfc/rfc9001.html#section-4.1.3)

第二行来自独立的内存实验。它把乱序帧交给实现库中的两个 QUIC 接收缓冲区，避免依赖操作系统恰好丢包。

| 到达的帧 | 接收应用此刻得到什么 |
| --- | --- |
| 流 0，偏移 1，字节 B | 流 0 等待偏移 0 |
| 流 4，偏移 0，字节 X | 流 4 立即交付 X |
| 流 0，偏移 0，字节 A | 流 0 按顺序交付 AB |

因此，“一个 QUIC 流出现数据缺口”与“整条连接停止交付”有不同的可观察结果。各流仍共享连接级流量控制、拥塞控制等资源，HTTP/3 的字段解码也可能有依赖，见下一节。[QUIC 有序交付](https://www.rfc-editor.org/rfc/rfc9000.html#section-2.2) · [连接与流的流量控制](https://www.rfc-editor.org/rfc/rfc9000.html#section-4)

## 5.4 为什么 HTTP/3 使用 QPACK？

```sh
python labs/transport/run.py compression
```

把包含 `:method: GET`、`:path: /catalog`、`x-locale: zh-CN` 的同一组字段编码两次，每次解码后逐字段核对。以下数值是当前固定版本和这组输入的结果：

| 编码方式 | 首次字段块 | 第二次字段块 | 同时观察到什么 |
| --- | ---: | ---: | --- |
| HPACK | 23 B | 3 B | 同一个编码、解码上下文按顺序复用已知字段 |
| QPACK | 24 B | 5 B | 第二次另有 21 B 的编码器流指令 |

HPACK 的动态表随有序接收的字段块更新。QPACK 把更新动态表的指令放在单向编码器流上，请求流上的字段块可以引用这些表项。实验故意先交付第二个字段块，解码器报告 `waited=True`；随后交付 21 字节指令，解码立即完成。这解释了 QUIC 流彼此独立时，某个字段块仍可能等待表项的原因。表中只量字段编码，协议帧、正文和网络开销都没有计入。[HPACK 压缩过程](https://www.rfc-editor.org/rfc/rfc7541.html#section-2) · [QPACK 阻塞流](https://www.rfc-editor.org/rfc/rfc9204.html#section-2.1.2) · [QPACK 编码器与解码器流](https://www.rfc-editor.org/rfc/rfc9204.html#section-4.2)

**合上笔记再答。** 为什么 h2 实验中的流 3 可以先完成，而 TCP 丢包仍可能同时影响多个 HTTP/2 流？HTTP/3 的相同实验可以直接证明哪些结论？分别指出真实请求的完成顺序、乱序帧的交付顺序、字段依赖三个观测量。

[返回目录](../README.md) · [下一章：提交后断线的重试](06-retries.md)
