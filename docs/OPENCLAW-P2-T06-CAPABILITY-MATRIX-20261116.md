# P2 T06 能力与调度健康矩阵实施回执

状态：completed。验收：2026-11-16T11:50:13.856769+00:00。代码：`49e80f66b2810bee30470019aeaeebab5c48c4ad`，隔离基线：`4ccfe2951692d04f446102c2b86c9b57c73a6df0`。T01—T06 completed；T07—T11 proposed。

## 实际交付与接口

新增只读 `AgentCapabilityAuditService.inspect(agent_id)` / `inspect_all()`，复用T01原生路径清单、现有CLI与原生只读SQLite，不创建数据库、调度器或业务任务。4个源码/测试文件选择性部署。管理员接口为 `GET /api/v2/agents/{agent_id}/capability-audit`；未登录401、非管理员403、未知Agent404；通过生产应用入口的隔离测试。现网OpenAPI已注册，现网未登录访问401。

`declared/discovered/config_enabled/eligible/agent_allowed/model_visible/session_snapshot/last_verified_invocation/blocked_reasons`分别表示角色声明、原生发现、配置状态、依赖、角色过滤、当前可见、历史加载、已证明成功的调用与阻断原因。未知布尔/计数字段为JSON null，并提供unknown/reason，不填写false或0。旧Skill registry绑定明确是看板标注，不能改变原生权限。审计只保存名称、路径、哈希、时间、枚举结果与聚合；不导出提示正文、任务payload、凭据或原生私有数据库。

## 16个Agent现场矩阵

| Agent | 声明 | 发现 | 依赖满足 eligible | 当前可见 | 历史加载 | 原生调度项 | 快照状态 |
|---|---:|---:|---:|---:|---:|---:|---|
| bumblebee | 20 | 70 | 42 | 17 | 17 | 7 | unverified_current |
| donatello | 20 | 70 | 42 | 16 | 16 | 1 | stale |
| inspector | 23 | 71 | 43 | 20 | 20 | 1 | stale |
| ironhide | 23 | 70 | 42 | 22 | 22 | 1 | stale |
| jazz | 24 | 70 | 42 | 13 | 13 | 1 | stale |
| leonardo | 23 | 70 | 42 | 19 | 19 | 1 | stale |
| main | 33 | 74 | 46 | 24 | 24 | 1 | unverified_current |
| michelangelo | 18 | 70 | 42 | 15 | 15 | 1 | stale |
| optimus | 27 | 73 | 45 | 24 | 24 | 3 | stale |
| perceptor | 21 | 70 | 42 | 16 | 15 | 2 | stale |
| raphael | 19 | 70 | 42 | 17 | 7 | 1 | stale |
| ratchet | 21 | 70 | 42 | 18 | 18 | 2 | unverified_current |
| shockwave | 23 | 70 | 42 | 20 | 20 | 6 | unverified_current |
| soundwave | 22 | 71 | 43 | 19 | 18 | 1 | stale |
| ultra-magnus | 21 | 70 | 42 | 17 | 17 | 1 | stale |
| wheeljack | 19 | 70 | 42 | 17 | 17 | 6 | unverified_current |


发现/依赖满足/当前可见来自原生CLI；历史加载来自已有会话报告，不能证明新会话或当前文件已加载。`stale`明确列出年龄、工作区、过滤器或报告不一致原因；`unverified_current`也没有当前配置内容pin，不能标成fresh。当前文件SHA与会话加载内容哈希是不同事实。所有Agent的实际成功调用仍为unknown；原生skill_usage仅为Skill读取/使用记录，累计数属于该文件的全生命周期，last_agent_id只证明最后一次归属。

来源并集包含声明、发现、全局配置、现用/旧副本、历史快照和使用记录。副本保留每个路径、版本、哈希；同名不同哈希单列漂移，未验证的哈希不报成“无漂移”。工作区或配置pin不一致时，不把当前文件哈希附到旧发现。对原生npm代际插件，验证已安装别名、插件清单id、清单哈希与其声明的skills根，再解析链接文件。4项飞书Skills在16个Agent上共64项来源哈希核对通过；没有修改安装包。

## Hooks与调度

16个Agent各发现5个eligible Hook。本次配置未选择内部Hooks，机器安装清单亦已核对；registration_policy与每个Hook的配置选择一致。原生没有支持的Agent级运行注册/触发回执，因此registration_observed=null、recent_trigger=unknown，不能将5个eligible说成5个正在运行。没有为了验收打开Hooks。

原生任务38项，12项明确禁用；本次最近7天结果聚合：`{"error": 1, "healthy": 22, "disabled": 12, "unknown": 2, "recovered": 1}`。每项保留调度所有者、执行Agent、配置与运行时间、当前CLI结果、有限窗口回执和排除原因；共享未归属项不归到所有Agent。只有明确store与执行Agent、合法起止时间、最近原生状态一致的回执才能支持当前health；其他Agent、旧store、冲突结果或未来时间保留为历史或unknown。当前配置revision未由原生接口给出时仍显式unknown，健康仅表示近期调度回执，不表示当前业务验收。

原生CLI提供total/hasMore/nextOffset/snapshotRevision，但本机CLI无offset翻页参数。若未来超过一页/上限，返回partial、下界和unknown总数，不能漏页后显示0项且完整；本次38项完整覆盖。源SQL读取均为只读、限时、限条数并关闭连接。

launchd继续持有Gateway、3021、两个worker相关进程、摘录、记忆门禁/矩阵/演练等原有任务。报告列出16个匹配入口与其配置、注册查询和最后退出状态；查询域不可达时为unknown，不冒充未注册。launchctl没有该次退出时间，不能把旧退出255直接称为当前故障。既有记忆矩阵/演练报告只引用其原时间，不把本批能力核对冒充新一轮记忆效果评估。

## 角色、副本与旧说明修正

`role-review-proposal.json`逐Agent评审了128项AlphaStar声明、不可用名称和副本，包含before/proposed/rollback过滤器。现有角色名称不能证明某专业Skill无关，且缺少角色回归证据，因此本批权限差异为0。11项全局有意禁用配置保持原样；旧副本保留回滚用途。browser/canvas、Jazz中的工具名与Skill名混用等问题登记为映射复核，不自动安装、启用或删除。

已对Ratchet现行AGENTS的2处`~/shared/knowledge`做精确路径替换，指向实际存在的`/Users/apple/工作桌面/knowledge`。旧`~/.openclaw/workspace/memory-system-doc.md`加当前说明与历史归档提示，明确16Agent、3021权威、safeguard及不截断原生会话，旧正文保留。修正前后哈希与次数已核对；私有字节备份只在Mac，未导出。四个T03试点AGENTS与OpenClaw配置前后不变；不强制刷新旧会话。

## 验证与保留问题

- 54项能力/审查回归、包含原有Skills及Agent Team的58项聚焦测试通过，部署后同组通过。包括生产应用入口管理员边界、连接释放、分页、跨Agent回执、配置/工作区冲突、npm插件来源与单次字节取样。
- 全量1487 passed、9 failed、228 skipped、2 xfailed；与本轮1433通过的新鲜基线逐个失败节点相同，无新增失败。9项为computer_use规划回归5例、context向量配置1例、graph bridge部署2例、tasks分页1例，详见baseline-comparison.json。
- 部署后16/16现场核对、飞书来源64/64、原生配置与允许列表不变；两处技术说明修正成功。三项健康200、两个worker正常。真实业务/模型调用、正式记忆发布和新调度项均为0。

本批“完成”指观测层、来源解释、边界验证和指定说明修正完成，不是把所有禁用项、旧会话、Hooks和调度都变成绿灯。后续依证据推进：角色映射/新会话验证由现有规则发布流程承接；Hooks运行回执和cron当前revision仍需原生可用接口；旧dashboard无效plist、未注册前端与隧道历史退出状态另由原运行所有者复核。本批未启动T07—T11，也未晋级知识域或融合模式。

## 回滚与证据

源码回滚采用Mac证据目录 `source-before-deployment`，仅在目标仍匹配本批after哈希时恢复/移除4个文件，再通过原launchd所有者重载；活跃业务先等到安全空闲。Ratchet/历史说明从`native-before-deployment`私有字节备份恢复，同样先验after哈希，不能覆盖后来的编辑。原生配置、权限和调度没有改动，无需回滚它们。共享Git分支、HEAD及其他未提交修改保留；代码与文档提交留在本批隔离分支。

公开证据在 [T06证据目录](review/openclaw-t06-20261116/evidence-index.json)：最终验收、16Agent完整矩阵、角色评审、审查决定、基线对比与部署后测试。原始Mac证据为`/private/tmp/agent-system-openclaw-t06-evidence-20261116`；私有备份不在公开包中。

## 观测结果的后续任务（proposed）

这些是观测到的运维/角色复核事项，不改变T07—T11状态，不自动重跑业务或开启能力。

| 优先级 | 事项与所有者 | 后续验收 |
|---|---|---|
| P2 | Bumblebee原生任务`f50a10dd-1aac-4049-b358-d6e32b3fae47`本次采样为error；沿原生任务所有者检查运行回执 | 解释失败来源并在后续自然周期验证恢复，不能用旧成功覆盖新失败 |
| P2 | 2个共享任务的执行Agent未正向归属；原生调度所有者 | 回执与store/执行Agent明确绑定，未绑定继续unknown |
| P2 | Hooks实际注册/触发和Skill成功执行缺运行回执；原生观测接口所有者 | 增加可核验的Agent/事件/版本/时间/结果回执，再受控验证；不以eligible代替 |
| P2 | 角色映射、专业Skills与旧快照；现有规则发布与角色负责人 | 按代表工作流逐角色回归，新会话证据与回滚齐备后再决定过滤器差异 |
| P2 | 旧dashboard入口和隧道历史退出状态；既有launchd所有者 | 先区分退役/活跃入口与证据时间，再验证实际管理配置和健康，不擅自接管其他实例 |

## 实施判断

- 沿用已授权的Mac隔离分支与选择性部署，保留审计和回滚材料；代价是额外存储及关联维护。
- 逐角色公布差异评审，保留当前允许列表与禁用项；缺少代表工作流证据前不裁剪，代价是暂留冗余能力。
- 本机原生CLI无offset翻页参数；未来清单不完整时返回partial与未知总数，代价是扩容前须补原生分页支持。
- 摘录、路径/规则发布、业务验收、提炼/审核/撤回、检索范围/弃答分别保留T01—T05/T08/T09所有者；本批不替它们签署效果验收，异常仍需相应所有者处理。
- 两处指定原生说明改造是本批交付，已在最终验收回读；失败应按before/after哈希回滚，不能留下失效的旧指令或覆盖后来编辑。

逐项审查、严重性判断与RED→GREEN对应见[审查决定](review/openclaw-t06-20261116/review-decisions.md)。本轮独立审查的9项Important均已验证修正，无遗留Minor；历史基线失败及其他阶段未完成效果不冒充本批修复。
