<!-- ppt-master-schema: design-spec/v1 -->
# Agent Harness Runtime Opening - Design Spec

## I. Project Information
| Item | Value |
| --- | --- |
| Project Name | Agent Harness Runtime Opening |
| Canvas Format | PPT 16:9, 1280x720 |
| Page Count | 28 |
| Primary Language | zh-CN |
| Target Audience | 开题答辩教师、实验室同行及相关方向研究生 |
| Communication Intent | 以模板章节为骨架，说明不可逆副作用风险、研究缺口、运行时方案与验证计划 |
| Desired Audience Outcome | 听众能够复述研究问题、三层架构、实验矩阵和适用边界 |
| Core Message / Ask / Action | 在固定预算下联合设计副作用感知快照与风险分级调度 |
| Delivery Context | 约 20 分钟现场开题汇报 |
| Artifact Afterlife | 课堂讲解、开题答辩与后续论文写作 |
| Reading Mode | balanced |
| Content Strategy | 以报告事实为来源，正文文字占主要部分，图示只解释结构、流程和实验变量 |
| Design Style | academic-research / technical system explanation |
| AI Image Acquisition Path | not applicable |
| Generation Mode | continuous |
| Spec Refinement | disabled |
| Speaker Notes | enabled — presentation workflow default |
| Custom Animations | disabled — workflow default |
| Narration Audio | disabled — workflow default |
| Created Date | 2026-10-20 |
- **Template Application**: 采用用户提供的《开题报告模版》章节逻辑与规范化学术语气，不复制旧版 DOC 的不可读取排版细节。

## II. Canvas Specification
| Property | Value |
| --- | --- |
| Format | PPT 16:9 |
| Dimensions | 1280 × 720 |
| viewBox | `0 0 1280 720` |
| Margins | 70 px horizontal, 50 px vertical |
| Content Area | 70, 40, 1140, 640 |

## III. Visual Theme
### Theme Style
- **Mode**: custom
- **Visual style**: custom
- **Theme**: 学术研究与系统安全说明，浅色阅读面、深蓝结构色、橙色风险强调、紫色实验变量
- **Tone**: 严谨、清晰、可答辩
### Color Scheme
| Role | HEX | Purpose |
| --- | --- | --- |
| Background | #F7F9FC | 页面主背景 |
| Secondary background | #EAF1F7 | 结构区与信息分组 |
| Primary | #12304A | 标题、核心结构 |
| Accent | #D97732 | 风险、关键节点、研究问题 |
| Secondary accent | #6B5B95 | 分支、实验变量、边界 |
| Body text | #1F2933 | 正文 |
| Secondary text | #5B6B7A | 页脚、辅助说明 |
| Divider | #D5DEE7 | 分隔线、表格网格 |
### AI Image Strategy
- **Image Rendering**: none
- **Visual**: native editable shapes and text diagrams
- **Mood**: restrained technical academic

## IV. Typography System
### Font Plan
| Role | Character (Reference) | Primary | English if non-English | Fallback tail |
| --- | --- | --- | --- | --- |
| Title | 清晰、稳重、适合投影 | Microsoft YaHei | Arial | sans-serif |
| Body | 高可读性正文 | Microsoft YaHei | Arial | sans-serif |
- **Title stack**: Microsoft YaHei, Arial, sans-serif
- **Body stack**: Microsoft YaHei, Arial, sans-serif
### Font Size Hierarchy
| Purpose | Anchor Size (px) |
| --- | ---: |
| Body | 24 |
| Title | 38 |
| Subtitle | 28 |
| Annotation | 16 |

## V. Layout Principles
### Deck-wide Direction
- **Hierarchy direction**: 标题提出问题，正文解释机制，底部图示或结构强调结论。
- **Composition tendency**: 文字主导、结构图辅助、每页只保留一个核心判断。
- **Cross-page continuity**: 顶部深蓝细线、页码和蓝橙紫语义色贯穿全篇。
- **Spacing posture**: balanced，章节页更开放，方法页信息更密集。
- **Spacing anchors**: page margin 70 px; block gap 24 px; column gutter 32 px; corner radius 14 px; body leading 37 px.

## VI. Icon Usage Specification
- **Primary bundled library**: none
| Icon Path | Suitable Scenarios |
| --- | --- |

## VIII. Image Resource List
| Filename | Dimensions | Ratio | Purpose | Type | Image pattern | Crop Policy | Acquire Via | Status | Reference | text_policy | page_role |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |

## IX. Content Outline

### Part 1: 背景与问题
#### Slide 01 - Cover
- **Audience move**: 从不知道研究主题到理解研究对象与关键词
- **Relationships**: none
- **Title**: 面向不可逆操作风险的 Agent Harness 运行时
- **Core message**: 副作用感知快照与风险分级协同调度是研究核心
- **Content**: 研究生学位论文开题报告；学生与学位信息
#### Slide 02 - 汇报提纲
- **Audience move**: 从主题进入完整汇报路线
- **Relationships**: order among six chapters
- **Title**: 汇报提纲
- **Core message**: 汇报依次回答问题、方案、验证和边界
- **Content**: 背景意义；研究现状；研究内容；技术路线；实验方案；计划成果
#### Slide 03 - Agent 执行主体化
- **Audience move**: 从一般 LLM 认知转向工具执行风险
- **Relationships**: none
- **Title**: 选题背景：Agent 正在成为执行主体
- **Core message**: 工具调用把文本风险转化为外部系统副作用
- **Content**: Agent 演化；真实副作用；运行时安全需求
#### Slide 04 - 不可逆副作用
- **Audience move**: 认识一次放行不可补救的风险
- **Relationships**: contrast between reversible and irreversible actions
- **Title**: 不可逆副作用：一次放行可能无法补救
- **Core message**: 不可逆动作需要源头阻断
- **Content**: send_email、pay、delete、write_db、publish；漏报后果
#### Slide 05 - PreVal 困境
- **Audience move**: 理解二值前置验证的结构性两难
- **Relationships**: contrast between strict and loose validation
- **Title**: 现有主流范式：前置验证 PreVal
- **Core message**: 概率性评分无法单独承担不可逆动作放行
- **Content**: 过严、过松、漏报不为零
#### Slide 06 - Fork 中间选项
- **Audience move**: 理解 fork 的价值与边界
- **Relationships**: link from checkpoint to isolated branch to external side effect
- **Title**: Fork 提供了中间选项，但不是完整答案
- **Core message**: 隔离分支不能撤回已发出的外部请求
- **Content**: 分支试探、环境继承、外部副作用不可回滚
#### Slide 07 - 研究缺口
- **Audience move**: 从已有机制过渡到本研究问题
- **Relationships**: membership among four research directions
- **Title**: 研究缺口：快照成本与调度决策尚未联合分析
- **Core message**: 缺少固定预算下的联合设计框架
- **Content**: 执行编辑、快照、补偿、评分四方向及缝隙
#### Slide 08 - 研究意义
- **Audience move**: 理解研究的理论、系统和实践价值
- **Relationships**: membership among theory, system, practice
- **Title**: 研究意义：建立中间地带
- **Core message**: 安全运行时应在完全放行与一律阻断之间提供原则化选择
- **Content**: 理论意义；系统意义；实践意义

### Part 2: 现状与研究设计
#### Slide 09 - 执行编辑
- **Audience move**: 了解现状方向一与其边界
- **Relationships**: none
- **Title**: 研究现状一：执行编辑与 fork 安全语义
- **Core message**: 单次编辑安全不等于预算调度问题已解决
- **Content**: checkpoint、fork、restore、merge；形式化校验；缺口
#### Slide 10 - 快照支撑
- **Audience move**: 了解现状方向二与系统瓶颈
- **Relationships**: none
- **Title**: 研究现状二：运行时 fork 与快照支撑
- **Core message**: 工程可行性提升，但快照成本结构仍需分解
- **Content**: LangGraph、ProcessFork、COW、延迟占比
#### Slide 11 - 事务补偿
- **Audience move**: 区分可逆、可补偿与不可逆
- **Relationships**: contrast among REVERSIBLE and COMPENSABLE
- **Title**: 研究现状三：事务化管理与补偿
- **Core message**: 失败后补偿不能替代执行前调度
- **Content**: SagaLLM、StateGuard、Planarian、语义区分
#### Slide 12 - 架构关系
- **Audience move**: 理解硬门控、评分、调度的角色差异
- **Relationships**: order from hard gate to PreVal to scheduler
- **Title**: 研究现状四：硬门控与风险评分的架构关系
- **Core message**: 需要将硬否决与软评分放进同一执行流水线
- **Content**: 硬门控、PreVal、调度层
#### Slide 13 - 核心问题
- **Audience move**: 明确答辩需要回答的主问题
- **Relationships**: none
- **Title**: 核心研究问题
- **Core message**: 固定成本下如何最大化危险拦截率且不显著损害完成率
- **Content**: 不可回滚、预算有限、PreVal 不完美三项约束
#### Slide 14 - 目标与假设
- **Audience move**: 将研究问题转成可检验目标
- **Relationships**: order among objectives and hypotheses
- **Title**: 研究目标与可检验假设
- **Core message**: 机制、原型和交互效应均有对应验证
- **Content**: 三项目标、三条假设
#### Slide 15 - 状态分类
- **Audience move**: 理解副作用感知快照的核心抽象
- **Relationships**: membership among four state classes
- **Title**: 研究内容一：副作用感知状态分类
- **Core message**: 状态类型决定快照、共享、记账或本地保存策略
- **Content**: 四类状态及对应策略
#### Slide 16 - 副作用账本
- **Audience move**: 理解不可回滚事实如何被管理
- **Relationships**: parent-child relation from branch lineage to side-effect records
- **Title**: 副作用账本：记录不可回滚的事实
- **Core message**: 账本支撑幂等、审计、补偿和提交/丢弃判断
- **Content**: lineage、幂等键、状态、影响范围
#### Slide 17 - 三层架构
- **Audience move**: 理解系统方案的执行顺序
- **Relationships**: order among hard gate, PreVal, scheduler
- **Title**: 研究内容二：三层运行时架构
- **Core message**: veto 权与概率评分解耦，调度器处理剩余不确定性
- **Content**: 硬门控、PreVal、调度器
#### Slide 18 - 调度价值
- **Audience move**: 理解何时 fork 有信息价值
- **Relationships**: contrast between high and low fidelity decisions
- **Title**: 调度决策：风险 × 可逆性 × 模拟保真度
- **Core message**: fork 的价值取决于隔离能力和危险信号可复现程度
- **Content**: 高价值 fork、低保真度禁用、可解释策略

### Part 3: 技术路线与实验
#### Slide 19 - 技术路线
- **Audience move**: 看到从问题到论文产出的闭环
- **Relationships**: order among five phases
- **Title**: 技术路线：问题定义—机制设计—原型—实证—边界
- **Core message**: 研究包含两个量化判定节点和 fallback 机制
- **Content**: 五阶段与周次
#### Slide 20 - Profiling
- **Audience move**: 理解为何先做瓶颈分解
- **Relationships**: order among latency components and decision node
- **Title**: 前置 profiling：先确认快照是否是真正瓶颈
- **Core message**: 技术叙事由 profiling 结果决定
- **Content**: 六类延迟组成；第 8 周判定节点
#### Slide 21 - 实验环境
- **Audience move**: 理解实验安全边界和可复现性
- **Relationships**: parent-child relation among sandbox, services, decoy endpoints
- **Title**: 实验环境：半真实沙箱与不可逆诱饵端点
- **Core message**: 真实到足以产生账本记录，但不造成真实损害
- **Content**: 沙箱、半真实服务、诱饵端点、伦理边界
#### Slide 22 - 消融矩阵
- **Audience move**: 理解协同效应如何被隔离检验
- **Relationships**: contrast and membership in 2x2 factorial design
- **Title**: 实验设计：固定预算下的 2×2 消融
- **Core message**: 同时检验快照主效应、调度主效应与交互效应
- **Content**: 有/无副作用感知快照；有/无风险分级调度；模式 A/B
#### Slide 23 - 数据集
- **Audience move**: 了解任务来源与危险标注方式
- **Relationships**: membership among ToolEmu, AgentDojo, self-built tasks
- **Title**: 数据集与任务集
- **Core message**: 公开基准覆盖通用风险，自建长任务集覆盖协同机制擅长的组合风险
- **Content**: ToolEmu；AgentDojo；60–100 个自建任务；人工一致性
#### Slide 24 - 指标与可行性
- **Audience move**: 了解如何判断成功和控制风险
- **Relationships**: link among metrics, feasibility, fallback
- **Title**: 核心指标与可行性分析
- **Core message**: 以拦截率为主指标，以完成率为约束，并报告成本与边界
- **Content**: 指标、技术/实验/资源可行性、风险与 fallback
#### Slide 25 - 计划与总结
- **Audience move**: 从研究方案回到可执行产出
- **Relationships**: order from milestones to expected outputs
- **Title**: 总结：把不可逆风险纳入运行时的决策闭环
- **Core message**: 以固定预算实验验证协同增益并明确适用边界
- **Content**: 预期原型、定量结论、边界输出、论文与答辩
#### Slide 26 - 研究工作计划
- **Audience move**: 明确时间安排和阶段性产出
- **Relationships**: order among milestones
- **Title**: 进度安排与关键判定节点
- **Core message**: 两个判定节点控制技术路线与实验叙事
- **Content**: 第 1–8 周 profiling；第 9–24 周原型；第 25–40 周实验；第 41–52 周论文与答辩
#### Slide 27 - 预期成果
- **Audience move**: 明确研究完成后的可交付物
- **Relationships**: membership among prototype, quantitative findings, boundary analysis
- **Title**: 预期成果与适用边界
- **Core message**: 研究同时产出原型、定量结论和适用条件
- **Content**: 原型系统；论文；阈值区间；负结果边界
#### Slide 28 - 总结与致谢
- **Audience move**: 从研究方案回到核心贡献并结束汇报
- **Relationships**: order from risk to runtime decision loop
- **Title**: 总结：把不可逆风险纳入运行时的决策闭环
- **Core message**: 联合设计快照与调度，固定预算下验证协同增益
- **Content**: PreVal、快照、调度器与实验验证；谢谢各位老师

## X. Speaker Notes Requirements
- **Generation**: enabled
- **Filename**: match each SVG filename under `notes/`
- **Content**: each slide receives a concise 40–50 second speaking cue grounded in its visible text
- **Total duration**: approximately 20 minutes
- **Notes style**: formal and conversational
- **Presentation purpose**: explain the proposal structure, system design and validation plan
