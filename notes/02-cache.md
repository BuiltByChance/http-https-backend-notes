# 02 · 缓存、条件请求与断点续传

一次 GET 得到 `200`，可能是源站刚发了正文，也可能是 CDN 用库存副本回答了请求。复习时从三个角度还原这次交换：**谁保存副本、何时需要回源、回源时需要传多少字节**。

从仓库根目录运行 `python labs/cache.py` 可依次执行六个实验。每个实验各自启动临时的 HTTP/1.1 源站并在结束时关闭。前三个实验用进程内缓存模型代表 CDN 或浏览器，所有回源请求都经过本地 TCP。为观察过期边界，缓存和源站共用由脚本推进的时钟。模型只处理演示用的 GET、字段与资源。[实验源码](../labs/cache.py)

## 1. 新鲜度决定本次读取是否需要回源

一条公开新闻响应带有 `Cache-Control: public, max-age=60, s-maxage=3`。共享缓存按 `s-maxage` 得到 3 秒寿命。年龄小于寿命时，该副本仍新鲜。年龄等于寿命时，它已经过期。实际部署中，响应年龄还包括前序缓存报告的年龄与传输耗时，不能简单地从本机插入缓存的时刻起算。[RFC 9111 §4.2.1 新鲜寿命](https://www.rfc-editor.org/rfc/rfc9111.html#section-4.2.1) · [§4.2.3 年龄](https://www.rfc-editor.org/rfc/rfc9111.html#section-4.2.3) · [§5.2.2.10 s-maxage](https://www.rfc-editor.org/rfc/rfc9111.html#section-5.2.2.10)

```sh
python labs/cache.py freshness
```

| 模型时间 | 缓存的动作 | 源站累计请求数 | 下游看到的响应 |
| --- | --- | ---: | --- |
| 0 秒 | 首次读取，保存 `200` | 1 | `200` 与正文 `edition 1` |
| 2 秒 | `HIT`，直接使用副本 | 1 | `200`，`Age: 2` |
| 3 秒 | 携带 ETag 回源，源站答 `304` | 2 | `200`，正文仍为 `edition 1` |

第三行有两段 HTTP 语义。缓存用条件 GET 验证版本，源站用没有正文的 `304` 确认可以沿用库存表示。下游发的是普通 GET，因此缓存更新元数据后交付完整的 `200`。排查“命中率高但回源多”时，要区分直接复用和带验证的复用。[RFC 9111 §4.3.3 处理验证响应](https://www.rfc-editor.org/rfc/rfc9111.html#section-4.3.3) · [§4.3.4 更新副本](https://www.rfc-editor.org/rfc/rfc9111.html#section-4.3.4)

## 2. Cache-Control 分别约束存储与复用

```sh
python labs/cache.py policies
```

每组连续读取同一个 URL 两次，期间时间保持不变。`stored` 是第二次请求结束后这条响应占用的缓存条目数。表中指令均为**响应指令**，`no-cache` 和 `private` 采用不带参数的形式。

| 源站返回的 Cache-Control | 共享缓存的结果 | 单用户私有缓存的结果 | 典型用途 |
| --- | --- | --- | --- |
| `no-cache, max-age=60` | 保存，第二次回源得到 `304` | 同左 | 可保留正文，每次展示前都需确认当前版本 |
| `no-store` | 两次回源取正文，`stored=0` | 同左 | 要求缓存避免保存本次交换 |
| `private, max-age=60` | 两次回源取正文，`stored=0` | 第二次 `HIT`，`stored=1` | 用户资料仅供该用户的缓存复用 |

例如，后台决定让浏览器保存个人资料一分钟时，可以从第三行开始设计。如果服务端还要求每次读取前核对版本，需另行表达验证要求。[RFC 9111 §5.2.2.4 no-cache](https://www.rfc-editor.org/rfc/rfc9111.html#section-5.2.2.4) · [§5.2.2.5 no-store](https://www.rfc-editor.org/rfc/rfc9111.html#section-5.2.2.5) · [§5.2.2.7 private](https://www.rfc-editor.org/rfc/rfc9111.html#section-5.2.2.7)

## 3. Vary 让同一 URL 的多个表示可以正确复用

`/greeting` 根据 `Accept-Language` 选择正文。源站在两种语言的响应中都发送 `Vary: Accept-Language`。缓存检查方法和目标 URI 后，还要匹配最初请求的语言字段，才能直接复用对应表示。[RFC 9110 §12.5.5 Vary](https://www.rfc-editor.org/rfc/rfc9110.html#section-12.5.5) · [RFC 9111 §4.1 选择缓存键](https://www.rfc-editor.org/rfc/rfc9111.html#section-4.1)

```sh
python labs/cache.py vary
```

```text
en  MISS  hello  origin_calls=1
fr  MISS  bonjour  origin_calls=2
en  HIT  hello  origin_calls=2
```

第二次请求在英文副本仍新鲜时到达，缓存仍然回源取得法文版。第三次请求直接复用英文版。由此可以排查“内容语言串了”的问题：先比较各语言响应的 `Vary`，再检查 CDN 实际使用的缓存键。

## 4. 条件读取用验证器判断正文是否已经变化

源站给草稿返回 `ETag: "v1"` 与 `Last-Modified`。ETag 是由源站生成的表示标识。客户端把标签或修改日期带回，源站据此决定本次 GET 是否需要返回正文。[RFC 9110 §8.8.2 Last-Modified](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.8.2) · [§8.8.3 ETag](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.8.3)

```sh
python labs/cache.py validators
```

| 条件 GET 带回的字段 | 预期 | 原因 |
| --- | --- | --- |
| `If-None-Match: W/"v1"` | `304`，0 字节正文 | 读取验证采用弱比较，标签中的不透明值相同 |
| `If-Modified-Since: Wed, 01 Jan 2025 00:00:00 GMT` | `304`，0 字节正文 | 该值取自先前响应，此后草稿没有修改 |
| `If-None-Match: "other"` 并带上同一日期 | `200`，5 字节正文 `draft` | 出现 `If-None-Match` 时忽略日期条件，当前标签与 `"other"` 不匹配 |

排查“两个条件得出相反结论”时，先看请求是否含有实体标签条件。日期的精度是秒，同一秒内可以发生多次修改。源站可以使用随内容修订的版本号生成强 ETag。[RFC 9110 §13.1.2 If-None-Match](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.2) · [§13.1.3 If-Modified-Since](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.3) · [§15.4.5 304](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.4.5)

## 5. 条件写入用强 ETag 避免覆盖他人的更新

Alice 和 Bob 同时开始编辑一份草稿，两人都读到了 `"v1"`。各自的 PUT 在保存时携带读取时的版本。服务端应将比较版本和写入作为一个原子操作，例如把版本加入数据库更新语句的 WHERE 条件，并检查实际更新的行数。[RFC 9110 §13.1.1 If-Match](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.1)

```sh
python labs/cache.py updates
```

```text
PUT alice  If-Match="v1" -> 204
PUT bob  If-Match="v1" -> 412
PUT bob  If-Match=W/"v2" -> 412
GET -> alice  ETag="v2"
```

第一次保存把版本推进到 `"v2"`。Bob 用旧标签保存时得到 `412 Precondition Failed`，他可以重新读取当前版本并合并自己的修改。第三次刻意带弱标签；写入前提采用强比较，所以它也会失败。最后一次 GET 检查两种失败路径都保留了 Alice 的修改。[RFC 9110 §8.8.3.2 强比较与弱比较](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.8.3.2) · [§15.5.13 412](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.5.13)

## 6. 断点续传先验证文件版本，再解释字节偏移

客户端保存了下载时的强 ETag，恢复时用 `Range` 指定缺失部分，用 `If-Range` 确认之前的字节仍属于当前版本。实验源站支持单段字节范围，示例文件为 ASCII 字节串 `0123456789`。字节索引从 0 开始，两个端点都算在区间内。[RFC 9110 §14.1.2 字节范围](https://www.rfc-editor.org/rfc/rfc9110.html#section-14.1.2) · [§13.1.5 If-Range](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.5)

```sh
python labs/cache.py ranges
```

| Range | If-Range | 预期观察 | 下载端如何处理 |
| --- | --- | --- | --- |
| `bytes=3-5` | 当前强标签 `"file-1"` | `206`，`Content-Range: bytes 3-5/10`，正文为 `345` | 核对区间后写入对应偏移 |
| `bytes=10-` | 当前强标签 | `416`，`Content-Range: bytes */10` | 有效偏移到 9 为止，按当前长度检查本地进度 |
| `bytes=3-5` | 旧标签 `"file-0"` | `200`，收到完整的 10 字节 | 用这份完整内容替换旧文件 |

处理下载响应时先按状态码分支。即使请求里写了 `Range`，服务端也可能忽略范围并发送完整表示。把这样的 `200` 直接追加到已有文件会重复写入字节。[RFC 9110 §14.2 Range](https://www.rfc-editor.org/rfc/rfc9110.html#section-14.2) · [§14.4 Content-Range](https://www.rfc-editor.org/rfc/rfc9110.html#section-14.4)

## 合上笔记自测

1. 新闻缓存存满 3 秒时，下游仍会得到正文吗？从哪一跳发出？用 `freshness` 的累计回源次数和状态码验证。
2. 私有缓存读取个人资料和收据各两次，哪一种只访问源站一次？用 `policies` 的第五、六行对照。
3. 为什么弱标签可以得到 `304`，却无法用来更新同一版本？比较 `validators` 和 `updates`。
4. 客户端要求第 3 至第 5 字节，实际收到了 10 字节，应如何写文件？在 `ranges` 中找出对应场景。

[返回目录](../README.md) · [下一章：浏览器、认证与反向代理](03-backend.md)
