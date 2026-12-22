-- Chrono Trace 数据库表结构设计
-- 参考 EchoTrace 设计，适配 Chrono Trace 的长期分析 + 短期实时建议场景

-- ========================================
-- 1. 会话（对话）表
-- ========================================
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,              -- 归属微信账号 wxid
    username TEXT NOT NULL,                  -- 微信username（唯一标识）
    display_name TEXT NOT NULL,              -- 显示名称（备注名 > 昵称 > username）
    remark TEXT,                             -- 备注名
    nickname TEXT,                           -- 昵称
    avatar_path TEXT,                        -- 头像路径（可选，预留扩展）
    conversation_type TEXT DEFAULT 'private', -- 会话类型: private, group
    platform TEXT DEFAULT 'wechat',          -- 平台：wechat（预留扩展）
    created_at INTEGER NOT NULL,             -- 首次聊天时间戳（秒）
    updated_at INTEGER NOT NULL,             -- 最后一条消息时间戳（秒）
    message_count INTEGER DEFAULT 0,         -- 消息总数
    is_deleted INTEGER DEFAULT 0,            -- 是否已删除（软删除）
    analysis_stale INTEGER NOT NULL DEFAULT 1, -- 分析结果待更新（导入/监听写入新消息时置1）
    analysis_message_count INTEGER,          -- 最近一次分析完成时的消息数快照
    analysis_watermark_ts INTEGER,           -- 最近一次分析完成时 MAX(timestamp)（展示/行级增量预留）
    UNIQUE(account_wxid, username, platform)
);

CREATE INDEX IF NOT EXISTS idx_conversations_account_username ON conversations(account_wxid, username);
CREATE INDEX IF NOT EXISTS idx_conversations_account_updated_at ON conversations(account_wxid, updated_at DESC);


-- ========================================
-- 2. 联系人表
-- ========================================
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,              -- 归属微信账号 wxid
    username TEXT NOT NULL,                  -- 微信username
    nickname TEXT,                           -- 昵称
    remark TEXT,                             -- 备注名
    alias TEXT,                              -- 微信号
    phone TEXT,                              -- 电话（部分用户可见）
    contact_type TEXT DEFAULT 'friend',      -- 类型: friend, stranger, official, chatroom_member
    avatar_path TEXT,                        -- 头像路径
    is_friend INTEGER DEFAULT 1,             -- 是否为好友
    is_deleted INTEGER DEFAULT 0,            -- 是否已删除
    created_at INTEGER,                      -- 添加时间
    updated_at INTEGER,                      -- 更新时间
    UNIQUE(account_wxid, username)
);

CREATE INDEX IF NOT EXISTS idx_contacts_account_username ON contacts(account_wxid, username);


-- ========================================
-- 3. 消息表
-- ========================================
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,        -- 关联会话ID
    local_id INTEGER,                        -- 微信本地消息ID
    talker TEXT NOT NULL,                    -- 对方username（群聊时为群ID）
    sender TEXT,                             -- 发送者username（群聊消息时有效）
    is_sender INTEGER NOT NULL,              -- 是否为本人发送（1=发送，0=接收）
    message_type INTEGER NOT NULL,           -- 消息类型（1=文本，3=图片，34=语音，43=视频等）
    content TEXT,                            -- 消息内容（文本消息）
    media_path TEXT,                         -- 媒体文件路径（图片/语音/视频，预留）
    timestamp INTEGER NOT NULL,              -- 消息时间戳（秒）
    source TEXT DEFAULT 'long',              -- 数据来源: long（长期导入）, realtime（实时监听）
    emotion REAL,                            -- 情绪分值（可选，AI分析后填充）
    created_at INTEGER NOT NULL,             -- 导入时间
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, timestamp DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_conv_local_unique
ON messages(conversation_id, local_id, timestamp)
WHERE local_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_messages_timestamp ON messages(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_messages_source ON messages(source);
CREATE INDEX IF NOT EXISTS idx_messages_type ON messages(message_type);


-- ========================================
-- 4. 分段分析结果表
-- ========================================
-- 用于存储按时间段（周/月）聚合的分析结果
CREATE TABLE IF NOT EXISTS analysis_segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,        -- 关联会话ID
    from_ts INTEGER NOT NULL,                -- 时间段起始（秒）
    to_ts INTEGER NOT NULL,                  -- 时间段结束（秒）
    summary TEXT,                            -- 总结摘要
    metrics_json TEXT,                       -- 统计指标JSON: {total, sent, received, emotion_avg, keywords:[], ...}
    created_at INTEGER NOT NULL,             -- 分析生成时间
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_analysis_conversation ON analysis_segments(conversation_id);
CREATE INDEX IF NOT EXISTS idx_analysis_time_range ON analysis_segments(from_ts, to_ts);


-- ========================================
-- 5. 建议记录表
-- ========================================
-- 存储LLM生成的话术建议
CREATE TABLE IF NOT EXISTS suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,        -- 关联会话ID
    intent TEXT NOT NULL,                    -- 意图: intimate(亲密), maintain(维持), distance(疏远)
    summary TEXT,                            -- 建议摘要
    speech_json TEXT,                        -- 话术列表JSON: ["话术1", "话术2", ...]
    source TEXT DEFAULT 'manual',            -- 来源: manual（手动触发）, realtime（实时生成）
    context_json TEXT,                       -- 上下文信息JSON（最近N条消息等）
    created_at INTEGER NOT NULL,             -- 生成时间
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_suggestions_conversation ON suggestions(conversation_id);
CREATE INDEX IF NOT EXISTS idx_suggestions_source ON suggestions(source);
CREATE INDEX IF NOT EXISTS idx_suggestions_created_at ON suggestions(created_at DESC);


-- ========================================
-- 6. 配置表
-- ========================================
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,                -- 配置键
    value TEXT,                              -- 配置值
    updated_at INTEGER NOT NULL              -- 更新时间
);

-- 默认配置
INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES 
    ('llm_model', 'local', strftime('%s', 'now')),
    ('realtime_interval_minutes', '30', strftime('%s', 'now')),
    ('analysis_range_days', '7', strftime('%s', 'now')),
    ('wechat_db_key', '', strftime('%s', 'now'));


-- ========================================
-- 7. 运行时事件表（可选）
-- ========================================
-- 用于记录实时监听、错误、心跳等事件
CREATE TABLE IF NOT EXISTS runtime_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,                -- 事件类型: heartbeat, error, realtime_message, import等
    payload_json TEXT,                       -- 事件数据JSON
    created_at INTEGER NOT NULL              -- 事件发生时间
);

CREATE INDEX IF NOT EXISTS idx_runtime_events_type ON runtime_events(event_type);
CREATE INDEX IF NOT EXISTS idx_runtime_events_created_at ON runtime_events(created_at DESC);


-- ========================================
-- 8. 导入记录表
-- ========================================
-- 记录每次导入操作的元数据
CREATE TABLE IF NOT EXISTS import_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    import_type TEXT NOT NULL,               -- 导入类型: wechat_full, wechat_incremental
    total_messages INTEGER DEFAULT 0,        -- 导入消息数
    total_conversations INTEGER DEFAULT 0,   -- 导入会话数
    status TEXT DEFAULT 'pending',           -- 状态: pending, success, failed
    error_message TEXT,                      -- 错误信息（如果失败）
    started_at INTEGER NOT NULL,             -- 开始时间
    completed_at INTEGER,                    -- 完成时间
    metadata_json TEXT                       -- 其他元数据JSON
);

CREATE INDEX IF NOT EXISTS idx_import_records_status ON import_records(status);
CREATE INDEX IF NOT EXISTS idx_import_records_started_at ON import_records(started_at DESC);


-- ========================================
-- 9. 实时消息暂存表
-- ========================================
-- 用于临时存储实时监听到的消息,会话结束后可处理迁移
CREATE TABLE IF NOT EXISTS realtime_message_buffer (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,             -- 归属微信账号 wxid
    
    -- 监听对象信息
    talker_username TEXT NOT NULL,          -- 对话对象username
    talker_display_name TEXT NOT NULL,      -- 对话对象显示名称
    
    -- 消息内容
    message_hash TEXT,                      -- 项目内生成的稳定消息哈希，用于去重
    runtime_id TEXT,                        -- 监听器提供的运行时消息ID
    sender_attr TEXT NOT NULL,              -- 发送者属性: self(本人), friend(对方), system(系统)
    content TEXT,                           -- 消息内容
    message_type TEXT,                      -- 消息类型(text/image/voice等)
    
    -- 时间信息
    timestamp INTEGER NOT NULL,             -- 消息时间戳(秒)
    captured_at INTEGER NOT NULL,           -- 抓取时间(秒)
    visible_index INTEGER DEFAULT -1,       -- 首次抓取时在可见消息列表中的顺序（用于同时间段稳定排序）
    
    -- 状态管理
    is_processed INTEGER DEFAULT 0,         -- 是否已处理(0=未处理, 1=已处理)
    batch_id TEXT,                          -- 批次ID(同一次监听的消息共享,用于批量处理)
    
    created_at INTEGER NOT NULL             -- 记录创建时间
);

CREATE INDEX IF NOT EXISTS idx_realtime_buffer_account_talker ON realtime_message_buffer(account_wxid, talker_username);
CREATE INDEX IF NOT EXISTS idx_realtime_buffer_account_batch ON realtime_message_buffer(account_wxid, batch_id);
CREATE INDEX IF NOT EXISTS idx_realtime_buffer_account_processed ON realtime_message_buffer(account_wxid, is_processed);
CREATE INDEX IF NOT EXISTS idx_realtime_buffer_account_timestamp ON realtime_message_buffer(account_wxid, timestamp);
CREATE INDEX IF NOT EXISTS idx_realtime_buffer_account_hash ON realtime_message_buffer(account_wxid, message_hash);


-- ========================================
-- 10. 消息预处理缓存表
-- ========================================
-- 存储清洗后的消息内容和统计信息，避免重复处理
CREATE TABLE IF NOT EXISTS message_preprocessed (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL UNIQUE,         -- 关联 messages.id
    conversation_id INTEGER NOT NULL,           -- 关联 conversations.id (冗余字段，便于查询)
    
    -- 清洗后的内容
    cleaned_content TEXT,                       -- 清洗后的文本内容
    
    -- 统计信息
    char_count INTEGER DEFAULT 0,               -- 字符数（不含空格）
    word_count INTEGER DEFAULT 0,               -- 词数（jieba分词）
    is_valid INTEGER DEFAULT 0,                 -- 是否为有效消息（1=有效，0=无效）
    
    -- 元数据标记
    has_xml INTEGER DEFAULT 0,                  -- 是否包含XML系统消息
    has_media INTEGER DEFAULT 0,                -- 是否包含媒体标签
    
    -- 时间戳
    created_at INTEGER NOT NULL,                -- 预处理时间
    
    FOREIGN KEY (message_id) REFERENCES messages(id) ON DELETE CASCADE,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_preprocessed_message ON message_preprocessed(message_id);
CREATE INDEX IF NOT EXISTS idx_preprocessed_conversation ON message_preprocessed(conversation_id);
CREATE INDEX IF NOT EXISTS idx_preprocessed_valid ON message_preprocessed(is_valid);


-- ========================================
-- 11. 特征提取：会话表
-- ========================================
-- 存储切分后的对话会话，记录每个会话的起止时间、消息数和发起者
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    start_time INTEGER NOT NULL,          -- 会话开始时间戳（秒）
    end_time INTEGER NOT NULL,            -- 会话结束时间戳（秒）
    message_count INTEGER NOT NULL,       -- 会话中的消息总数
    initiator TEXT NOT NULL,              -- 会话发起者: 'user' 或 'other'
    source TEXT DEFAULT 'long',           -- 数据来源: long=长期导入, realtime=实时监听
    created_at INTEGER NOT NULL,          -- 分析完成时间戳（秒）
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    CHECK (initiator IN ('user', 'other')),
    CHECK (end_time >= start_time),
    CHECK (message_count >= 1)
);

CREATE INDEX IF NOT EXISTS idx_sessions_conversation ON sessions(conversation_id, start_time DESC);


-- ========================================
-- 12. 特征提取：响应时间表
-- ========================================
-- 存储每对发送-回复消息的响应时间，标记异常值
CREATE TABLE IF NOT EXISTS response_times (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    sent_message_id INTEGER NOT NULL,     -- 发送的消息ID
    reply_message_id INTEGER NOT NULL,    -- 回复的消息ID
    response_time_seconds REAL,           -- 响应时间（秒），NULL表示异常值
    is_abnormal INTEGER DEFAULT 0,        -- 是否异常值：0=正常, 1=异常
    abnormal_reason TEXT,                 -- 异常原因：'negative', 'too_long', 'single_message'
    source TEXT DEFAULT 'long',           -- 数据来源
    created_at INTEGER NOT NULL,          -- 记录创建时间戳（秒）
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    FOREIGN KEY (sent_message_id) REFERENCES messages(id) ON DELETE CASCADE,
    FOREIGN KEY (reply_message_id) REFERENCES messages(id) ON DELETE CASCADE,
    CHECK (is_abnormal IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_response_times_conversation ON response_times(conversation_id, response_time_seconds);
CREATE INDEX IF NOT EXISTS idx_response_times_abnormal ON response_times(is_abnormal);


-- ========================================
-- 13. 特征提取：主动性统计表（聚合结果）
-- ========================================
-- 存储每个对话的主动性聚合统计（主动率、会话数分布）
CREATE TABLE IF NOT EXISTS initiative_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL UNIQUE,  -- 每个会话一条记录
    total_sessions INTEGER NOT NULL,          -- 总会话数
    user_initiated_sessions INTEGER NOT NULL, -- 用户主动发起的会话数
    other_initiated_sessions INTEGER NOT NULL,-- 对方主动发起的会话数
    initiative_rate REAL NOT NULL,            -- 对方主动率（0-1）
    last_updated INTEGER NOT NULL,            -- 最后更新时间戳（秒）
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    CHECK (total_sessions = user_initiated_sessions + other_initiated_sessions),
    CHECK (initiative_rate >= 0.0 AND initiative_rate <= 1.0),
    CHECK (total_sessions > 0)
);


-- ========================================
-- 14. 特征提取：字数统计表（聚合结果）
-- ========================================
-- 存储字数统计，支持整体统计和按会话统计
CREATE TABLE IF NOT EXISTS word_counts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    session_id INTEGER,                       -- NULL表示整体统计
    user_char_count INTEGER NOT NULL,         -- 用户字数
    other_char_count INTEGER NOT NULL,        -- 对方字数
    char_ratio REAL NOT NULL,                 -- 字数比（对方/用户）
    last_updated INTEGER NOT NULL,            -- 最后更新时间戳（秒）
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
    CHECK (user_char_count >= 0),
    CHECK (other_char_count >= 0),
    CHECK (char_ratio >= 0)
);

CREATE INDEX IF NOT EXISTS idx_word_counts_conversation ON word_counts(conversation_id);
CREATE INDEX IF NOT EXISTS idx_word_counts_session ON word_counts(session_id);


-- ========================================
-- 15. 好感度分析：情感缓存表
-- ========================================
-- 缓存情感分析结果,避免重复计算
CREATE TABLE IF NOT EXISTS sentiment_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL UNIQUE,          -- 关联 messages.id
    polarity INTEGER NOT NULL,                   -- -1 (负面), 0 (中性), 1 (正面)
    intensity REAL NOT NULL,                     -- -1.0 到 1.0
    embedding_vector BLOB,                       -- 384维向量 (序列化为字节)
    created_at INTEGER NOT NULL,                 -- 缓存时间戳
    ctx_used TEXT,                               -- 分析时的上文串（ctx 口径指纹；
                                                 -- 与当前上文不一致即重算，见
                                                 -- sentiment_context/preprocessing_orchestrator）
    FOREIGN KEY (message_id) REFERENCES messages(id) ON DELETE CASCADE,
    CHECK (polarity IN (-1, 0, 1)),
    CHECK (intensity >= -1.0 AND intensity <= 1.0)
);

CREATE INDEX IF NOT EXISTS idx_sentiment_cache_message ON sentiment_cache(message_id);

-- ========================================
-- 15.5 嵌入向量持久缓存（分析增量化的 L2）
-- ========================================
-- text→vector 是模型的纯函数：按 (content_sha1, model, device) 落库后，
-- 重复分析/增量导入后重分析只嵌新文本，其余走缓存（实测嵌入占分析
-- 耗时 99%）。ALGO_VERSION bump 不需要清本表；换模型 repo id / 切换
-- 设备自动键隔离；零向量兜底禁止写入。
CREATE TABLE IF NOT EXISTS embedding_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content_sha1 TEXT NOT NULL,              -- sha1(text utf-8)
    model TEXT NOT NULL,                     -- EMBEDDING_MODEL_REPO_ID
    device TEXT NOT NULL,                    -- 解析后设备 'cpu'|'cuda'（auto 漂移不入键）
    dim INTEGER NOT NULL,                    -- 模型原生维度（bge-small 512）
    vector BLOB NOT NULL,                    -- float32 little-endian 原始字节（非 pickle 非 fp16）
    created_at INTEGER NOT NULL,
    UNIQUE(content_sha1, model, device)  -- 此 UNIQUE 自动建索引，L2 批查(sha1 IN + model + device)直接命中；已有两轮审查误判缺索引
);

CREATE INDEX IF NOT EXISTS idx_embedding_cache_created ON embedding_cache(created_at);


-- 实时消息轮询使用的轻量情感缓存（历史数据库也由 message_query 幂等补建）
CREATE TABLE IF NOT EXISTS realtime_sentiment_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL UNIQUE,
    polarity INTEGER,
    intensity REAL,
    confidence REAL,
    raw_score REAL,
    rules_applied TEXT,
    created_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_realtime_sentiment_message
    ON realtime_sentiment_cache(message_id);


-- ========================================
-- 16. 好感度分析：发言单元表
-- ========================================
-- 存储合并后的发言单元 (连续5分钟内同一发送者的消息)
CREATE TABLE IF NOT EXISTS speech_units (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    message_ids TEXT NOT NULL,                   -- 逗号分隔的消息ID列表 (如 "123,124,125")
    sender TEXT NOT NULL,                        -- 'user' 或 'other'
    first_message_timestamp INTEGER NOT NULL,    -- 发言单元第一条消息时间戳
    last_message_timestamp INTEGER NOT NULL,     -- 发言单元最后一条消息时间戳
    message_count INTEGER NOT NULL,              -- 发言单元包含的消息数
    created_at INTEGER NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    CHECK (sender IN ('user', 'other')),
    CHECK (message_count >= 1),
    CHECK (first_message_timestamp <= last_message_timestamp)
);

CREATE INDEX IF NOT EXISTS idx_speech_units_conversation ON speech_units(conversation_id, first_message_timestamp);


-- ========================================
-- 17. 好感度分析：交互对表
-- ========================================
-- 存储构建的交互对 (speech_unit_A → speech_unit_B)
CREATE TABLE IF NOT EXISTS interaction_pairs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    from_speech_unit_id INTEGER NOT NULL,        -- 发起方发言单元ID
    to_speech_unit_id INTEGER NOT NULL,          -- 响应方发言单元ID
    time_gap INTEGER NOT NULL,                   -- 两个发言单元之间的时间间隔 (秒)
    semantic_similarity REAL,                    -- 余弦相似度 (可选,稍后计算)
    from_polarity INTEGER NOT NULL,              -- 发起方情感极性 (-1, 0, 1)
    to_polarity INTEGER NOT NULL,                -- 响应方情感极性 (-1, 0, 1)
    from_intensity REAL NOT NULL,                -- 发起方情感强度 (-1.0 到 1.0)
    to_intensity REAL NOT NULL,                  -- 响应方情感强度 (-1.0 到 1.0)
    is_negative_initiation INTEGER DEFAULT 0,    -- 是否为负面情绪发起 (1=是)
    is_empathetic_response INTEGER DEFAULT 0,    -- 是否为共情响应 (1=是)
    created_at INTEGER NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    FOREIGN KEY (from_speech_unit_id) REFERENCES speech_units(id) ON DELETE CASCADE,
    FOREIGN KEY (to_speech_unit_id) REFERENCES speech_units(id) ON DELETE CASCADE,
    CHECK (time_gap >= 0),
    CHECK (from_polarity IN (-1, 0, 1)),
    CHECK (to_polarity IN (-1, 0, 1)),
    CHECK (from_intensity >= -1.0 AND from_intensity <= 1.0),
    CHECK (to_intensity >= -1.0 AND to_intensity <= 1.0),
    CHECK (is_negative_initiation IN (0, 1)),
    CHECK (is_empathetic_response IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_interaction_pairs_conversation ON interaction_pairs(conversation_id);
CREATE INDEX IF NOT EXISTS idx_interaction_pairs_from_unit ON interaction_pairs(from_speech_unit_id);
CREATE INDEX IF NOT EXISTS idx_interaction_pairs_to_unit ON interaction_pairs(to_speech_unit_id);


-- ========================================
-- 18. 好感度分析：配置表
-- ========================================
-- 存储每个对话的配置 (权重、阈值、关键词)
CREATE TABLE IF NOT EXISTS affinity_config (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL UNIQUE,
    config_version INTEGER DEFAULT 1,
    -- 维度权重 (必须总和为1.0)
    weight_emotional_resonance REAL DEFAULT 0.30,
    weight_chat_positivity REAL DEFAULT 0.30,
    weight_attitude_tendency REAL DEFAULT 0.20,
    weight_preference_compatibility REAL DEFAULT 0.20,
    -- 阈值配置
    reply_timeliness_threshold INTEGER DEFAULT 3600,            -- 回复及时阈值 (秒, 默认1小时)
    topic_continuity_time_window INTEGER DEFAULT 604800,        -- 话题延续时间窗口 (秒, 默认7天)
    similarity_threshold_initiation REAL DEFAULT 0.40,          -- 相似度阈值 (用于判定新话题)
    sliding_window_size INTEGER DEFAULT 5,                      -- 滑动窗口大小
    -- 关键词自定义 (JSON格式)
    custom_keywords_json TEXT,                                 -- 自定义关键词覆盖
    preference_keywords_json TEXT,                             -- 用户提供的喜好关键词
    -- 元数据
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    CHECK (reply_timeliness_threshold > 0),
    CHECK (topic_continuity_time_window >= 86400),
    CHECK (similarity_threshold_initiation >= 0.0 AND similarity_threshold_initiation <= 1.0),
    CHECK (sliding_window_size >= 3)
);

CREATE INDEX IF NOT EXISTS idx_affinity_config_conversation ON affinity_config(conversation_id);


-- ========================================
-- 19. 好感度分析：关键词库表
-- ========================================
-- 存储全局关键词库 (默认集合 + 用户扩展)
CREATE TABLE IF NOT EXISTS keyword_libraries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,                     -- 'positive', 'negative', 'empathy', 'soothing', 'privacy', 'holiday'
    keyword TEXT NOT NULL,
    is_custom INTEGER DEFAULT 0,                -- 1=用户添加, 0=默认关键词
    created_at INTEGER NOT NULL,
    UNIQUE(category, keyword)
);

CREATE INDEX IF NOT EXISTS idx_keyword_libraries_category ON keyword_libraries(category);

-- 填充默认关键词 (is_custom=0, 不可删除)
-- 使用 INSERT OR IGNORE 避免重复插入；建库脚本每次启动都会执行，
-- 扩充种子对已有库在下一次启动时自动补齐（用户删除过的默认词会复活，既有行为）
INSERT OR IGNORE INTO keyword_libraries (category, keyword, is_custom, created_at) VALUES
-- Positive (正面词) - 25个
('positive', '哈哈', 0, strftime('%s', 'now')),
('positive', '谢谢', 0, strftime('%s', 'now')),
('positive', '开心', 0, strftime('%s', 'now')),
('positive', '高兴', 0, strftime('%s', 'now')),
('positive', '棒', 0, strftime('%s', 'now')),
('positive', '赞', 0, strftime('%s', 'now')),
('positive', '喜欢', 0, strftime('%s', 'now')),
('positive', '爱', 0, strftime('%s', 'now')),
('positive', '幸福', 0, strftime('%s', 'now')),
('positive', '满足', 0, strftime('%s', 'now')),
('positive', '感动', 0, strftime('%s', 'now')),
('positive', '温暖', 0, strftime('%s', 'now')),
('positive', '治愈', 0, strftime('%s', 'now')),
('positive', '惊喜', 0, strftime('%s', 'now')),
('positive', '期待', 0, strftime('%s', 'now')),
('positive', '有趣', 0, strftime('%s', 'now')),
('positive', '好玩', 0, strftime('%s', 'now')),
('positive', '有意思', 0, strftime('%s', 'now')),
('positive', '不错', 0, strftime('%s', 'now')),
('positive', '太好了', 0, strftime('%s', 'now')),
('positive', '舒服', 0, strftime('%s', 'now')),
('positive', '放松', 0, strftime('%s', 'now')),
('positive', '可爱', 0, strftime('%s', 'now')),
('positive', '心动', 0, strftime('%s', 'now')),
('positive', '幸运', 0, strftime('%s', 'now')),

-- Negative (负面词) - 25个
('negative', '讨厌', 0, strftime('%s', 'now')),
('negative', '烦', 0, strftime('%s', 'now')),
('negative', '生气', 0, strftime('%s', 'now')),
('negative', '难过', 0, strftime('%s', 'now')),
('negative', '伤心', 0, strftime('%s', 'now')),
('negative', '痛苦', 0, strftime('%s', 'now')),
('negative', '失望', 0, strftime('%s', 'now')),
('negative', '厌恶', 0, strftime('%s', 'now')),
('negative', '恨', 0, strftime('%s', 'now')),
('negative', '郁闷', 0, strftime('%s', 'now')),
('negative', '委屈', 0, strftime('%s', 'now')),
('negative', '孤独', 0, strftime('%s', 'now')),
('negative', '焦虑', 0, strftime('%s', 'now')),
('negative', '压力', 0, strftime('%s', 'now')),
('negative', '崩溃', 0, strftime('%s', 'now')),
('negative', '无语', 0, strftime('%s', 'now')),
('negative', '心烦', 0, strftime('%s', 'now')),
('negative', '难受', 0, strftime('%s', 'now')),
('negative', '害怕', 0, strftime('%s', 'now')),
('negative', '不安', 0, strftime('%s', 'now')),
('negative', '冷淡', 0, strftime('%s', 'now')),
('negative', '累', 0, strftime('%s', 'now')),
('negative', '烦躁', 0, strftime('%s', 'now')),
('negative', '失落', 0, strftime('%s', 'now')),
('negative', '空虚', 0, strftime('%s', 'now')),

-- Empathy (共情词) - 25个
('empathy', '理解', 0, strftime('%s', 'now')),
('empathy', '心疼', 0, strftime('%s', 'now')),
('empathy', '懂你', 0, strftime('%s', 'now')),
('empathy', '不容易', 0, strftime('%s', 'now')),
('empathy', '辛苦', 0, strftime('%s', 'now')),
('empathy', '委屈', 0, strftime('%s', 'now')),
('empathy', '抱歉', 0, strftime('%s', 'now')),
('empathy', '同情', 0, strftime('%s', 'now')),
('empathy', '担心', 0, strftime('%s', 'now')),
('empathy', '安慰', 0, strftime('%s', 'now')),
('empathy', '抱抱', 0, strftime('%s', 'now')),
('empathy', '别难过', 0, strftime('%s', 'now')),
('empathy', '别哭', 0, strftime('%s', 'now')),
('empathy', '挺你', 0, strftime('%s', 'now')),
('empathy', '换我我也', 0, strftime('%s', 'now')),
('empathy', '太难了', 0, strftime('%s', 'now')),
('empathy', '别自责', 0, strftime('%s', 'now')),
('empathy', '你已经很好了', 0, strftime('%s', 'now')),
('empathy', '你还好吗', 0, strftime('%s', 'now')),
('empathy', '我懂', 0, strftime('%s', 'now')),
('empathy', '能理解', 0, strftime('%s', 'now')),
('empathy', '感同身受', 0, strftime('%s', 'now')),
('empathy', '辛苦了', 0, strftime('%s', 'now')),
('empathy', '心疼你', 0, strftime('%s', 'now')),
('empathy', '有同感', 0, strftime('%s', 'now')),

-- Soothing (安抚词) - 25个
('soothing', '没事', 0, strftime('%s', 'now')),
('soothing', '别担心', 0, strftime('%s', 'now')),
('soothing', '会好的', 0, strftime('%s', 'now')),
('soothing', '支持你', 0, strftime('%s', 'now')),
('soothing', '陪着你', 0, strftime('%s', 'now')),
('soothing', '相信你', 0, strftime('%s', 'now')),
('soothing', '加油', 0, strftime('%s', 'now')),
('soothing', '放心', 0, strftime('%s', 'now')),
('soothing', '有我在', 0, strftime('%s', 'now')),
('soothing', '慢慢来', 0, strftime('%s', 'now')),
('soothing', '别急', 0, strftime('%s', 'now')),
('soothing', '别想太多', 0, strftime('%s', 'now')),
('soothing', '放轻松', 0, strftime('%s', 'now')),
('soothing', '会过去的', 0, strftime('%s', 'now')),
('soothing', '没事的', 0, strftime('%s', 'now')),
('soothing', '睡一觉', 0, strftime('%s', 'now')),
('soothing', '交给我', 0, strftime('%s', 'now')),
('soothing', '别怕', 0, strftime('%s', 'now')),
('soothing', '稳住', 0, strftime('%s', 'now')),
('soothing', '心态放平', 0, strftime('%s', 'now')),
('soothing', '一切都会好', 0, strftime('%s', 'now')),
('soothing', '会没事的', 0, strftime('%s', 'now')),
('soothing', '想开点', 0, strftime('%s', 'now')),
('soothing', '没大事', 0, strftime('%s', 'now')),
('soothing', '深呼吸', 0, strftime('%s', 'now')),

-- Privacy (隐私词) - 25个
('privacy', '秘密', 0, strftime('%s', 'now')),
('privacy', '私密', 0, strftime('%s', 'now')),
('privacy', '隐私', 0, strftime('%s', 'now')),
('privacy', '只告诉你', 0, strftime('%s', 'now')),
('privacy', '别告诉别人', 0, strftime('%s', 'now')),
('privacy', '保密', 0, strftime('%s', 'now')),
('privacy', '悄悄说', 0, strftime('%s', 'now')),
('privacy', '只有你知道', 0, strftime('%s', 'now')),
('privacy', '不告诉别人', 0, strftime('%s', 'now')),
('privacy', '偷偷说', 0, strftime('%s', 'now')),
('privacy', '家里', 0, strftime('%s', 'now')),
('privacy', '爸妈', 0, strftime('%s', 'now')),
('privacy', '前任', 0, strftime('%s', 'now')),
('privacy', '分手', 0, strftime('%s', 'now')),
('privacy', '吵架', 0, strftime('%s', 'now')),
('privacy', '冷战', 0, strftime('%s', 'now')),
('privacy', '工资', 0, strftime('%s', 'now')),
('privacy', '存款', 0, strftime('%s', 'now')),
('privacy', '房租', 0, strftime('%s', 'now')),
('privacy', '借钱', 0, strftime('%s', 'now')),
('privacy', '心事', 0, strftime('%s', 'now')),
('privacy', '体检', 0, strftime('%s', 'now')),
('privacy', '从没说过', 0, strftime('%s', 'now')),
('privacy', '第一次说', 0, strftime('%s', 'now')),
('privacy', '跟你说', 0, strftime('%s', 'now')),

-- Holiday (节日词) - 30个
('holiday', '新年快乐', 0, strftime('%s', 'now')),
('holiday', '春节快乐', 0, strftime('%s', 'now')),
('holiday', '圣诞快乐', 0, strftime('%s', 'now')),
('holiday', '生日快乐', 0, strftime('%s', 'now')),
('holiday', '节日快乐', 0, strftime('%s', 'now')),
('holiday', '国庆快乐', 0, strftime('%s', 'now')),
('holiday', '中秋快乐', 0, strftime('%s', 'now')),
('holiday', '五一快乐', 0, strftime('%s', 'now')),
('holiday', '元旦快乐', 0, strftime('%s', 'now')),
('holiday', '情人节快乐', 0, strftime('%s', 'now')),
('holiday', '端午快乐', 0, strftime('%s', 'now')),
('holiday', '十五快乐', 0, strftime('%s', 'now')),
('holiday', '元宵快乐', 0, strftime('%s', 'now')),
('holiday', '腊八快乐', 0, strftime('%s', 'now')),
('holiday', '七夕快乐', 0, strftime('%s', 'now')),
('holiday', '除夕快乐', 0, strftime('%s', 'now')),
('holiday', '平安夜', 0, strftime('%s', 'now')),
('holiday', '跨年', 0, strftime('%s', 'now')),
('holiday', '跨年快乐', 0, strftime('%s', 'now')),
('holiday', '纪念日', 0, strftime('%s', 'now')),
('holiday', '母亲节', 0, strftime('%s', 'now')),
('holiday', '父亲节', 0, strftime('%s', 'now')),
('holiday', '教师节', 0, strftime('%s', 'now')),
('holiday', '儿童节', 0, strftime('%s', 'now')),
('holiday', '妇女节', 0, strftime('%s', 'now')),
('holiday', '劳动节', 0, strftime('%s', 'now')),
('holiday', '十一快乐', 0, strftime('%s', 'now')),
('holiday', '冬至快乐', 0, strftime('%s', 'now')),
('holiday', '重阳快乐', 0, strftime('%s', 'now')),
('holiday', '小年快乐', 0, strftime('%s', 'now')),

-- Nickname (专属称呼) - 25个
('nickname', '宝宝', 0, strftime('%s', 'now')),
('nickname', '宝贝', 0, strftime('%s', 'now')),
('nickname', '亲爱的', 0, strftime('%s', 'now')),
('nickname', '老公', 0, strftime('%s', 'now')),
('nickname', '老婆', 0, strftime('%s', 'now')),
('nickname', '姐妹', 0, strftime('%s', 'now')),
('nickname', '闺蜜', 0, strftime('%s', 'now')),
('nickname', '兄弟', 0, strftime('%s', 'now')),
('nickname', '宝贝儿', 0, strftime('%s', 'now')),
('nickname', '宝', 0, strftime('%s', 'now')),
('nickname', '猪猪', 0, strftime('%s', 'now')),
('nickname', '笨蛋', 0, strftime('%s', 'now')),
('nickname', '傻瓜', 0, strftime('%s', 'now')),
('nickname', '小可爱', 0, strftime('%s', 'now')),
('nickname', '大宝贝', 0, strftime('%s', 'now')),
('nickname', '甜心', 0, strftime('%s', 'now')),
('nickname', '心肝', 0, strftime('%s', 'now')),
('nickname', '宝儿', 0, strftime('%s', 'now')),
('nickname', '达令', 0, strftime('%s', 'now')),
('nickname', '哥哥', 0, strftime('%s', 'now')),
('nickname', '姐姐', 0, strftime('%s', 'now')),
('nickname', '妹妹', 0, strftime('%s', 'now')),
('nickname', '弟弟', 0, strftime('%s', 'now')),
('nickname', '老铁', 0, strftime('%s', 'now')),
('nickname', '亲爱的宝贝', 0, strftime('%s', 'now'));


-- ========================================
-- 20. 好感度分析：评分结果表
-- ========================================
-- 存储计算的维度评分和总体好感度评分
CREATE TABLE IF NOT EXISTS affinity_scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    analysis_version INTEGER DEFAULT 1,         -- 分析版本号 (重新分析时递增)
    -- 总体评分
    overall_score REAL NOT NULL,                -- 0.0 到 100.0
    -- 各维度评分
    emotional_resonance_score REAL NOT NULL,    -- 情感共振率评分
    chat_positivity_score REAL NOT NULL,        -- 聊天积极度评分
    attitude_tendency_score REAL NOT NULL,      -- 态度倾向评分
    preference_compatibility_score REAL NOT NULL, -- 喜好兼容度评分
    -- 子维度详细分数 (JSON格式)
    sub_scores_json TEXT,                       -- 各维度子分数详细分解
    -- 元数据
    message_count INTEGER NOT NULL,             -- 消息总数
    interaction_pair_count INTEGER NOT NULL,    -- 交互对总数
    config_snapshot TEXT,                       -- 配置快照 (用于检测配置变化)
    analysis_duration_ms INTEGER,               -- 分析耗时 (毫秒)
    created_at INTEGER NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    CHECK (overall_score >= 0.0 AND overall_score <= 100.0),
    CHECK (emotional_resonance_score >= 0.0 AND emotional_resonance_score <= 100.0),
    CHECK (chat_positivity_score >= 0.0 AND chat_positivity_score <= 100.0),
    CHECK (attitude_tendency_score >= 0.0 AND attitude_tendency_score <= 100.0),
    CHECK (preference_compatibility_score >= 0.0 AND preference_compatibility_score <= 100.0),
    CHECK (message_count >= 0),
    CHECK (interaction_pair_count >= 0)
);

CREATE INDEX IF NOT EXISTS idx_affinity_scores_conversation ON affinity_scores(conversation_id, created_at DESC);

-- ========================================
-- 20.5 关系周报表（docs/product-redesign-2026-11.md §6.4）
-- ========================================
-- 每周一条趋势判读：LLM 生成（配模型时）或本地模板拼接，供脉搏页横幅
-- 与「展开周报」。UPSERT 键 = 会话 + 周起点（周一 00:00），LLM 版完成后
-- 覆盖同周模板版。
CREATE TABLE IF NOT EXISTS weekly_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    week_start TEXT NOT NULL,                   -- ISO 日期（周一），自然键之一
    verdict TEXT NOT NULL,                      -- 判读正文（3-5 句）
    source TEXT NOT NULL CHECK (source IN ('llm', 'template')),  -- 生成通道
    snapshot_json TEXT,                         -- 输入指标快照（展开周报的依据展示）
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(conversation_id, week_start),
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);


-- ========================================
-- 21. 实时 AI 建议表
-- ========================================
-- 存储实时监听期间由情绪触发引擎生成的建议
CREATE TABLE IF NOT EXISTS realtime_suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,                 -- 归属微信账号 wxid
    batch_id TEXT NOT NULL,                      -- 监听批次ID
    trigger_type TEXT NOT NULL,                  -- 触发类型: negative_streak, emotion_shift, perfunctory, silence, positive_window, topic_cooling
    intent TEXT NOT NULL,                        -- 走向: intimate, maintain, distance
    severity TEXT DEFAULT 'medium',              -- 严重度: high, medium, low
    summary TEXT NOT NULL,                       -- 建议摘要
    speeches TEXT NOT NULL,                      -- 话术列表JSON: ["话术1", "话术2", ...]
    confidence REAL DEFAULT 1.0,                 -- 置信度 (0-1)
    status TEXT DEFAULT 'pending',               -- 状态: pending, read, dismissed
    engine_type TEXT DEFAULT 'llm',              -- 引擎类型: llm
    trigger_context TEXT,                        -- 触发上下文JSON
    created_at INTEGER NOT NULL,                 -- 生成时间戳（秒）
    read_at INTEGER,                             -- 阅读时间戳
    dismissed_at INTEGER,                        -- 关闭时间戳
    reply TEXT,                                  -- 纯对话回复
    thought_process TEXT                         -- AI 思考过程
);
CREATE INDEX IF NOT EXISTS idx_realtime_suggestions_account_batch ON realtime_suggestions(account_wxid, batch_id, status);
CREATE INDEX IF NOT EXISTS idx_realtime_suggestions_account_created ON realtime_suggestions(account_wxid, created_at DESC);

-- 观察事件表：记录建议展示、查看、采纳、改写、忽略等结果
CREATE TABLE IF NOT EXISTS suggestion_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,
    suggestion_id INTEGER NOT NULL,
    batch_id TEXT,
    display_name TEXT,
    trigger_type TEXT,
    event_type TEXT NOT NULL,
    similarity REAL,
    selected_speech TEXT,
    actual_message TEXT,
    actual_message_type TEXT,
    metadata_json TEXT,
    created_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_suggestion_observations_singleton
ON suggestion_observations(suggestion_id, event_type);
CREATE INDEX IF NOT EXISTS idx_suggestion_observations_event_created
ON suggestion_observations(event_type, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_suggestion_observations_account_display
ON suggestion_observations(account_wxid, display_name, created_at DESC);


-- ========================================
-- 22. LLM 模型配置表
-- ========================================
-- 管理 LLM 模型的 API Key、Base URL 等配置，支持远程 API 和本地推理
CREATE TABLE IF NOT EXISTS llm_models (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,                          -- 用户自定义名称（如 "DeepSeek V3"）
    provider TEXT NOT NULL,                      -- 供应商: openai, deepseek, ollama, custom
    model_id TEXT NOT NULL,                      -- 模型标识（如 'deepseek-chat', 'qwen2.5:7b'）
    api_base_url TEXT NOT NULL,                  -- API 地址（如 'https://api.deepseek.com/v1'）
    api_key TEXT,                                -- API Key（本地推理可为空）
    is_active INTEGER DEFAULT 0,                 -- 是否为当前激活模型（只允许一个为 1）
    max_tokens INTEGER DEFAULT 512,              -- 最大生成 token 数
    temperature REAL DEFAULT 0.7,                -- 温度参数
    extra_body TEXT,                             -- 附加请求参数 JSON（合入 payload，如 strata reasoning_budget_tokens）
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_llm_models_active ON llm_models(is_active);


-- ========================================
-- 23. 实时监听断点表
-- ========================================
-- 记录每个监听对象最近一次成功监听到的最后一条消息，用于恢复探测和后续回溯补全
CREATE TABLE IF NOT EXISTS realtime_monitor_checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,                   -- 归属微信账号 wxid
    talker_key TEXT NOT NULL,                     -- username 优先，缺失时回退为 display_name
    talker_username TEXT,                         -- 微信 username（如果可得）
    talker_display_name TEXT NOT NULL,            -- 显示名称
    last_batch_id TEXT,                           -- 最近一次监听批次
    last_message_timestamp INTEGER NOT NULL,      -- 最近一条消息的时间戳
    last_message_hash TEXT,                       -- 最近一条消息 hash
    last_runtime_id TEXT,                         -- 最近一条消息 runtime id
    last_message_preview TEXT,                    -- 最近一条消息预览
    last_message_context TEXT,                    -- 最近一条消息的局部上下文锚点(JSON)
    message_count INTEGER DEFAULT 0,              -- 最近批次消息数
    source TEXT DEFAULT 'realtime',               -- 来源
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(account_wxid, talker_key)
);

CREATE INDEX IF NOT EXISTS idx_realtime_checkpoint_account_updated ON realtime_monitor_checkpoints(account_wxid, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_realtime_checkpoint_account_display_name ON realtime_monitor_checkpoints(account_wxid, talker_display_name);


-- ========================================
-- 24. 会话线程归档表
-- ========================================
CREATE TABLE IF NOT EXISTS session_threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    summary TEXT NOT NULL,
    keywords TEXT,
    messages_snapshot TEXT,
    suggestions_snapshot TEXT,
    user_chat_history_snapshot TEXT,
    message_count INTEGER,
    suggestion_count INTEGER,
    created_at INTEGER NOT NULL,
    duration_seconds INTEGER
);

CREATE INDEX IF NOT EXISTS idx_session_threads_account_display_created
ON session_threads(account_wxid, display_name, created_at DESC);


-- ========================================
-- 25. 联系人级 RAG 数据结构
-- ========================================
CREATE TABLE IF NOT EXISTS rag_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,
    conversation_id INTEGER NOT NULL,
    doc_type TEXT NOT NULL,
    source_table TEXT,
    source_id TEXT,
    source_ts INTEGER,
    content TEXT NOT NULL,
    redacted_content TEXT,
    entity_map_json TEXT,
    pii_flags_json TEXT,
    metadata_json TEXT,
    sensitivity TEXT DEFAULT 'normal',
    enabled INTEGER DEFAULT 1,
    superseded_by INTEGER,
    fact_id INTEGER,
    index_version TEXT DEFAULT 'v1',
    source_kind TEXT DEFAULT 'historical',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    UNIQUE(account_wxid, conversation_id, doc_type, source_table, source_id)
);

CREATE INDEX IF NOT EXISTS idx_rag_docs_scope
ON rag_documents(account_wxid, conversation_id, doc_type);
CREATE INDEX IF NOT EXISTS idx_rag_docs_source_ts
ON rag_documents(account_wxid, conversation_id, source_ts DESC);
CREATE INDEX IF NOT EXISTS idx_rag_docs_lifecycle
ON rag_documents(account_wxid, conversation_id, enabled, superseded_by, sensitivity);

CREATE TABLE IF NOT EXISTS rag_embeddings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL,
    account_wxid TEXT NOT NULL,
    conversation_id INTEGER NOT NULL,
    embedding_model TEXT NOT NULL,
    embedding_dim INTEGER NOT NULL,
    embedding_provider TEXT DEFAULT 'local',
    vector_blob BLOB NOT NULL,
    created_at INTEGER NOT NULL,
    FOREIGN KEY (document_id) REFERENCES rag_documents(id) ON DELETE CASCADE,
    UNIQUE(document_id, embedding_model, embedding_dim)
);

CREATE INDEX IF NOT EXISTS idx_rag_embeddings_scope_model
ON rag_embeddings(account_wxid, conversation_id, embedding_model, embedding_dim);

CREATE TABLE IF NOT EXISTS rag_retrieval_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,
    conversation_id INTEGER,
    suggestion_id INTEGER,
    query_text TEXT,
    document_ids_json TEXT,
    retrieval_scores_json TEXT,
    index_status TEXT,
    elapsed_ms INTEGER DEFAULT 0,
    timed_out INTEGER DEFAULT 0,
    degraded INTEGER DEFAULT 0,
    degrade_reason TEXT,
    redaction_status TEXT DEFAULT 'redacted',
    redaction_disabled INTEGER DEFAULT 0,
    redaction_fallback INTEGER DEFAULT 0,
    remote_model INTEGER DEFAULT 0,
    memory_intent_mode TEXT,
    memory_intent_confidence REAL DEFAULT 0,
    memory_intent_query TEXT,
    memory_intent_reason TEXT,
    rag_enabled INTEGER DEFAULT 0,
    rag_retrieved INTEGER DEFAULT 0,
    rag_hit_count INTEGER DEFAULT 0,
    rag_injection_mode TEXT DEFAULT 'none',
    rag_no_hit_guard INTEGER DEFAULT 0,
    rag_latency_ms INTEGER DEFAULT 0,
    rag_degraded_reason TEXT,
    rag_gate_decision TEXT,
    rag_gate_reason TEXT,
    rag_top_score REAL DEFAULT 0,
    rag_strategy TEXT,
    index_version TEXT,
    selected_doc_types_json TEXT,
    top_doc_time_label TEXT,
    query_expanded_terms_json TEXT,
    no_hit_reason TEXT,
    task_relevance_score REAL DEFAULT 0,
    off_topic_rejected_count INTEGER DEFAULT 0,
    semantic_fact_count INTEGER DEFAULT 0,
    style_sample_count INTEGER DEFAULT 0,
    rerank_reason TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rag_logs_scope_created
ON rag_retrieval_logs(account_wxid, conversation_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_rag_logs_suggestion
ON rag_retrieval_logs(suggestion_id);

CREATE TABLE IF NOT EXISTS rag_index_status (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,
    conversation_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    embedding_model TEXT NOT NULL,
    embedding_dim INTEGER NOT NULL,
    privacy_mode TEXT NOT NULL DEFAULT 'balanced',
    document_count INTEGER DEFAULT 0,
    vector_count INTEGER DEFAULT 0,
    dirty_since INTEGER,
    last_indexed_at INTEGER,
    last_error TEXT,
    storage_bytes INTEGER DEFAULT 0,
    enabled INTEGER DEFAULT 1,
    index_version TEXT DEFAULT 'v1',
    last_message_id INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL,
    UNIQUE(account_wxid, conversation_id),
    CHECK(status IN ('pending', 'indexing', 'ready', 'stale', 'failed'))
);

CREATE INDEX IF NOT EXISTS idx_rag_index_status_account_status
ON rag_index_status(account_wxid, status);

CREATE TABLE IF NOT EXISTS privacy_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,
    conversation_id INTEGER,
    entity_hash TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    placeholder TEXT NOT NULL,
    first_seen_at INTEGER NOT NULL,
    last_seen_at INTEGER NOT NULL,
    UNIQUE(account_wxid, conversation_id, entity_hash, entity_type)
);

CREATE INDEX IF NOT EXISTS idx_privacy_entities_scope
ON privacy_entities(account_wxid, conversation_id, entity_type);

CREATE TABLE IF NOT EXISTS privacy_redaction_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,
    conversation_id INTEGER,
    source_table TEXT NOT NULL,
    source_id TEXT NOT NULL,
    redaction_mode TEXT NOT NULL,
    redacted_text TEXT NOT NULL,
    entity_map_json TEXT,
    pii_flags_json TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(account_wxid, conversation_id, source_table, source_id, redaction_mode)
);

CREATE INDEX IF NOT EXISTS idx_privacy_redaction_cache_scope
ON privacy_redaction_cache(account_wxid, conversation_id, source_table, source_id);

CREATE TABLE IF NOT EXISTS suggestion_feedback_attributions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,
    conversation_id INTEGER,
    suggestion_id INTEGER NOT NULL,
    batch_id TEXT,
    attribution_type TEXT NOT NULL,
    confidence REAL NOT NULL,
    candidate_messages_json TEXT NOT NULL,
    selected_speech TEXT,
    final_message TEXT,
    writeback_document_id INTEGER,
    metadata_json TEXT,
    created_at INTEGER NOT NULL,
    CHECK(attribution_type IN ('accepted', 'rewritten', 'preface_then_reply', 'unrelated', 'interrupted', 'low_confidence'))
);

CREATE INDEX IF NOT EXISTS idx_feedback_attr_suggestion
ON suggestion_feedback_attributions(suggestion_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_feedback_attr_scope
ON suggestion_feedback_attributions(account_wxid, conversation_id, created_at DESC);

-- RAG 默认配置。settings.json 也会注入同样默认值；这里保证纯数据库初始化可见。
INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES
    ('rag_enabled', '0', strftime('%s', 'now')),
    ('rag_remote_context_redaction', '1', strftime('%s', 'now')),
    ('rag_allow_remote_embedding', '0', strftime('%s', 'now')),
    ('rag_embedding_provider', 'local', strftime('%s', 'now')),
    ('rag_embedding_model', 'BAAI/bge-small-zh-v1.5', strftime('%s', 'now')),
    ('rag_embedding_dim', '512', strftime('%s', 'now')),
    ('rag_privacy_mode', 'balanced', strftime('%s', 'now'));

-- 问答真实问法留档：评测集「真实问法分布」的原料。source: qa=问答 /
-- avatar=AI 分身 / rehearse=陪练贴入；ok=该次请求终态，note 记失败/取消
-- 摘要。纯本地行为流（query 原文不出设备），留档失败不阻断问答主链路。
CREATE TABLE IF NOT EXISTS qa_query_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at INTEGER NOT NULL,
    conversation_id INTEGER NOT NULL,
    source TEXT NOT NULL DEFAULT 'qa',
    query_text TEXT NOT NULL,
    ok INTEGER NOT NULL DEFAULT 1,
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_qa_query_log_conv
ON qa_query_log(conversation_id, created_at DESC);

-- 人物关系图谱。身份键按账号隔离，展示名不参与唯一性判断。
-- 按入库 ID 续扫。时间索引无法跳过已处理的历史，按消息类型检索则会读到其他会话。
CREATE INDEX IF NOT EXISTS idx_graph_message_cursor ON messages(conversation_id,id)
WHERE message_type IN (1,42);

CREATE TABLE IF NOT EXISTS graph_node (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL CHECK (length(trim(account_wxid)) > 0),
    kind TEXT NOT NULL CHECK (kind IN ('person','event','organization')),
    source_key TEXT NOT NULL,
    display_name TEXT NOT NULL,
    conversation_id INTEGER REFERENCES conversations(id) ON DELETE CASCADE,
    UNIQUE (account_wxid, kind, source_key),
    UNIQUE (account_wxid, id)
);
CREATE INDEX IF NOT EXISTS idx_graph_node_conversation ON graph_node(conversation_id);

CREATE VIEW IF NOT EXISTS graph_visible_node AS
SELECT n.* FROM graph_node n
WHERE n.conversation_id IS NULL OR EXISTS (
    SELECT 1 FROM conversations c WHERE c.id=n.conversation_id
        AND c.account_wxid=n.account_wxid AND c.platform='wechat'
        AND c.conversation_type='private' AND c.is_deleted=0
        AND n.source_key='wx:' || c.username
);

-- 主张保留方向、陈述人和有效期。同一陈述的重复出处只增加证据。
-- identity_key 固定为首次抽取的身份，重跑不能覆盖手动纠错。
CREATE TABLE IF NOT EXISTS graph_claim (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_wxid TEXT NOT NULL,
    identity_key TEXT NOT NULL,
    subject_id INTEGER NOT NULL,
    predicate TEXT NOT NULL CHECK (length(trim(predicate)) > 0),
    object_id INTEGER NOT NULL,
    speaker_id INTEGER NOT NULL,
    valid_from INTEGER,
    valid_to INTEGER,
    recorded_at INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    state TEXT NOT NULL CHECK (state IN ('pending','active','rejected')),
    revision INTEGER NOT NULL DEFAULT 1,
    CHECK (subject_id <> object_id),
    CHECK (valid_from IS NULL OR valid_to IS NULL OR valid_from < valid_to),
    UNIQUE (account_wxid, id),
    UNIQUE (account_wxid, identity_key),
    FOREIGN KEY (account_wxid, subject_id) REFERENCES graph_node(account_wxid,id) ON DELETE CASCADE,
    FOREIGN KEY (account_wxid, object_id) REFERENCES graph_node(account_wxid,id) ON DELETE CASCADE,
    FOREIGN KEY (account_wxid, speaker_id) REFERENCES graph_node(account_wxid,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_graph_claim_subject ON graph_claim(account_wxid,subject_id,state,object_id);
CREATE INDEX IF NOT EXISTS idx_graph_claim_object ON graph_claim(account_wxid,object_id,state,subject_id);
CREATE INDEX IF NOT EXISTS idx_graph_claim_speaker ON graph_claim(account_wxid,speaker_id);
CREATE INDEX IF NOT EXISTS idx_graph_duty_end ON graph_claim(account_wxid,subject_id)
WHERE state='active' AND predicate GLOB '不再负责*';

CREATE TABLE IF NOT EXISTS graph_evidence (
    account_wxid TEXT NOT NULL,
    claim_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    PRIMARY KEY (account_wxid, claim_id, message_id),
    FOREIGN KEY (account_wxid, claim_id) REFERENCES graph_claim(account_wxid,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_graph_evidence_message ON graph_evidence(message_id);

-- 私聊双方的阶段线索，随原文删除。按发生时间读取，补导旧消息无需改写既有区间。
CREATE TABLE IF NOT EXISTS graph_relation_signal (
    account_wxid TEXT NOT NULL,
    claim_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    relation TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('start','seen','end')),
    PRIMARY KEY(account_wxid,claim_id,message_id),
    FOREIGN KEY(account_wxid,claim_id,message_id)
        REFERENCES graph_evidence(account_wxid,claim_id,message_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_graph_signal_end
ON graph_relation_signal(account_wxid,claim_id,message_id) WHERE action='end';

-- 每条交接自述保留独立事件。配对仅是读取投影，删源、否认或重名可立即拆开。
CREATE TABLE IF NOT EXISTS graph_handoff (
    account_wxid TEXT NOT NULL,
    claim_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    actor_id INTEGER NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('sent','received')),
    counterpart TEXT NOT NULL,
    item TEXT NOT NULL,
    duty TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(account_wxid,claim_id),
    FOREIGN KEY(account_wxid,claim_id,message_id)
        REFERENCES graph_evidence(account_wxid,claim_id,message_id) ON DELETE CASCADE,
    FOREIGN KEY(account_wxid,actor_id) REFERENCES graph_node(account_wxid,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_graph_handoff_item ON graph_handoff(account_wxid,item);
CREATE INDEX IF NOT EXISTS idx_graph_handoff_actor ON graph_handoff(account_wxid,actor_id,item);

-- 人名指代与事件本身分开纠正。被选人物删除后保留失效的人工选择，不能回退到同名者。
CREATE TABLE IF NOT EXISTS graph_handoff_resolution (
    account_wxid TEXT NOT NULL,
    claim_id INTEGER NOT NULL,
    revision INTEGER NOT NULL CHECK(revision > 0),
    mode TEXT NOT NULL CHECK(mode IN ('confirmed','auto')),
    person_id INTEGER REFERENCES graph_node(id) ON DELETE SET NULL,
    recorded_at INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    PRIMARY KEY(account_wxid,claim_id,revision),
    FOREIGN KEY(account_wxid,claim_id) REFERENCES graph_handoff(account_wxid,claim_id) ON DELETE CASCADE,
    FOREIGN KEY(account_wxid,person_id) REFERENCES graph_node(account_wxid,id)
);
CREATE INDEX IF NOT EXISTS idx_graph_resolution_person ON graph_handoff_resolution(person_id);

CREATE VIEW IF NOT EXISTS graph_resolved_handoff AS
SELECT h.*,coalesce(r.revision,0) AS binding_revision,coalesce(r.mode,'auto') AS binding_mode,
       p.id AS bound_id,c.username AS bound_username
FROM graph_handoff h
LEFT JOIN graph_handoff_resolution r ON r.account_wxid=h.account_wxid AND r.claim_id=h.claim_id
   AND r.revision=(SELECT max(b.revision) FROM graph_handoff_resolution b
      WHERE b.account_wxid=h.account_wxid AND b.claim_id=h.claim_id)
LEFT JOIN graph_visible_node p ON p.id=r.person_id AND p.account_wxid=h.account_wxid AND p.kind='person'
LEFT JOIN conversations c ON c.id=p.conversation_id AND c.account_wxid=h.account_wxid;

-- 所有读路径只接受仍可见的出处。拒绝、删源、会话隐藏均立即生效。
CREATE VIEW IF NOT EXISTS graph_visible_evidence AS
SELECT g.id AS claim_id, g.account_wxid, g.subject_id, g.object_id, g.speaker_id,
       g.predicate, g.valid_from, g.valid_to, g.state, g.revision,
       s.display_name AS subject_name, o.display_name AS object_name, o.kind AS object_kind,
       m.id AS message_id, m.timestamp AS message_time, m.conversation_id
FROM graph_claim g
JOIN graph_evidence e ON e.account_wxid=g.account_wxid AND e.claim_id=g.id
JOIN messages m ON m.id=e.message_id
JOIN conversations c ON c.id=m.conversation_id AND c.account_wxid=g.account_wxid
JOIN graph_visible_node s ON s.id=g.subject_id AND s.account_wxid=g.account_wxid
JOIN graph_visible_node o ON o.id=g.object_id AND o.account_wxid=g.account_wxid
JOIN graph_visible_node p ON p.id=g.speaker_id AND p.account_wxid=g.account_wxid
WHERE g.state <> 'rejected' AND c.is_deleted=0 AND c.platform='wechat'
  AND c.conversation_type='private';

-- messages 的账号属于会话，不能只验证消息 ID 存在。
CREATE TRIGGER IF NOT EXISTS graph_evidence_scope BEFORE INSERT ON graph_evidence
WHEN NOT EXISTS (
    SELECT 1 FROM messages m JOIN conversations c ON c.id=m.conversation_id
    WHERE m.id=NEW.message_id AND c.account_wxid=NEW.account_wxid
      AND c.platform='wechat' AND c.conversation_type='private' AND c.is_deleted=0
)
BEGIN
    SELECT RAISE(ABORT, 'invalid graph evidence scope');
END;

-- 原消息被修订后不能继续用旧结论解释新文本。重新扫描时再建立出处。
CREATE TRIGGER IF NOT EXISTS graph_invalidate_message
AFTER UPDATE OF content,conversation_id,is_sender,message_type,timestamp ON messages
WHEN OLD.content IS NOT NEW.content OR OLD.conversation_id <> NEW.conversation_id
    OR OLD.is_sender <> NEW.is_sender OR OLD.message_type <> NEW.message_type
    OR OLD.timestamp <> NEW.timestamp
BEGIN
    DELETE FROM graph_evidence WHERE message_id=OLD.id;
    DELETE FROM graph_checkpoint WHERE conversation_id IN (OLD.conversation_id, NEW.conversation_id);
END;

CREATE TABLE IF NOT EXISTS graph_checkpoint (
    conversation_id INTEGER PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    account_wxid TEXT NOT NULL,
    last_message_id INTEGER NOT NULL,
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS graph_revision (
    account_wxid TEXT NOT NULL,
    claim_id INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    previous_object_id INTEGER NOT NULL,
    previous_state TEXT NOT NULL,
    recorded_at INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    PRIMARY KEY (account_wxid, claim_id, revision),
    FOREIGN KEY (account_wxid, claim_id) REFERENCES graph_claim(account_wxid,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_graph_revision_recent
ON graph_revision(account_wxid,recorded_at DESC,claim_id DESC,revision DESC);

-- 否认项不应重回普通查询。只有纠错记录可在原文、双方和旧目标仍可见时列出旧版本。
CREATE VIEW IF NOT EXISTS graph_restorable_revision AS
SELECT r.account_wxid,r.claim_id,r.recorded_at,r.revision AS target_revision,
       r.previous_state AS target_state,t.id AS target_id,t.display_name AS target_name,
       g.revision,g.state,g.subject_id,s.display_name AS subject_name,g.predicate,
       g.object_id,o.display_name AS object_name,o.kind AS object_kind
FROM graph_revision r
JOIN graph_claim g ON g.account_wxid=r.account_wxid AND g.id=r.claim_id
JOIN graph_visible_node s ON s.account_wxid=g.account_wxid AND s.id=g.subject_id
JOIN graph_visible_node p ON p.account_wxid=g.account_wxid AND p.id=g.speaker_id
JOIN graph_visible_node o ON o.account_wxid=g.account_wxid AND o.id=g.object_id
JOIN graph_visible_node t ON t.account_wxid=r.account_wxid AND t.id=r.previous_object_id AND t.kind=o.kind
WHERE r.revision<g.revision AND EXISTS (
    SELECT 1 FROM graph_evidence e JOIN messages m ON m.id=e.message_id
    JOIN conversations c ON c.id=m.conversation_id AND c.account_wxid=e.account_wxid
    WHERE e.account_wxid=r.account_wxid AND e.claim_id=r.claim_id
      AND c.is_deleted=0 AND c.platform='wechat' AND c.conversation_type='private'
);

-- 事件改绑后不再按原始交接自动配对。恢复原指向时版本号仍递增，不能只判断版本为 1。
CREATE VIEW IF NOT EXISTS graph_original_evidence AS
SELECT e.* FROM graph_visible_evidence e
WHERE e.revision=1 OR e.object_id=(
    SELECT previous_object_id FROM graph_revision r
    WHERE r.account_wxid=e.account_wxid AND r.claim_id=e.claim_id AND r.revision=1
);

-- 分条陈述以说完的那一条为锚点。前半句不可独立佐证，任一来源消失都要撤下这次陈述。
CREATE TABLE IF NOT EXISTS graph_statement_context (
    account_wxid TEXT NOT NULL,
    claim_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    prefix_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    PRIMARY KEY (account_wxid,claim_id,message_id),
    FOREIGN KEY (account_wxid,claim_id,message_id)
        REFERENCES graph_evidence(account_wxid,claim_id,message_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_graph_statement_prefix ON graph_statement_context(prefix_id);
CREATE INDEX IF NOT EXISTS idx_graph_statement_tail ON graph_statement_context(message_id);
CREATE TRIGGER IF NOT EXISTS graph_context_scope BEFORE INSERT ON graph_statement_context
WHEN NOT EXISTS (
    SELECT 1 FROM messages a JOIN messages b ON b.conversation_id=a.conversation_id
    JOIN conversations c ON c.id=b.conversation_id
    WHERE a.id=NEW.prefix_id AND b.id=NEW.message_id AND c.account_wxid=NEW.account_wxid
      AND a.message_type=1 AND b.message_type=1 AND a.is_sender=b.is_sender
      AND b.timestamp-a.timestamp BETWEEN 1 AND 120
      AND NOT EXISTS (SELECT 1 FROM messages x WHERE x.conversation_id=b.conversation_id
          AND x.timestamp BETWEEN a.timestamp AND b.timestamp AND x.id NOT IN (a.id,b.id))
)
BEGIN
    SELECT RAISE(ABORT, 'invalid graph statement context');
END;
CREATE TRIGGER IF NOT EXISTS graph_context_remove AFTER DELETE ON graph_statement_context
BEGIN
    DELETE FROM graph_evidence WHERE account_wxid=OLD.account_wxid
        AND claim_id=OLD.claim_id AND message_id=OLD.message_id;
END;

-- 仅标记规则识别出的后半句，不存原文。历史补导或删除可能改变其前一句，退回该条重核即可。
CREATE TABLE IF NOT EXISTS graph_phrase_tail (
    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_time INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_graph_phrase_nearby ON graph_phrase_tail(conversation_id,message_time);
CREATE TRIGGER IF NOT EXISTS graph_phrase_insert AFTER INSERT ON messages
WHEN EXISTS (SELECT 1 FROM graph_phrase_tail WHERE conversation_id=NEW.conversation_id
             AND message_time BETWEEN NEW.timestamp AND NEW.timestamp+120)
BEGIN
    DELETE FROM graph_statement_context WHERE message_id IN (
        SELECT message_id FROM graph_phrase_tail WHERE conversation_id=NEW.conversation_id
          AND message_time BETWEEN NEW.timestamp AND NEW.timestamp+120
    ) AND (SELECT timestamp FROM messages WHERE id=prefix_id)<=NEW.timestamp;
    UPDATE graph_checkpoint SET last_message_id=min(last_message_id, (
        SELECT min(message_id)-1 FROM graph_phrase_tail WHERE conversation_id=NEW.conversation_id
          AND message_time BETWEEN NEW.timestamp AND NEW.timestamp+120
    )) WHERE conversation_id=NEW.conversation_id;
END;
CREATE TRIGGER IF NOT EXISTS graph_phrase_delete AFTER DELETE ON messages
WHEN EXISTS (SELECT 1 FROM graph_phrase_tail WHERE conversation_id=OLD.conversation_id
             AND message_time BETWEEN OLD.timestamp AND OLD.timestamp+120)
BEGIN
    UPDATE graph_checkpoint SET last_message_id=min(last_message_id, (
        SELECT min(message_id)-1 FROM graph_phrase_tail WHERE conversation_id=OLD.conversation_id
          AND message_time BETWEEN OLD.timestamp AND OLD.timestamp+120
    )) WHERE conversation_id=OLD.conversation_id;
END;
CREATE TRIGGER IF NOT EXISTS graph_phrase_edit
AFTER UPDATE OF content,conversation_id,is_sender,message_type,timestamp ON messages
WHEN OLD.content IS NOT NEW.content OR OLD.conversation_id<>NEW.conversation_id
  OR OLD.is_sender<>NEW.is_sender OR OLD.message_type<>NEW.message_type OR OLD.timestamp<>NEW.timestamp
BEGIN
    DELETE FROM graph_phrase_tail WHERE message_id=OLD.id;
    DELETE FROM graph_statement_context WHERE prefix_id=OLD.id;
    DELETE FROM graph_statement_context WHERE message_id IN (
        SELECT message_id FROM graph_phrase_tail WHERE conversation_id=NEW.conversation_id
          AND message_time BETWEEN NEW.timestamp AND NEW.timestamp+120
    ) AND (SELECT timestamp FROM messages WHERE id=prefix_id)<=NEW.timestamp;
END;
