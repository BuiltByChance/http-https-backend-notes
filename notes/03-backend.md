# 03 · 从浏览器到网关，追踪一次 API 请求

前端同事说“接口返回 200，但页面报错”，网关日志里又有一个 204。先问三个问题：由谁发起请求？读到的是哪一跳的响应？哪一层决定把数据交给调用方？下面的实验分别观察浏览器、API 服务和反向代理。

## 3.1 服务端怎样认出下一次请求？

```sh
python labs/web.py cookies
```

实验先访问 `/lab/session/me`，然后 POST 到 `/lab/session/start`。服务端签发一个仅在本次实验有效的会话标识，并用 `Set-Cookie` 指定属性。客户端保存它，在匹配路径的下一次请求中用 `Cookie` 字段带回标识。服务端据此查到身份。试着先预测三个读取结果。[RFC 6265 §4.1 服务端签发](https://datatracker.ietf.org/doc/html/rfc6265#section-4.1) · [§5.4 客户端发送](https://datatracker.ietf.org/doc/html/rfc6265#section-5.4)

| 观测点 | 结果 | 解释 |
| --- | --- | --- |
| 会话开始前，GET `/lab/session/me` | `guest` | 客户端还没有会话标识 |
| 会话开始后，再读同一路径 | `member` | 请求路径匹配 `Path=/lab/session`，客户端带回 Cookie |
| 同一客户端 GET `/other/me` | `guest` | 目标路径超出了该 Cookie 的发送范围 |

要直接观察 `HttpOnly`，运行下面的命令，打开打印的网址。页面本身位于匹配的路径内。打开浏览器开发者工具的网络面板并刷新，在 `/lab/session/me` 的请求里可以看到 Cookie，页面用 `document.cookie` 读取该会话标识时结果为 `false`。这个标志限制脚本直接读取 Cookie，脚本发出的匹配请求依然可以携带它。演示结束后在终端按 Ctrl+C。[RFC 6265 §4.1.2.6 HttpOnly](https://datatracker.ietf.org/doc/html/rfc6265#section-4.1.2.6) · [页面源码](../labs/browser.html)

```sh
python labs/web.py --browser
```

## 3.2 为什么命令行收到 200，浏览器里的 fetch 却失败？

对普通 HTTP(S) URL，源由协议、主机、端口共同确定。上面的页面和 API 都在 `127.0.0.1`，端口各不相同，因此属于两个源。浏览器依照 CORS 决定能否向发起请求的脚本共享跨源响应。有些请求还要先用 `OPTIONS` 预检，询问服务端是否允许指定方法和请求字段。[HTML Standard · Origins](https://html.spec.whatwg.org/multipage/browsers.html#origin) · [Fetch Standard · CORS protocol](https://fetch.spec.whatwg.org/#http-cors-protocol)

```sh
python labs/web.py cors
python labs/web.py --browser
```

第一条命令用普通 HTTP 客户端核对两端的协议字段。第二条命令提供真实浏览器实验，在网络面板按路径查看以下三组交换。

| 页面发起的请求 | 网络面板中的顺序 | JavaScript 观察 |
| --- | --- | --- |
| `PUT /cors/allow`，带 `X-Lab-Mode` | `OPTIONS 204` 后出现 `PUT 200` | 读到 `accepted` |
| 同样的 PUT 指向 `/cors/deny` | `OPTIONS 403`，浏览器在预检处停止 | `fetch` 抛出 `TypeError` |
| 普通 `GET /cors/hidden` | GET 已抵达，服务端返回 200，缺少 `Access-Control-Allow-Origin` | 浏览器拒绝向脚本提供响应 |

第一组的预检请求带 `Origin`、`Access-Control-Request-Method: PUT` 和 `Access-Control-Request-Headers: x-lab-mode`。服务端核对白名单，再声明允许的方法和字段。此处页面选择 `credentials: "include"`，预检响应和实际响应都给出精确的页面源以及 `Access-Control-Allow-Credentials: true`。这种模式不能使用通配来源 `*`。服务端按来访源决定是否共享时，同时返回 `Vary: Origin`，让缓存区分不同来源的响应。第三组说明 API 仍需自行决定调用者有无权限。[Fetch Standard · Credentials](https://fetch.spec.whatwg.org/#cors-protocol-and-credentials) · [CORS 与缓存](https://fetch.spec.whatwg.org/#cors-protocol-and-http-caches)

## 3.3 同一个受保护端点，为什么先返回 401，再返回 403？

```sh
python labs/auth.py bearer
```

本实验使用仓库首页的完整依赖，建立通过证书校验的 HTTPS 连接。程序在内存里签发两种随机演示令牌，再对同一个 `GET /reports` 发起四次请求。生产资源服务器收到 Bearer 凭据后也需要分别核验令牌有效性与访问权限。[RFC 6750 §2.1 Authorization](https://datatracker.ietf.org/doc/html/rfc6750#section-2.1) · [§5.2 传输与令牌保护](https://datatracker.ietf.org/doc/html/rfc6750#section-5.2) · [实验源码](../labs/auth.py)

| 客户端携带的凭据 | 响应 | 下一步 |
| --- | --- | --- |
| 无令牌 | `401`，`WWW-Authenticate: Bearer realm="reports"` | 按挑战获取适合该资源的凭据 |
| 未签发的令牌 | `401`，挑战包含 `invalid_token` | 检查令牌有效性 |
| 有效令牌，缺少读取权限 | `403`，挑战包含 `insufficient_scope` 和 `scope="reports.read"` | 检查授权范围 |
| 有效令牌，含读取权限 | `200`，正文为 `report` | 可以读取报告 |

排查时先核对状态码，再读 `WWW-Authenticate`。同一枚缺少权限的令牌反复重试，访问条件依然没有变化。[RFC 6750 §3.1 Bearer 错误](https://datatracker.ietf.org/doc/html/rfc6750#section-3.1) · [RFC 9110 §11.6.1 认证挑战](https://datatracker.ietf.org/doc/html/rfc9110#section-11.6.1)

## 3.4 反向代理转发时，哪些字段还能到达上游？

```sh
python labs/web.py proxy
```

客户端向本地网关发 GET，网关另开连接请求上游的 `/inspect`。两次都带 `Accept-Language: zh` 和 `X-Lab-Note: trace`，第二次额外发送 `Connection: X-Lab-Note`。这个字段把 `X-Lab-Note` 声明为只在当前连接上生效，代理转发前应移除它以及收到的 `Connection`。上游回显的语言两次均为 `zh`，备注由 `trace` 变为 `null`。[RFC 9110 §7.6.1 Connection](https://datatracker.ietf.org/doc/html/rfc9110#section-7.6.1)

再看上游返回的 JSON。其 `Host` 指向实验选定的上游端口，`Via: 1.1 lab-gateway` 标记中间接收方及其收到请求的协议版本。网关还根据自身看到的连接写入 `Forwarded: for=127.0.0.1;proto=http`。生产中若入口终止 TLS，这个 `proto` 可以记录客户端访问入口时使用的 HTTPS。要依据它生成外部 URL，应用需要先确认哪些入口有权写入转发信息。[RFC 9110 §7.6.3 Via](https://datatracker.ietf.org/doc/html/rfc9110#section-7.6.3) · [RFC 7239 §5.4 proto](https://datatracker.ietf.org/doc/html/rfc7239#section-5.4) · [§8.1 字段可信性](https://datatracker.ietf.org/doc/html/rfc7239#section-8.1)

## 3.5 是上游报错，还是网关等不到上游？

```sh
python labs/web.py gateway
```

| 上游行为 | 客户端看到的状态 | 谁生成了状态码 |
| --- | --- | --- |
| 上游响应 `404` | `404` | 上游，网关转交了有效响应 |
| 上游接受连接，然后在发送响应前关闭 | `502 Bad Gateway` | 网关，未能取得有效的上游响应 |
| 上游保持连接，超过网关的读取时限 | `504 Gateway Timeout` | 网关，等待上游响应超时 |

这里的超时时限由实验网关配置为 1 秒。诊断线上超时时，要定位哪一跳触发了时限，记录该跳连接与读取阶段的耗时。若上游正在执行写入，仅凭网关返回 504 无法判断写入结果；第六章通过实际提交后的断线来验证这件事。[RFC 9110 §15.6.3 502](https://datatracker.ietf.org/doc/html/rfc9110#section-15.6.3) · [§15.6.5 504](https://datatracker.ietf.org/doc/html/rfc9110#section-15.6.5) · [网关源码](../labs/web.py)

## 合上笔记后自测

1. 页面拿不到跨源 GET 的正文时，怎样用网络面板判断请求是否已抵达服务端？重跑 `--browser` 的后两组请求。
2. 同一地址返回 401 或 403 时，哪条响应字段能帮助区分“凭据失效”和“权限不足”？重跑 `bearer`。
3. 上游没收到客户端设置的备注时，应该检查客户端到网关这一跳的哪个字段？重跑 `proxy`。

[返回目录](../README.md) · [下一章：HTTPS 与 TLS](04-https.md)
