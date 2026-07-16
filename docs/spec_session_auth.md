# 用户登录与会话认证

## 目标

前端身份由用户名和密码登录产生的 HttpOnly 会话 Cookie 决定，不再要求操作员在系统设置中粘贴 API Key。现有 `ActorContext`、租户绑定、角色和 scope 校验保持不变。

## 配置

`APP_USERS_JSON` 保存用户元数据和 PBKDF2 密码摘要，不保存明文密码：

```json
[
  {
    "username": "local-admin",
    "actor_id": "local-admin",
    "tenant_id": "default",
    "roles": ["system_admin"],
    "scopes": ["*"],
    "password_hash": "pbkdf2_sha256:600000:<salt>:<digest>",
    "enabled": true
  }
]
```

`APP_SESSION_SECRET_FILE` 指向仅服务端可读的会话签名密钥。会话内容只包含用户名和过期时间，签名采用 HMAC-SHA256，默认有效期 8 小时。生产环境缺少用户配置或会话密钥时启动失败。

## HTTP 契约

- `POST /auth/login`：JSON `{ "username": "...", "password": "..." }`，成功后设置 `contract_agent_session` HttpOnly、SameSite=Lax Cookie，并返回当前身份能力。
- `GET /auth/me`：从 Cookie 读取当前用户，返回 `ActorContext` 的前端能力投影；未登录返回 401。
- `POST /auth/logout`：删除会话 Cookie，返回 `{ "ok": true }`。

登录失败统一返回“用户名或密码错误”，不区分用户不存在、停用或密码错误。Cookie 不通过 JavaScript 读取，前端请求使用 `credentials: include`。API Key 仅保留给受控自动化和迁移期集成客户端，不再出现在前端界面。

## 前端行为

未登录时仅显示登录界面和系统设置；登录成功后根据 `/auth/me` 的 capability 显示导航。系统设置展示当前用户、租户和角色，并提供退出登录。切换身份等价于退出后使用另一用户凭证登录。
