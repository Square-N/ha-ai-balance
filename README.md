# AI Balance for Home Assistant

<p align="center">
  <img src="custom_components/ai_balance/brand/icon.png" alt="AI Balance icon" width="128" />
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/hacs_repository/?owner=Square-N&repository=ha-ai-balance&category=integration"><img src="https://my.home-assistant.io/badges/hacs_repository.svg" alt="Open your Home Assistant instance and open a repository inside the Home Assistant Community Store." /></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Home%20Assistant-2025.8%2B-blue?logo=homeassistant" alt="Home Assistant 2025.8+" />
  <a href="https://github.com/Square-N/ha-ai-balance/releases"><img src="https://img.shields.io/github/v/release/Square-N/ha-ai-balance?include_prereleases" alt="GitHub Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/Square-N/ha-ai-balance" alt="License" /></a>
</p>

在 Home Assistant 中统一监控 **8 家 AI 模型提供商**的账户余额与套餐余量。每个提供商/账户作为独立配置条目运行，轮询与实体完全隔离，内置**简体中文**与 **English** 界面翻译。

<p align="center">
  <img src="docs/images/dashboard-overview.png" alt="AI Balance 仪表盘总览示例" width="520" />
</p>

---

## 支持的提供商

| 提供商 | 监控类型 | 查询接口 / 方式 | 所需凭据 | 单位 / 币种 |
| --- | --- | --- | --- | --- |
| **DeepSeek** | 余额 | `/user/balance` | API Key | CNY / USD |
| **GLM / 智谱** | 余额 | 控制台余额接口（非公开 API） | API Key | CNY |
| **Kimi / Moonshot** | 余额 | `/v1/users/me/balance` | API Key | CNY |
| **阿里云百炼（BSS）** | 余额 | 阿里云 `QueryAccountBalance` | AccessKey ID + Secret | CNY |
| **小米 MiMo** | 余额 | `/v1/platform/balance` | API Key | CNY |
| **V-API / gpt.ge** | 余额 | `/api/user/self` | Access Token + 用户 ID | USD（按 quota 换算） |
| **百炼 Token Plan** | 套餐余量 | 控制台网关 `tokenplan/personal/api/v2/*`（非公开 API） | AccessKey ID + Secret + 站点 | Credits 使用率（%） |
| **火山方舟 Agent Plan（个人版）** | 套餐余量 | 管控面 `GetAFPUsage`（V4 签名） | AccessKey ID + Secret | AFP 使用率（%） |

---

## 主要特性

- **多账户与故障隔离**：每个账户独立配置条目与轮询周期；单家接口超时、限流或凭据失效不会影响其他提供商。
- **自动多币种拆分**：如 DeepSeek、MiMo 返回多个币种，会自动按币种创建对应的余额传感器。
- **低余额告警**：余额型提供商支持按账户单独配置低余额阈值，自动触发 `binary_sensor` 告警。
- **套餐余量查询**：火山方舟 Agent Plan 按 5 小时 / 日（默认禁用） / 周 / 月窗口、百炼 Token Plan 按月窗口（或接口返回数据）生成使用率传感器，并附带剩余天数传感器。
- **按需手动刷新**：提供 `button` 刷新实体（内置 30 秒冷却，防止频繁点击触发限流）。
- **重认证与脱敏诊断**：凭据失效会进入「需要重新认证」状态并暂停轮询；支持一键导出已自动脱敏的诊断信息。

---

## 安装

**系统要求**：Home Assistant **2025.8.0** 或更高版本。

### 方式一：通过 HACS 安装（推荐）

1. 点击页面顶部的 **Open your Home Assistant instance**（HACS）徽章直接跳转，或在 **HACS → 集成 → 右上角菜单 → 自定义存储库** 中添加仓库地址：
   ```text
   https://github.com/Square-N/ha-ai-balance
   ```
   类别选择 **Integration（集成）**。
2. 在 HACS 中搜索 **AI Balance** 并下载。
3. 重启 Home Assistant。

### 方式二：手动安装

1. 下载本仓库中的 `custom_components/ai_balance/` 目录。
2. 将其复制到 Home Assistant 配置目录下的 `custom_components/ai_balance/`。
3. 重启 Home Assistant。

---

## 配置与使用

前往 **设置 → 设备与服务 → 添加集成 → 搜索 `AI Balance`**，选择对应的提供商并按向导填写凭据。

- **多账户支持**：可重复添加同一提供商的不同账号，填写可选的「账户备注」（如 `工作号`）即可在设备名称与实体中区分。
- **配置选项**：添加后可在集成条目的 **配置** 中调整：
  - **刷新间隔**：默认 `60` 分钟（可选范围 `10` – `1440` 分钟）。
  - **低余额阈值**：仅适用于余额型提供商，按主币种计算，默认 `0`。

---

## 实体说明

### 1. 余额型提供商

实体 ID 前缀随提供商名称或账户备注变化（单账号默认即为 `<provider>`，如 `deepseek`）：

| 实体 | 类型 | 说明 |
| --- | --- | --- |
| `sensor.<device>_balance` | 余额 | 当前可用余额（`device_class: monetary`）；多币种时按币种追加后缀（如 `_usd`） |
| `sensor.<device>_total_spent` | 累计消费 | 仅在接口提供累计消费数据时创建（目前为 V-API / GLM） |
| `sensor.<device>_last_refresh` | 诊断 | 最近一次成功刷新的时间 |
| `button.<device>_refresh` | 按钮 | 手动立即刷新（30 秒冷却） |
| `binary_sensor.<device>_low_balance` | 告警 | 余额低于设定阈值时变为 `on` |

<p align="center">
  <img src="docs/images/entity-balance.png" alt="余额型提供商设备实体示例" width="400" />
</p>

> **属性与统计说明**：余额传感器属性中包含现金、赠金、代金券、授信、冻结金额等明细（视各家接口返回而定）。由于账户余额会随充值与消费上下波动，余额传感器不启用长期统计 `state_class`，仅保留历史曲线；累计消费传感器使用 `state_class: total`。

### 2. 余量型提供商

按时间窗口创建使用率传感器与剩余天数传感器：

| 实体 | 说明 |
| --- | --- |
| `sensor.<device>_5h_usage` | 5 小时窗口使用率（%） |
| `sensor.<device>_daily_usage` | 日窗口使用率（%，默认禁用） |
| `sensor.<device>_weekly_usage` | 周窗口使用率（%，百炼 Token Plan 默认禁用） |
| `sensor.<device>_monthly_usage` | 月窗口使用率（%） |
| `sensor.<device>_remaining_days` | 套餐剩余天数（向下取整） |
| `sensor.<device>_last_refresh` | 最近一次成功刷新的时间 |
| `button.<device>_refresh` | 手动立即刷新（30 秒冷却） |

<p align="center">
  <img src="docs/images/entity-quota.png" alt="余量型提供商设备实体示例" width="400" />
</p>

> **实体 ID 兼容说明**：0.3.0 版本起对实体 ID 的命名方式进行了调整，旧版本已注册的实体 ID 保持不变；新添加条目的实体 ID 由 Home Assistant 按「设备名 + 实体名」自动生成。

---

## 各提供商配置指南

- **V-API / gpt.ge**：
  - 需要填写个人中心「用户 ID」与安全设置生成的**系统访问令牌（Access Token），不要填写 `sk-` 开头的推理 API Key**。
  - `每美元额度（quota_per_usd）` 默认为 `500000`。
- **阿里云百炼（BSS）**：
  - 查询的是**阿里云账户总余额**，而非百炼单独额度。
  - 建议在阿里云「访问控制 RAM」创建仅具备 `AliyunBSSReadOnlyAccess` 权限的子用户并生成永久 AccessKey。
- **百炼 Token Plan**：
  - 查询百炼 Token Plan 套餐额度（与上面的阿里云账户余额为两个独立条目，可共用同一 AccessKey；**注意 `sk-sp-` 推理密钥无法查询余量**）。
  - 该接口复用官方 `bl` CLI 使用的控制台网关（非公开接口，实体属性标注 `unofficial_api: true`），支持中国站（北京 / 新加坡）与国际站（新加坡）三个站点（当前仅实测**中国站·北京**）。
  - 需满足两处权限：
    1. **RAM 授权**：授予 `AliyunTokenPlanReadOnlyAccess`、`AliyunBSSReadOnlyAccess` 及允许 `modelstudio:GenerateCLIAccessToken` 的自定义策略；
    2. **百炼控制台授权**：在「账号管理 → 权限管理」中将该 RAM 用户加入默认业务空间，并在编辑权限「应用」页签中勾选「智能体-操作」。
  - 完整操作步骤与常见报错排查见：[套餐余量提供商权限配置指南](docs/quota-providers-guide.md#一阿里云百炼-token-plan)。

  <details>
  <summary>展开查看：modelstudio:GenerateCLIAccessToken 自定义 RAM 策略 JSON</summary>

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

  </details>

- **火山方舟 Agent Plan（个人版）**：
  - 仅支持个人版套餐；企业版席位需 `GetSeatAFPUsage` 等接口，暂未支持。
  - 需在火山引擎控制台「访问控制（IAM）→ 用户管理」新建子用户并授予 `ArkReadOnlyAccess` 权限，使用其 **AccessKey ID / Secret** 调用管控面 OpenAPI（与方舟推理 API Key 不是同一套凭据）。
  - 完整操作步骤与常见报错排查见：[套餐余量提供商权限配置指南](docs/quota-providers-guide.md#二火山方舟-agent-plan个人版)。
- **GLM / 智谱**：
  - 目前依赖控制台非公开接口（实体属性中会标注 `unofficial_api: true`），若官方页面改版可能导致接口失效。
- **Kimi / Moonshot**：
  - 主余额已包含代金券，现金与代金券明细可在实体属性中查看。

---

## 自动化示例

### 示例一：余额不足通知（余额型）

```yaml
alias: AI 余额不足提醒
triggers:
  - trigger: state
    entity_id: binary_sensor.deepseek_low_balance
    to: "on"
actions:
  - action: notify.persistent_notification
    data:
      title: "DeepSeek 余额不足"
      message: >-
        DeepSeek 当前可用余额 {{ states('sensor.deepseek_balance') }}
        {{ state_attr('sensor.deepseek_balance', 'currency') }}，请及时充值。
```

### 示例二：套餐月额度超 80% 提醒（余量型）

```yaml
alias: AI 套餐月额度预警
triggers:
  - trigger: numeric_state
    entity_id: sensor.bailian_token_plan_monthly_usage
    above: 80
actions:
  - action: notify.persistent_notification
    data:
      title: "百炼 Token Plan 额度预警"
      message: >-
        本月已使用 {{ states('sensor.bailian_token_plan_monthly_usage') }}%，
        套餐剩余 {{ states('sensor.bailian_token_plan_remaining_days') }} 天。
```

---

## 安全性与故障排查

- **凭据存储**：与大多数 Home Assistant 集成一致，API Key 等凭据保存在 HA 的 `.storage/core.config_entries` 中（权限 `600` 的本地 JSON）。建议为每家服务使用独立、可随时吊销的专用 Key，并妥善保管 HA 备份文件。
- **常见状态说明**：
  - **鉴权失败**（Key 无效、过期或权限不足）：条目会进入「需要重新认证」状态并暂停轮询，重新填入有效凭据即可恢复。
  - **网络异常或上游接口临时不可用**：实体会标记为 `unavailable`，手动刷新按钮与上次成功时间依然可用，待接口恢复后自动恢复。
- **诊断信息**：如需排查或反馈问题，可在 **设置 → 设备与服务 → AI Balance → 下载诊断信息**，所有敏感凭据会自动脱敏为 `**REDACTED**`。

---

## 关于

本项目为 Vibe Coding 开发完成（主力开发 DeepSeek V4.1 Flash，代码审查 Gemini 4 Hydrogen），已经过实际部署验证。

## License

[MIT](LICENSE)
