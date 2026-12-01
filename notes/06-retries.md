# 06 · 综合练习：创建任务时连接断了，要不要重试？

后台要创建一项导出任务。请求已经发出，连接在客户端读到状态行前关闭。此时没有 HTTP 状态码，调用方也无法单凭断线判断服务端是否已提交。先猜一猜：重发相同请求后，任务表里会有几条记录？

从仓库根目录运行以下命令。实验启动本地 HTTP/1.1 服务和临时 SQLite 数据库，在**第一次写事务提交之后、发送任何响应字节之前**主动关闭连接。脚本用独立的 GET 核对已提交记录，再显式重发一次。两种方法各从空数据库开始。[实验源码](../labs/retries.py)

```sh
python labs/retries.py
```

## 1. POST 到集合，由服务端分配资源 ID

单独运行 `python labs/retries.py post`。两次请求都是 `POST /jobs`，正文都是 `export`。该端点把每一次 POST 定义为创建一项新任务。

```text
POST /jobs: response=lost  committed_ids=[1]
retry: status=201  committed_ids=[1, 2]  rows=2
```

第一项任务已入库，客户端却没有收到创建成功的确认。第二次 POST 又成功创建了任务，服务端为它分配 ID 2。即便请求字节完全相同，列表中也留下了两项待执行的导出。RFC 9110 建议客户端仅在知道具体操作有幂等语义，或能确定第一次请求没有执行时，才自动重试这类非幂等方法。[RFC 9110 §9.2.2 幂等方法与重试](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.2) · [§9.3.3 POST](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.3.3)

## 2. PUT 到已知的任务 URI，重发同一份表示

单独运行 `python labs/retries.py put`。客户端在首次发送前就确定资源路径 `/jobs/42`。重试时沿用该路径和原正文。

```text
PUT /jobs/42: response=lost  committed_ids=[42]
retry: status=204  committed_ids=[42]  rows=1
```

第一次 PUT 创建 ID 42 对应的资源。第二次 PUT 把同一资源设置为相同内容，服务端以 `204` 表示更新成功。幂等描述多次相同请求对目标资源的预期效果；各次响应状态可以不同。实验以主键约束保证 URI 对应唯一记录，并在同一个写事务中检查存在性和写入。[RFC 9110 §9.3.4 PUT](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.3.4) · [§9.2.2 幂等方法](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.2)

**设计题**　如果接口必须保留 `POST /jobs`，如何让同一项导出可以重试？

一种应用层约定是让客户端为一次业务操作生成操作 ID，所有重试复用这个 ID。服务端对“调用方、操作 ID”设置唯一约束，将操作记录与创建任务放进同一事务。重复请求命中已有记录时，可返回已创建任务的位置。对同一 ID 携带不同参数的情形，接口应明确冲突处理方式。这是双方为该端点实现的重试契约，通用 HTTP 客户端仍按 POST 的标准语义判断。若还要防止不同编辑者互相覆盖，同一 URI 上可以另设版本条件，配套实验是 [If-Match 与 412](02-cache.md#5-条件写入用强-etag-避免覆盖他人的更新)。

[返回复习目录](../README.md)
