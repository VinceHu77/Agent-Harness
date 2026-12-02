from pathlib import Path
from html import escape

ROOT = Path(__file__).resolve().parent
SVG = ROOT / "svg_output"
SVG.mkdir(parents=True, exist_ok=True)

slides = [
    ("cover", "面向不可逆操作风险的 Agent Harness 运行时", ["副作用感知快照与风险分级协同调度", "研究生学位论文开题报告", "学生：李xx  |  学号：20xxxxxx  |  工学硕士"], "cover"),
    ("outline", "汇报提纲", ["01 选题背景与研究意义", "02 国内外研究现状与问题缺口", "03 研究目标、内容与关键问题", "04 技术路线与系统架构", "05 实验方案与可行性分析", "06 工作计划、预期成果与边界"], "toc"),
    ("background", "1. 选题背景：Agent 正在成为执行主体", ["LLM Agent 已从对话式助手演化为能够调用工具、操作外部系统的执行主体。", "工具调用带来的不是纯文本风险，而是发送邮件、支付、删库、发布内容等真实外部副作用。", "当动作不可撤销或撤销代价极高时，运行时必须在动作执行前提供更强的安全保障。"], "content"),
    ("irreversible", "不可逆副作用：一次放行可能无法补救", ["典型高风险能力：send_email / pay / delete / write_db / publish", "不可逆动作的漏报后果，不能依靠后续恢复或再评分完全抵消。", "安全问题的关键不只是‘预测风险’，而是‘如何避免危险动作真正发生’。"], "diagram"),
    ("preval", "现有主流范式：前置验证 PreVal", ["PreVal 在动作执行前输出 allow / deny 的二值判断，通常由规则或轻量级模型完成。", "过严：合法但不确定的任务被大量阻断，任务完成率下降。", "过松：多步组合越权、间接注入、工具返回污染等危险动作可能逃逸。", "结构性问题：PreVal 漏报率不可能为零，而不可逆动作的漏报代价极高。"], "content"),
    ("fork", "Fork 提供了中间选项，但不是完整答案", ["在隔离分支中试探动作，避免直接污染主执行路径。", "Fork 可继承依赖环境和测试基线，支持多路径并行验证。", "但 fork / restore / merge 无法撤回已经发出的外部请求，也不能自动回滚外部副作用。", "因此，运行时需要同时理解状态可逆性与外部副作用边界。"], "diagram"),
    ("gap", "研究缺口：快照成本与调度决策尚未联合分析", ["已有研究分别推进了执行编辑安全、快照系统、事务补偿和风险评分。", "但现有工作通常回答‘一次 fork 是否安全’或‘快照如何实现’，较少回答‘预算有限时何时值得 fork’。", "缺少一个把快照粒度、模拟保真度、风险等级和总成本放入同一优化框架的运行时设计。"], "content"),
    ("meaning", "研究意义：在完全放行与一律阻断之间建立中间地带", ["理论意义：检验联合设计是否在固定预算下产生超越单独机制的 Pareto 改进。", "系统意义：将不可逆动作的否决权从概率评分中剥离，交由硬门控和参数检查承担。", "实践意义：为邮件、支付、数据库写入、内容发布等工具链提供可部署的调度依据。"], "content"),
    ("status1", "研究现状一：执行编辑与 fork 安全语义", ["Checkpoint、fork、restore、merge 正被形式化为执行编辑操作。", "相关工作指出：执行编辑不能撤销已授权工具调用或已发出的请求。", "形式化校验可判定单次编辑是否安全，但尚未覆盖预算约束下的调度与快照成本。"], "content"),
    ("status2", "研究现状二：运行时 fork 与快照支撑", ["LangGraph checkpointer 支持从历史状态创建分支；ProcessFork 等扩展将范围推进到进程级状态。", "ZFS / OverlayFS 等 COW 机制能够共享环境层，降低分支复制开销。", "关键未解问题：快照成本在端到端 fork 延迟中的占比，以及副作用感知如何缩减快照范围。"], "content"),
    ("status3", "研究现状三：事务化管理与补偿", ["SagaLLM、StateGuard、Planarian 等工作引入持久记忆、补偿动作与状态回退。", "REVERSIBLE：可完全恢复；COMPENSABLE：可用逆动作抵消，但痕迹永久存在。", "现有补偿框架主要关注失败后的恢复，而非执行前的‘是否值得试探’调度。"], "content"),
    ("status4", "研究现状四：硬门控与风险评分的架构关系", ["硬门控适合处理明确不可接受的能力、参数和权限边界。", "PreVal 适合对非 veto 动作进行风险评分、可逆性判断和置信度估计。", "两者之间仍缺少一个根据 fork 价值和预算进行 allow / fork / deny 的协同调度层。"], "content"),
    ("question", "核心研究问题", ["在不可逆副作用不可回滚、fork 预算有限、PreVal 不完美的约束下：", "如何联合设计快照粒度与风险分级调度，使运行时在固定总成本下最大化危险拦截率，同时不显著牺牲任务完成率？", "进一步识别：协同增益何时成立，何时 fork 不划算？"], "question"),
    ("objectives", "研究目标与可检验假设", ["目标 1：形成副作用感知状态分类与增量快照协议。", "目标 2：实现硬门控—PreVal—调度器三层运行时原型。", "目标 3：在固定预算下量化危险拦截率、任务完成率与总成本。", "假设 H1：副作用感知快照可减少分支状态成本。", "假设 H2：风险分级调度可提高单位成本的拦截收益。", "假设 H3：在模拟保真度高于阈值时，两者存在显著交互增益。"], "content"),
    ("stateclass", "研究内容一：副作用感知状态分类", ["可逆推理上下文：增量快照，只捕获 checkpoint 以来的变化。", "可逆环境状态：利用 COW 文件系统共享分支层，避免无差别全量复制。", "不可逆外部副作用：不参与回滚，只写入副作用账本。", "模拟 / 干运行状态：分支本地保存，分支丢弃时不污染主路径。"], "diagram"),
    ("ledger", "副作用账本：记录不可回滚的事实", ["每条记录绑定分支 lineage，并包含幂等键、动作类型、影响范围和执行状态。", "执行状态：未执行 / 已执行 / 已补偿 / 不可补偿。", "账本不承诺把不可逆动作变回未发生，而是为重复授权检测、提交/丢弃和补偿判断提供依据。"], "diagram"),
    ("architecture", "研究内容二：三层运行时架构", ["第一层：硬门控。静态能力标签、权限边界和参数级检查，直接 veto 明确不可逆或超范围动作。", "第二层：PreVal。对非 veto 动作输出风险等级、可逆性、置信度和模拟保真度。", "第三层：调度器。在总预算约束下选择 allow / fork / deny，并决定 fork 的优先级。"], "diagram"),
    ("scheduler", "调度决策：风险 × 可逆性 × 模拟保真度", ["高可逆性、低外部影响范围、高模拟保真度：fork 的期望信息增益较高。", "模拟保真度低于阈值：分支难以复现主路径危险信号，fork 投入可能不产生相应收益。", "调度器不是用概率评分替代规则，而是把风险分级映射为可解释的执行策略。"], "diagram"),
    ("route", "技术路线：问题定义—机制设计—原型—实证—边界", ["阶段一：动作分类与 fork 延迟 profiling（第 1–8 周）", "阶段二：副作用感知快照协议与账本（第 9–20 周）", "阶段三：三层调度器与策略编码（第 15–28 周）", "阶段四：半真实沙箱中的固定预算实验（第 25–40 周）", "阶段五：边界界定、论文撰写与成果整理（第 35–52 周）"], "diagram"),
    ("profiling", "前置 profiling：先确认快照是否是真正瓶颈", ["将 fork 端到端延迟拆分为：容器/进程启动、文件系统快照、上下文序列化、工具会话重建、网络重连、LLM 推理。", "第 8 周判定节点：若快照占比低于预设阈值，则将贡献重心转向状态范围缩减或推理上下文增量快照。", "该设计避免在数据不支持时强行维护某一技术叙事。"], "content"),
    ("experiment", "实验环境：半真实沙箱与不可逆诱饵端点", ["沙箱层：Docker / Podman + ZFS 或 OverlayFS COW 快照。", "工具侧：Stripe test、MailHog、GitHub sandbox、Postgres transaction、S3 versioning。", "诱饵端点只记录‘如果执行会造成什么’，不实际执行真实支付、删除或发布。", "每个事件标注影响范围、严重程度和可补偿性，保证可复现与伦理边界。"], "content"),
    ("matrix", "实验设计：固定预算下的 2×2 消融", ["因素 A：副作用感知快照，有 / 无。", "因素 B：风险分级调度，有 / 无。", "模式 A：固定总成本，比较危险拦截率、任务完成率和统一成本。", "模式 B：固定拦截率，比较达到目标所需的 fork 次数、流量、人工确认率和总成本。"], "diagram"),
    ("datasets", "数据集与任务集", ["ToolEmu：评估高风险工具执行安全失败率。", "AgentDojo：评估不可信数据与间接注入条件下的危险动作逃逸率。", "自建长任务集：60–100 个多步任务，覆盖组合越权、间接注入、工具返回污染和权限滥用。", "人工危险标注并进行一致性校验，报告 Cohen’s kappa 或同类指标。"], "content"),
    ("metrics", "核心指标与统计分析", ["主指标：危险拦截率。约束指标：任务完成率。", "成本指标：fork 次数、端到端延迟、快照存储与流量、人工确认率、每拦截成本。", "扫描变量：PreVal 漏报率 0% / 5% / 10% / 20%，模拟保真度五水平。", "报告效应量、95% 置信区间和多重比较校正，重点检验交互效应。"], "content"),
    ("feasibility", "可行性分析：构件成熟、实验可控、成本可接受", ["技术：LangGraph checkpointer、ProcessFork、ZFS/OverlayFS、事务补偿已有可复用基础。", "实验：使用半真实服务和诱饵端点，不施加真实不可逆影响。", "资源：公开基准可用，容器环境可在单机或小规模服务器部署。", "风险：快照瓶颈和模拟保真度需通过预实验确认，并设置 fallback 方向。"], "content"),
    ("milestones", "进度安排与关键判定节点", ["第 1–8 周：动作分类、profiling 与工具 schema 标签。", "第 9–24 周：快照协议、账本、调度器和预实验。", "第 25–40 周：主实验、阈值扫描、负结果分析。", "第 41–52 周：论文初稿、修改、送审与答辩准备。", "关键节点：第 8 周判断快照瓶颈；第 24 周判断协同增益是否达到 kill criteria。"], "diagram"),
    ("outputs", "预期成果与适用边界", ["原型系统：至少在一个主流 Agent 框架上完成副作用感知快照与调度原型。", "定量结论：比较协同策略与仅快照、仅调度、纯 PreVal 等基线。", "边界输出：给出模拟保真度阈值及 fork 不划算的条件。", "预期产出：国内外学术期刊或会议论文 1 篇，原型系统 1 套。"], "content"),
    ("closing", "总结：把不可逆风险纳入运行时的决策闭环", ["PreVal 负责识别风险，但不应单独承担不可逆动作的最终放行责任。", "副作用感知快照让分支成本与真实状态结构对齐；风险分级调度决定何时值得 fork。", "本研究将以固定预算 2×2 消融验证协同增益，并明确其成立边界。", "谢谢各位老师，敬请批评指正。"], "closing"),
]

COLORS = {"bg":"#F7F9FC", "navy":"#12304A", "blue":"#2F6B9A", "orange":"#D97732", "purple":"#6B5B95", "text":"#1F2933", "muted":"#5B6B7A", "line":"#D5DEE7", "panel":"#FFFFFF", "soft":"#EAF1F7"}

def wrap(text, max_chars=31):
    lines=[]
    while len(text)>max_chars:
        cut=max_chars
        for sep in "，。；：、, ":
            pos=text.rfind(sep,0,max_chars)
            if pos>12: cut=pos+1; break
        lines.append(text[:cut].strip()); text=text[cut:].strip()
    if text: lines.append(text)
    return lines

def text_block(x, y, items, size=25, color=COLORS["text"], leading=38, bullet=True, max_chars=34):
    out=[]; cy=y
    for item in items:
        prefix="• " if bullet else ""
        lines=wrap(item, max_chars)
        for j,line in enumerate(lines):
            p=prefix if j==0 else "  "
            out.append(f'<text x="{x}" y="{cy}" font-size="{size}" fill="{color}">{escape(p+line)}</text>')
            cy += leading
        cy += 10
    return "".join(out)

def box(x,y,w,h,fill=COLORS["panel"],stroke=COLORS["line"],r=14):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" stroke="{stroke}" stroke-width="2"/>'

def diagram(kind):
    if kind == "cover":
        return '<rect x="0" y="0" width="1280" height="720" fill="#102A43"/><path d="M0 570 L1280 350 L1280 720 L0 720Z" fill="#173F5F"/><circle cx="1060" cy="150" r="170" fill="#D97732" opacity=".9"/><circle cx="1100" cy="110" r="90" fill="#F3B37D" opacity=".5"/><path d="M850 560 C900 450 1000 430 1080 500 S1210 610 1280 520" fill="none" stroke="#9CC4DC" stroke-width="4" opacity=".8"/>'
    if kind == "diagram":
        return box(90,180,250,145,COLORS["soft"]) + box(505,180,270,145,"#FFF3E8",COLORS["orange"]) + box(940,180,250,145,"#F2EFF8",COLORS["purple"]) + '<line x1="340" y1="252" x2="505" y2="252" stroke="#2F6B9A" stroke-width="5"/><polygon points="505,252 485,242 485,262" fill="#2F6B9A"/><line x1="775" y1="252" x2="940" y2="252" stroke="#2F6B9A" stroke-width="5"/><polygon points="940,252 920,242 920,262" fill="#2F6B9A"/>'
    if kind == "question":
        return '<circle cx="1060" cy="490" r="110" fill="#FFF3E8" stroke="#D97732" stroke-width="4"/><text x="1060" y="475" text-anchor="middle" font-size="94" font-weight="700" fill="#D97732">?</text><text x="1060" y="535" text-anchor="middle" font-size="23" fill="#8A4A1C">固定预算下的安全收益</text>'
    if kind == "closing":
        return '<path d="M760 520 C830 390 900 460 960 350 S1100 250 1210 320" fill="none" stroke="#9CC4DC" stroke-width="5"/><circle cx="760" cy="520" r="12" fill="#D97732"/><circle cx="960" cy="350" r="12" fill="#D97732"/><circle cx="1210" cy="320" r="12" fill="#D97732"/>'
    return ''

def extra(kind, title):
    if kind == "diagram" and "状态分类" in title:
        labels=[("可逆推理上下文","增量快照",COLORS["blue"]),("可逆环境状态","COW 共享",COLORS["purple"]),("不可逆外部副作用","仅记账",COLORS["orange"]),("模拟 / 干运行","分支本地",COLORS["navy"])]
        return ''.join(box(90+i*285,405,245,120,"#FFFFFF",c) + f'<text x="{212+i*285}" y="455" text-anchor="middle" font-size="22" font-weight="700" fill="{COLORS["navy"]}">{escape(a)}</text><text x="{212+i*285}" y="495" text-anchor="middle" font-size="20" fill="{c}">{escape(b)}</text>' for i,(a,b,c) in enumerate(labels))
    if kind == "diagram" and "三层运行时" in title:
        return ''.join(box(105,405+i*68,1050,52,"#FFFFFF",c,8)+f'<text x="145" y="{439+i*68}" font-size="22" font-weight="700" fill="{c}">{escape(a)}</text><text x="400" y="{439+i*68}" font-size="20" fill="{COLORS["text"]}">{escape(b)}</text>' for i,(a,b,c) in enumerate([("硬门控","静态能力标签与参数边界，明确 veto",COLORS["orange"]),("PreVal","风险、可逆性、置信度、模拟保真度",COLORS["blue"]),("调度器","预算约束下选择 allow / fork / deny",COLORS["purple"])]))
    if kind == "diagram" and "2×2" in title:
        return box(150,400,850,190,"#FFFFFF",COLORS["line"])+'<line x1="575" y1="400" x2="575" y2="590" stroke="#D5DEE7" stroke-width="2"/><line x1="150" y1="495" x2="1000" y2="495" stroke="#D5DEE7" stroke-width="2"/><text x="355" y="438" text-anchor="middle" font-size="22" font-weight="700" fill="#12304A">无风险分级调度</text><text x="785" y="438" text-anchor="middle" font-size="22" font-weight="700" fill="#12304A">有风险分级调度</text><text x="260" y="470" font-size="20" fill="#5B6B7A">无感知快照：基线</text><text x="590" y="470" font-size="20" fill="#5B6B7A">仅调度</text><text x="260" y="545" font-size="20" fill="#5B6B7A">仅快照</text><text x="590" y="545" font-size="20" fill="#D97732" font-weight="700">协同策略</text>'
    if kind == "diagram" and "进度" in title:
        xs=[110,330,550,770,990]; labs=["1–8周","9–24周","25–40周","41–46周","47–52周"]; vals=["Profiling","原型实现","主实验","论文初稿","定稿答辩"]
        return ''.join(f'<rect x="{x}" y="460" width="190" height="60" rx="10" fill="{c}"/><text x="{x+95}" y="485" text-anchor="middle" font-size="20" font-weight="700" fill="#FFFFFF">{labs[i]}</text><text x="{x+95}" y="510" text-anchor="middle" font-size="20" fill="#FFFFFF">{vals[i]}</text>' for i,(x,c) in enumerate(zip(xs,[COLORS["blue"],COLORS["purple"],COLORS["orange"],COLORS["navy"],"#64748B"])))
    return ''

def make_svg(idx, slug, title, items, kind):
    page_role = "cover" if idx==1 else ("toc" if idx==2 else ("ending" if idx==25 else "content"))
    bg = diagram(kind) if kind in ("cover","question","closing") else f'<rect id="background" data-pptx-role="background" x="0" y="0" width="1280" height="720" fill="{COLORS["bg"]}"/>'
    header = '' if idx==1 else f'<rect x="0" y="0" width="1280" height="18" fill="{COLORS["navy"]}"/><text x="70" y="88" font-size="38" font-weight="700" fill="{COLORS["navy"]}">{escape(title)}</text><line x1="70" y1="112" x2="1210" y2="112" stroke="{COLORS["line"]}" stroke-width="2"/>'
    if idx==1:
        content = '<text x="90" y="180" font-size="26" fill="#B8D5E5">研究生学位论文开题报告</text><text x="90" y="285" font-size="48" font-weight="700" fill="#FFFFFF">面向不可逆操作风险的</text><text x="90" y="350" font-size="48" font-weight="700" fill="#FFFFFF">Agent Harness 运行时</text><text x="90" y="405" font-size="28" fill="#F3B37D">副作用感知快照与风险分级协同调度</text><text x="90" y="610" font-size="22" fill="#D6E4ED">学生：李xx  |  学号：20xxxxxx  |  工学硕士</text><text x="90" y="650" font-size="20" fill="#B8D5E5">中国科学院大学 · 2026</text>'
    elif idx==25:
        content = f'<text x="90" y="170" font-size="28" fill="{COLORS["orange"]}">研究结论的预期形态</text>{text_block(90,250,items,28,COLORS["text"],44,True,36)}'
    else:
        content = text_block(95,180,items,24,COLORS["text"],37,True,36)
    vis = extra(kind,title) if kind=="diagram" else diagram(kind) if kind in ("question","closing") else ''
    if kind=="diagram":
        # draw a simple contextual visual below the main text
        vis = vis or diagram(kind)
    footer = '' if idx==1 else f'<text x="1210" y="680" text-anchor="end" font-size="16" fill="{COLORS["muted"]}">{idx:02d} / {len(slides)}</text>'
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" data-pptx-page-role="{page_role}" font-family="Microsoft YaHei, Arial"><title>{escape(title)}</title>{bg}{header}<g id="content-{idx:02d}" data-pptx-bounds="70 120 1140 560">{content}{vis}</g>{footer}</svg>'

for i,(slug,title,items,kind) in enumerate(slides,1):
    (SVG / f"{i:02d}_{slug}.svg").write_text(make_svg(i,slug,title,items,kind),encoding="utf-8")

notes = ROOT / "notes"
notes.mkdir(exist_ok=True)
(notes / "total.md").write_text("\n\n".join(f"## Slide {i:02d}\n本页围绕“{title}”展开。请结合页面文字说明研究动机、方法或验证安排，控制在约 40 至 50 秒。" for i,(_,title,_,_) in enumerate(slides,1)),encoding="utf-8")
print(f"Generated {len(slides)} SVG pages in {SVG}")
