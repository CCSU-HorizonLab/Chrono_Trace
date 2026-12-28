"""Conservative, evidence-based selection for the Memories view only."""

from __future__ import annotations

import re
from typing import Any, Sequence

_PLAN = {"plan", "plan_or_appointment", "promise", "promise_or_commitment"}
_PREFERENCE = {"preference", "preference_like", "preference_dislike", "recurring_habit", "hobby_or_game"}
_BOUNDARY = {"boundary", "relationship_boundary"}
_PERSONAL = {"personal_fact", "personal_profile", "health"}

_UNCERTAINTY = re.compile(r"还以为|不知道(?:是不是|要不要|会不会)|谁知道|往.{0,8}猜|我猜|估计(?:是|要|会)|(?:可能|大概)是")
_INVITATION = re.compile(r"要不要|有没有空|有空的话|要是有空|改天.{0,8}(?:一起|约)|找个时间")
_PENDING_REPLY = re.compile(r"再(?:答复|告诉你|回复你|约|确认)|先看看|还不确定|不一定去|还没定[时哪]|等我.{0,18}(?:再说|答复|回复)")
_CANCELLED = re.compile(r"取消了|(?:把|的).{0,18}(?:票|预约).{0,8}退了|退掉了|(?:这次|周[一二三四五六日天]|今晚|明天).{0,10}不去了")
_TRANSACTION = re.compile(r"(?:转我|转你|转账|收款|各付|AA|代付|报销).{0,9}(?:[0-9一二三四五六七八九十]+(?:块|元|刀)?|了)|打车.{0,12}\d+.{0,4}(?:元|块)")
_ROUTINE = re.compile(r"(?:到了吗|到哪了|在楼下|下来吧|等我两分钟|稍等|路上了|我到了|收到啦?|报销|转账)")
_QUESTION = re.compile(r'[吗么？?]$')
_ACKNOWLEDGEMENT = re.compile(r'^(?:好|嗯|哦|行|可以|收到|哈哈)[，。！!]*$')
_MENTION = re.compile(r"^(?:我|对方)提到[：:]\s*")
_EXPLICIT_PLAN = re.compile(r"(?:(?:我|我们)(?:已经|最近)?|^)(?:准备|打算|计划|决定|想好了|要)(?:去|开始)?")
_LIFE_PLAN = re.compile(r"搬家|搬入|入职|换工作|离职|辞职|转岗|搬到|留学|报考|结婚|领证|买房|退休|开业|毕业|出院|复诊")
_DAY = re.compile(r"(?:周|星期)[一二三四五六日天]|[上下]周|明[天早晚]|后天|\d{1,2}[月日号]")
_CLOCK = re.compile(r"\d{1,2}(?:[点时]|:\d{2})|(?:十[一二]?|[一二三四五六七八九])点")
_MEETING_POINT = re.compile(r"[东西南北]门")
_TIME_OR_LOCATION = re.compile(f"{_DAY.pattern}|{_CLOCK.pattern}|{_MEETING_POINT.pattern}|门口|车站|老地方")
_ACTION = re.compile(r"见面|碰头|接你|接我|一起|见$|出发|集合|取(?:书|票|行李)|吃饭|骑车|爬山|看展|看电影|坐车|去.{1,15}(?:门口|车站|见)")
_EXPLICIT_AGREEMENT = re.compile(r"就这么定|那就.{1,18}(?:见|集合|碰头|去|一起)|定好了|定了|没问题|可以.{0,12}(?:见|到|去)|(?:好|行|嗯)[，,。！!]\s*[^，。]{2,22}(?:见|集合|碰头|到)")
_STABLE = re.compile(r"一般|平时|向来|习惯|每次|每周|经常|长期|一直|喜欢|讨厌|不爱|不喜欢|忌口|过敏|不(?:吃|喝|碰|抽|玩)")
_BOUNDARY_SIGNAL = re.compile(r"以后.{0,18}(?:别|不要|先问)|别.{0,18}(?:发给|转发|告诉别人|给别人)|不希望|我介意|我不接受|(?:转发|发给|转给).{0,16}(?:不舒服|我不同意)")
_PAST_TIME = re.compile(r"那次|那天|那晚|上次|去年|上周|昨晚|昨天|今天|以前|刚才|第一(?:次|晚|天)|那时候|当时")
_EVENT_DETAIL = re.compile(r"一起|幸亏|谢谢|一直.{0,12}等|等到|等我|留下|留下来|还记得|套路梗|就叫|起名|送给|陪我|陪你|闹钟|计时器|合照|票根|照片|胶片|纸条|长椅|内胎|包子")
_COMPLETED = re.compile(r"终面过了|面试过了|通过.{0,12}面试|拿到.{0,14}(?:offer|录取)|搬进|住进|冲出来了|刚冲完|翻印好了|修好了|办完了|拍了.{0,4}(?:照|张|照片)|(?:独自|一个人|自己).{0,4}去(?:了|过)|骑(?:完|了)|停下(?:来)?等(?:我|你)|掉头回来接(?:我|你)|爆胎|到了山顶|等到.{2,12}(?:点|出来|下去)|考上了|就职了", re.IGNORECASE)
_PENDING_TASK = re.compile(r"还没.{0,5}(?:冲|洗|修|弄|整理|导出|写|发出)|没来得及.{0,5}(?:冲|洗|修|弄|整理|做|写)|等.{0,10}(?:冲出|洗出|修好).{0,8}(?:再|后|我发|发你)")
_UNRESOLVED_REFERENCE = re.compile(r"都不是.{0,8}就那|不知道是哪|记不清是哪|等.{0,5}找.{0,10}照片")
_STABLE_PERSONAL = re.compile(r"我.{0,8}(?:在|住在|来自|从事|工作于|毕业于|是|每周|确诊|过敏).{2,24}|(?:已经|刚刚|终于).{0,12}(?:入职|毕业|搬进|搬到|通过|考上|拿到)")


def _primary_text(content: str) -> str:
    return _MENTION.sub("", content.split("\n相关上下文", 1)[0].strip()).strip("“”\" ")


def _evidence_texts(evidence: Sequence[dict[str, Any]]) -> list[str]:
    return [str(message.get("text") or "").strip() for message in evidence]


def _routine_only(texts: list[str]) -> bool:
    lines = [line for line in texts if line]
    return bool(lines) and all(
        _ACKNOWLEDGEMENT.fullmatch(line) or (_ROUTINE.search(line) and len(line) <= 20)
        for line in lines
    )


def _conflicting_schedule(proposal: str, reply: str) -> bool:
    for pattern in (_DAY, _CLOCK, _MEETING_POINT):
        proposed = set(pattern.findall(proposal))
        answered = set(pattern.findall(reply))
        if proposed and answered and proposed.isdisjoint(answered):
            return True
    return False


def _is_confirmed_plan(evidence: Sequence[dict[str, Any]], texts: list[str]) -> bool:
    if len({bool(message.get("is_sender")) for message in evidence}) < 2:
        return False
    for index, line in enumerate(texts):
        if not (_TIME_OR_LOCATION.search(line) and _ACTION.search(line)):
            continue
        role = bool(evidence[index].get("is_sender"))
        for response, response_text in zip(evidence[index + 1:], texts[index + 1:]):
            if bool(response.get("is_sender")) == role:
                continue
            if _PENDING_REPLY.search(response_text) or _UNCERTAINTY.search(response_text):
                return False
            agreed = _EXPLICIT_AGREEMENT.search(response_text)
            if not agreed or _INVITATION.search(response_text):
                continue
            if not _conflicting_schedule(line, response_text):
                return True
    return False


def _has_completed_clause(text: str) -> bool:
    return any(
        _PAST_TIME.search(clause) and _COMPLETED.search(clause)
        and not _UNCERTAINTY.search(clause) and not _QUESTION.search(clause)
        for clause in re.split(r"[，。；！,\n;!]", text)
    )


def is_featured_memory(kind: str, content: str, evidence: Sequence[dict[str, Any]]) -> bool:
    """Decide whether an indexed fact is a useful, grounded default-view excerpt."""
    primary = _primary_text(content)
    if not primary or not evidence:
        return False
    texts = _evidence_texts(evidence)
    original = "\n".join(texts)
    focal = next((text for text in texts if text and primary == text), "")
    if _TRANSACTION.search(original) or _CANCELLED.search(original) or _routine_only(texts):
        return False
    anchor = focal or primary
    if _UNCERTAINTY.search(anchor) and not _has_completed_clause(anchor):
        return False
    if _UNRESOLVED_REFERENCE.search(original):
        return False

    if kind in _BOUNDARY:
        return any(_BOUNDARY_SIGNAL.search(line) for line in texts)
    if kind in _PREFERENCE:
        return any(
            _STABLE.search(line) and not _INVITATION.search(line) and not _QUESTION.search(line) and len(line) >= 5
            for line in texts
        )
    if kind in _PLAN:
        if any(
            _EXPLICIT_PLAN.search(line) and _LIFE_PLAN.search(line) and not _INVITATION.search(line) and not _QUESTION.search(line)
            for line in texts
        ):
            return True
        if _is_confirmed_plan(evidence, texts):
            return True
        # The original index can tag a retrospective event as a plan.
        return not _INVITATION.search(original) and any(_has_completed_clause(line) for line in texts)

    completed = bool(_COMPLETED.search(original))
    if _PENDING_TASK.search(original) and not completed:
        return False
    if _INVITATION.search(primary) and not completed:
        return False
    if completed or (_PAST_TIME.search(original) and _EVENT_DETAIL.search(original)):
        return True
    return kind in _PERSONAL and any(
        _STABLE_PERSONAL.search(line) and not _UNCERTAINTY.search(line) for line in texts
    )
