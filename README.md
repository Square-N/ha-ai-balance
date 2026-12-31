# AI Balance for Home Assistant

<p align="center">
  <img src="custom_components/ai_balance/brand/icon.png" alt="AI Balance icon" width="128" />
</p>

[![hacs_badge](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Square-N&repository=ha-ai-balance&category=integration)

在 Home Assistant 中统一监控 8 家 AI 模型提供商的账户余额 / 套餐额度。每个提供商/账户作为独立配置条目运行，互不干扰。

> Monitor account balances and plan quotas for eight AI model providers (V-API, DeepSeek, Xiaomi MiMo, Alibaba Cloud Bailian, Bailian Token Plan, GLM, Kimi, Volcengine Ark Agent Plan) in Home Assistant. Each provider/account runs as an independent config entry with isolated polling and entities.

## 支持的提供商

| 提供商 | 查询接口 / 方式 | 所需凭据 | 币种 |
| --- | --- | --- | --- |
| **V-API / gpt.ge** | `/api/user/self` | Access Token + 用户 ID | USD（按 quota 换算） |
| **DeepSeek** | `/user/balance` | API Key | CNY / USD |
| **Xiaomi MiMo** | `/v1/platform/balance` | API Key | CNY |
| **阿里云百炼（BSS）** | 阿里云 `QueryAccountBalance` | AccessKey ID + Secret | CNY |
| **百炼 Token Plan** | 控制台网关 `tokenplan/personal/api/v2/*`（非公开 API） | AccessKey ID + Secret + 站点 | Credits 使用率（%） |
| **GLM / 智谱** | 控制台余额接口（非公开 API） | API Key | CNY |
| **Kimi / Moonshot** | `/v1/users/me/balance` | API Key | CNY |
| **火山方舟 Agent Plan（个人版）** | 管控面 `GetAFPUsage`（V4 签名） | AccessKey ID + Secret | AFP 使用率（%） |

## 主要特性

- **多账户与故障隔离**：每个账户独立轮询，单家接口超时、限流或凭据失效不会影响其他提供商。
- **自动多币种拆分**：如 DeepSeek、MiMo 返回多个币种，会自动按币种创建对应的余额传感器。
- **低余额告警**：支持按账户单独配置低余额阈值，触发 `binary_sensor` 告警。
- **配额型套餐**：Agent Plan 按 5 小时 / 日 / 周 / 月四个滚动窗口、百炼 Token Plan 按接口返回的窗口（当前仅月额度；5 小时 / 周窗口若返回则默认禁用）生成使用率传感器，属性含已用 / 配额 / 剩余 / 重置时间 / 套餐档位；另提供剩余天数传感器。
- **按需手动刷新**：提供 `button` 刷新实体（内置 30 秒冷却，防止频繁请求触发限流）。
- **完善的重认证与诊断**：凭据失效会提示重新认证并暂停轮询；支持导出已自动脱敏的诊断信息。

## 安装

**系统要求**：Home Assistant **2025.8.0** 或更高版本。

### 方式一：通过 HACS 安装（推荐）

1. 点击上方 **Open your Home Assistant instance** 徽章，或在 **HACS → 集成 → 右上角菜单 → 自定义存储库** 中添加仓库地址：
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

## 配置与使用

### 添加账户

前往 **设置 → 设备与服务 → 添加集成 → 搜索 `AI Balance`**，选择对应的提供商并填写凭据。

- **多账户支持**：可重复添加同一提供商的不同账号，填写可选的「账户备注」（如 `工作号`）即可在设备名称中区分。
- **配置选项**：添加后可在集成条目的「配置」中修改：
  - **刷新间隔**：默认 `60` 分钟（范围 `10` – `1440` 分钟）。
  - **低余额阈值**：按该条目的主币种计算，默认 `0`。

## 实体说明

以 DeepSeek 为例（实体 ID 前缀为对应提供商名称）：

| 实体 | 类型 | 说明 |
| --- | --- | --- |
| `sensor.deepseek_balance` | 余额 | 当前可用余额（`device_class: monetary`）；多币种时按币种追加后缀（如 `_usd`） |
| `sensor.deepseek_total_spent` | 累计消费 | 仅在接口提供累计消费数据时创建（目前为 V-API / GLM） |
| `sensor.deepseek_last_refresh` | 诊断 | 最近一次成功刷新的时间 |
| `button.deepseek_refresh` | 按钮 | 手动立即刷新（30 秒冷却） |
| `binary_sensor.deepseek_low_balance` | 告警 | 余额低于设定阈值时变为 `on` |

配额型提供商（如火山方舟 Agent Plan、百炼 Token Plan）不创建余额 / 低余额实体，而是按窗口创建使用率传感器。实体 ID 由 Home Assistant 按「设备名 + 实体名」自动生成；旧版本已注册的实体 ID 保持不变。

| 实体 | 说明 |
| --- | --- |
| `sensor.<device>_5h_usage` | 5 小时窗口使用率（%） |
| `sensor.<device>_daily_usage` | 日窗口使用率（%，默认禁用，可在实体注册表手动启用） |
| `sensor.<device>_weekly_usage` | 周窗口使用率（%，百炼 Token Plan 默认禁用） |
| `sensor.<device>_monthly_usage` | 月窗口使用率（%） |
| `sensor.<device>_remaining_days` | 套餐剩余天数（向下取整） |

> 火山方舟旧版条目已注册的 `sensor.<provider>_afp_5h_usage` 等实体 ID 不会变化；新增量为设备名 + 实体名（如 `sensor.volcengine_ark_agent_plan_monthly_usage`、`sensor.bailian_token_plan_monthly_usage`）。

> **说明**：余额传感器的状态属性中包含现金、赠金、代金券、授信、冻结金额等明细（视各家接口返回而定）。由于账户余额会随充值和消费上下波动，余额传感器不启用长期统计 `state_class`，仅保留历史记录曲线；累计消费传感器使用 `state_class: total`。

## 各提供商注意事项

- **V-API**：需要填写控制台「用户 ID」及 Access Token；`quota_per_usd` 默认为 `500000`，如站点汇率不同可在添加时修改。
- **阿里云百炼**：通过阿里云费用中心（BSS）查询的是**阿里云账户总余额**，而非百炼单独额度。建议创建仅具备 BSS 只读权限的 RAM 子账号 AccessKey。
- **百炼 Token Plan**：查询的是百炼 Token Plan 套餐额度（与上面的阿里云账户余额是两个独立条目，可共用同一 AccessKey）。需要 RAM 用户具备 `AliyunTokenPlanReadOnlyAccess`、`AliyunBSSReadOnlyAccess` 和一个允许 `modelstudio:GenerateCLIAccessToken` 的自定义策略，并在百炼控制台「账号管理 → 权限管理」把该用户加入业务空间、编辑权限中勾选「智能体-操作」。该接口为控制台网关（未公开，实体属性 `unofficial_api: true`），`sk-sp-` 推理密钥无法查询余量。支持中国站（北京 / 新加坡）与国际站（新加坡）三个站点。
- **火山方舟 Agent Plan**：仅支持个人版套餐；企业版席位需 `GetSeatAFPUsage` 等接口，暂未支持。需创建火山引擎 IAM 子用户并授予方舟只读权限（如 `ArkReadOnlyAccess`），使用其 AccessKey 调用管控面 OpenAPI（与方舟推理 API Key 不是同一套凭据）。
- **GLM / 智谱**：目前依赖控制台非公开接口（实体属性中会标注 `unofficial_api: true`），若官方页面改版可能导致接口失效。
- **Kimi / Moonshot**：主余额已包含代金券，现金与代金券明细可在实体属性中查看。

## 自动化示例

当余额低于设定阈值时发送持久通知：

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

也可以结合其它自动化或仪表盘按钮按需触发 `button.<provider>_refresh` 进行刷新。

## 安全性与故障排查

- **凭据存储**：与大多数 Home Assistant 集成一致，API Key 等凭据保存在 HA 的 `.storage/core.config_entries` 中（权限 `600` 的本地 JSON）。建议为每家服务使用独立、可随时吊销的专用 Key，并妥善保管 HA 备份文件。
- **故障表现**：
  - 鉴权失败（如 Key 无效、过期、权限不足）：条目会进入「需要重新认证」状态并暂停轮询，重新填入有效凭据即可恢复。
  - 网络异常或上游接口临时不可用：实体会标记为 `unavailable`，但手动刷新按钮与上次成功时间依然可用，待接口恢复后自动恢复。
- **诊断日志**：如需反馈问题，可在 **设置 → 设备与服务 → AI Balance → 下载诊断信息**，所有敏感凭据会自动脱敏为 `**REDACTED**`。

## 说明

本项目是 Vibe Coding 产物，开发所用模型为 **DeepSeek V4.1 Flash**，代码审查模型为 **Gemini 4 Hydrogen**。已经过实际部署验证，但用于生产环境仍建议复核配置与代码。

## License

[MIT](LICENSE)
