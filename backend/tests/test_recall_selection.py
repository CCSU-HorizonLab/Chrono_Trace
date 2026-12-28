"""Validate featured recall against the user's scored synthetic excerpts."""

import pytest

from app.webview.api.recall_selection import is_featured_memory


# Seed likely index entries for this policy test. It does not run the extractor.
_CASES = [
    (1, "event", True, [(1, "今天终面过了！这几个月没少听我吐槽吧。"), (0, "你昨天还说肯定没戏。快，把我们练面试用的那个计时器卸了。"), (1, "不卸，下次轮到我给你计时。")]),
    (2, "plan", False, [(0, "下周要不要去北山骑车？我找了条沿河的路线。"), (1, "等我看下周末要不要加班，周五答复你。")]),
    (3, "event", False, [(1, "到了吗？"), (0, "在楼下，你下来吧。"), (1, "好，等我两分钟。")]),
    (4, "plan", True, [(1, "你今天在坡顶停下来等我，我还以为你早就骑下去了。"), (0, "说好了一起骑嘛。下次带件干衣服，你那件到家还在滴水。")]),
    (5, "preference", True, [(0, "我一般喝冰美式，不加糖。下午三点以后就喝茶，不然晚上睡不着。"), (1, "好，下次帮你带。")]),
    (6, "event", True, [(1, "你昨天是不是在我家楼下坐到十二点？"), (0, "十一点半吧，看到你发『睡得着了』我就走了。"), (1, "其实没发生什么大事，就是那晚不太想一个人待着。谢谢你。")]),
    (7, "event", False, [(0, "周五的演出票我退了，我临时要出差。下月也还不确定。"), (1, "收到，等你回来再约。")]),
    (8, "event", False, [(0, "刚翻到咱们以前出去玩拍的那卷胶片，居然还没冲。"), (1, "是海边那卷吗？我只记得有张照片你把手指拍进去了。"), (0, "就是那卷。等冲出来我发你。")]),
    (9, "event", False, [(1, "今天打车 38 块，你转我 19 就行。"), (0, "转了，看看收到了没。"), (1, "收到了。")]),
    (10, "event", True, [(0, "胶片冲出来了。海边那张是你把手指拍进去了，不是我。"), (1, "行，这张留着。第一张反而忘了是谁拍的。")]),
    (11, "event", True, [(0, "上周我自己去了青岛。早晨六点在海边坐着，一直等到太阳出来。"), (1, "难怪你那天发照片这么早。下次有机会带我去看看。")]),
    (12, "event", True, [(1, "你昨天在我妈面前说你已经吃过了，出门就买了两个包子。"), (0, "她做了一桌菜，我怕说饿了她又去加菜。"), (1, "她后来问我，你是不是怕她累着。")]),
    (13, "boundary", True, [(0, "以后别把我的工作消息转给别人哈。我知道你是想帮我问，但我不太舒服。"), (1, "明白了。以后先问你。")]),
    (14, "event", True, [(1, "今天那锅面，盐是不是放了两遍？"), (0, "你说『我还没放』的时候，我手里还拿着盐勺。"), (1, "以后这道菜就叫双倍确定。")]),
    (17, "plan", True, [(0, "我准备搬家了，还没定去哪。之前说想去杭州，后来感觉也不一定。"), (1, "等你定了告诉我，我来帮你收书。")]),
    (18, "event", True, [(0, "第一晚住进新家，刚发现你在纸箱底下塞了张『先开这一箱』。"), (1, "里面有灯泡和拖鞋。你搬家两次都先拆书，所以这次给你贴了张大一点的。")]),
    (20, "event", True, [(0, "今天路过旧校区，门卫室旁边那把长椅还在。"), (1, "就是咱俩每次说只坐十分钟，最后都坐到熄灯的那把？"), (0, "对。我拍了张照，突然想起那时候你总带着保温杯。")]),
]


@pytest.mark.parametrize("case", _CASES, ids=lambda case: str(case[0]))
def test_user_labeled_excerpt_selection(case):
    _, kind, expected, turns = case
    evidence = [{"is_sender": bool(side), "text": text} for side, text in turns]
    assert is_featured_memory(kind, turns[0][1], evidence) is expected


@pytest.mark.parametrize(("statement", "evidence", "expected"), [
    ("双方周六十点东门见", [(0, "周六十点东门见？我们一起去看展。"), (1, "好，周六十点东门见。")], True),
    ("双方已经约好去骑车", [(0, "周六十点一起去骑车？"), (1, "好，那就周日十一点去看展。")], False),
    ("对方安排要去参加活动", [(1, "都有安排了，我也是往你会去这个方向猜。"), (1, "但你具体去哪？")], False),
    ("我计划换个聚餐安排", [(1, "我还以为你要看展才让我改安排，我这才说去南门吧。"), (0, "当时还没决定。")], False),
    ("我还以为你今天在坡顶停下来等我", [(1, "我还以为你今天在坡顶停下来等我。"), (0, "今天我直接下山了。")], False),
    ("双方周六十点东门见", [(0, "周六十点东门见？我们一起去看展。"), (1, "好，周六十一点西门见。")], False),
])
def test_plan_evidence(statement, evidence, expected):
    turns = [{"is_sender": bool(side), "text": text} for side, text in evidence]
    assert is_featured_memory("plan", statement, turns) is expected
