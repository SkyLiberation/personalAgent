# ADR 0059 · Web 实例以固定所有者鉴权

## 问题与依据

Web 的 API Key 同时决定主体和权限，普通请求也可携带身份字段。未配 Key 时装配跳过认证。浏览器需要独立登录会话，设备间需要查找同一所有者已提交的历史。[问题与现有运行证据](../optimization/to_verify/web-owner-identity.md#1-问题与依据)

## 决定与取舍

Web 组合根要求非空普通 Key，构造固定主体 `personal-agent:owner`。普通与管理 Key 解析为同一主体，权限由凭据决定。认证层在入口校验 Host 和浏览器来源，再验证请求头或 Cookie。会话及启动码仅由当前进程签发、核销，重启失效。HTTPS 入口使用 Secure Cookie。飞书与 CLI 沿用各自的身份来源。

单实例以独立存储服务一位所有者。Conversation 与 Artifact 消费现有完整主体，单字段业务存储使用完整主体键归属 Web 记录，CLI、飞书和独立配置的裸用户 ID 不含分隔符。Journal 是服务端会话摘要与历史的唯一事实源。读取只物化既有提交结果，不另写会话索引。该决定省去多用户目录及凭据映射，代价是多所有者需要独立实例，服务进程重启后需重新登录。

后端配置与 HTTP 调用的迁移使用独立业务存储。[部署与接口契约](../optimization/to_verify/web-owner-identity.md#4-部署与接口契约)

## 验证与退出

正式 Web 在隔离 Postgres 上完成 47 项零模型鉴权检查。使用新 Key 打开同一份 Journal 时，能读到原会话，重复提交返回原 Turn。SF03 定向用例交付 926 页 PDF，结果为 1/1。[鉴权检查](../optimization/to_verify/web-owner-identity.md#后端工程结果) · [正式入口定向结果](../optimization/to_verify/web-owner-identity.md#正式入口定向结果)
