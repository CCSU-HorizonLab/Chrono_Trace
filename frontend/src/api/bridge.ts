import type { MemoryContext, MemoryPage } from '@/utils/memoryCards'
export type AnalysisDeviceMode = 'auto' | 'gpu' | 'cpu'
export type WechatAccount = {
  wxid: string
  label: string
  avatar: string
  wechat_dir: string
  source: string
  db_key: string
  import_completed: boolean
  last_import_at?: number | null
  last_import_total_size: number
  last_import_files: Array<Record<string, any>>
}

type WechatCustomPaths = {
  wechat_dir: string
  current_user: string
  account_wxid?: string
}

type FeatureExtractionConfig = {
  analysis_device_mode?: AnalysisDeviceMode
} & Record<string, any>

type PyWebViewApi = {
  ping: () => Promise<string>
  // 微信数据导入
  get_wechat_accounts: () => Promise<any>
  set_active_wechat_account: (wxid: string) => Promise<any>
  get_wechat_paths: (account_wxid?: string) => Promise<any>
  verify_wechat_key: (
    db_key: string,
    custom_paths?: WechatCustomPaths,
    account_wxid?: string,
  ) => Promise<any>
  get_wechat_key_capture_status: () => Promise<any>
  restart_wechat_for_key_capture: () => Promise<any>
  start_wechat_db_key_capture: (account_wxid?: string, timeout_seconds?: number) => Promise<any>
  get_wechat_db_key_capture_session: (session_id: string) => Promise<any>
  capture_wechat_db_key: (account_wxid?: string, timeout_seconds?: number) => Promise<any>
  import_wechat_data: (db_key: string, options?: Record<string, any>, account_wxid?: string) => Promise<any>
  get_import_progress: (task_id: string) => Promise<any>
  refresh_wechat_contact_avatars: (
    db_key: string,
    custom_paths?: WechatCustomPaths,
    account_wxid?: string,
  ) => Promise<any>
  detect_wechat_import_increment: (account_wxid?: string) => Promise<any>
  // 通用导入与分析
  ingest_data: (file_path: string, options?: Record<string, any>) => Promise<any>
  get_conversation_list: (account_wxid?: string) => Promise<any>
  export_chat_records: (conversation_id: number, format?: string, start_date?: string, end_date?: string) => Promise<any>
  get_analysis: (params: { conversation_id: number; from: string; to: string }) => Promise<any>
  // 时光深度：分桶情绪演变/里程碑（bucket: day/week/month/year；日期窗只作用情绪曲线，
  // 词云/大五/里程碑按全会话·章节边界分段，payload.chapter_spans）
  get_deep_analysis: (conversation_id: number, from: string, to: string, bucket?: string) => Promise<any>
  // 时光深度：关系章节（变点检测分段+周级大五分布，纯统计零 LLM；全会话口径不收日期窗）
  get_relationship_chapters: (conversation_id: number) => Promise<any>
  start_chapter_summaries: (conversation_id: number) => Promise<any>
  get_chapter_summaries_progress: (task_id?: string) => Promise<any>
  cancel_chapter_summaries: (task_id?: string) => Promise<any>
  // 时光深度：情感补算（sentiment_cache 缺口后台补算，任务+轮询）
  get_sentiment_coverage: (conversation_id: number) => Promise<any>
  start_sentiment_backfill: (conversation_id: number) => Promise<any>
  get_sentiment_backfill_progress: (task_id: string) => Promise<any>
  cancel_sentiment_backfill: (task_id?: string) => Promise<any>
  // 表情博物馆（§6.1）：双方 Top/月度演变/小时节奏/自定义表情墙（快照缓存，fingerprint 失效整算）
  get_emoji_stats: (conversation_id: number, force_refresh?: boolean) => Promise<any>
  // 时光深度：大五人格印象（本地基础层永远可用；LLM 增强层 ±15 有界校正）
  // 可选 fromTs/toTs（秒级闭区间）为时间窗——大五演变面板按段取数，须与段边界一致；缺省全会话
  get_big5_impressions: (conversation_id: number, account_wxid?: string, fromTs?: number, toTs?: number) => Promise<any>
  enhance_big5_impressions: (conversation_id: number, account_wxid?: string, fromTs?: number, toTs?: number) => Promise<any>
  cancel_big5_impressions: (conversation_id: number, account_wxid?: string, fromTs?: number, toTs?: number) => Promise<any>
  // 画像演变（按章节边界分段对比，全会话口径；include_self 附带我的画像；force 无视缓存重算）
  generate_profile_evolution: (conversation_id: number, include_self?: boolean, force?: boolean, account_wxid?: string) => Promise<any>
  cancel_profile_evolution: (conversation_id: number, account_wxid?: string) => Promise<any>
  // 时光深度：分享海报（前端 html2canvas 合成，PNG 落盘导出目录）
  get_poster_payload: (conversation_id: number, from: string, to: string, account_wxid?: string) => Promise<any>
  // 年度报告/纪念册（§6.2 传播产线）：窗口 payload（温度封面/总量/词云/
  // 专属梗/表情/里程碑/节奏），REPORT_TEMPLATES 模板组消费
  get_report_payload: (conversation_id: number, from: string, to: string, account_wxid?: string) => Promise<any>
  // 专属梗词典（§4.3 画像页）：全会话跨度挖掘，条目比报告页宽
  get_meme_dictionary: (conversation_id: number) => Promise<any>
  // 镜像对照统计（§4.3 画像页）：回复速度/开场主动/字数投入的我↔TA 分侧聚合
  get_mirror_stats: (conversation_id: number) => Promise<any>
  save_share_image: (image_data: string, file_name?: string) => Promise<any>
  open_export_folder: () => Promise<any>
  generate_suggestion: (intent: string, context: Record<string, any>) => Promise<any>
  start_suggestion_stream: (intent: string, context: Record<string, any>) => Promise<any>
  get_suggestion_stream: (stream_id: string, cursor?: number) => Promise<any>
  get_settings: () => Promise<any>
  get_current_user_profile: (account_wxid?: string) => Promise<any>
  set_settings: (payload: Record<string, any>) => Promise<any>
  perform_close_action: (action: string) => Promise<any>
  get_rag_status: (account_wxid?: string) => Promise<any>
  get_monitor_rag_status: (account_wxid?: string) => Promise<any>
  get_rag_log_detail: (log_id: number) => Promise<any>
  get_contact_facts: (conversation_id: number, account_wxid?: string, limit?: number, offset?: number, sort?: string, kind?: string, enabled?: boolean) => Promise<any>
  set_fact_feedback: (fact_id: number, action: string, reason?: string) => Promise<any>
  list_memory_cards: (conversation_id: number, account_wxid?: string, saved_only?: boolean, offset?: number, hidden_only?: boolean) => Promise<MemoryPage>
  get_memory_card_context: (conversation_id: number, fact_id: number, account_wxid?: string) => Promise<MemoryContext>
  set_memory_card_hidden: (conversation_id: number, fact_id: number, hidden: boolean, account_wxid?: string) => Promise<{ ok: boolean; hidden?: boolean; error?: string }>
  set_memory_card_saved: (conversation_id: number, fact_id: number, saved: boolean, account_wxid?: string) => Promise<{ ok: boolean; saved?: boolean; error?: string }>
  get_fact_evolution: (fact_id: number, account_wxid?: string) => Promise<any>
  rebuild_rag_index: (conversation_id: number, account_wxid?: string) => Promise<any>
  clear_rag_index: (conversation_id: number, account_wxid?: string) => Promise<any>
  backfill_all_rag_extraction: (account_wxid?: string) => Promise<any>
  set_rag_conversation_enabled: (conversation_id: number, enabled: boolean, account_wxid?: string) => Promise<any>
  set_rag_fact_read_mode: (conversation_id: number, mode: 'inherit' | 'facts' | 'documents', account_wxid?: string) => Promise<any>
  update_model_root_dir: (new_dir: string) => Promise<any>
  get_embedding_cache_stats: () => Promise<{ ok: boolean; rows: number; bytes: number; max_rows: number; by_model: Array<{ model: string; device: string; rows: number }> }>
  clear_embedding_cache: () => Promise<{ ok: boolean; deleted?: number; error?: string }>
  // 好感度分析与配置（与 backend Bridge 方法一一对应，F8）
  get_relationship_context: (conversation_id: number) => Promise<any>
  save_relationship_context: (conversation_id: number, context: Record<string, any>) => Promise<any>
  get_relationship_field_options: () => Promise<any>
  get_affinity_config: (conversation_id: number) => Promise<any>
  update_affinity_config: (conversation_id: number, config: Record<string, any>) => Promise<any>
  get_affinity_keywords: () => Promise<any>
  add_affinity_keywords: (category: string, keywords: any[]) => Promise<any>
  remove_affinity_keywords: (category: string, keywords: any[]) => Promise<any>
  get_preference_keywords: (conversation_id: number) => Promise<any>
  update_preference_keywords: (conversation_id: number, keywords: any[]) => Promise<any>
  cancel_analysis: () => Promise<any>
  analyze_affinity: (conversation_id: number, force_reanalyze?: boolean, config_overrides?: Record<string, any>) => Promise<any>
  retry_llm_relationship: (conversation_id: number) => Promise<any>
  get_affinity_scores: (conversation_id: number) => Promise<any>
  // 脉搏页：门面指标聚合（指标直白化层，只翻译不新算）
  get_pulse_overview: (conversation_id: number) => Promise<any>
  // 关系周报：读本周（无则同步落模板版）；LLM 升级后台跑，前端轮询读取
  get_weekly_report: (conversation_id: number) => Promise<any>
  request_weekly_llm: (conversation_id: number) => Promise<any>
  // 文件/目录选择
  select_file: (title?: string, file_types?: string) => Promise<any>
  select_directory: (title?: string) => Promise<any>
  scan_wechat_directory: (wechat_dir: string) => Promise<any>
  // 实时监听
  start_realtime_monitor: (talker_display_name: string, resume_mode?: string, account_wxid?: string) => Promise<any>
  stop_realtime_monitor: (user_chat_history?: any[]) => Promise<any>
  get_realtime_status: () => Promise<any>
  get_realtime_messages: (batch_id: string, limit?: number) => Promise<any>
  get_realtime_resume_info: (talker_display_name: string, threshold_seconds?: number, account_wxid?: string) => Promise<any>
  run_realtime_backfill: (
    talker_display_name: string,
    threshold_seconds?: number,
    max_scroll_rounds?: number,
    account_wxid?: string,
  ) => Promise<any>
  // AI 建议（建议配置按联系人存储：conversation_id 维度，缺省回落内置默认）
  get_pending_suggestions: (batch_id: string, account_wxid?: string) => Promise<any>
  get_realtime_recent_messages: (batch_id: string, limit?: number, account_wxid?: string) => Promise<any>
  dismiss_suggestion: (suggestion_id: number) => Promise<any>
  get_suggestion_config: (conversation_id?: number) => Promise<any>
  set_suggestion_config: (config: any, conversation_id?: number) => Promise<any>
  get_dynamic_quick_prompts: (batch_id: string) => Promise<any>
  // LLM 模型管理
  get_llm_models: () => Promise<any>
  save_llm_model: (model: Record<string, any>) => Promise<any>
  delete_llm_model: (model_id: number) => Promise<any>
  fetch_provider_models: (base_url: string, api_key?: string) => Promise<any>
  // 联系人画像与本体画像（from_ts/to_ts 可选历史时间窗，秒级闭区间；window 为快照窗口标注）
  get_contact_profile: (display_name: string, account_wxid?: string) => Promise<any>
  generate_contact_profile: (display_name: string, budget_level?: string, custom_budget?: number, account_wxid?: string, cancel_key?: number, from_ts?: number, to_ts?: number) => Promise<any>
  get_self_profile: (display_name: string, account_wxid?: string) => Promise<any>
  generate_self_profile: (display_name: string, budget_level?: string, custom_budget?: number, account_wxid?: string, cancel_key?: number, from_ts?: number, to_ts?: number) => Promise<any>
  cancel_profile_generation: (cancel_key: number) => Promise<any>
  list_profile_snapshots: (display_name: string, account_wxid?: string, profile_kind?: 'contact' | 'self', window_kind?: 'rolling' | 'custom') => Promise<any>
  // 特征提取
  extract_features: (conversation_id: number, config?: FeatureExtractionConfig) => Promise<any>
  get_extraction_progress: (task_id: string) => Promise<any>
  get_sessions: (conversation_id: number, limit?: number, offset?: number) => Promise<any>
  get_session_messages: (session_id: number) => Promise<any>
  get_conversation_span: (conversation_id: number) => Promise<{ success: boolean; data?: { from_date: string; to_date: string } | null; error?: string }>
  get_milestone_messages: (conversation_id: number, start_ms: number, end_ms?: number, limit?: number) => Promise<any>
  get_response_times: (conversation_id: number) => Promise<any>
  get_initiative_stats: (conversation_id: number) => Promise<any>
  get_word_counts: (conversation_id: number, by_session?: boolean) => Promise<any>
  get_activity_calendar: (conversation_id: number, year?: number) => Promise<any>
  reanalyze: (conversation_id: number) => Promise<any>
  // 悬浮窗管理
  enter_floating_mode: () => Promise<any>
  exit_floating_mode: () => Promise<any>
  get_floating_status: () => Promise<any>
  set_floating_expanded: (expanded: boolean) => Promise<any>
  start_floating_drag: () => Promise<any>
  move_floating_window: (dx: number, dy: number) => Promise<any>
  // 主窗口无框 chrome（自绘标题栏）
  window_drag_start: () => Promise<any>
  window_move_to: (x: number, y: number) => Promise<any>
  window_start_resize: (edge: string) => Promise<any>
  window_resize_to: (x: number, y: number, width: number, height: number, anchor?: string) => Promise<any>
  window_toggle_maximized: () => Promise<{ ok: boolean; maximized?: boolean; error?: string }>
  window_minimize: () => Promise<any>
  // 好感度分析进度
  check_gpu_status: () => Promise<any>
  check_analysis_model_status: () => Promise<any>
  get_affinity_progress: (task_id: string) => Promise<any>
  // 问问微信（历史问答 + 引用溯源）；history 为近期问答（时间升序），支持多轮指代；
  // req_id 提供时 LLM 正文增量经 chrono:qa-push 事件实时回传（打字机）
  ask_history: (
    conversation_id: number,
    question: string,
    history?: Array<{ question: string; answer: string }>,
    req_id?: string
  ) => Promise<any>
  cancel_history_qa: (conversation_id: number) => Promise<any>
  // 陪练（智囊页）：贴 TA 的消息 → 三温度档回复方向+后果预判；取消同问答 scope
  rehearse_reply: (conversation_id: number, received_text: string) => Promise<any>
  // AI 分身（画像页·分身聊天）：以 TA 的口吻模拟对话（画像+语气采样+相关记忆）；
  // history 为此前轮次（时间升序，{role:'user'|'assistant', content}）；
  // req_id 提供时增量经 chrono:avatar-push 事件实时回传（打字机）
  ask_avatar_chat: (
    conversation_id: number,
    message: string,
    history?: Array<{ role: string; content: string }>,
    req_id?: string
  ) => Promise<any>
  cancel_avatar_chat: (conversation_id: number) => Promise<any>
  // 群聊统计与日报
  get_group_stats: (conversation_id: number, start?: number, end?: number) => Promise<any>
  generate_group_summary: (conversation_id: number, days?: number) => Promise<any>
  cancel_group_summary: (conversation_id: number) => Promise<any>
  get_group_member_big5: (conversation_id: number) => Promise<any>
  // 关系体检报告导出
  export_affinity_report: (conversation_id: number) => Promise<any>
  // 会话线程归档与继承
  get_latest_thread: (display_name: string, account_wxid?: string) => Promise<any>
  load_thread_context: (thread_id: number) => Promise<any>
  open_external_url: (url: string) => Promise<any>
}

function getApi(): PyWebViewApi {
  const api = (window as any)?.pywebview?.api
  if (!api) throw new Error('pywebview.api 未就绪')
  return api as PyWebViewApi
}

export async function bridgeReady(): Promise<void> {
  if ((window as any)?.pywebview?.api) return
  await new Promise<void>((resolve) => {
    window.addEventListener('pywebviewready', () => resolve(), { once: true })
  })
}

export const api: PyWebViewApi = new Proxy({} as any, {
  get(_, prop: string) {
    return async (...args: any[]) => {
      await bridgeReady()
      const a = getApi()
      return (a as any)[prop](...args)
    }
  }
})
