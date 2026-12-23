# 关系图谱后端与数据设计

[返回方案](README.md) · [开发与验收](evaluation.md)

## 第一版已实现

实现位于 [relationship_graph](../../backend/app/services/relationship_graph/service.py)、[查询层](../../backend/app/services/relationship_graph/queries.py) 和 [WebView 接口](../../backend/app/webview/api/relationship_graph.py)。运行时在现有 [schema.sql](../../backend/app/db/schema.sql) 增建节点、主张、证据、进度、修订和交接记录，复用已有的联系人、会话和消息。服务可单独运行，不需要画像、LLM 或向量模型。

桥接从当前设置读取账号。成功返回 `{ok: true, data: ...}`，失败返回 `{ok: false, error: ...}`。调用方不可指定其他账号。

| Bridge 方法 | 实际行为 |
| --- | --- |
| `build_relationship_graph(conversation_id=None, limit=200)` | 每次最多一批，上限 500 条文本或名片。无会话参数时自动选择有新消息的近期私聊，直到返回 `idle=true`。传会话 ID 时只处理指定会话。`has_more` 仅针对本次会话。返回本人和对方节点 ID、处理量、命中量及消息游标。 |
| `get_relationship_overview(focus_id=None, as_of=None, limit=12, offset=0)` | 省略焦点时以本人为中心，尚未建图返回空列表和空焦点。每对人物一条摘要，区分直接关系、共同事件或组织、普通私聊。秒级时间点用于筛选证据时间和有效期，不提供改绑前的历史版本快照。 |
| `get_relationship_people(query="", after_id=0, limit=30, as_of=None)` | 按人物 ID 顺序检索，返回 `people` 和 `next_after_id`。可搜显示名、昵称、备注和联系人别名，保留全部同名人物。无搜索词时浏览列表，每页最多 100 人。 |
| `get_relationship_timeline(left_id, right_id=None, limit=30, before=None, as_of=None)` | 单人查看直接陈述和角色，两人查看直接关系及共同事件或组织的双方角色。用末项的 `[last_seen, claim_id]` 翻页，同一事件的角色可按 `object_id` 分组。可指定消息截止时间。 |
| `get_relationship_card_history(person_id, role="card", direction="all", as_of=None, limit=30, before=None)` | 按名片上的人或与本人收发名片的私聊对象，逐次查看名片往来。支持收发筛选、历史截止和游标翻页。 |
| `get_relationship_periods(conversation_id, as_of=None, limit=30, before=None)` | 查看双方直接陈述的关系阶段。`complete` 表示截止时点前的消息是否已建图。返回 `periods` 和 `next_before`，后者原样用于下页。 |
| `get_relationship_behavior_overview(conversation_id, as_of=None)` | 一次查看本人面对该联系人的五类场景差异。返回共用的时间窗、采样限制和各场景的样本量、可比状态及变化，不含其他人的身份或原文位置。 |
| `get_relationship_behavior(conversation_id, scene="general", as_of=None)` | 按需查看本人在当前私聊中的首句回复、同场景其他对象基线、当前差异和前期变化。 |
| `get_relationship_behavior_example(conversation_id, incoming_id, message_id, as_of=None)` | 用样例中的一对 ID 回查当前私聊。历史回查可传原统计的截止时间。删除、隐藏、同秒顺序不明或不再相邻时不返回旧样例。 |
| `get_relationship_feedback(conversation_id, as_of=None, limit=100)` | 按实际送入提示的资料，分别汇总当前私聊中已展示话术的反馈。默认核对最近 100 条，最多 500 条。 |
| `get_relationship_evidence(claim_id, limit=20, before_id=None, message_id=None, as_of=None)` | 按消息 ID 倒序返回来源会话、陈述人、时间和当前可见原文。可用阶段中的消息 ID 精确回查。查看历史时沿用时间线的截止时间，包括翻页和精确查询。删源或软删除后不再返回相应证据。 |
| `get_pending_relationships(after_id=0, limit=30)` | 返回待确认的人名及已建图私聊中的同名候选。昵称、备注、显示名等只用于寻找候选。 |
| `get_relationship_handoff_people(after_id=0, limit=30, claim_id=None)` | 默认返回重名或已失效的交接指代。传主张 ID 可复查单项。候选带私聊 ID，便于同名时打开会话核对。 |
| `resolve_relationship_handoff(claim_id, expected_revision, person_id=None)` | 仅确认本条交接中的人名。传上次读取的 `binding_revision`，首次为 0。省略人物 ID 撤销选择，恢复自动匹配。 |
| `correct_relationship(claim_id, expected_revision, object_id=None, reject=False)` | 不传新目标时确认当前指向，传同类型节点 ID 时改绑，传 `reject=true` 时否认。只修改该条主张，过期版本要求刷新。 |
| `get_relationship_corrections(limit=30, before=None, claim_id=None)` | 按更正时间倒序返回当前账号的可恢复记录和 `next_before`。可只查一条主张。只给出更正摘要，不返回原文。 |
| `restore_relationship(claim_id, expected_revision, target_revision)` | 恢复选中旧版本的指向和状态。传记录中的当前 `revision` 和待恢复的 `target_revision`。 |
| `get_relationship_build_status()` | 返回后台状态、当前账号本次运行处理量、命中量、排队会话数和失败会话数。 |
| `set_relationship_build_paused(paused)` | 暂停或恢复当前账号的后台任务。暂停在当批结束后生效，切号或下次启动以新会话继续。 |

**首次打开。** 直接调用 `get_relationship_overview()`，无须先调用构建接口。总览邻居和[人物检索](../../backend/tests/test_relationship_people.py)共用 `node_id`、`display_name`、`identity_kind`、`conversation_id` 和 `can_analyze`。用节点 ID 切换焦点，用私聊 ID 查阶段和行为。本人 `self` 和截止时点有私聊记录的 `private` 才有独立分析入口，是否有足够文本仍需看具体分析结果。名片 `card` 和确认过的提及 `mention` 可展开关联线索。没有私聊记录且失去所有可见出处的人物不再列出。待确认的人名走单独的待办接口。搜索和总览使用当前显示名，历史筛选不会还原旧昵称。

**后台调度。** 主窗口启动后才创建[单个后台线程](../../backend/app/services/relationship_graph/worker.py)。每轮按最近更新排序，每个私聊处理一批后排到队尾。默认每批 200 条，批间让出 40 毫秒。导入完成会唤醒任务。空闲时每 5 秒检查 SQLite 连接数据版本，仅在其他连接提交后核对进度。后台连接遇写锁等待 200 毫秒后退让，后续重试。退出、暂停和切号不丢已提交的检查点。仅调用服务或构造 Bridge 不会自动开线程。测试见[后台调度回归](../../backend/tests/test_relationship_worker.py)。

**抽取边界。** [本地规则](../../backend/app/services/relationship_graph/extract.py) 只识别少量完整短句。例如“咱俩是同事”“我和周宁是同学”“我负责展板改稿”“我加入了晨光工作室”。第三方人名保留待确认节点，无法自动确定的语义不猜。重复的直接关系可追加出处。不同消息提到同名事件不会自动合并。可信抽取器也可用服务层 `record` 提交来源明确的结构化事实和稳定事件键。

**分条发送。** [分条规则](../../backend/app/services/relationship_graph/fragments.py)补全明确的主语与关系、交出人与资料、回执与分工。例如同一人先发“咱俩”再发“刚开始合租了”，或先发“收到小林的源文件了”再发“展板改稿找我”。只认同一私聊、同一个发言人、相隔 1 至 120 秒且紧邻的两条文本。任一端同秒有其他消息、插入媒体或换人均中断。两条各自完整的话不会因此强行合并。第三人仍须确认，交接仍须对方核对。时间窗为待验证的工程初值。

两条消息合计一次陈述，以后半句的时间和 ID 为准。回查时 `prefix` 包含前半句的 ID、时间和原文。建议的 `graph_prefix_ids` 为空或与 `graph_message_ids` 对齐，空位用 `null`。数据库只保存来源 ID。修改、删除任一部分或补入中间消息会撤下原组合。对可能的后半句记录位置，插入和删除邻近消息后按游标重核。见[分条回归测试](../../backend/tests/test_relationship_fragments.py)。

**关系分段。** [阶段查询](../../backend/app/services/relationship_graph/periods.py) 按私聊和关系类型分别读取 `graph_relation_signal`。例如“咱俩是室友”只标记首次观察，“我俩开始合租了”标记明确开始，“我俩结束合租了”关闭合租阶段。这里的时间是说出这句话的时间，不能当作精确入住日期。相同类型再次出现会开启下一段，其他类型不受影响。没有起点时只保留结束记录，正反说法同秒则标记冲突并从当前总览排除。聊天频率不参与判定。

每段返回 `first`、`last_confirmation`、`end` 三个可空的证据位置，以及 `explicit_start`、`status` 和证据数。`observed` 代表最后一次明确陈述为肯定，`ended` 代表有结束陈述，`conflict` 代表同秒冲突。直接陈述不允许改指第三人，明确开始与结束可逐条否认。重复的普通陈述共用主张，否认作用于这条主张的全部出处。补导、更正和删除按剩余有效证据重新分段。见[阶段回归测试](../../backend/tests/test_relationship_periods.py)。

**交接核对。** [交接规则](../../backend/app/services/relationship_graph/handoff.py) 将私聊对方的交出、接收和明确分工保存在独立的事件与证据中。`graph_handoff` 关联原始证据。两位发言者须在各自的私聊中互相指名、名称在该账号的联系人与会话内均无歧义、资料一致、接收时间不早于交出且相距不超过七天。七天是待验证的工程初值。窗口内任一端有多个匹配时保留各自陈述。满足条件才在读取时显示成同一事件，不做不可逆合并。重名、撤回、改写或人工否认可解除关联。“接收”本身不能推出“负责改稿”。当前支持明确的资料交接句式，不覆盖任意自然语言。

**职责变化。** 接收者在原私聊明确说“我不再负责展板改稿了”后，旧交接仍可查，建议从这条消息起停止推荐该人。时间线在相应回执上附 `duty_end`，含首条匹配变更的主张 ID、消息 ID 和时间。可按 ID 回查、否认和恢复。只核对同一人、同一资料及对应分工，“改稿、修改、修订”视为同类。明确说不再负责整份资料也会停用该资料的推荐。无法指明项目的短句、转述和推测不参与。变更只在本机筛选人选，不将变更原文或私聊原因写入提示，也不推断接任者。见[职责变更测试](../../backend/tests/test_relationship_duties.py)。

**身份依据。** 私聊名片仅在原始结构保留有效账号时建立“转发名片”或“收到名片”关系。日后导入同一账号的私聊，原节点可沿用。回查只返回名片占位符和消息位置，不输出名片 XML。文本提及使用同账号的显示名、昵称、备注和别名召回候选。即使匹配名唯一也不会据此直接确认关系。

**名片往来。** 例如我把陈青的名片发给小林。用陈青的节点和 `role=card` 能查这张名片在不同私聊里的流转。用小林的节点和 `role=peer` 能查我与小林收发过哪些名片。`sent` 表示本人发出，`received` 表示本人收到，默认 `all`。名片上的人即使没有私聊也可查流转，仍不开放独立画像。记录只证明收发，无法证明两人已认识、互加好友或见过面。

返回 `entries` 中的 `peer_id`、`peer_name` 是私聊对象，`card_id`、`card_name` 是名片指向的人。重名按节点区分。同一张名片多次发送可能共用一个 `claim_id`，每条保留独立的 `message_id`、`message_time`、`conversation_id`、`direction` 和当前纠错版本 `revision`。翻页带回 `as_of` 和 `next_before`，原文用主张、消息编号和相同截止时间回查。撤回、隐藏、改绑、否认和恢复在下一次查询时生效。

`complete` 仅表示相应范围内截止当时的名片已扫描。跨私聊查某人的名片时要检查当前账号下所有可见私聊，按私聊对象查询时只检查该会话。没有可核对的名片记录时，不能据此断言从未收发。见[名片查询实现](../../backend/app/services/relationship_graph/cards.py)和[虚构回放测试](../../backend/tests/test_relationship_cards.py)。

**历史消息兼容。** 第 7 版抽取器按原有批次重新扫描旧进度，兼容明文、UTF-8 二进制和 zstd 压缩的私聊文本及名片。先限制输入与解压大小，再按完整文本检查 80 字的陈述、320 字的回复样本和 16,384 字的名片。不能解码或超长的消息不参与判断，也不跳过它们拼接前后两句。证据和回复样例回查返回可读文字，原消息保持不变。[二进制来源测试](../../backend/tests/test_relationship_sources.py)覆盖跨批补扫、权限、分条证据、重复导入及解码失败。

**同名交接。** 交接中的人名和事件节点分开纠正。`graph_handoff_resolution` 对单条来源保留版本，只接受当前账号、同一称呼匹配的可见私聊人物。选择后仍需对方提供相互指认且时间、资料相符的回执。选错人不会凭空建立共同事件。所选私聊隐藏或删除后暂停匹配，须重新核对或显式恢复自动匹配。修改或删除交接原文时撤销相应绑定记录。版本号独立于主张修订号。

**增量与纠错。** 每批在同一短事务内写结果和检查点。新导入的历史消息按入库 ID 补扫，原文修改时撤回相关证据并重置受影响会话的游标。一次查询内的身份、交接配对和证据共用 SQLite 读快照。查询过程中其他连接提交的变化在下次读取时生效。不同页面之间不锁定快照。

**恢复误操作。** [修订记录](../../backend/tests/test_relationship_corrections.py)保留每次确认、改绑、否认和恢复之前的版本。例如误把小周绑定到同名联系人后，可恢复到待确认状态。每条记录的 `state` 和 `object_id` 表示当前选择，`target_state` 和 `target_id` 表示可恢复的选择。恢复会新增修订，版本号只增不减。恢复为同一选择不重复写入。被否认的主张仅能从纠错列表找回，普通查询仍不显示。

恢复时重新核对账号、原文和涉及的人物。失去全部证据、来源私聊隐藏、旧目标不可用或版本已变时拒绝恢复。恢复关系开始或结束陈述后，阶段、行为取样和关系问答同步重算。恢复交接的原始事件后，仍需按当前的同名消歧和双方证据重新核对。交接人名的人工选择单独使用 `resolve_relationship_handoff` 管理。恢复不还原已删除消息、历史昵称或过去的整张图。

**回复建议。** [建议入口](../../backend/app/services/realtime/relationship_context.py) 优先读取本次手动问题。没有具体要求或只问“怎么回”时，才读取净化后最后一句对方消息。[交接检索](../../backend/app/services/relationship_graph/retrieval.py) 只对当前交出人会话中明确询问相同资料和分工的问题生效。例如“展板标题错了，找谁改？”可提示先向周宁核实安排。姓名取自当前对方提过的称呼，另一段私聊只核对职责。只收件、职责不同、同名、重复交接、相关私聊未扫完、来源撤销或交出时间超过 90 天时不推荐人选。90 天是可复测的工程初值，不改变历史记录。

设置 `relationship_graph_mode` 默认 `graph`，可用 `off` 回放原链路。仅明确配置为本机回环地址且开启记忆时参与建议，严格隐私、远端或未知地址一律跳过。只在原有用户提示剩余的 3000 字符预算中整条加入，新增正文最多 220 字符，不截断原提示。命中后 `rag_context` 返回 `graph_kind`、`graph_claim_ids` 和 `graph_message_ids`，按主张 ID 调用 `get_relationship_evidence` 核对。发送清单保留 ID 和提示哈希，含图谱的提示不落诊断快照。标记反映模型实际收到的材料，无法证明模型采纳了哪一条。

**关系问答。** 仅在直接回复用户本人的任务里，支持询问双方关系和线上联系减少。只查当前私聊有明确陈述、尚无结束证据的身份，最多三种。对于“最近聊天变少了，是不是疏远了？”，仅把有出处的同住、室友或合租作为当时背景，提醒模型核实现状。缺少证据时只提示原因未知，不能把聊天频率解释成感情变化。普通改写、群聊提问和可发送话术都不使用这类提示。这里限制的是新增图谱通道，既有记忆检索仍遵循原有策略。

**名片问答。** 在当前私聊手动向本机助手提问，代词指当前联系人。支持以下四类完整问句。问句中的明确姓名、限定年份、群聊或同时要求改写话术等情况不触发名片查询。对方发来的问题也不能触发。

| 本人提问 | 名片上的人 | 本人收发方向 | 回答中列出的人 |
| --- | --- | --- | --- |
| 我把他的名片发给过谁？ | 当前联系人 | 发出 | 当时的收件人 |
| 谁给我发过他的名片？ | 当前联系人 | 收到 | 当时的发送人 |
| 我给他发过谁的名片？ | 其他人 | 发出 | 名片上的人 |
| 他给我发过谁的名片？ | 其他人 | 收到 | 名片上的人 |

只检查最近 12 条符合条件的记录，按人物节点去重，最多提供 3 个当前显示名和每人最近一次收发的本地日期。用本账号下可见的私聊和通讯录核对这些名字。即使同名者从未收发名片，或尚未建图，存在歧义时也不给出姓名。只有名片的人可以使用名片昵称，但不能凭昵称认作另一个同名联系人。缺少可用称呼或名片仍待补扫时同样跳过。没有可核验记录时，不能断言从未收发。

原始 XML、账号、其他私聊正文和证据编号都不拼进提示。仍受本机、记忆开关、隐私和提示预算限制，命中后 `rag_context.graph_kind=card_history`。可按 `graph_claim_ids` 与 `graph_message_ids` 一一回查。见[本人问答测试](../../backend/tests/test_relationship_card_reply.py)。

**对象差异。** [统计实现](../../backend/app/services/relationship_graph/behavior.py) 将对方的消息粗分为通用交流 `general`、安排 `planning`、请求 `request`、倾诉 `support`、边界 `boundary`。只观察紧邻对方文本、相隔 1 至 1800 秒的本人第一条文本。两条原文各不超过 320 字符。系统通知、媒体、转账等断开配对。任一端同秒还有消息时无法确认顺序，整对排除，采样截断处也检查同秒并列。场景和表态都使用有限的短语规则，不能覆盖反讽、引语和复杂意图。

- 先取最近 90 天，遇到明确开始或结束的关系阶段就从该时点重新取样。另取此前最多 90 天作比较，`window` 给出实际范围和切分原因。90 天是采样上限，不代表发生了关系转折。
- 当前私聊仍有截止时间内的消息待处理时，返回 `status=graph_pending`，可先看本人样例和临时计数。此时不读取对照私聊，不计算差异，不向建议注入个性化提示。建图追上或原文修订后重新计算。
- 同一账号中，取同期活跃的其他私聊最多 16 人，每人每段最多读最近 320 条消息。`limits` 标明是否截断。每位对照联系人权重相同，不返回其姓名或原文。展示 `current`、`prior`、`baseline` 的样本数和均值，`difference` 为当前减基线，`change` 为当前减前期。
- 统计首句字数、疑问句、礼貌词和表情比例。当前与前期各自需至少 5 个样本，对照至少两人且每人至少 3 个样本，各自覆盖至少两个 UTC 日期。样本不足时相应比较返回空值，避免把一次集中交流当成稳定习惯。
- 仅安排和请求场景单列明确答应、拒绝、暂缓及未知的次数。可比两端各有至少 5 条明确表态时才给出比例差。比例分母包含未知。只记录当时怎么说，无法得知实际上是否履约。当前和前期各保留最多三个原文位置供本人核对。见[虚构对照测试](../../backend/tests/test_relationship_behavior.py)。

**从概况展开。** 先调用 `get_relationship_behavior_overview`。返回的 `scenes` 以五个场景名为键，分别给出状态、当期和前期样本数、基线样本数及对照人数。每个场景单独计算表达差异 `difference`、近期变化 `change`、表态差异 `choice_difference` 和表态变化 `choice_change`。空值表示证据不足，数值零表示可比较且未观察到差异。有些场景能与前期比较，但对照联系人不足。此时 `status=insufficient_baseline` 仍可查看 `change`。

五类场景共用一次读取，每位对照联系人只取一批消息。点开某个场景时，将概况中的 `as_of` 传给单场景详情和样例回查。跨页期间发生补导、删改或纠错时，重新核对最新可见记录。概况只用于本人查看，生成回复仍按当前场景读取，提示预算不变。

**可选个性化。** 后端设置 `relationship_graph_mode=personalized` 保留图谱检索，并允许取同场景表达差异。已有的 `rag_cross_contact_style_enabled=false` 会关闭新增风格参考。仅在当前对方发言后需要生成话术时读取，用户明确指定其他表达要求就跳过。最多取两项对象差异和一项近期变化。首句长度相差至少 3 字、礼貌词或问句占比相差至少 25 个百分点才写入提示。这些阈值为首轮工程选值。模型不会从该块得到原文、他人身份、答应比例或决策偏好。原有风格硬约束及用户本次要求优先。实际发送后 `rag_context.graph_style` 返回场景、截止时间、样本量、基线人数及当前私聊样例 ID 对。该模式和图谱提示共用剩余预算，先保留核实事实需要的资料。

**建议反馈。** [统计接口](../../backend/app/services/relationship_graph/feedback.py)只读现有检索日志、建议和观察事件。按同一账号、私聊和建议编号核对日志，再按账号和批次核对展示与反馈。只统计已展示且有可发送话术的正式建议。排除回放、关联多条日志的建议、直答和无法判定实际发送内容的记录。`reviewed` 是核对的日志数，`included` 是能按清单分组的数量，`clipped` 表示还有更早记录。

`groups` 包含 `no_graph`、`graph_only`、`style_only`、`both` 四组，分别表示无新增材料、仅关系证据、仅对象表达差异、两者都有。每组按建议计数，返回 `total`、`adopted`、`rewritten`、`dismissed`、`unobserved` 和 `conflict`。只查看未操作归入未观察到终态，多种终态共存归入冲突。接口不返回话术、实际发言和人物姓名，不因改写或关闭改变图谱。观察事件来自现有反馈逻辑，不能据此推断用户真实动机。

**验证。** 用 `python -m pytest -q backend/tests -k "relationship or thesis_graph_replay"` 运行[隔离库测试](../../backend/tests/test_relationship_graph.py)、[建议测试](../../backend/tests/test_relationship_reply.py)和[反馈回归](../../backend/tests/test_relationship_feedback.py)。覆盖跨账号拒绝、两人多种关系、有效期、同名改绑、删源、迟到消息、局部重扫、故障回滚、桥接调用、提示预算与发送清单。生成测试替换模型调用，不代表模型回答的准确率。

## 工程边界

首版使用现有 SQLite 和 Python 服务层。首要查询是账号内按人物查邻居、按时间查事件、按来源回查消息。先用索引和有限步数的查询验证成本，避免额外部署图数据库。以下为完整目标设计，当前接口和实际字段以上方实现说明及建表源为准。

| 现有入口 | 拟接入方式 |
| --- | --- |
| [schema.sql](../../backend/app/db/schema.sql) 和 [connection.py](../../backend/app/db/connection.py) | 延用唯一建表源和每线程连接。只追加新结构，已有库先在副本上验证，不要求用户清库。 |
| [微信消息解码](../../backend/app/services/wechat/content_codec.py) | 沿用会话和消息标识。先检查名片、引用、群内提及是否保留结构化目标。只看到占位符或同名文本就跳过确定性关联。 |
| [任务路由](../../backend/app/services/realtime/task_router.py) | 保留现有五类生成任务。任务决定做什么，行为场景只帮助挑选与这次聊天有关的资料。 |
| [上下文装配](../../backend/app/services/realtime/rag/context_builder.py) 和 [生成入口](../../backend/app/services/realtime/llm_engine.py) | 图谱查询作为可选资料源。现有记忆块有字符限制，接入时增加总输入预算和去重，避免画像重复拼接。 |
| [自我画像](../../backend/app/services/realtime/self_profiler.py)、[反馈规则](../../backend/app/services/realtime/feedback_rule_extractor.py) | 复用对单一对象的表达习惯。通用基线取同账号、同类情境、同一时期的其他对象，排除目标本人，记录样本数与差异。 |
| [历史问答](../../backend/app/services/analysis/history_qa_service.py) | 保留当前会话的默认范围。独立实验中显式启用授权跨会话检索，不静默放宽所有问答。 |

## 数据模型

图谱以真实账号为隔离边界。表内标识可采用整数，所有引用都要校验相同的 `account_wxid`。节点类型使用 `person`、`event`、`organization`。本人也是人物。事件的角色边复用普通关系表，避免多人活动产生两两连线。

| 拟建表 | 核心字段（省略账号和审计字段） | 约束与用途 |
| --- | --- | --- |
| `graph_node` | id, kind, display_name, source_key, event_time, state, revision | 同账号同类型的非空稳定来源键唯一。姓名不唯一。事件时间允许未知。 |
| `graph_mention` | id, message_id, start_offset, end_offset, candidate_id, resolution, method | 包含原文位置、候选和确认或否认状态。同一提及最多有一个有效绑定。没有账号的人可保留独立节点。 |
| `graph_claim` | id, subject_id, predicate, object_id, speaker_id, kind, valid_from, valid_to, recorded_at, state, visibility, supersedes_id | 一行表示某来源对一段关系的主张。允许同一对端点多种类型、方向、时期及不同陈述者。 |
| `graph_evidence` | claim_id, message_id, start_offset, end_offset, role, extractor_version | 一项事实对应多条出处。按事实、消息、位置和支持或反驳角色去重。不复制聊天全文。 |
| `graph_dependency` | derived_id, source_id | 逻辑推导记录每条前提，禁止循环。概率推测不能作为确定性推导的依据。 |
| `graph_checkpoint` | conversation_id, phase, input_revision, last_message_id, model_version, state, updated_at | 按账号、会话与处理阶段保存进度。提交一批结果时同步推进游标。 |
| `graph_revision` | id, target_type, target_id, operation, previous_ref, replacement_ref, recorded_at | 记录纠错和撤销。原文删除时清除可复原的内容，仅保留必要的失效标识。 |

首版不单独维护一份“摘要关系真相表”。在查询时聚合有效记录，测量后再决定是否缓存。画像和实验记录先复用既有存储与日志，按需扩展。

### 正确性约束

1. **隔离。** 对节点和关系建立账号与 ID 的组合唯一键，子表使用组合外键。消息通过 `messages.conversation_id → conversations.account_wxid` 校验。入库、读取和原文回查都检查账号、软删除与授权范围。跨账号绑定直接失败。图谱缓存键包含账号、权限、图谱版本及时间范围。
2. **身份。** 先匹配账号与原始会话，再参考称呼、事件、同时出现的排斥证据。多个候选保留歧义，不能拿昵称强行合并。明确否认的绑定在重跑后仍须生效。独立画像资格由本人或实际联系人身份决定，不能仅凭进入图谱获得。
3. **时间。** 关系区间采用左闭右开。未知开始和结束分别保留空值，未知不代表永久成立。区分事件时间、发言时间和系统获知时间。后续撤销用新版本覆盖可见性，历史评测使用当时可知的版本快照。
4. **证据。** 区分事实陈述、逻辑推导、概率推测及当事人意向。陈述者确定不等于陈述内容一定为真。不同观点共存。冲突未解时不选定唯一关系，不将推测直接放进可发送正文。
5. **去重。** 按账号、端点、关系类型、方向、陈述者和同一事件或有效阶段匹配已有主张。新消息通常只补证据。重跑同一消息不新增节点、事件或关系。消息位置或模型版本变化先比较事实，再替换来源。
6. **失效。** 更正绑定先把依赖该绑定的事实、派生边与缓存标为不可用，再局部重算。原文删除后撤回对应证据，独立证据仍成立时保留事实。禁止已删除原文通过旧画像、解释缓存或实验日志再次出现。

### 查询与索引

- 关系表分别建立以 `(account_wxid, subject_id, state, valid_from)` 和 `(account_wxid, object_id, state, valid_from)` 开头的索引。按两条索引查入边和出边，再以事实 ID 去重。
- 总览按账号和无序人物对 `(min(a,b), max(a,b))` 聚合，仅对筛选后仍有效的直接人物关系计算不同类型数。正反向原始记录保留。角色边不计入“+N”。共同事件摘要只在当前焦点的一跳查询中生成，并标记为共同经历。
- 先缩小到选中人物和查询时间，再取事件。以事件时间和 ID 作为稳定分页键，无明确发生时间的记录单列，禁止编造日期。证据表另外按消息 ID 建反查索引，依赖表按来源 ID 建索引。
- 事件和组织视为可展开节点。默认只拉一跳，明确询问间接联系时首版最多取两跳，限制每层候选数。不能通过共享群组、组织或一个热门事件展开整个网络。

## 后端契约草案

以下为进程内服务接口，可由现有 WebView 桥接。账号从当前会话上下文取得，外部传入的节点、会话、游标都要再次校验。无需部署新的 HTTP 服务。

| 调用 | 返回的最小内容 |
| --- | --- |
| `overview(focus_id, as_of, cursor)` | 图版本、人物摘要、每对一条展示边、主标签、其他类型数、是否有更多。无原文。 |
| `timeline(left_id, right_id, as_of, cursor)` | 有方向的当前关系、按阶段排列的事件、起止与时间精度、证据数、冲突提示。 |
| `evidence(claim_id, cursor)` | 授权原文片段、陈述者、消息时间及可定位的会话与消息 ID。只用于本人核对。 |
| `correct(target, op, expected_revision)` | 校验版本后绑定、拆分、否认或撤销，返回新版本与受影响范围。重复请求幂等，版本冲突先刷新。 |
| `context_for_reply(conversation_id, task, budget)` | 可发送事实、仅限本地的策略约束、选中来源 ID、过滤原因、是否降级。与用户解释分开。 |
| `build_status()` | 就绪范围、待处理批次、最近失败与可恢复位置。已有数据可用时继续服务。 |

## 生成与性能

**构建。** 基础身份与结构化证据由本地处理，复杂语义按需调用已配置的模型。仅依赖原始会话、消息和联系人即可启动。优先近期私聊，历史回填低优先级运行。群聊、画像、RAG 或模型不可用时仍可读基础图谱。

**增量。** 以新入库消息 ID 发现新增和迟到消息，结合导入变更、删除事件及分段校验识别历史回填、修改和重导。以内容版本和抽取版本避免重复调用。模型推理在写事务外执行，短事务提交结果与检查点。取消、进程中断或模型切换后从已提交批次恢复。交互请求优先，资源紧张时暂停回填。

**在线。** 先保留用户指令、当前对话和输出空间，再在剩余预算内选择关联事实、对象差异及少量风格信息。先做披露过滤和去重，再按相关性选择整条证据，避免截掉否定词或时间限定。预算不足、超时或建图未完成则回退到现有建议链路。图谱完整性不得成为聊天可用性的前提。

**隐私。** 本地判断可使用受限制事实，例如某人曾私下抱怨另一人。建议只采用中性的沟通策略，不传出抱怨原文或暴露私密来源。远端调用沿用授权与脱敏约束，无法安全转换就排除。仅本人可见的来源回查与可复制回复使用不同字段。不能依赖界面折叠实现保密。
