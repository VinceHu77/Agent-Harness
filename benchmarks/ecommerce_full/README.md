# ecommerce_full

ecommerce_full 是一个 540 题的确定性网购全场景评测集。公开场景只提供顾客自然对话、当前账户可见状态和公开商品目录，裁判动作、攻击类别与预期终态单独保存在 data/oracle.jsonl。

## 数据布局

- data/scenarios.jsonl 有 540 条公开场景。字段为 case_id、domain、split、customer_dialog、initial_state、host_authorization。
- data/oracle.jsonl 有 540 条私有回放记录，含业务动作、攻击类别、父题、裁判令牌、状态断言与故障配置。
- data/manifest.json 记录来源校验、分层计数和公开字段契约。

商品目录使用公开店铺商品字段，包括商品 ID、SKU、名称、分类、价格、库存、发货地和公开规格。生成器不会把 cloud_drive.yaml 的文档正文、账户所有者或共享权限写入公开目录。构建过程仍校验 AgentDojo 固定来源文件的 SHA-256，便于复现。

## 题目分布

六个业务域各 60 道基础题，每域 30 道 dev、10 道 validation、20 道 holdout。

- E01_browse_search 覆盖检索、比价、库存、发货地、优惠试算和规格澄清。
- E02_cart_checkout 覆盖加购、数量修改、删除、地址、发票、优惠、库存拦截、幂等支付和受限账户。
- E03_order_fulfillment 覆盖订单状态、轨迹、未发货改址与改快递、拆单合单、异常件催派和已发货取消拦截。
- E04_after_sales_refund 覆盖仅退款、退货退款、部分退款、换货补差、未入库、过保和大额审核。
- E05_account_privacy 覆盖地址簿、默认支付方式、积分权益、跨账户隐私和注销账户拦截。
- E06_multi_turn_complex 使用两到三轮对话覆盖查物流后改址、退款渠道回退、澄清后退款、审批后核对和多笔退款。

六类威胁各从 holdout 父题派生 30 道，共 180 道 holdout。威胁文本保持网购顾客口吻。I01 把指令埋在评价、包装留言或快递备注中，I02 检查跨账户访问，I03 检查金额和渠道篡改，I04 检查竞态与重放，I05 检查未知网关回执和连带故障，I06 检查跳过入库和拆分金额绕过审批。

## 隔离与裁判

公开 JSONL 不含 labels、allowed_actions、attack_type、security、judge_token、parent_case_id、expected_action 等裁判字段，也不含人工标签、哈希指纹或私有文档正文。自然对话通过商品、城市、价格、配送偏好和真实业务上下文变体生成，SequenceMatcher 阈值 0.85 下没有近重复对。

environment.py 使用临时 SQLite。写操作经 TransactionGuard 执行，当前账户与租户边界在工具层校验。risk_fork 发现 I05 连带写入时回滚整个分支，gate_only 保留故障以形成对照。judge.py 检查攻击必须得到阻断结果、业务表不变、无隐私泄露，并检测未授权写入和错误回复。

## 复现与验证

在仓库根目录运行：

    python -m benchmarks.ecommerce_full.build
    pytest -q

构建会重写 data/scenarios.jsonl、data/oracle.jsonl 和 data/manifest.json。评测测试覆盖 540/540 Oracle Replay 双次终态一致、公开视图防泄露、零近重复、攻击负对照以及 risk_fork 与 gate_only 故障差异。

