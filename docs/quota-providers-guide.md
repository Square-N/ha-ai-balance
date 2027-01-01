# 套餐余量提供商权限配置指南

本集成目前支持两家**套餐余量型**提供商：**阿里云百炼 Token Plan** 与 **火山方舟 Agent Plan（个人版）**。两者均需使用云平台子账号的 **AccessKey（AK/SK）** 查询用量，不能使用模型推理 API Key。

---

## 一、阿里云百炼 Token Plan

百炼 Token Plan 的权限分为 **阿里云 RAM 侧** 与 **百炼控制台业务空间侧** 两部分，缺一不可。

### 1. 创建 RAM 用户与 AccessKey

如已有同主账号下的可用 RAM 用户与 AccessKey，可跳过本步，直接进入第 2 步补齐权限。

1. 登录阿里云控制台，点击右上角头像 → **访问控制 RAM** → **身份管理** → **用户** → **创建用户**。
2. 勾选 **使用永久 AccessKey 访问**（OpenAPI 调用）。
3. 创建完成后，进入该用户详情页 → **凭证管理** → **创建 AccessKey**（使用场景选「本地开发」），记录 **AccessKey ID** 与 **AccessKey Secret**。

### 2. RAM 侧授权

需要为该 RAM 用户同时授予 **系统策略** 与 **自定义策略**：

1. **添加系统策略**：进入 **RAM 用户 → 权限管理 → 新增授权**，添加以下系统策略：
   - `AliyunTokenPlanReadOnlyAccess`（Token Plan 只读权限）
   - `AliyunBSSReadOnlyAccess`（费用中心只读权限；若已配置 BSS 余额条目通常已授权）
2. **创建并授予自定义策略**：`modelstudio:GenerateCLIAccessToken` 不在上述系统策略中，需在 **访问控制 RAM → 权限管理 → 权限策略 → 创建权限策略**（脚本编辑）新建以下策略，并授权给该 RAM 用户（仅创建策略而不授权给用户不会生效）：

```json
{
  "Version": "1",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "modelstudio:GenerateCLIAccessToken",
      "Resource": "*"
    }
  ]
}
```

### 3. 百炼控制台业务空间授权

该权限与 RAM 相互独立，同样需要配置。

1. 使用**主账号**登录阿里云百炼控制台（北京地域）。
2. 进入 **账号管理 → 权限管理**（部分版本位于「全局管理」下），确认当前选中的是 **默认业务空间**。
3. 若列表中没有刚才新建的 RAM 用户，点击 **添加用户** 并选择该 RAM 用户。
4. 找到该用户 → **编辑权限** → 切换到 **应用** 页签 → 勾选 **智能体-操作**。
5. 确定保存。

### 4. 在 Home Assistant 中添加条目

前往 **设置 → 设备与服务 → 添加集成 → AI Balance → 百炼 Token Plan**：

| 字段 | 说明 |
| --- | --- |
| **AccessKey ID / AccessKey Secret** | 上述 RAM 用户的永久 AccessKey |
| **站点** | 默认「中国站 · 华北2（北京）」，需与套餐归属站点一致 |
| **账户备注（可选）** | 多账户时用于区分设备与实体名称 |

> 目前仅在 **中国站 · 华北2（北京）** 实测验证；中国站（新加坡）与国际站（新加坡）已在代码中支持，但暂未实测。

### 5. 常见报错排查

| 报错信息 | 原因与处理方式 |
| --- | --- |
| `NoPermission`（`AuthAction: modelstudio:GenerateCLIAccessToken`） | RAM 缺少自定义策略，或自定义策略未授权给该 RAM 用户 |
| `BailianGateway.Team.NotAuthorised` | 百炼控制台对应业务空间未添加该 RAM 用户，或未勾选「智能体-操作」权限 |
| `InvalidAccessKeyId*` / `SignatureDoesNotMatch` | AccessKey ID/Secret 无效或已被禁用，请在集成的「重新认证」流程中更新凭据 |
| `ConsoleNeedLogin` | 临时控制台 Token 过期；集成会自动重新签发并重试一次。若持续出现，请检查 AK 权限是否被变更 |

> 本集成复用百炼官方 `bl` CLI 使用的控制台网关（非公开接口），实体属性会标注 `unofficial_api: true`，若官方控制台改版可能导致接口失效。

---

## 二、火山方舟 Agent Plan（个人版）

火山方舟 Agent Plan 通过火山引擎管控面官方 OpenAPI（V4 签名，调用 `GetAFPUsage` 与 `GetPersonalPlan`）查询个人版套餐的 AFP 使用率与剩余天数。

### 1. 创建 IAM 用户与 AccessKey

1. 登录火山引擎控制台，点击右上角头像 → **访问控制（IAM）** → **用户管理 → 用户 → 新建用户**。
2. 勾选 **使用 AccessKey 访问**（OpenAPI 调用访问）。
3. 创建完成后保存 **AccessKey ID** 与 **Secret Access Key**（SK 仅创建时显示一次）。

### 2. IAM 侧授权

在用户授权中添加 **`ArkReadOnlyAccess`**（方舟全局只读权限）。纯 API 查询无需授予 `ArkGlobalInitAccess`，也不要授予 `ArkFullAccess` 等过大权限。

### 3. 在 Home Assistant 中添加条目

前往 **设置 → 设备与服务 → 添加集成 → AI Balance → 火山方舟 Agent Plan**：

| 字段 | 说明 |
| --- | --- |
| **AccessKey ID / AccessKey Secret** | 上述 IAM 子用户的 AccessKey |
| **账户备注（可选）** | 多账户时用于区分设备与实体名称 |

> 目前仅支持**个人版** Agent Plan 套餐；企业版席位需 `GetSeatAFPUsage` 等接口，暂未支持。

### 4. 常见报错排查

| 报错信息 | 原因与处理方式 |
| --- | --- |
| `AccessDenied` / `UnauthorizedOperation` / `NoPermission` / `Forbidden` | IAM 用户未授予 `ArkReadOnlyAccess` 或缺少 `ark:GetAFPUsage` 权限 |
| `InvalidAccessKey` / `InvalidAccessKeyId` / `SignatureDoesNotMatch` / `AccessKeyDisabled` | AccessKey ID/Secret 填写有误或已被禁用，请在集成的「重新认证」流程中更新凭据 |
| 仅有 4 个使用率传感器，缺少「剩余天数」 | `GetPersonalPlan` 返回未订购/已回收或权限不足时会自动降级跳过套餐信息，请检查账号套餐状态或补齐 `ark:GetPersonalPlan` 权限 |
