# 04 · HTTPS 从握手到第一条 HTTP 响应

排查一次 HTTPS 访问失败，先确认客户端走到了哪一步。本章使用 TCP 承载 TLS。TCP 建连成功后，TLS 仍可能因证书或协商失败而中断。客户端只有走到 HTTP 层，才有机会收到服务端的 401、403 或 500。下面三个实验用同一个本地服务分别观察握手、身份验证和协议选择。

从仓库根目录运行，使用支持 TLS 1.3 的 Python 3.10+。在当前虚拟环境安装一次依赖。每个案例使用回环地址和随机端口，结束时销毁临时证书目录。客户端只在自己的 TLS 上下文中加载实验根证书。

```sh
python -m pip install -r labs/transport/requirements.txt
python labs/transport/run.py --list
```

## 4.1 哪一步开始可以发送 HTTP 请求？

```sh
python labs/transport/run.py handshake
```

在常规 CPython 构建上，可以看到以下握手消息。方向以客户端为准。最后一行里的密码套件随 TLS 库和平台配置而变化。

```text
write:CLIENT_HELLO → read:SERVER_HELLO → read:ENCRYPTED_EXTENSIONS
→ read:CERTIFICATE → read:CERTIFICATE_VERIFY → read:FINISHED → write:FINISHED
SNI=localhost TLS=TLSv1.3 cipher=TLS_AES_256_GCM_SHA384 ALPN=http/1.1 HTTP=200 body=/ready
```

1. 客户端在 ClientHello 中提出支持的版本、密码套件和密钥交换参数。服务端用 ServerHello 给出选择。这个案例使用 TLS 1.3、临时密钥交换和基于证书的服务器认证。
2. 双方导出握手密钥。服务端随后发送加密的扩展、证书链、CertificateVerify 和 Finished。CertificateVerify 用与叶证书匹配的私钥为握手记录签名。Finished 让对端核对握手记录和派生的密钥。
3. 客户端验证服务端身份与 Finished，发出自己的 Finished。实验此时才发送 `GET /ready`，并检查已解密的 HTTP 状态和正文。应用数据使用会话派生的对称密钥获得机密性和完整性保护。[TLS 1.3 完整握手与消息时序](https://www.rfc-editor.org/rfc/rfc8446.html#section-2) · [认证消息](https://www.rfc-editor.org/rfc/rfc8446.html#section-4.4) · [HTTPS URI](https://www.rfc-editor.org/rfc/rfc9110.html#section-4.2.2)

消息名来自客户端 TLS 实现的诊断回调，因此即使消息在网络上已加密，端点仍能观察到它。其他 Python 实现如果没有该回调，将只输出握手结果。输出中的 `TLS_AES_256_GCM_SHA384` 指定记录保护算法和密钥派生所用的哈希；证书签名算法和密钥交换组分别协商。[TLS 1.3 密码套件](https://www.rfc-editor.org/rfc/rfc8446.html#appendix-B.4)

## 4.2 为什么装了根证书，连接仍可能失败？

```sh
python labs/transport/run.py trust
```

实验即时创建三层证书路径。根 CA 签发中间 CA，中间 CA 签发叶证书，叶证书的 `subjectAltName` 含 `DNS:localhost`。所有请求都连接 `127.0.0.1`。每一行新建客户端 TLS 上下文，独立检查信任锚、服务端发送的链和客户端要访问的名字。

| 客户端信任实验根 | 服务端发送 | 客户端验证的名字 | 预期结果 |
| --- | --- | --- | --- |
| 否 | 叶 + 中间 | localhost | `unknown-root: rejected` |
| 是 | 仅叶 | localhost | `missing-intermediate: rejected` |
| 是 | 叶 + 中间 | other.test | `name-mismatch: rejected` |
| 是 | 叶 + 中间 | localhost | `HTTP=200` |

前两种失败都可能显示 `unable to get local issuer certificate`。诊断时分别确认客户端加载了哪个信任锚，以及服务端实际提供了哪些中间证书。最后两组的证书、网络地址和信任锚完全相同，改变“我打算访问谁”就足以改变验证结果。DNS 名按证书 SAN 中的 DNS-ID 匹配；如果 URL 用 IP 字面量，则需要匹配 IP-ID。[证书路径验证](https://www.rfc-editor.org/rfc/rfc5280.html#section-6) · [TLS 证书列表及顺序](https://www.rfc-editor.org/rfc/rfc8446.html#section-4.4.2) · [服务身份验证](https://www.rfc-editor.org/rfc/rfc9525.html#section-6)

## 4.3 同一个 TCP 端口怎么决定说 HTTP/1.1 还是 HTTP/2？

```sh
python labs/transport/run.py alpn
```

| 客户端提供的 ALPN 列表 | 本例服务端偏好 | TLS 版本 | 最终应用协议 |
| --- | --- | --- | --- |
| http/1.1, h2 | h2, http/1.1 | TLSv1.3 | h2 |
| http/1.1 | h2, http/1.1 | TLSv1.3 | http/1.1 |

SNI 告诉服务器客户端想访问的 DNS 名，可用于选择虚拟主机和证书。4.1 输出的 `SNI=localhost` 来自服务端实际收到的名字。ALPN 决定这条连接随后怎样编码应用数据。TLS 1.3 把服务端选择的 ALPN 放在 EncryptedExtensions 中。先记录 TLS 版本，再记录协商出的 ALPN，才能区分“两端成功建立了 TLS”和“两端成功协商了 HTTP/2”。本例让服务端优先选择 `h2`，第二次握手只提供 `http/1.1`，两次都能成功。[SNI 扩展](https://www.rfc-editor.org/rfc/rfc6066.html#section-3) · [ALPN 选择规则](https://www.rfc-editor.org/rfc/rfc7301.html#section-3.2) · [TLS 1.3 扩展消息位置](https://www.rfc-editor.org/rfc/rfc8446.html#section-4.2)

**合上笔记再答。** 客户端信任根 CA，服务端也发送完整链，为何用 `other.test` 仍然失败？日志里只看到 `TLSv1.3`，还需要哪个字段才能确定 HTTP 版本？分别重跑 `trust` 和 `alpn`，用只改变一个条件的两组输出解释。

[返回目录](../README.md) · [下一章：HTTP 版本与传输](05-versions.md)
